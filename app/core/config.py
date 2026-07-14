from functools import lru_cache
from pydantic_settings import BaseSettings
from pydantic import Field


class Settings(BaseSettings):
    ENVIRONMENT: str = "dev"
    DEBUG: bool = True
    DATABASE_URL: str = Field(...)
    SECRET_KEY: str = Field(...)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 120
    MAX_EXPENSE_AMOUNT: float = 50000.0
    REQUIRE_RECEIPT_ABOVE: float = 50.0

    # ── Approval-time rules ───────────────────────────────────────────────────
    # MANAGER_APPROVAL_LIMIT:
    #   A regular manager can approve expenses up to this amount.
    #   Above this threshold the Finance Director must approve.
    #   Real-world rationale: separation of duties, fraud prevention.
    MANAGER_APPROVAL_LIMIT: float = 5000.0

    # MAX_EXPENSE_AGE_DAYS:
    #   How many days after the expense_date a manager is still allowed to
    #   approve the expense. Prevents approving 6-month-old stale claims.
    #   Typical corporate policy is 30–90 days.
    MAX_EXPENSE_AGE_DAYS: int = 90

    # MIN_REJECT_REASON_LENGTH:
    #   Rejection reason must be this many characters long.
    #   A one-word reason gives the employee nothing to act on.
    #   We require a proper sentence (at least 20 chars).
    MIN_REJECT_REASON_LENGTH: int = 20

    model_config = {
        "env_prefix": "EXPENSEFLOW_",
        "env_file": ".env",
    }


@lru_cache()
def get_settings() -> Settings:
    return Settings()
