"""
ui/pages/vessel_detail_helpers.py — Small pure-function helpers used
by the vessel detail page. Extracted to keep vessel_detail.py focused
on orchestration.
"""

from datetime import datetime, timedelta, timezone

from repositories.vessel_repo import load_positions


def latest_position_age_hours(vessel_id: int) -> float | None:
    """Hours since the most recent AIS position for this vessel.

    Returns None when there is no position in the last ~7 days — in that
    case the vessel is treated as OFFLINE regardless of exact age.

    We probe load_positions() with a 7-day window to keep the query tiny
    (single-vessel filter + date range index). If that returns nothing,
    we don't bother checking further back — an offshore vessel that
    hasn't pinged in a week is offline by any reasonable standard.
    """
    try:
        now_utc = datetime.now(timezone.utc)
        week_ago = (now_utc - timedelta(days=7)).strftime("%Y-%m-%d")
        today = now_utc.strftime("%Y-%m-%d")
        recent = load_positions(vessel_id, week_ago, today) or []
        if not recent:
            return None
        stamps = [p.get("position_utc") for p in recent if p.get("position_utc")]
        if not stamps:
            return None
        latest_str = max(stamps)
        s = latest_str.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            dt = datetime.fromisoformat(s.replace(" ", "T"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_h = (now_utc - dt).total_seconds() / 3600
        return max(0.0, age_h)
    except Exception:
        return None


def focused_wells(state) -> list[dict]:
    """Return the list of wells that fall within the current focus range."""
    wells = state.get("all_wells") or []
    f_from = state.get("focus_from")
    f_to = state.get("focus_to")
    if not f_from or not f_to:
        return wells
    out = []
    for w in wells:
        ws = (w.get("detected_start") or "")[:10]
        # Ongoing wells extend to "today" — without this, an ongoing
        # well with a stale detected_end would be filtered out of focus
        # ranges that reach into the present.
        if w.get("is_ongoing"):
            from datetime import date as _date
            we = _date.today().strftime("%Y-%m-%d")
        else:
            we = (w.get("detected_end") or "")[:10] or f_to
        if ws <= f_to and we >= f_from:
            out.append(w)
    return out


def short_iso(iso: str) -> str:
    """Short date formatter: '2026-04-22' -> 'Apr 22'."""
    if not iso:
        return ""
    try:
        from datetime import date as _date
        return _date.fromisoformat(iso[:10]).strftime("%b %-d")
    except Exception:
        return iso[:10]