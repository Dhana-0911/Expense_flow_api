# app/middleware/request_logger.py
# ============================================================
# WHAT IS MIDDLEWARE?
# ============================================================
# Middleware sits BETWEEN the HTTP server and your route handler.
# It runs on EVERY request — you don't add it to individual routes.
#
# The full request lifecycle with middleware looks like this:
#
#   Browser / Postman / Frontend
#         ↓  HTTP request arrives
#   ┌─────────────────────────────┐
#   │   RequestLoggingMiddleware  │  ← middleware START (before route)
#   │     • assign request_id     │
#   │     • start timer           │
#   └─────────┬───────────────────┘
#             ↓
#   ┌─────────────────────────────┐
#   │      Route Handler          │  ← your @router.get / @router.post
#   │      Service Layer          │
#   │      Repository → DB        │
#   └─────────┬───────────────────┘
#             ↓
#   ┌─────────────────────────────┐
#   │   RequestLoggingMiddleware  │  ← middleware END (after route)
#   │     • stop timer            │
#   │     • log the request       │
#   │     • add X-Request-ID      │
#   └─────────────────────────────┘
#         ↓  HTTP response sent back
#   Browser / Postman / Frontend
#
# WHY DO REAL APIS HAVE THIS?
#   1. OBSERVABILITY — every request is logged with timing.
#      When something is slow in production, you can search logs
#      by path and see exactly how long each call took.
#   2. TRACING — X-Request-ID ties a request together across logs.
#      If a user reports "my request failed at 14:05", you search
#      for that request_id and see the full story in logs.
#   3. SINGLE PLACE — if you need to add auth, rate limiting, or
#      response compression, middleware is the right place.
# ============================================================

import time
import uuid
import logging

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

# Use Python's standard logging module.
# getLogger(__name__) → logger name will be "app.middleware.request_logger"
logger = logging.getLogger(__name__)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Logs every HTTP request with timing and assigns a unique request ID.

    What it adds to every response header:
        X-Request-ID: <uuid4>   ← unique ID for this specific request

    What it logs to the console:
        INFO  POST /api/v1/expenses  201  12.4ms  req_id=abc123...

    Freshers: open the uvicorn console while running Swagger — you'll see
    one log line per HTTP call you make.
    """

    async def dispatch(self, request: Request, call_next):
        # ── Step 1: Generate a unique ID for this specific request ────────
        # uuid4() creates a random universally unique identifier.
        # This ID will appear in logs AND in the response header,
        # so you can link what you see in Swagger to what's in the console.
        request_id = str(uuid.uuid4())

        # ── Step 2: Start a high-precision timer ──────────────────────────
        # time.perf_counter() is more accurate than time.time() for measuring
        # short durations (milliseconds). Returns seconds as a float.
        start_time = time.perf_counter()

        # ── Step 3: Call the actual route handler ─────────────────────────
        # call_next(request) passes the request DOWN to the route handler.
        # The route handler runs fully (including service and DB calls),
        # then returns a response object back here.
        try:
            response = await call_next(request)

            # ── Step 4: Calculate how long the route handler took ─────────
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)

            # ── Step 5: Log the completed request ─────────────────────────
            # Format: METHOD  /path  STATUS  duration  request_id
            logger.info(
                "%-6s %-35s %d  %7.1fms  req_id=%.8s",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
                request_id,
            )

            # ── Step 6: Attach X-Request-ID to the response header ────────
            # This is visible in Swagger UI's "Response headers" section.
            # In production it lets frontend developers match a failed API
            # call to the corresponding server log line.
            response.headers["X-Request-ID"] = request_id
            return response

        except Exception as exc:
            # ── Error path: log failures before re-raising ────────────────
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            logger.error(
                "%-6s %-35s ERROR  %7.1fms  req_id=%.8s  error=%s",
                request.method,
                request.url.path,
                duration_ms,
                request_id,
                str(exc),
            )
            raise
