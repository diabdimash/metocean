"""
core/admin.py
=============
Admin authorisation for the app.

Two complementary mechanisms:

1. **Role-based (primary)**: Merit's /hasPermission tells us which
   role IDs the signed-in user holds. The set defined in
   services.merit.ADMIN_ROLE_IDS (currently {0=Admin, 6=Riser
   Manager}) grants MetOcean admin access. This is the path most
   users go through.

2. **Email allowlist (escape hatch)**: An optional ADMIN_EMAILS
   env var (comma-separated) can grant admin to specific accounts
   regardless of their Merit roles. Useful for support / debug
   accounts that may not have the right Merit roles assigned. If
   ADMIN_EMAILS is unset, this mechanism is dormant.

Either mechanism is sufficient -- a user is admin if EITHER their
role grants it OR their email is in the allowlist.

Why both?
---------
Role-based is the right primary mechanism because admin membership
should be driven by the same source of truth as everything else
(Merit). But we keep the env allowlist as an escape hatch so that:
  * A new MetOcean deployment can grant initial admin access before
    anyone has the right Merit roles
  * Support engineers can be admins without polluting Merit's role
    catalog
  * If Merit's permission API is ever unavailable at login (we don't
    block login on permission failure), the allowlist still works

Callers
-------
Use `is_admin(session)` from anywhere you need to gate an admin
surface. Pass the full Session (preferred) so role-based checks
work. For legacy compatibility, `is_admin(email_str)` still works
and falls back to env allowlist only.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Union

if TYPE_CHECKING:
    from ui.middleware.auth import Session


def _load_admin_emails() -> frozenset[str]:
    """Read ADMIN_EMAILS from the environment, normalised."""
    raw = os.environ.get("ADMIN_EMAILS", "")
    if not raw:
        return frozenset()
    return frozenset(
        e.strip().lower()
        for e in raw.split(",")
        if e.strip()
    )


# Cached at module load. Restart to change.
_ADMIN_EMAILS: frozenset[str] = _load_admin_emails()


def is_admin(subject: Union["Session", str, None]) -> bool:
    """True iff the subject is granted admin access.

    Args:
        subject:
            * A Session (preferred) -- checks both role IDs and
              the env allowlist.
            * A bare email string -- only checks the env
              allowlist. Roles are not available without a
              session, so role-based admin can't fire here.
              Provided for backwards compatibility.
            * None or empty -- returns False.

    Comparison is case-insensitive for emails.
    """
    if subject is None:
        return False

    # Bare string: email-only path (legacy callers).
    if isinstance(subject, str):
        return subject.strip().lower() in _ADMIN_EMAILS

    # Session: check roles first (the primary mechanism), then
    # fall back to the email allowlist (the escape hatch). Lazy
    # import of the role IDs constant so this module stays
    # importable from contexts that haven't loaded services.merit.
    role_ids = getattr(subject, "role_ids", None) or frozenset()
    if role_ids:
        from services.merit import ADMIN_ROLE_IDS
        if role_ids & ADMIN_ROLE_IDS:
            return True

    email = getattr(subject, "user_email", "") or ""
    return email.strip().lower() in _ADMIN_EMAILS


def admin_emails() -> frozenset[str]:
    """Read-only view of the configured admin emails.

    Useful for diagnostics ('who can see this page?'). Returns a
    frozenset so the caller can't mutate the cached list.
    """
    return _ADMIN_EMAILS