# app/routes/expenses.py
#
# Production-style REST endpoints for the Expense resource.
#
# URL prefix: /api/v1/expenses  (registered in main.py)
#
# Endpoint summary:
#   GET    /api/v1/expenses              — list expenses (paginated, filterable)
#   POST   /api/v1/expenses              — create a new draft expense
#   GET    /api/v1/expenses/{id}         — get a single expense
#   PATCH  /api/v1/expenses/{id}         — partial update (draft only)
#   DELETE /api/v1/expenses/{id}         — delete (draft only)
#   POST   /api/v1/expenses/{id}/submit  — submit for manager review
#   POST   /api/v1/expenses/{id}/approve — manager approves
#   POST   /api/v1/expenses/{id}/reject  — manager rejects (reason required)

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.schemas.expense import (
    ApproveRequest,
    ExpenseCreate,
    ExpenseResponse,
    ExpenseUpdate,
    RejectRequest,
)
from app.models.schemas.responses import DeleteResponse, ErrorResponse, PaginatedResponse, PaginationParams
from app.repositories.expense_repo import ExpenseRepository
from app.services.expense_service import ExpenseService

router = APIRouter(prefix="/expenses", tags=["Expenses"])


# ─── Dependency helpers ──────────────────────────────────────────────────────

async def get_expense_repo(db: AsyncSession = Depends(get_db)) -> ExpenseRepository:
    return ExpenseRepository(session=db)


async def get_expense_service(
    repo: ExpenseRepository = Depends(get_expense_repo),
) -> ExpenseService:
    return ExpenseService(repo=repo)


# ─── List ────────────────────────────────────────────────────────────────────

@router.get(
    "",
    response_model=PaginatedResponse[ExpenseResponse],
    summary="List expenses",
    responses={422: {"model": ErrorResponse}},
)
async def list_expenses(
    status: str | None = Query(
        default=None,
        description="Filter by workflow status",
        enum=["draft", "submitted", "approved", "rejected"],
    ),
    page: int = Query(default=1, ge=1, description="Page number"),
    per_page: int = Query(default=20, ge=1, le=100, description="Items per page"),
    repo: ExpenseRepository = Depends(get_expense_repo),
):
    """
    Returns a paginated list of expenses.

    **Optional filters:**
    - `status` — restrict to one workflow stage (rendered as a dropdown in Swagger)
    - `page` / `per_page` — standard pagination controls

    The response envelope always includes `total`, `page`, `per_page`, and
    `has_next` so clients can implement pagination without a separate count call.
    """
    paging = PaginationParams(page=page, per_page=per_page)

    if status:
        expenses = await repo.get_by_status(status)
        # apply pagination manually on the filtered list
        total = len(expenses)
        paged = expenses[paging.skip: paging.skip + paging.per_page]
    else:
        expenses = await repo.get_all(skip=paging.skip, limit=paging.per_page)
        all_expenses = await repo.get_all(skip=0, limit=10_000)
        total = len(all_expenses)
        paged = expenses

    return PaginatedResponse(
        items=paged,
        total=total,
        page=paging.page,
        per_page=paging.per_page,
        has_next=(paging.skip + len(paged)) < total,
    )


# ─── Create ──────────────────────────────────────────────────────────────────

@router.post(
    "",
    response_model=ExpenseResponse,
    status_code=201,
    summary="Create expense",
    responses={422: {"model": ErrorResponse}},
)
async def create_expense(
    data: ExpenseCreate,
    service: ExpenseService = Depends(get_expense_service),
):
    """
    Creates a new expense in **`draft`** status.

    **Business rules enforced by the service layer:**
    - Amount must not exceed `MAX_EXPENSE_AMOUNT`
    - Receipt URL is required when amount exceeds `REQUIRE_RECEIPT_ABOVE`

    Returns **201 Created** with the full expense object including its
    database-assigned `id`, `status`, and audit timestamps.
    """
    expense_data = data.model_dump()
    expense_data["submitted_by_id"] = 1   # replaced by auth in production
    expense_data["status"] = "draft"
    try:
        return await service.create_expense(expense_data)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


# ─── Read ─────────────────────────────────────────────────────────────────────

@router.get(
    "/{id}",
    response_model=ExpenseResponse,
    summary="Get expense",
    responses={
        404: {"model": ErrorResponse},
    },
)
async def get_expense(
    id: int,
    repo: ExpenseRepository = Depends(get_expense_repo),
):
    """
    Returns a single expense by its ID.

    **404** is returned when no expense exists with the given ID.

    FastAPI automatically returns **422** if `id` is not a valid integer
    (e.g. `/api/v1/expenses/abc`) — no extra validation code needed.
    """
    expense = await repo.get_by_id(id)
    if expense is None:
        raise HTTPException(status_code=404, detail=f"Expense id={id} not found.")
    return expense


# ─── Update ──────────────────────────────────────────────────────────────────

@router.patch(
    "/{id}",
    response_model=ExpenseResponse,
    summary="Update expense",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def update_expense(
    id: int,
    data: ExpenseUpdate,
    service: ExpenseService = Depends(get_expense_service),
):
    """
    Partially updates an expense.

    Only **`draft`** expenses can be edited. Once submitted or reviewed,
    the expense is locked — this protects the audit trail.

    All fields in `ExpenseUpdate` are optional — send only the fields
    you want to change. Omitted fields retain their current values.
    """
    try:
        return await service.update_expense(id=id, data=data.model_dump())
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg)


# ─── Delete ──────────────────────────────────────────────────────────────────

@router.delete(
    "/{id}",
    response_model=DeleteResponse,
    summary="Delete expense",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def delete_expense(
    id: int,
    repo: ExpenseRepository = Depends(get_expense_repo),
):
    """
    Permanently deletes an expense.

    **404** is returned if no expense exists with the given ID.

    In a full production system, delete would be restricted to `draft`
    expenses only. Submitted or approved expenses should be cancelled
    instead to preserve the financial audit trail.
    """
    deleted = await repo.delete(id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Expense id={id} not found.")
    return DeleteResponse(message="Expense deleted.", id=id)


# ─── Workflow ─────────────────────────────────────────────────────────────────

@router.post(
    "/{id}/submit",
    response_model=ExpenseResponse,
    summary="Submit for approval",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def submit_expense(
    id: int,
    service: ExpenseService = Depends(get_expense_service),
):
    """
    Transitions the expense from **`draft` → `submitted`**.

    The employee signals that the expense is complete and ready for
    manager review. After this point the expense cannot be edited.

    **422** is returned if the expense is not in `draft` status.
    """
    try:
        return await service.submit_expense(id=id)
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg)


@router.post(
    "/{id}/approve",
    response_model=ExpenseResponse,
    summary="Approve expense",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def approve_expense(
    id: int,
    body: ApproveRequest = ApproveRequest(),
    service: ExpenseService = Depends(get_expense_service),
):
    """
    Transitions the expense from **`submitted` → `approved`**.

    **Production business rules enforced by the service layer:**
    - Must be in `submitted` status
    - Amount must not exceed `MANAGER_APPROVAL_LIMIT` ($5,000 by default) —
      higher amounts require Finance Director approval
    - Expense date must be within `MAX_EXPENSE_AGE_DAYS` (90 days by default) —
      stale expenses cannot be approved
    - Receipt URL must still be present for amounts above `REQUIRE_RECEIPT_ABOVE`

    **Optional body:** `{ "comment": "Approved — receipt verified" }` —
    stored as `manager_comment` on the expense record.
    """
    try:
        return await service.approve_expense(id=id, comment=body.comment)
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg)


@router.post(
    "/{id}/reject",
    response_model=ExpenseResponse,
    summary="Reject expense",
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def reject_expense(
    id: int,
    body: RejectRequest,
    service: ExpenseService = Depends(get_expense_service),
):
    """
    Transitions the expense from **`submitted` → `rejected`**.

    A `reason` (**minimum 20 characters**) is required in the request body.
    Employees must be given a clear, actionable reason for rejection so
    they can correct and resubmit. Short vague reasons like "denied" are
    rejected by the API itself.

    The reason is stored as `manager_comment` on the expense record.

    **422** is returned if the expense is not in `submitted` status or if
    the rejection reason is too short.
    """
    try:
        return await service.reject_expense(id=id, reason=body.reason)
    except ValueError as e:
        msg = str(e)
        code = 404 if "not found" in msg.lower() else 422
        raise HTTPException(status_code=code, detail=msg)
