"""
ui/pages/health.py
------------------
HTTP health-check endpoint for production deployments.

`GET /healthz` returns plain text "ok" with HTTP 200 when the app
is reachable AND a tiny SQLite ping succeeds (`SELECT 1`). Used by:

  * Load balancers (AWS ELB, GCP, nginx upstream health check)
  * Kubernetes liveness / readiness probes
  * External uptime monitors (Pingdom, BetterUptime, etc.)

If the DB ping fails, returns HTTP 503 with "db_error". Liveness
probes can then trigger a restart, and load balancers can take the
instance out of rotation while it recovers.

This route is whitelisted in `ui.middleware.auth.UNRESTRICTED_ROUTES`
so it does NOT require authentication. Monitors hit it without a
session.

Privacy: the body deliberately reveals no version, build info, or
DB shape. Just "ok" or "db_error".
"""

import logging

from fastapi import Request
from fastapi.responses import PlainTextResponse

from database import get_connection

logger = logging.getLogger(__name__)


def register(app_):
    """Register /healthz on the underlying FastAPI app.

    Uses FastAPI's `@app.get` (NOT NiceGUI's `@ui.page`) because:
      * Health checks shouldn't render HTML or open a WebSocket.
      * We want a plain HTTP response we control byte-for-byte.
      * Monitors call it many times per minute — keeping it
        outside the NiceGUI page machinery avoids unnecessary
        websocket setup.

    NiceGUI lets us reach the underlying Starlette app for this
    via `app.add_api_route` (or `@app_.get` if exposed).
    """
    @app_.get("/healthz", include_in_schema=False)
    async def healthz(_: Request) -> PlainTextResponse:
        # Tiny DB liveness probe. Open + ping + close. We don't
        # cache the result — if the DB has gone away, callers should
        # know immediately.
        try:
            conn = get_connection()
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
        except Exception:
            logger.exception("Health check: DB ping failed")
            return PlainTextResponse("db_error", status_code=503)
        return PlainTextResponse("ok", status_code=200)