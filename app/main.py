import logging
import logging.handlers
from pathlib import Path
from contextlib import asynccontextmanager
 
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
 
from app.core.config import get_settings
from app.core.database import engine
from app.middleware.request_logger import RequestLoggingMiddleware
from app.models.database.base import Base
from app.models.database.expense import Expense  # noqa: F401 - table registration
from app.routes.expenses import router as expenses_router
 
# ── Logging setup ──────────────────────────────────────────────────────────
# LOG LEVELS (from most to least verbose):
#
#   DEBUG    — detailed diagnostic info: every function call, variable value.
#              Use during development to trace exactly what the code is doing.
#   INFO     — normal operation: "server started", "request received".
#   WARNING  — something unexpected but recoverable happened.
#   ERROR    — an operation failed (exception caught, DB error, etc.)
#   CRITICAL — the application cannot continue running.
#
# We write to TWO destinations simultaneously:
#   1. Console — so you watch logs live while clicking in Swagger
#   2. logs/app.log — rotating file (max 1 MB × 5 backups) for history
#
# Logger hierarchy — who logs what:
#   app.*              → our own code (routes, middleware, services) → DEBUG
#   sqlalchemy.engine  → every SQL query that hits the database      → DEBUG
#   uvicorn / fastapi  → HTTP server internals                       → INFO
#   watchfiles         → file-change reloader (noisy, kept at WARNING)
 
LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "app.log"
 
# ── FRESH LOG ON EVERY RESTART ────────────────────────────────────────────
# Truncate (empty) the log file before attaching any handler.
# This means: every time you start (or restart) the server, you get a
# clean log with only entries from THIS run. Old sessions are gone.
#
# WHY: During training (and local development) it is much easier to read
# a log that contains only the current session's requests.
# In production you would NOT do this — you keep history for auditing.
# There you would use log shipping (e.g. Datadog, Splunk) instead.
LOG_FILE.open("w").close()  # truncate to zero bytes
 
LOG_FORMAT = "%(asctime)s  %(levelname)-5s  %(name)-40s  %(message)s"
LOG_DATE_FMT = "%Y-%m-%d %H:%M:%S"
 
# ── Handlers ──────────────────────────────────────────────────────────────
_formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FMT)
 
# Handler 1 — console (stdout)
_console_handler = logging.StreamHandler()
_console_handler.setFormatter(_formatter)
 
# Handler 2 — rotating file
_file_handler = logging.handlers.RotatingFileHandler(
    LOG_FILE,
    maxBytes=1 * 1024 * 1024,   # 1 MB per file
    backupCount=5,
    encoding="utf-8",
)
_file_handler.setFormatter(_formatter)
 
# ── Root logger: catch everything at DEBUG and let per-logger overrides
#    raise the bar for noisy third-party packages ─────────────────────────
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.addHandler(_console_handler)
root_logger.addHandler(_file_handler)
 
# Our own application code — full DEBUG
logging.getLogger("app").setLevel(logging.INFO)
 
# SQLAlchemy — show all SQL statements and their bound parameters
logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
 
# HTTP server internals — INFO is enough (DEBUG is very noisy)
logging.getLogger("uvicorn").setLevel(logging.INFO)
logging.getLogger("uvicorn.access").setLevel(logging.INFO)
logging.getLogger("fastapi").setLevel(logging.INFO)
 
# File-change watcher — WARNING only (reloader chatter is not useful)
logging.getLogger("watchfiles").setLevel(logging.WARNING)
 
settings = get_settings()
 
tags_metadata = [
    {
        "name": "Health",
        "description": "Liveness and readiness checks.",
    },
    {
        "name": "Expenses",
        "description": (
            "Full expense lifecycle — create, read, update, delete, and workflow transitions.\n\n"
            "**Workflow:** `draft` → `submitted` → `approved` or `rejected`\n\n"
            "Business rules are enforced by the service layer before any database write."
        ),
    },
]
 
 
@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.getLogger(__name__).info("ExpenseFlow API starting up — logs → %s", LOG_FILE)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    logging.getLogger(__name__).info("ExpenseFlow API shutting down.")
    await engine.dispose()
 
 
app = FastAPI(
    title="ExpenseFlow API",
    description="""
Smart Employee Expense Reimbursement System.
 
### Architecture
 
Every HTTP request passes through all layers in order:
 
```
HTTP Request
    ↓
Middleware          (RequestLoggingMiddleware — logs every call, assigns X-Request-ID)
    ↓
Route Handler       (HTTP contract — validates input, calls service)
    ↓
Service Layer       (business rules — amount limits, receipt rules, status transitions)
    ↓
Repository          (data access — CRUD operations, no business logic)
    ↓
SQLAlchemy ORM      (table mapping — Python objects ↔ SQL rows)
    ↓
SQLite Database     (persistent storage)
    ↓
Response flows back through all layers in reverse
```
 
### Expense workflow
 
| Status | Meaning | Next allowed transitions |
|--------|---------|--------------------------|
| `draft` | Created, not yet submitted | → `submitted` |
| `submitted` | Pending manager review | → `approved`, `rejected` |
| `approved` | Manager approved | — (terminal state) |
| `rejected` | Manager rejected | — (terminal state) |
 
### Business rules enforced by the service layer
 
- Amount cannot exceed **50,000** (requires Finance Director approval beyond this)
- Receipt URL is **required** when amount > **50** (audit requirement)
- Status transitions are strictly enforced — you cannot skip or reverse steps
    """,
    version="1.0.0",
    lifespan=lifespan,
    openapi_tags=tags_metadata,
)
 
app.include_router(expenses_router, prefix="/api/v1")
 
# ── Middleware (registered in REVERSE order — last added runs FIRST) ──────────
#
# CORS — Cross-Origin Resource Sharing
#   Without this, a browser running a React/Vue frontend on localhost:3000
#   will be BLOCKED from calling this API on localhost:8000.
#   The browser enforces the "same-origin policy" as a security rule.
#   CORSMiddleware adds the right headers so browsers allow the cross-origin call.
#
#   allow_origins=["*"] → accept requests from ANY origin (fine for a demo/POC)
#   In production you'd list specific allowed domains:
#       allow_origins=["https://yourapp.com", "https://staging.yourapp.com"]
#
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
 
# Request Logging
#   Logs every request to the console with method, path, status code, duration.
#   Also adds an X-Request-ID header to every response — visible in Swagger
#   under "Response headers" after executing any endpoint.
#
app.add_middleware(RequestLoggingMiddleware)
 
 
@app.get("/", tags=["Health"], summary="Root", include_in_schema=False)
def root():
    return {"message": "ExpenseFlow API is running", "docs": "/docs", "version": "1.0.0"}
 
 
@app.get("/health", tags=["Health"], summary="Health check")
def health():
    """Returns the current liveness status of the API server."""
    return {"status": "ok", "version": "1.0.0"}
 
 
 