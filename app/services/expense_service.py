# app/services/expense_service.py
#
# ExpenseService — business rules for expenses.
#
# This is the SERVICE LAYER. Its job:
#   1. Enforce business rules BEFORE touching the database
#   2. Coordinate between the repository and business logic
#   3. Raise meaningful errors when rules are violated
#
# The route calls the service. The service calls the repository.
# The repository talks to the database.
#
#   Route → Service → Repository → Database
#
# Business rules enforced here:
#   - Amount cannot exceed MAX_EXPENSE_AMOUNT (from settings)
#   - Receipt URL required when amount > REQUIRE_RECEIPT_ABOVE (from settings)
#   - Status transitions: only valid paths allowed
#       draft → submitted
#       submitted → approved
#       submitted → rejected

from datetime import date

from app.repositories.expense_repo import ExpenseRepository
from app.models.database.expense import Expense
from app.core.config import get_settings
import logging

logger = logging.getLogger(__name__)
# __name__ resolves to "app.services.expense_service"
# This means every log line from this file is labelled:
#   app.services.expense_service  DEBUG  <message>
# Freshers can immediately see WHICH file produced which log line.

# Valid status transitions: current_status → allowed next statuses
VALID_TRANSITIONS: dict[str, list[str]] = {
    "draft":     ["submitted"],
    "submitted": ["approved", "rejected"],
    "approved":  [],
    "rejected":  [],
}


class ExpenseService:
    """
    Service layer for Expense business logic.

    Usage:
        service = ExpenseService(repo=expense_repo)
        expense = await service.create_expense(data)
        expense = await service.submit_expense(id=1)
    """

    def __init__(self, repo: ExpenseRepository):
        self.repo = repo
        self.settings = get_settings()

    async def create_expense(self, data: dict) -> Expense:
        """
        Create a new expense — business rules enforced BEFORE saving.

        Rules:
            1. Amount cannot exceed MAX_EXPENSE_AMOUNT
            2. If amount > REQUIRE_RECEIPT_ABOVE, receipt_url is required
        """
        amount = data.get("amount", 0)
        receipt_url = data.get("receipt_url")

        logger.debug("create_expense called — title=%r amount=%s receipt=%r",
                     data.get("title"), amount, receipt_url)

        # Rule 1 — amount limit
        if amount > self.settings.MAX_EXPENSE_AMOUNT:
            logger.debug("RULE 1 BLOCKED — amount %s > MAX_EXPENSE_AMOUNT %s",
                         amount, self.settings.MAX_EXPENSE_AMOUNT)
            raise ValueError(
                f"Amount {amount} exceeds the maximum allowed amount of "
                f"{self.settings.MAX_EXPENSE_AMOUNT}. "
                f"Expenses above this limit require Finance Director approval."
            )
        logger.debug("RULE 1 PASSED — amount %s <= MAX_EXPENSE_AMOUNT %s",
                     amount, self.settings.MAX_EXPENSE_AMOUNT)

        # Rule 2 — receipt required above threshold
        if amount > self.settings.REQUIRE_RECEIPT_ABOVE and not receipt_url:
            logger.debug("RULE 2 BLOCKED — amount %s > REQUIRE_RECEIPT_ABOVE %s and no receipt",
                         amount, self.settings.REQUIRE_RECEIPT_ABOVE)
            raise ValueError(
                f"Receipt URL is required for expenses above "
                f"{self.settings.REQUIRE_RECEIPT_ABOVE}. "
                f"Please upload a receipt and provide the URL."
            )
        logger.debug("RULE 2 PASSED — receipt check OK (amount=%s threshold=%s receipt=%r)",
                     amount, self.settings.REQUIRE_RECEIPT_ABOVE, receipt_url)

        logger.debug("All rules passed — calling repo.create()")
        expense = await self.repo.create(data)
        logger.debug("Expense created in DB — id=%s status=%s", expense.id, expense.status)
        return expense

    async def submit_expense(self, id: int) -> Expense:
        """
        Submit an expense for approval — enforces status transition draft → submitted.
        """
        logger.debug("submit_expense called — id=%s", id)
        expense = await self.repo.get_by_id(id)

        if expense is None:
            logger.debug("submit_expense BLOCKED — id=%s not found in DB", id)
            raise ValueError(f"Expense with id={id} not found.")

        logger.debug("Expense found — id=%s current_status=%r", id, expense.status)

        if expense.status != "draft":
            allowed = VALID_TRANSITIONS.get(expense.status, [])
            logger.debug("TRANSITION BLOCKED — %r → 'submitted' is not allowed. allowed from %r: %s",
                         expense.status, expense.status, allowed or "none")
            raise ValueError(
                f"Cannot submit expense id={id}. "
                f"Current status is '{expense.status}'. "
                f"Submit is only allowed from 'draft' status. "
                f"Valid next transitions from '{expense.status}': {allowed or 'none'}."
            )

        logger.debug("TRANSITION OK — 'draft' → 'submitted' for id=%s", id)
        updated = await self.repo.update_status(id=id, new_status="submitted")
        logger.debug("Expense id=%s status updated to %r", id, updated.status)
        return updated

    async def approve_expense(self, id: int, comment: str | None = None) -> Expense:
        """
        Approve an expense — enforces status transition submitted → approved.

        Production-grade rules checked at approval time:
          1. Must be in 'submitted' status
          2. Expense amount must not exceed the manager approval limit
             (above this the Finance Director must sign off)
          3. Expense must not be older than MAX_EXPENSE_AGE_DAYS days
             (prevents approving stale / forgotten claims)
          4. Receipt URL must still be present for high-value expenses
             (defensive double-check — data could have been modified)
        """
        logger.debug("approve_expense called — id=%s", id)
        expense = await self.repo.get_by_id(id)

        if expense is None:
            logger.debug("approve_expense BLOCKED — id=%s not found in DB", id)
            raise ValueError(f"Expense with id={id} not found.")

        logger.debug("Expense found — id=%s status=%r amount=%s date=%s",
                     id, expense.status, expense.amount, expense.expense_date)

        # Rule 1 — must be submitted
        if expense.status != "submitted":
            logger.debug("RULE 1 BLOCKED — %r → 'approved' is not allowed", expense.status)
            raise ValueError(
                f"Cannot approve expense id={id}. "
                f"Current status is '{expense.status}'. "
                f"Approve is only allowed from 'submitted' status."
            )
        logger.debug("RULE 1 PASSED — status is 'submitted'")

        # Rule 2 — manager approval limit
        # Above MANAGER_APPROVAL_LIMIT, only the Finance Director can approve.
        # This enforces separation of duties: no single manager can approve
        # large amounts without a higher authority.
        if expense.amount > self.settings.MANAGER_APPROVAL_LIMIT:
            logger.debug(
                "RULE 2 BLOCKED — amount %.2f exceeds MANAGER_APPROVAL_LIMIT %.2f",
                expense.amount, self.settings.MANAGER_APPROVAL_LIMIT,
            )
            raise ValueError(
                f"Expense id={id} amount ${expense.amount:.2f} exceeds the manager "
                f"approval limit of ${self.settings.MANAGER_APPROVAL_LIMIT:.2f}. "
                f"Finance Director approval is required for high-value expenses."
            )
        logger.debug("RULE 2 PASSED — amount %.2f within manager limit %.2f",
                     expense.amount, self.settings.MANAGER_APPROVAL_LIMIT)

        # Rule 3 — expense must not be stale
        # Count days from the expense date (the date the cost was incurred).
        # Companies typically require expenses to be submitted and approved
        # within 30–90 days.  Approving 6-month-old claims is a red flag for
        # fraudulent or inflated retrospective expense claims.
        age_days = (date.today() - expense.expense_date).days
        if age_days > self.settings.MAX_EXPENSE_AGE_DAYS:
            logger.debug(
                "RULE 3 BLOCKED — expense is %d days old, MAX_EXPENSE_AGE_DAYS=%d",
                age_days, self.settings.MAX_EXPENSE_AGE_DAYS,
            )
            raise ValueError(
                f"Expense id={id} is {age_days} days old (incurred on {expense.expense_date}). "
                f"Cannot approve expenses older than {self.settings.MAX_EXPENSE_AGE_DAYS} days. "
                f"Ask the employee to re-submit with Finance team justification."
            )
        logger.debug("RULE 3 PASSED — expense is %d days old (limit=%d)",
                     age_days, self.settings.MAX_EXPENSE_AGE_DAYS)

        # Rule 4 — receipt must be present for high-value expenses
        # Even though we enforce receipt at creation time, we re-check here
        # as a defensive measure ('belt and suspenders').  Data could have
        # been patched directly in the DB or the threshold could have changed.
        if expense.amount > self.settings.REQUIRE_RECEIPT_ABOVE and not expense.receipt_url:
            logger.debug(
                "RULE 4 BLOCKED — amount %.2f > REQUIRE_RECEIPT_ABOVE %.2f but no receipt on file",
                expense.amount, self.settings.REQUIRE_RECEIPT_ABOVE,
            )
            raise ValueError(
                f"Cannot approve expense id={id}: receipt URL is missing for an expense "
                f"of ${expense.amount:.2f} (receipt required above "
                f"${self.settings.REQUIRE_RECEIPT_ABOVE:.2f}). "
                f"Ask the employee to attach a receipt before re-submitting."
            )
        logger.debug("RULE 4 PASSED — receipt check OK")

        logger.debug("ALL RULES PASSED — transitioning 'submitted' → 'approved' for id=%s", id)
        updated = await self.repo.update_status(id=id, new_status="approved", comment=comment)
        logger.debug("Expense id=%s approved — reviewed_at=%s", id, updated.reviewed_at)
        return updated

    async def reject_expense(self, id: int, reason: str) -> Expense:
        """
        Reject an expense — enforces status transition submitted → rejected.

        Production-grade rules:
          1. Reason must be at least MIN_REJECT_REASON_LENGTH characters
             A short vague reason ('denied', 'no') is not good enough —
             employees have a right to know exactly why they were rejected
             so they can correct and resubmit.
          2. Reason must not be only whitespace
          3. Must be in 'submitted' status
        """
        logger.debug("reject_expense called — id=%s reason=%r", id, reason)

        # Rule 1 — rejection reason quality
        # MIN_REJECT_REASON_LENGTH comes from settings (default 20 chars).
        # A good rejection reason example:
        #   BAD:  "no"  (2 chars — employee has no idea what to fix)
        #   BAD:  "invalid receipt"  (15 chars — still vague)
        #   GOOD: "Receipt image is blurry and amount is illegible."  (50 chars)
        stripped_reason = (reason or "").strip()
        if len(stripped_reason) < self.settings.MIN_REJECT_REASON_LENGTH:
            logger.debug(
                "RULE 1 BLOCKED — reason %d chars (stripped), minimum is %d",
                len(stripped_reason), self.settings.MIN_REJECT_REASON_LENGTH,
            )
            raise ValueError(
                f"Rejection reason is too short ({len(stripped_reason)} characters). "
                f"Minimum required: {self.settings.MIN_REJECT_REASON_LENGTH} characters. "
                f"Employees must be given a clear, actionable reason for rejection "
                f"so they can correct and resubmit their expense."
            )
        logger.debug("RULE 1 PASSED — reason length %d chars OK", len(stripped_reason))

        expense = await self.repo.get_by_id(id)

        if expense is None:
            logger.debug("reject_expense BLOCKED — id=%s not found in DB", id)
            raise ValueError(f"Expense with id={id} not found.")

        logger.debug("Expense found — id=%s current_status=%r", id, expense.status)

        # Rule 2 — must be submitted
        if expense.status != "submitted":
            logger.debug("RULE 2 BLOCKED — %r → 'rejected' is not allowed", expense.status)
            raise ValueError(
                f"Cannot reject expense id={id}. "
                f"Current status is '{expense.status}'. "
                f"Reject is only allowed from 'submitted' status."
            )
        logger.debug("RULE 2 PASSED — status is 'submitted'")

        logger.debug("ALL RULES PASSED — transitioning 'submitted' → 'rejected' for id=%s", id)
        # reason is stored as manager_comment so the employee can read why
        updated = await self.repo.update_status(id=id, new_status="rejected", comment=stripped_reason)
        logger.debug("Expense id=%s rejected — reviewed_at=%s comment=%r",
                     id, updated.reviewed_at, updated.manager_comment)
        return updated

    async def update_expense(self, id: int, data: dict) -> Expense:
        """
        Partially update an expense — only allowed while status is 'draft'.
        """
        logger.debug("update_expense called — id=%s fields=%s", id, list(data.keys()))
        expense = await self.repo.get_by_id(id)

        if expense is None:
            logger.debug("update_expense BLOCKED — id=%s not found in DB", id)
            raise ValueError(f"Expense with id={id} not found.")

        logger.debug("Expense found — id=%s current_status=%r", id, expense.status)

        if expense.status != "draft":
            logger.debug("update_expense BLOCKED — only draft can be edited, current=%r", expense.status)
            raise ValueError(
                f"Cannot edit expense id={id}. "
                f"Only draft expenses can be modified. "
                f"Current status: '{expense.status}'."
            )

        # Remove keys with None values — only apply fields explicitly provided
        changes = {k: v for k, v in data.items() if v is not None}
        logger.debug("Applying changes to id=%s — fields: %s", id, list(changes.keys()))
        updated = await self.repo.update(expense, changes)
        logger.debug("Expense id=%s updated successfully", id)
        return updated
