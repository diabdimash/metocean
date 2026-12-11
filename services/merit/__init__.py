"""
services/merit/
---------------
Merit integration package.

Public API:
    MeritClient                  — authenticated per-user API wrapper
    login(email, password)       — authenticate, returns session cookies
    MeritError                   — base exception
    MeritAuthError               — credentials/session rejected
    MeritUnavailable             — network / 5xx
    MeritBadResponse             — Merit returned unexpected shape

Dataclasses:
    Rig, Operation, OperationDetail, OperationCreate, DailyReport,
    Operator, Permissions

Constants:
    ROLE_NAMES        — id -> human role name catalog
    ADMIN_ROLE_IDS    — role IDs that grant MetOcean admin access

Typical usage:
    from services.merit import MeritClient, login, MeritAuthError

    try:
        cookies = login(email, password)          # returns dict
    except MeritAuthError:
        # show "invalid credentials" to the user
        ...

    client = MeritClient(cookies)
    rigs = client.list_rigs()
"""

from services.merit.client import MeritClient
from services.merit.errors import (
    MeritAuthError,
    MeritBadResponse,
    MeritError,
    MeritUnavailable,
)
from services.merit.transport import login
from services.merit.types import (
    ADMIN_ROLE_IDS,
    DailyReport,
    Operation,
    OperationCreate,
    OperationDetail,
    Operator,
    Permissions,
    Rig,
    ROLE_NAMES,
)

__all__ = [
    "MeritClient",
    "login",
    "MeritError",
    "MeritAuthError",
    "MeritUnavailable",
    "MeritBadResponse",
    "Rig",
    "Operation",
    "OperationDetail",
    "OperationCreate",
    "DailyReport",
    "Operator",
    "Permissions",
    "ROLE_NAMES",
    "ADMIN_ROLE_IDS",
]