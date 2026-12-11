"""
services/merit/transport.py
---------------------------
Low-level HTTP plumbing for Merit.

This is the ONLY file in services/merit/ that imports `requests`. Everything
else calls through these functions so the HTTP library can be swapped or
mocked without touching the client logic.

Responsibilities:
  * Build the base URL (configurable via env var / settings)
  * Attach common headers (User-Agent, X-Requested-With, Accept)
  * Apply explicit connect + read timeouts on every call
  * Convert raw HTTP failures and suspicious responses into one of:
        MeritAuthError, MeritUnavailable, MeritBadResponse

All functions are stateless. Cookies are passed in as a dict; none are
retained. login() is the one function that creates cookies.
"""

import logging
from typing import Any

import requests

from services.merit.errors import (
    MeritAuthError,
    MeritBadResponse,
    MeritUnavailable,
)

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────────
# Timeouts
# ──────────────────────────────────────────────────────────────────
# Separate connect vs read so we fail fast on unreachable servers but
# give Merit room to chew on big list queries.
CONNECT_TIMEOUT = 5       # seconds — give up fast if DNS/TCP can't connect
READ_TIMEOUT = 30         # seconds — Merit sometimes takes a moment on lists
_TIMEOUT = (CONNECT_TIMEOUT, READ_TIMEOUT)

# ──────────────────────────────────────────────────────────────────
# Default base URL — overridable via env or settings
# ──────────────────────────────────────────────────────────────────
_DEFAULT_BASE_URL = "https://merit.mertonriser.com"

USER_AGENT = "MetOcean/1.0 (Merit integration)"


def _base_url() -> str:
    """Read Merit's base URL from config, falling back to the default.

    Reads are done per-call so a settings change (unusual — typically a
    one-time deploy-config thing) is picked up without restart.
    """
    try:
        from core.config import get
        url = (get("merit_base_url") or "").strip()
    except Exception:
        url = ""
    return (url or _DEFAULT_BASE_URL).rstrip("/")


def _common_headers() -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json, text/plain, */*",
    }


# ──────────────────────────────────────────────────────────────────
# Login
# ──────────────────────────────────────────────────────────────────

def login(email: str, password: str) -> dict[str, str]:
    """Authenticate with Merit. Returns the session cookies dict.

    The caller is responsible for storing the returned cookies in whatever
    session store they want (e.g. MetOcean's sessions table). Nothing in
    this module retains state across calls.

    Raises
    ------
    MeritAuthError
        Credentials were rejected (401/403, or Merit re-rendered the
        login form, or the response body contained an explicit error).
    MeritUnavailable
        Network failure, timeout, or Merit returned 5xx during login.
    MeritBadResponse
        Login returned 200 but we couldn't parse a successful auth
        out of it (e.g. no cookies set).
    """
    if not email or not password:
        # We could raise MeritAuthError but that would confuse log analysis —
        # this is a programmer error, not Merit saying no.
        raise ValueError("email and password are required")

    session = requests.Session()
    base = _base_url()
    url = f"{base}/login"
    payload = {
        "email": email,
        "password": password,
        "latestTermsAndConditionVersion": 1,
    }
    headers = {
        **_common_headers(),
        "Content-Type": "application/json",
        "Referer": f"{base}/login.html",
    }

    try:
        # Establish session first (some servers set initial cookies on GET
        # that are required for POST /login to succeed).
        session.get(f"{base}/login.html", timeout=_TIMEOUT)
        response = session.post(url, json=payload, headers=headers, timeout=_TIMEOUT)
    except requests.Timeout as e:
        logger.warning("Merit login timed out for %s", email)
        raise MeritUnavailable("Merit login timed out") from e
    except requests.ConnectionError as e:
        logger.warning("Merit login connection error: %s", e)
        raise MeritUnavailable("Cannot reach Merit") from e
    except requests.RequestException as e:
        logger.error("Merit login unexpected error: %s", e)
        raise MeritUnavailable(f"Merit login failed: {e}") from e

    status = response.status_code
    if status in (401, 403):
        raise MeritAuthError("Merit rejected the credentials")
    if status >= 500:
        raise MeritUnavailable(f"Merit login returned {status}")
    if status != 200:
        raise MeritBadResponse(f"Merit login returned unexpected status {status}")

    # Response body may be JSON with a success/error flag, or may be
    # empty/non-JSON depending on Merit's whims. Be tolerant.
    body: Any = None
    try:
        body = response.json()
    except ValueError:
        # Non-JSON. If the HTML smells like a login page came back,
        # that's Merit's way of saying "credentials rejected".
        text_lc = (response.text or "").lower()
        if "login" in text_lc and "password" in text_lc:
            raise MeritAuthError("Merit re-rendered the login form (credentials rejected)")
        # Otherwise we proceed and rely on cookies-set check below.

    if isinstance(body, dict):
        if body.get("error"):
            raise MeritAuthError(f"Merit login error: {body['error']}")
        if body.get("success") is False:
            raise MeritAuthError("Merit login responded success=false")

    cookies = dict(session.cookies)
    if not cookies:
        raise MeritBadResponse("Merit login returned no session cookies")

    logger.info("Merit login succeeded for %s", email)
    return cookies


# ──────────────────────────────────────────────────────────────────
# GET / POST with cookies
# ──────────────────────────────────────────────────────────────────

def get_json(
    path: str,
    params: dict | None,
    cookies: dict[str, str],
) -> dict:
    """GET a Merit JSON endpoint. Expects response body to be a JSON
    object (the standard {data, success} envelope shape).

    See _do_request for error semantics.
    """
    return _do_request("GET", path, cookies, params=params or {})


def get_json_list(
    path: str,
    params: dict | None,
    cookies: dict[str, str],
) -> list:
    """GET a Merit endpoint that returns a bare JSON array (not an envelope).

    A small number of Merit's endpoints — /getIds is the only one we've
    confirmed so far — return raw arrays instead of the usual
    {data, success} envelope. Use this helper for those; everything
    else should stay on get_json().

    Shares all the auth / error / timeout handling with the dict path.
    The only difference is the expected body shape: a list instead
    of a dict.

    Returns:
        The parsed JSON array.

    Raises:
        MeritAuthError, MeritUnavailable, MeritBadResponse.
    """
    return _do_request_list("GET", path, cookies, params=params or {})


def post_json(
    path: str,
    payload: dict,
    cookies: dict[str, str],
) -> dict:
    """POST a JSON body to a Merit endpoint. See _do_request."""
    return _do_request("POST", path, cookies, json=payload)


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

def _do_request(
    method: str,
    path: str,
    cookies: dict[str, str],
    *,
    params: dict | None = None,
    json: dict | None = None,
) -> dict:
    """Shared request implementation.

    Returns the parsed JSON body on success.

    Raises
    ------
    MeritAuthError
        401/403, OR 200-with-error-body that mentions session/auth/login.
    MeritUnavailable
        Network error, timeout, or 5xx.
    MeritBadResponse
        Non-JSON body, or a 200 whose envelope indicates failure in
        some way we can't interpret as auth.
    """
    if not cookies:
        # Programmer error — refuse to silently issue an unauthed request.
        raise ValueError("Merit API calls require session cookies")

    url = f"{_base_url()}{path}"
    headers = _common_headers()
    if json is not None:
        headers["Content-Type"] = "application/json"

    try:
        response = requests.request(
            method,
            url,
            params=params,
            json=json,
            cookies=cookies,
            headers=headers,
            timeout=_TIMEOUT,
        )
    except requests.Timeout as e:
        logger.warning("%s %s timed out", method, path)
        raise MeritUnavailable(f"{method} {path} timed out") from e
    except requests.ConnectionError as e:
        logger.warning("%s %s connection error: %s", method, path, e)
        raise MeritUnavailable(f"{method} {path}: cannot reach Merit") from e
    except requests.RequestException as e:
        logger.error("%s %s failed: %s", method, path, e)
        raise MeritUnavailable(f"{method} {path} failed: {e}") from e

    return _parse_response(response, method, path)


def _do_request_list(
    method: str,
    path: str,
    cookies: dict[str, str],
    *,
    params: dict | None = None,
    json: dict | None = None,
) -> list:
    """Like _do_request, but expects the response body to be a JSON array
    rather than a JSON object.

    Shares all the same network, timeout, status-code, and auth handling.
    The only divergence is the body-shape check at the end.
    """
    if not cookies:
        raise ValueError("Merit API calls require session cookies")

    url = f"{_base_url()}{path}"
    headers = _common_headers()
    if json is not None:
        headers["Content-Type"] = "application/json"

    try:
        response = requests.request(
            method,
            url,
            params=params,
            json=json,
            cookies=cookies,
            headers=headers,
            timeout=_TIMEOUT,
        )
    except requests.Timeout as e:
        logger.warning("%s %s timed out", method, path)
        raise MeritUnavailable(f"{method} {path} timed out") from e
    except requests.ConnectionError as e:
        logger.warning("%s %s connection error: %s", method, path, e)
        raise MeritUnavailable(f"{method} {path}: cannot reach Merit") from e
    except requests.RequestException as e:
        logger.error("%s %s failed: %s", method, path, e)
        raise MeritUnavailable(f"{method} {path} failed: {e}") from e

    return _parse_response_list(response, method, path)


def _parse_response_list(
    response: requests.Response,
    method: str,
    path: str,
) -> list:
    """List-expecting variant of _parse_response.

    Status-code and error handling are identical. Only the body-shape
    check differs: we require a JSON array instead of an envelope dict.
    """
    status = response.status_code

    if status in (401, 403):
        logger.info("Merit %s %s returned %d (session expired?)", method, path, status)
        raise MeritAuthError(f"{path}: session rejected ({status})")

    if status >= 500:
        body_snippet = (response.text or "")[:500].replace("\n", " ")
        logger.warning(
            "Merit %s %s returned %d | body: %s",
            method, path, status, body_snippet,
        )
        raise MeritUnavailable(f"{path}: Merit returned {status}")

    if status != 200:
        logger.warning("Merit %s %s returned unexpected %d", method, path, status)
        raise MeritBadResponse(f"{path}: unexpected status {status}")

    try:
        body = response.json()
    except ValueError as e:
        logger.warning("Merit %s %s: non-JSON response", method, path)
        raise MeritBadResponse(f"{path}: response was not JSON") from e

    if not isinstance(body, list):
        # Auth-shaped errors can come back as dicts even at 200 — handle
        # that here so the caller gets MeritAuthError, not a confusing
        # "expected a list" error.
        if isinstance(body, dict):
            err = body.get("error") or body.get("message")
            if err:
                err_lc = str(err).lower()
                if any(w in err_lc for w in ("session", "login", "auth", "expired", "unauthor")):
                    logger.info("Merit %s %s auth-shaped error: %s", method, path, err)
                    raise MeritAuthError(str(err))
                raise MeritBadResponse(str(err))
        raise MeritBadResponse(f"{path}: response was not a JSON array")

    return body


def _parse_response(response: requests.Response, method: str, path: str) -> dict:
    """Interpret a Merit response. Promotes auth-shaped errors to
    MeritAuthError so the caller can bounce the user to re-login."""
    status = response.status_code

    if status in (401, 403):
        logger.info("Merit %s %s returned %d (session expired?)", method, path, status)
        raise MeritAuthError(f"{path}: session rejected ({status})")

    if status >= 500:
        # Log a snippet of the body — often contains a useful error
        # message or stack-trace hint from Merit's backend. Kept short
        # so we don't spam the log with HTML error pages.
        body_snippet = (response.text or "")[:500].replace("\n", " ")
        logger.warning(
            "Merit %s %s returned %d | body: %s",
            method, path, status, body_snippet,
        )
        raise MeritUnavailable(f"{path}: Merit returned {status}")

    if status != 200:
        logger.warning("Merit %s %s returned unexpected %d", method, path, status)
        raise MeritBadResponse(f"{path}: unexpected status {status}")

    # Parse body
    try:
        body = response.json()
    except ValueError as e:
        logger.warning("Merit %s %s: non-JSON response", method, path)
        raise MeritBadResponse(f"{path}: response was not JSON") from e

    if not isinstance(body, dict):
        raise MeritBadResponse(f"{path}: response was not a JSON object")

    # Merit's envelope: {"data": {...}, "success": true} on OK,
    # sometimes {"error": "..."} on failure even with status 200.
    if body.get("success") is False or body.get("error"):
        err_msg = body.get("error") or "Merit returned success=false"
        err_lc = str(err_msg).lower()
        # Heuristically detect auth-related 200-body failures
        if any(w in err_lc for w in ("session", "login", "auth", "expired", "unauthor")):
            logger.info("Merit %s %s auth-shaped error: %s", method, path, err_msg)
            raise MeritAuthError(str(err_msg))
        logger.warning("Merit %s %s error: %s", method, path, err_msg)
        raise MeritBadResponse(str(err_msg))

    return body