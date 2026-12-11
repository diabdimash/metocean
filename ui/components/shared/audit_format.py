"""
ui/components/shared/audit_format.py
=====================================
Display helpers for audit log entries.

The audit_log table stores raw machine-friendly action names like
'well_extension_ignore' and ISO timestamps. The UI needs human
copy ('ignored extension proposal') and relative timestamps
('2 hours ago'). This module provides the lookups.

Used by:
  * the per-target activity footer
  * the admin audit log page
  * anywhere else that surfaces audit data

PURE — no I/O, no UI. Easy to unit-test.
"""

from __future__ import annotations

from datetime import datetime, timezone


# ─── Action → display name ─────────────────────────────────────────
# Verb-style copy meant to read fluently after a name:
#   "Jane Doe <action_label> ..."
# Action names not in this map fall back to the raw key, prettified.

ACTION_LABELS: dict[str, str] = {
    # Auth
    "login":                          "logged in",
    "logout":                         "logged out",

    # Detection & analysis
    "detection_rerun":                "re-ran detection",
    "vessel_fetch_positions":         "fetched AIS",
    "stormglass_fetch_manual":        "fetched weather",

    # Well lifecycle
    "well_confirm":                   "confirmed well",
    "well_reject":                    "rejected well",
    "well_edit":                      "edited well",
    "well_extend":                    "accepted forward extension",
    "well_extend_start":              "accepted backward extension",
    "well_reopen":                    "reopened well",
    "well_extension_ignore":          "ignored proposal",
    "well_extension_unignore":        "restored proposal",

    # Merit integration
    "merit_sync_refresh":             "synced with Merit",
    "merit_push_operation_create":    "pushed new well to Merit",
    "merit_push_operation_update":    "updated well in Merit",
    "merit_push_daily_reports":       "pushed daily reports",
    "merit_accept_merit_dates":       "accepted Merit dates",

    # Rig linking
    "rig_link_create":                "linked to Merit rig",
    "rig_link_update":                "updated rig link",
    "rig_link_delete":                "unlinked from Merit",

    # Vessel management
    "vessel_add":                     "added vessel",
    "vessel_toggle_monitoring":       "toggled monitoring",
    "vessel_parameter_change":        "changed detection parameter",

    # Settings
    "settings_save":                  "changed settings",
    "settings_api_key_set":           "updated API key",
}


def action_label(action: str) -> str:
    """Human-readable verb for an audit action. Falls back to
    prettifying the raw key if it's not in the map (e.g. a new
    action we haven't catalogued yet)."""
    if action in ACTION_LABELS:
        return ACTION_LABELS[action]
    # Fallback: 'foo_bar_baz' -> 'foo bar baz'
    return action.replace("_", " ")


# ─── Per-action smart details summary ──────────────────────────────
# Each audit action can carry a JSON details blob with action-specific
# payload. The popover wants ONE short line summarising the most
# important fields — not the raw key=value dump (which lives on the
# admin audit page). Per-action helpers return a string, or "" to say
# "this action's details add nothing useful, omit the summary line".

def _short_date(s):
    """'2026-04-28' -> 'Apr 28'. Returns input unchanged if it doesn't
    parse — we don't want to silently swallow weird payloads."""
    if not s or not isinstance(s, str):
        return str(s) if s is not None else ""
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%b %d")
    except (ValueError, TypeError):
        return s


def _fmt_well_edit(d: dict) -> str:
    """Build a 'what changed' summary from well_edit details.

    Compares old_X vs new_X for each editable field and lists only
    the fields that actually changed. So a save with only a name
    change shows 'renamed → X' rather than every field's before/after.
    """
    parts = []
    # Renamed?
    name = d.get("name")
    if name:  # the audit doesn't currently store old_name, so we
        # only know the new value. Surface it as a rename indicator;
        # the user can see whether it's "the same name" or different
        # by checking the well.
        parts.append(f"name: {name}")
    # Start change?
    old_s, new_s = d.get("old_start"), d.get("new_start")
    if old_s and new_s and old_s != new_s:
        parts.append(f"start: {_short_date(old_s)} → {_short_date(new_s)}")
    elif new_s and not old_s:
        parts.append(f"start: {_short_date(new_s)}")
    # End change?
    old_e, new_e = d.get("old_end"), d.get("new_end")
    if old_e != new_e:
        if new_e is None:
            parts.append(f"end: {_short_date(old_e)} → (cleared)")
        elif old_e is None:
            parts.append(f"end: → {_short_date(new_e)}")
        else:
            parts.append(f"end: {_short_date(old_e)} → {_short_date(new_e)}")
    # Ongoing flag — only mention when explicitly carried in details
    # (False on a closed-well edit is the default and uninteresting).
    if d.get("ongoing"):
        parts.append("ongoing: yes")
    return ", ".join(parts)


def _fmt_well_extend(d: dict) -> str:
    extra = d.get("extra_days")
    new_end = d.get("new_end")
    if extra and new_end:
        return f"+{extra}d, to {_short_date(new_end)}"
    if new_end:
        return f"to {_short_date(new_end)}"
    return ""


def _fmt_well_extend_start(d: dict) -> str:
    extra = d.get("extra_days")
    new_start = d.get("new_start")
    if extra and new_start:
        return f"-{extra}d, from {_short_date(new_start)}"
    if new_start:
        return f"from {_short_date(new_start)}"
    return ""


def _fmt_well_reopen(d: dict) -> str:
    new_end = d.get("new_end") or d.get("last_seen_day")
    if new_end:
        return f"last seen {_short_date(new_end)}"
    return ""


def _fmt_well_confirm(d: dict) -> str:
    return "as ongoing" if d.get("ongoing") else ""


def _fmt_detection_rerun(d: dict) -> str:
    f, t = d.get("from"), d.get("to")
    found = d.get("wells_found")
    parts = []
    if f and t:
        parts.append(f"{_short_date(f)} → {_short_date(t)}")
    if found is not None:
        parts.append(f"{found} well{'s' if found != 1 else ''} found")
    # Parameters — only mention if non-default-ish. We don't know
    # the global defaults from here, so always list them; the user
    # can compare across rows to spot tuning patterns.
    param_parts = []
    for k, label in (
        ("radius_nm", "radius"), ("min_days", "min"),
        ("gap_days", "gap"), ("speed_threshold", "speed"),
    ):
        v = d.get(k)
        if v is not None:
            param_parts.append(f"{label} {v}")
    if param_parts:
        parts.append(" · ".join(param_parts))
    return " · ".join(parts)


def _fmt_merit_push_create(d: dict) -> str:
    op = d.get("merit_operation_id")
    return f"op_id: {op}" if op else ""


def _fmt_merit_push_update(d: dict) -> str:
    op = d.get("merit_operation_id")
    # If the audit captured a date diff (push_metocean_dates path
    # does), surface that — it's the most actionable info.
    new_latch = d.get("new_latch")
    new_unlatch = d.get("new_unlatch")
    if new_latch and new_unlatch:
        return (
            f"dates → {_short_date(new_latch)} → "
            f"{_short_date(new_unlatch)}"
        )
    if new_latch:
        return f"new latch: {_short_date(new_latch)}"
    return f"op_id: {op}" if op else ""


def _fmt_merit_push_dailies(d: dict) -> str:
    n = d.get("count") or d.get("days_pushed") or d.get("dates_count")
    if n is not None:
        return f"{n} day{'s' if n != 1 else ''}"
    return ""


def _fmt_vessel_toggle_monitoring(d: dict) -> str:
    if "live_monitoring" in d:
        return "live monitoring: " + ("on" if d["live_monitoring"] else "off")
    return ""


def _fmt_well_extension_ignore(d: dict) -> str:
    """Summary for ignore/unignore actions — shows the proposal's
    direction and its target date. Renders e.g.:
        forward, to Jul 15
        backward, from Dec 20
        reopen, last seen Apr 23
    Empty if neither direction nor target is in the details (older
    audit rows may have empty details — they
    fall through to no summary line).
    """
    direction = d.get("direction")
    if not direction:
        return ""
    if direction == "forward":
        ne = d.get("new_end")
        return f"forward, to {_short_date(ne)}" if ne else "forward"
    if direction == "backward":
        ns = d.get("new_start")
        return f"backward, from {_short_date(ns)}" if ns else "backward"
    if direction == "reopen":
        ls = d.get("last_seen_day")
        return f"reopen, last seen {_short_date(ls)}" if ls else "reopen"
    return direction  # unknown direction, surface as-is


def _fmt_vessel_parameter_change(d: dict) -> str:
    """Render a vessel_parameter_change audit row.

    Three shapes:
      * normal set      old=X, new=Y  → "radius: 0.3 → 0.5"
      * reset to default old=X, new=None → "radius: 0.5 → default"
      * first-time set   old=None, new=Y → "radius: → 0.5"
    """
    param = d.get("param")
    if not param:
        return ""
    # Short, label-like name. The full key is verbose ("radius_nm");
    # users see this on a row already labelled "changed detection
    # parameter", so a short form reads better.
    label_map = {
        "speed_threshold": "speed",
        "radius_nm":       "radius",
        "min_days":        "min days",
        "gap_days":        "gap days",
    }
    label = label_map.get(param, param)
    old, new = d.get("old"), d.get("new")
    if new is None:
        return f"{label}: {old} → default"
    if old is None:
        return f"{label}: → {new}"
    return f"{label}: {old} → {new}"


# Dispatch table — action name → formatter. Actions without a
# formatter render NO summary line (clean omission). The popover
# already shows the action label + actor + timestamp, which is
# self-sufficient for actions like login/logout.
_DETAILS_FORMATTERS: dict = {
    "well_edit":                     _fmt_well_edit,
    "well_extend":                   _fmt_well_extend,
    "well_extend_start":             _fmt_well_extend_start,
    "well_reopen":                   _fmt_well_reopen,
    "well_confirm":                  _fmt_well_confirm,
    "well_extension_ignore":         _fmt_well_extension_ignore,
    "well_extension_unignore":       _fmt_well_extension_ignore,
    "detection_rerun":               _fmt_detection_rerun,
    "merit_push_operation_create":   _fmt_merit_push_create,
    "merit_push_operation_update":   _fmt_merit_push_update,
    "merit_push_daily_reports":      _fmt_merit_push_dailies,
    "merit_accept_merit_dates":      _fmt_merit_push_update,  # same shape
    "vessel_toggle_monitoring":      _fmt_vessel_toggle_monitoring,
    "vessel_parameter_change":       _fmt_vessel_parameter_change,
}


def format_action_details(action: str, details: dict | None) -> str:
    """Return a one-line summary string for an audit row's details.

    Empty string means "no useful summary" — the popover should omit
    the summary line entirely for that row.

    Unknown actions fall back to a raw 'key=value · key=value' dump
    (truncated by the popover's CSS, not here) so newly-audited
    actions still surface their details until a smart formatter is
    written.
    """
    if not details or not isinstance(details, dict):
        return ""
    fmt = _DETAILS_FORMATTERS.get(action)
    if fmt is not None:
        try:
            return fmt(details).strip()
        except (KeyError, TypeError, ValueError):
            # A malformed payload shouldn't break the popover. Fall
            # through to the raw dump.
            pass
    # Unknown action OR formatter threw — render raw fields as a
    # last-resort key=value · key=value line.
    parts = [
        f"{k}={v}" for k, v in details.items()
        if not k.startswith("_") and v is not None
    ]
    return " · ".join(parts)


# ─── Timestamp formatting ──────────────────────────────────────────

def _parse_utc(ts: str) -> datetime | None:
    """Parse an audit_log timestamp. Defaults to datetime('now') style
    ('YYYY-MM-DD HH:MM:SS'). Falls back to ISO parser for newer rows.
    Returns None if unparseable (so callers can degrade gracefully)."""
    if not ts:
        return None
    s = ts.strip()
    # The audit_log default is sqlite's "YYYY-MM-DD HH:MM:SS" — no
    # tz suffix. Treat as UTC (which it is, by sqlite's datetime('now')).
    try:
        dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        return dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # ISO with 'T' and possibly 'Z' / offset.
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def format_relative_time(ts: str, now: datetime | None = None) -> str:
    """Render an audit timestamp as a short human-readable delta.

    Examples:
        < 60s   -> 'just now'
        < 60m   -> 'N minutes ago'
        < 24h   -> 'N hours ago'
        < 7d    -> 'N days ago'
        >= 7d   -> 'Mar 15, 2026'

    'now' is overridable for testability. Returns the raw string if
    the timestamp can't be parsed (better than throwing).
    """
    dt = _parse_utc(ts)
    if dt is None:
        return ts or ""
    now = now or datetime.now(timezone.utc)
    delta = now - dt
    seconds = delta.total_seconds()
    if seconds < 0:
        # Future timestamp (clock skew). Don't pretend to know.
        return dt.strftime("%b %d, %Y")
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        mins = int(seconds // 60)
        return f"{mins} minute{'s' if mins != 1 else ''} ago"
    if seconds < 86400:
        hrs = int(seconds // 3600)
        return f"{hrs} hour{'s' if hrs != 1 else ''} ago"
    if seconds < 7 * 86400:
        days = int(seconds // 86400)
        return f"{days} day{'s' if days != 1 else ''} ago"
    # A week or older — absolute date is more useful than "8 days ago".
    return dt.strftime("%b %d, %Y")


def format_absolute_time(ts: str) -> str:
    """Absolute date+time for tooltips / detail views. Returns the
    raw timestamp if unparseable."""
    dt = _parse_utc(ts)
    if dt is None:
        return ts or ""
    return dt.strftime("%Y-%m-%d %H:%M UTC")