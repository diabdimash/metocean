"""
services/api_health.py
----------------------
Lightweight credential-validation helpers for the two third-party
APIs MetOcean depends on.

These do NOT replace the real `fetch_*` functions in datalastic.py
and stormglass.py — they're separate, intentionally minimal probes
that the Settings page calls to answer one question: *"is the
configured API key valid right now?"*

What "valid" means
------------------
For each provider we make a single GET that:
  * Returns 200 + a sensible JSON body when the key is good
  * Returns 401 / 403 (or a body with an auth-related error
    message) when the key is bad
  * Returns 5xx / network errors when the provider is unreachable

We translate all of that into a small `ApiHealthResult` dataclass
that the UI can render directly.

Why not call the real fetch_* functions?
----------------------------------------
The real fetch functions take meaningful arguments (a specific
well, a date range) and have downstream side-effects (logging,
quota burns, partial data writes on failure). A "Test connection"
button needs a cheap, side-effect-free probe — these helpers
provide that.

Stormglass note: Stormglass charges per data point. The probe
below requests a single point at lat=0,lon=0 for a single
timestamp, which costs 1 request from the daily quota. That's
acceptable for a manual "Test" button but is why we don't
auto-probe on every page load.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import requests

from core.config import get

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Result type
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ApiHealthResult:
    """Outcome of a single API health probe.

    ok          — True if the credential works and the API
                  responded successfully. False otherwise.
    label       — Short one-line summary for the UI badge
                  ("Connected", "Auth failed", "Unreachable", ...).
    detail      — Longer message suitable for a tooltip. Often
                  contains the HTTP status + a snippet of the
                  provider's error message.
    latency_ms  — Round-trip time of the probe, in milliseconds.
                  Useful for surfacing slow providers.
    """
    ok:         bool
    label:      str
    detail:     str
    latency_ms: int


# ──────────────────────────────────────────────────────────────────
# Datalastic
# ──────────────────────────────────────────────────────────────────

_DATALASTIC_URL = "https://api.datalastic.com/api/v0/vessel_pro"


def test_datalastic() -> ApiHealthResult:
    """Probe Datalastic with the configured key.

    We hit /vessel_pro with a deliberately bogus IMO. Datalastic
    parses the key BEFORE checking the IMO, so:
      * Bad key   → 401 / 403 / "Invalid API key" body
      * Good key  → 200 with a "vessel not found" body (still
                    counts as auth success — we got far enough
                    to be told the IMO is missing)
      * Provider down → 5xx / timeout / connection error

    This costs one API hit but doesn't burn a meaningful quota
    item — Datalastic's free tier allows enough lookups that a
    test button used a few times a day doesn't matter.
    """
    api_key = get("datalastic_api_key")
    if not api_key:
        return ApiHealthResult(
            ok=False,
            label="Not configured",
            detail="No Datalastic API key is configured.",
            latency_ms=0,
        )

    started = time.monotonic()
    try:
        response = requests.get(
            _DATALASTIC_URL,
            params={"api-key": api_key, "imo": "0000000"},
            timeout=10,
        )
    except requests.Timeout:
        return ApiHealthResult(
            ok=False,
            label="Timed out",
            detail="Datalastic did not respond within 10s.",
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except requests.ConnectionError as e:
        return ApiHealthResult(
            ok=False,
            label="Unreachable",
            detail=f"Cannot reach api.datalastic.com: {e}",
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except requests.RequestException as e:
        return ApiHealthResult(
            ok=False,
            label="Error",
            detail=f"Datalastic probe failed: {e}",
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    latency_ms = int((time.monotonic() - started) * 1000)
    status = response.status_code

    # Auth failures
    if status in (401, 403):
        return ApiHealthResult(
            ok=False,
            label="Auth failed",
            detail=f"Datalastic rejected the key (HTTP {status}).",
            latency_ms=latency_ms,
        )

    # Server failures
    if status >= 500:
        snippet = (response.text or "")[:120]
        return ApiHealthResult(
            ok=False,
            label="Provider error",
            detail=f"Datalastic returned HTTP {status}: {snippet}",
            latency_ms=latency_ms,
        )

    # 200 — could be either "good key + no vessel found" (success)
    # or "good HTTP, but Datalastic returned auth error in body".
    if status == 200:
        try:
            body = response.json()
        except ValueError:
            return ApiHealthResult(
                ok=False,
                label="Bad response",
                detail="Datalastic returned 200 but body wasn't JSON.",
                latency_ms=latency_ms,
            )
        # Datalastic encodes API-key errors in `meta.error` rather
        # than HTTP status. Check there before declaring success.
        meta = body.get("meta") or {}
        err = meta.get("error") or body.get("error")
        if err and "key" in str(err).lower():
            return ApiHealthResult(
                ok=False,
                label="Auth failed",
                detail=f"Datalastic error: {err}",
                latency_ms=latency_ms,
            )
        # No auth error → key works.
        return ApiHealthResult(
            ok=True,
            label="Connected",
            detail=f"Datalastic responded in {latency_ms} ms.",
            latency_ms=latency_ms,
        )

    # Some other unexpected status. Treat as failure.
    return ApiHealthResult(
        ok=False,
        label="Unexpected response",
        detail=f"Datalastic returned HTTP {status}.",
        latency_ms=latency_ms,
    )


# ──────────────────────────────────────────────────────────────────
# Stormglass
# ──────────────────────────────────────────────────────────────────

_STORMGLASS_URL = "https://api.stormglass.io/v2/weather/point"


def test_stormglass() -> ApiHealthResult:
    """Probe Stormglass with the configured key.

    Costs ONE quota point per call (Stormglass meters per
    weather point fetched). We request a single hourly snapshot
    at lat=0, lon=0 (open ocean off Africa) for a recent past
    timestamp.

    * 200             → key works
    * 401 / 402 / 403 → auth or quota problem
    * 5xx / timeout   → provider down
    """
    api_key = get("stormglass_api_key")
    if not api_key:
        return ApiHealthResult(
            ok=False,
            label="Not configured",
            detail="No Stormglass API key is configured.",
            latency_ms=0,
        )

    # Use a fixed past hour (yesterday at noon UTC) so the
    # request is deterministic and Stormglass can serve from its
    # cache without re-modelling.
    now = datetime.now(timezone.utc)
    yesterday_noon = datetime(
        now.year, now.month, now.day, 12, 0, 0, tzinfo=timezone.utc,
    )
    start = int(yesterday_noon.timestamp()) - 86400
    end = start + 3600  # one hour window

    started = time.monotonic()
    try:
        response = requests.get(
            _STORMGLASS_URL,
            headers={"Authorization": api_key},
            params={
                "lat":    0.0,
                "lng":    0.0,
                "params": "waveHeight",
                "start":  start,
                "end":    end,
                "source": "sg",
            },
            timeout=15,
        )
    except requests.Timeout:
        return ApiHealthResult(
            ok=False,
            label="Timed out",
            detail="Stormglass did not respond within 15s.",
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except requests.ConnectionError as e:
        return ApiHealthResult(
            ok=False,
            label="Unreachable",
            detail=f"Cannot reach api.stormglass.io: {e}",
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except requests.RequestException as e:
        return ApiHealthResult(
            ok=False,
            label="Error",
            detail=f"Stormglass probe failed: {e}",
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    latency_ms = int((time.monotonic() - started) * 1000)
    status = response.status_code

    if status in (401, 403):
        return ApiHealthResult(
            ok=False,
            label="Auth failed",
            detail=f"Stormglass rejected the key (HTTP {status}).",
            latency_ms=latency_ms,
        )

    # 402 = quota exceeded. The key is technically valid -- the
    # account just has no quota left -- but for the user's purpose
    # of "is this connection working" it's a failure.
    if status == 402:
        return ApiHealthResult(
            ok=False,
            label="Quota exceeded",
            detail="Stormglass returned HTTP 402 (quota exhausted).",
            latency_ms=latency_ms,
        )

    if status >= 500:
        snippet = (response.text or "")[:120]
        return ApiHealthResult(
            ok=False,
            label="Provider error",
            detail=f"Stormglass returned HTTP {status}: {snippet}",
            latency_ms=latency_ms,
        )

    if status == 200:
        try:
            body = response.json()
        except ValueError:
            return ApiHealthResult(
                ok=False,
                label="Bad response",
                detail="Stormglass returned 200 but body wasn't JSON.",
                latency_ms=latency_ms,
            )
        if "errors" in body:
            return ApiHealthResult(
                ok=False,
                label="Auth failed",
                detail=f"Stormglass errors: {body['errors']}",
                latency_ms=latency_ms,
            )
        return ApiHealthResult(
            ok=True,
            label="Connected",
            detail=(
                f"Stormglass responded in {latency_ms} ms "
                "(cost: 1 quota point)."
            ),
            latency_ms=latency_ms,
        )

    return ApiHealthResult(
        ok=False,
        label="Unexpected response",
        detail=f"Stormglass returned HTTP {status}.",
        latency_ms=latency_ms,
    )


# ──────────────────────────────────────────────────────────────────
# Dispatch
# ──────────────────────────────────────────────────────────────────

# Map of settings key → test function. Keeps the Settings page
# from having to know which provider goes with which key.
_TESTERS = {
    "datalastic_api_key": test_datalastic,
    "stormglass_api_key": test_stormglass,
}


def test_integration(settings_key: str) -> ApiHealthResult:
    """Run the test probe for a settings key. Unknown keys return
    a failure result (instead of raising) so the Settings page UI
    doesn't have to special-case anything."""
    tester = _TESTERS.get(settings_key)
    if tester is None:
        return ApiHealthResult(
            ok=False,
            label="No test available",
            detail=f"No health probe configured for {settings_key}.",
            latency_ms=0,
        )
    return tester()