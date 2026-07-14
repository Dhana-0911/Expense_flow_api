# app/repositories/expense_repo.py
# ExpenseRepository — expense-specific DB operations

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timezone

from app.repositories.base import BaseRepository
from app.models.database.expense import Expense


class ExpenseRepository(BaseRepository[Expense]):
    """
    Repository for the Expense model.
    Inherits: create / get_by_id / get_all / delete from BaseRepository.
    Adds: get_by_status — filter expenses by their status field.
    """

    def __init__(self, session: AsyncSession):
        # Pass the Expense model class and session to the base class
        super().__init__(model=Expense, session=session)

    async def get_by_status(self, status: str) -> list[Expense]:
        """Return all expenses with the given status (draft / pending / approved / rejected)."""
        stmt = select(Expense).where(Expense.status == status)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def update_status(
        self,
        id: int,
        new_status: str,
        comment: str | None = None,
    ) -> Expense | None:
        """
        Update status and stamp the appropriate audit timestamp.

        submitted  → sets submitted_at to now
        approved / rejected → sets reviewed_at to now, optionally saves comment
        """
        obj = await self.get_by_id(id)
        if obj is None:
            return None
        obj.status = new_status
        now = datetime.now(timezone.utc)
        if new_status == "submitted":
            obj.submitted_at = now
        elif new_status in ("approved", "rejected"):
            obj.reviewed_at = now
            if comment is not None:
                obj.manager_comment = comment
        await self.session.commit()
        await self.session.refresh(obj)
        return obj
