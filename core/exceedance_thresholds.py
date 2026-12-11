"""
core/exceedance_thresholds.py
=============================
Single source of truth for weather-exceedance threshold values.

Use this module anywhere you need "is this measurement watch/severe?"
The dashboard's weather-exceedance section is the primary consumer,
but the same numbers should be used in any other place that
classifies weather (per-well risk badges, vessel-detail weather
chart annotations, etc.) so a threshold change in one place
propagates everywhere.

Storage model
-------------
The dashboard is a USER-FACING feature — analysts adjust thresholds
without restarting the app. So thresholds live in the database
`settings` table, NOT in environment variables.

Priority (highest wins):
  1. database `settings` row     (e.g. key="exceedance_wave_severe")
  2. hard-coded default          in DEFAULTS below

Env vars were considered and rejected for this config because:
  - they require editing .env + restarting the app
  - they're per-machine; useless for a multi-user web app
  - users would have no UI to change them

If you ever need a deployment-wide hardcoded override (e.g. a test
environment), edit DEFAULTS in this file.

Note: wind has been dropped from the metocean_data schema (see
migration m011). Only `current` and `wave` are active here. If wind
is restored later, append a third entry to DEFAULTS and every
caller picks it up automatically — the dashboard iterates over
all_metrics().

Public API
----------
    get(metric, level)      -> float       e.g. get("wave", "severe") = 20.0
    classify(metric, value) -> "calm"|"watch"|"severe"
    metric_spec(metric)     -> full dict (watch, severe, unit, label, db_col)
    all_metrics()           -> ["current", "wave"]
    config_summary()        -> dict of everything for the /settings page
    set_threshold(metric, level, value) -- persists to settings + reloads cache
    reload()                -- re-read from DB; call after manual settings edits
"""

from __future__ import annotations

import logging
from typing import Literal

logger = logging.getLogger(__name__)

Metric = Literal["current", "current_hours", "wave"]
Level  = Literal["watch", "severe"]
Class  = Literal["calm", "watch", "severe"]


# ────────────────────────────────────────────────────────────────────
# Defaults. Can be overridden from the Settings page.
# Values are in the units stored in metocean_data:
#   max_current_kts      (kt)
#   max_wave_height_ft   (ft)
# ────────────────────────────────────────────────────────────────────

DEFAULTS: dict[str, dict[str, float | str]] = {
    "current": {
        "watch":  2.0,
        "severe": 3.5,
        "unit":   "kt",
        "label":  "Current",
        "db_col": "max_current_kts",
    },
    "current_hours": {
        # Daily exposure duration to >2 kt current. Different from
        # 'current' because a vessel can have a high peak briefly
        # (manageable) or be in strong current all day (operationally
        # crippling). Stormglass derives this from hourly samples.
        "watch":  6.0,
        "severe": 12.0,
        "unit":   "hrs",
        "label":  "Hrs > 2kt",
        "db_col": "hours_current_over_2kts",
    },
    "wave": {
        "watch":  10.0,
        "severe": 20.0,
        "unit":   "ft",
        "label":  "Wave",
        "db_col": "max_wave_height_ft",
    },
}


def settings_key(metric: Metric, level: Level) -> str:
    """The `settings` table key used to persist this threshold.
    Exposed so the /settings admin page can list / edit them."""
    return f"exceedance_{metric}_{level}"


def _resolve(metric: Metric, level: Level) -> float:
    """Resolve a single threshold value: DB > default."""
    try:
        from database import get_setting
        v = get_setting(settings_key(metric, level))
        if v is not None and v != "":
            try:
                return float(v)
            except (ValueError, TypeError):
                logger.warning(
                    "Ignoring non-numeric setting %s=%r; using default.",
                    settings_key(metric, level), v,
                )
    except Exception as exc:
        # Pre-migration or DB unavailable -- log once but don't blow up.
        # This module must be safe to import before the DB exists
        # (e.g. by migrations themselves).
        logger.debug(
            "get_setting failed for %s: %s",
            settings_key(metric, level), exc,
        )
    return float(DEFAULTS[metric][level])


# In-memory cache. None means "not resolved yet"; loaded lazily on
# first access so this module is safe to import before the DB is ready.
_CACHED: dict[str, dict[str, float | str]] | None = None


def _build_cache() -> dict[str, dict[str, float | str]]:
    out: dict[str, dict[str, float | str]] = {}
    for metric, spec in DEFAULTS.items():
        out[metric] = {
            "watch":  _resolve(metric, "watch"),
            "severe": _resolve(metric, "severe"),
            "unit":   spec["unit"],
            "label":  spec["label"],
            "db_col": spec["db_col"],
        }
    return out


def _ensure() -> dict[str, dict[str, float | str]]:
    global _CACHED
    if _CACHED is None:
        _CACHED = _build_cache()
    return _CACHED


# ────────────────────────────────────────────────────────────────────
# Public API
# ────────────────────────────────────────────────────────────────────

def reload() -> None:
    """Force a re-read from the DB. Call this after any code path that
    edits the `settings` table for an exceedance key."""
    global _CACHED
    _CACHED = _build_cache()


def get(metric: Metric, level: Level) -> float:
    """Return one threshold value. e.g. get("wave", "severe") -> 20.0"""
    return float(_ensure()[metric][level])


def metric_spec(metric: Metric) -> dict[str, float | str]:
    """Full spec for a metric: watch, severe, unit, label, db_col."""
    return dict(_ensure()[metric])


def all_metrics() -> list[str]:
    """Active metric names. Wind drops out naturally because it's no
    longer in DEFAULTS (column was removed in m011)."""
    return list(DEFAULTS.keys())


def classify(metric: Metric, value: float | None) -> Class:
    """Classify one value. None → 'calm' (no data, no flag)."""
    if value is None:
        return "calm"
    spec = _ensure()[metric]
    if value >= spec["severe"]:
        return "severe"
    if value >= spec["watch"]:
        return "watch"
    return "calm"


def config_summary() -> dict[str, dict[str, float | str]]:
    """Snapshot of every current threshold. Useful on the /settings
    page where the admin can list and edit them."""
    return {m: dict(v) for m, v in _ensure().items()}


def set_threshold(metric: Metric, level: Level, value: float) -> None:
    """Persist a new threshold to the settings table and refresh the
    in-memory cache so subsequent calls see the new value.

    Raises ValueError on a non-numeric or non-positive value.
    """
    if metric not in DEFAULTS:
        raise ValueError(f"Unknown metric: {metric!r}")
    if level not in ("watch", "severe"):
        raise ValueError(f"Unknown level: {level!r}")
    v = float(value)
    if v <= 0:
        raise ValueError(f"Threshold must be > 0, got {value!r}")

    from database import set_setting
    set_setting(settings_key(metric, level), str(v))
    reload()