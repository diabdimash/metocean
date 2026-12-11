"""
services/merit/errors.py
------------------------
Custom exceptions for the Merit integration.

Three distinct error types so calling code can react appropriately:

  MeritAuthError      — session cookies rejected or credentials wrong.
                        Caller should redirect to login.

  MeritUnavailable    — network failure, timeout, or 5xx from Merit.
                        Caller should show "Merit unreachable, try again"
                        and may safely retry after a delay.

  MeritBadResponse    — Merit returned 200 but the shape was unexpected.
                        This usually means Merit changed their API and
                        our code needs updating. Do NOT retry — log and
                        surface clearly so the problem gets fixed.

All three inherit from MeritError so `except MeritError` catches any
Merit-related failure at a higher level if that's what you want.
"""


class MeritError(Exception):
    """Base class for all Merit integration errors."""


class MeritAuthError(MeritError):
    """Authentication failed or session expired."""


class MeritUnavailable(MeritError):
    """Network error, timeout, or Merit returned a 5xx status."""


class MeritBadResponse(MeritError):
    """Merit returned 200 but the payload shape was not as expected."""