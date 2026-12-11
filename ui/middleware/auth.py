"""
ui/middleware/auth.py
---------------------
Authentication helpers — Starlette middleware, following NiceGUI's
official authentication example exactly.

Reference:
    https://github.com/zauberzeug/nicegui/blob/main/examples/authentication/main.py

Exports:

    AuthMiddleware          — Starlette middleware class. Registered
                              ONCE in main.py via app.add_middleware().
                              Intercepts every HTTP request; if the
                              user isn't authenticated and the path
                              isn't /_nicegui internals or an
                              unrestricted route, returns a
                              RedirectResponse to /login.

    current_session()       — Called from inside @ui.page handlers to
                              get the current user's Session, or None.

    Session                 — The dataclass returned by current_session.

    set_session(email, cookies) — Called from the login handler after
                                  Merit auth succeeds.

    clear_session()         — Called from the logout handler.

Why this shape (vs. matching registered page routes)
----------------------------------------------------
The official NiceGUI example intercepts EVERY URL that isn't /_nicegui
or explicitly unrestricted. It doesn't try to distinguish "registered
NiceGUI page" from "arbitrary URL" — because the middleware's job is
"anyone not logged in goes to /login, period." FastAPI's 404 handler
deals with unknown URLs after the user authenticates.

An earlier version of this file tried to match against
Client.page_routes.values() to only intercept registered pages. That
approach has a bug with path parameters: `/vessels/{vessel_id}` is
stored as the template, and a request for `/vessels/5` doesn't
string-equal the template. Fixing that requires regex pattern
matching, caching, and invalidation logic — all to solve a problem
the official example sidesteps entirely.

We follow the official pattern: simpler, fewer edge cases, proven.

Session lifetime policy
-----------------------
Storage is NiceGUI's app.storage.user, signed by storage_secret.
We enforce two timeouts explicitly on top of NiceGUI's persistence:

    INACTIVITY_TIMEOUT    no activity for 7 days → logged out
    ABSOLUTE_MAX_LIFETIME logged in more than 30 days ago → logged out

These are checked on every current_session() call. Expired sessions
have their auth keys cleared.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import app
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Policy
# ──────────────────────────────────────────────────────────────────

INACTIVITY_TIMEOUT = timedelta(days=7)
"""How long a session stays valid without activity."""

ABSOLUTE_MAX_LIFETIME = timedelta(days=30)
"""Hard upper bound on session age."""

# Paths that anonymous users are allowed to reach. /login and /logout
# must be here; add any other public URLs (health checks, public
# landing pages) as the app grows.
UNRESTRICTED_ROUTES: set[str] = {"/login", "/logout"}


# ──────────────────────────────────────────────────────────────────
# Session dataclass
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Session:
    """A loaded, currently-valid session.

    role_ids is the set of Merit role IDs this user holds, as
    returned by /hasPermission at login time. May be empty if the
    permission fetch failed (we don't block login on a permission
    fetch failure -- the user can still use the app, they just
    won't see admin surfaces).

    merit_name is the user's real name as Merit returned it (e.g.
    "María Pérez"). May be None if /hasPermission didn't return
    a name field, in which case callers should fall back to
    display_name_for(user_email).
    """
    user_email:    str
    merit_cookies: dict[str, str]
    logged_in_at:  str
    last_seen_at:  str
    role_ids:      frozenset[int]
    merit_name:    str | None = None


# ──────────────────────────────────────────────────────────────────
# Middleware
# ──────────────────────────────────────────────────────────────────

class AuthMiddleware(BaseHTTPMiddleware):
    """Intercept HTTP requests; redirect unauthenticated users to /login.

    Follows NiceGUI's official authentication example exactly:
    redirect ANY URL that isn't a framework internal (/_nicegui) and
    isn't explicitly unrestricted (UNRESTRICTED_ROUTES).

    This naturally handles path-parameter routes like /vessels/{id}
    because we don't attempt route matching at all — any URL that
    looks like a user-facing page gets the auth check.
    """

    async def dispatch(self, request: Request, call_next):
        if _load_valid_session() is None:
            path = request.url.path
            if not path.startswith("/_nicegui") and path not in UNRESTRICTED_ROUTES:
                # Preserve where the user was heading.
                next_param = path
                if request.url.query:
                    next_param = f"{path}?{request.url.query}"
                logger.info("AuthMiddleware redirecting %s → /login", next_param)
                return RedirectResponse(
                    url=f"/login?next={next_param}",
                    status_code=303,  # 303 = "see other"; forces GET on target
                )
        return await call_next(request)


# ──────────────────────────────────────────────────────────────────
# Used by page handlers
# ──────────────────────────────────────────────────────────────────

def current_session() -> Session | None:
    """Return the authenticated session for the current user, or None.

    Call this from inside an @ui.page handler. Outside of a page
    context (startup tasks, background jobs), returns None.
    """
    return _load_valid_session()


def set_session(
    user_email: str,
    merit_cookies: dict[str, str],
    role_ids: frozenset[int] | set[int] | list[int] | None = None,
    merit_name: str | None = None,
) -> None:
    """Install a fresh authenticated session in NiceGUI user storage.

    Called by the login handler after Merit authentication succeeds.

    role_ids is optional so this function stays callable from older
    code paths that don't yet fetch permissions (e.g. tests). An
    empty role set is equivalent to "no admin access".

    merit_name is the user's real name from Merit's /hasPermission
    response. Optional -- callers can fall back to display_name_for
    on the email if it's not provided.
    """
    if not user_email:
        raise ValueError("user_email is required")
    if not merit_cookies:
        raise ValueError("merit_cookies must be non-empty")

    # Storage is JSON-backed -- frozensets don't round-trip. Persist
    # as a sorted list of ints; reconstruct as a frozenset on read.
    if role_ids is None:
        role_ids_list: list[int] = []
    else:
        role_ids_list = sorted(int(r) for r in role_ids)

    now = _now_iso()
    app.storage.user["user_email"] = user_email
    app.storage.user["merit_cookies"] = dict(merit_cookies)
    app.storage.user["logged_in_at"] = now
    app.storage.user["last_seen_at"] = now
    app.storage.user["role_ids"] = role_ids_list
    # Storing None is fine -- it round-trips through JSON as null
    # and reconstructs cleanly.
    app.storage.user["merit_name"] = merit_name


def clear_session() -> None:
    """Clear the authenticated session. Called on logout."""
    _clear()

def audit_action(
    action: str,
    *,
    target_type: str | None = None,
    target_id=None,
    details: dict | None = None,
    success: bool = True,
    error_message: str | None = None,
) -> None:
    """Record an audit row attributed to the CURRENT user.

    Thin wrapper over audit_repo.record() that reads the current
    session's email for you. Call from UI event handlers only.
    """
    # Lazy import to avoid a circular dependency at module load time
    from repositories.audit_repo import record

    session = _load_valid_session()
    user_email = session.user_email if session else "<unknown>"

    record(
        action,
        user_email=user_email,
        target_type=target_type,
        target_id=target_id,
        details=details,
        success=success,
        error_message=error_message,
    )
    
# ──────────────────────────────────────────────────────────────────
# Internals — session read + expiry enforcement
# ──────────────────────────────────────────────────────────────────

def _load_valid_session() -> Session | None:
    """Return the current session dataclass if valid, else None.

    Shared by the middleware's dispatch() and the page-level
    current_session() helper. Clears expired storage as a side effect.
    """
    try:
        store = app.storage.user
    except (RuntimeError, Exception):
        # No request context, or storage not initialized. Treat as
        # unauthenticated — the middleware will redirect accordingly.
        return None

    email = store.get("user_email")
    cookies = store.get("merit_cookies")
    logged_in_at = store.get("logged_in_at")
    last_seen_at = store.get("last_seen_at")

    if not email or not isinstance(cookies, dict) or not cookies:
        return None
    if not logged_in_at or not last_seen_at:
        _clear()
        return None

    now = datetime.now(timezone.utc)

    logged_in_dt = _parse_iso(logged_in_at)
    last_seen_dt = _parse_iso(last_seen_at)
    if logged_in_dt is None or last_seen_dt is None:
        _clear()
        return None

    if now - logged_in_dt > ABSOLUTE_MAX_LIFETIME:
        logger.info("Session expired (absolute): user=%s", email)
        _clear()
        return None

    if now - last_seen_dt > INACTIVITY_TIMEOUT:
        logger.info(
            "Session expired (inactivity): user=%s last_seen=%s",
            email, last_seen_at,
        )
        _clear()
        return None

    # Valid — bump last_seen.
    store["last_seen_at"] = _now_iso()

    # role_ids is persisted as a list of ints (frozensets don't
    # round-trip through JSON). Reconstruct defensively -- missing
    # field, wrong type, or non-int entries all degrade to empty
    # so the session still loads (just without admin access).
    raw_roles = store.get("role_ids") or []
    if isinstance(raw_roles, list):
        try:
            role_ids = frozenset(int(r) for r in raw_roles)
        except (TypeError, ValueError):
            role_ids = frozenset()
    else:
        role_ids = frozenset()

    # merit_name is optional -- if Merit didn't return it or the
    # session predates the merit-name field, fall back to None
    # (callers will use display_name_for on the email).
    raw_name = store.get("merit_name")
    merit_name = str(raw_name) if isinstance(raw_name, str) and raw_name else None

    return Session(
        user_email=str(email),
        merit_cookies=dict(cookies),
        logged_in_at=str(logged_in_at),
        last_seen_at=str(store["last_seen_at"]),
        role_ids=role_ids,
        merit_name=merit_name,
    )


def _clear() -> None:
    """Remove only our auth-specific keys from user storage."""
    try:
        store = app.storage.user
    except Exception:
        return
    for key in (
        "user_email", "merit_cookies",
        "logged_in_at", "last_seen_at",
        "role_ids", "merit_name",
    ):
        store.pop(key, None)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None