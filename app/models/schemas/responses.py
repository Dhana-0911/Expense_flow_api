# ============================================================
# SESSION 7+8 — Common response schemas
# ============================================================

from typing import Generic, TypeVar
from pydantic import BaseModel, Field

T = TypeVar("T")


# ─────────────────────────────────────────────────────────────
# PaginationParams — query parameters for list endpoints
# Used as Depends() in GET /api/v1/expenses
# ─────────────────────────────────────────────────────────────
class PaginationParams(BaseModel):
    page: int = Field(default=1, ge=1, description="Page number (starts at 1)")
    per_page: int = Field(default=20, ge=1, le=100, description="Items per page (max 100)")

    @property
    def skip(self) -> int:
        return (self.page - 1) * self.per_page


# ─────────────────────────────────────────────────────────────
# PaginatedResponse[T] — generic list response wrapper
# Works with any model: PaginatedResponse[ExpenseResponse]
# ─────────────────────────────────────────────────────────────
class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int = Field(..., description="Total number of matching records")
    page: int = Field(..., description="Current page number")
    per_page: int = Field(..., description="Items per page")
    has_next: bool = Field(..., description="Whether there are more pages")


# ─────────────────────────────────────────────────────────────
# DeleteResponse — returned by DELETE endpoints
# ─────────────────────────────────────────────────────────────
class DeleteResponse(BaseModel):
    message: str = Field(..., description="Confirmation message")
    id: int = Field(..., description="ID of the deleted record")


# ─────────────────────────────────────────────────────────────
# ErrorResponse — documents error body shape in Swagger
# FastAPI returns {"detail": "..."} for HTTPException.
# ─────────────────────────────────────────────────────────────
class ErrorResponse(BaseModel):
    detail: str = Field(..., description="Human-readable error description")

