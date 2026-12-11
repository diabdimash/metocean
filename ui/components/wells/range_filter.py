"""
ui/components/wells/range_filter.py — Time-range filtering and
page-level filter matchers for the wells page.

Two responsibility groups in this module:

  1. Per-vessel time-range selection: resolving range codes
     ("6m", "1y", "all", "year:NNNN") into concrete date bounds,
     deciding which wells (and which Merit-only operations)
     overlap the selected window, and persisting the user's
     selection to app.storage.user.

  2. Page-level filter matchers: substring match on well/vessel
     name (search box) and sync-state match (state pills). Lives
     here alongside the range matcher because all three compose
     with AND when deciding whether a well renders.

No UI rendering — these are pure data helpers. The toolbar UI
that drives them lives in filter_toolbar.py.
"""

from datetime import date, datetime, timedelta
from nicegui import app

from ui.components.wells.constants import RANGE_DEFAULT


def years_with_data(wells: list[dict]) -> list[int]:
    """Years (calendar) that this vessel's confirmed wells touch.

    Sorted ascending; we use this to populate the year picker so it
    only offers years that have data. Includes every year between a
    well's start and end (a well that runs Nov 2024 → Feb 2025
    contributes both 2024 and 2025).
    """
    years: set[int] = set()
    today = date.today()
    for w in wells:
        s = w.get("confirmed_start") or w.get("detected_start")
        if not s:
            continue
        try:
            s_dt = datetime.strptime(s, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        is_ongoing = bool(w.get("is_ongoing"))
        e_str = (
            None if is_ongoing
            else (w.get("confirmed_end") or w.get("detected_end"))
        )
        if e_str:
            try:
                e_dt = datetime.strptime(e_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                e_dt = s_dt
        else:
            e_dt = today
        for y in range(s_dt.year, e_dt.year + 1):
            years.add(y)
    return sorted(years)


def resolve_range(code: str, wells: list[dict]) -> tuple[date, date]:
    """Convert a range code into concrete (start, end) dates.

    Rules:
      "6m"        → today - 6 months → today
      "1y"        → today - 1 year   → today
      "all"       → earliest well start → latest well end
                    (or today for ongoing)
      "year:NNNN" → Jan 1 NNNN → Dec 31 NNNN

    Unknown or malformed codes fall back to "all". An empty wells
    list with "all" falls back to a 1-year window ending today so
    the timeline still has a coherent axis.
    """
    today = date.today()
    if code == "6m":
        return (today - timedelta(days=183), today)
    if code == "1y":
        return (today - timedelta(days=365), today)
    if code.startswith("year:"):
        try:
            yr = int(code.split(":", 1)[1])
            return (date(yr, 1, 1), date(yr, 12, 31))
        except (ValueError, IndexError):
            pass  # fall through to "all"

    # "all" or unknown → derive from wells
    if not wells:
        return (today - timedelta(days=365), today)
    starts: list[date] = []
    ends: list[date] = []
    for w in wells:
        s = w.get("confirmed_start") or w.get("detected_start")
        if not s:
            continue
        try:
            s_dt = datetime.strptime(s, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        starts.append(s_dt)
        is_ongoing = bool(w.get("is_ongoing"))
        e_str = (
            None if is_ongoing
            else (w.get("confirmed_end") or w.get("detected_end"))
        )
        if e_str:
            try:
                ends.append(
                    datetime.strptime(e_str, "%Y-%m-%d").date()
                )
            except (ValueError, TypeError):
                ends.append(s_dt)
        else:
            ends.append(today)
    if not starts:
        return (today - timedelta(days=365), today)
    return (min(starts), max(ends))


def well_overlaps_range(
    well: dict, r_start: date, r_end: date,
) -> bool:
    """True if the well's lifespan intersects [r_start, r_end].

    A well qualifies if it was active for any part of the range,
    even if it extends past either end (it'll be drawn clipped).
    """
    s = well.get("confirmed_start") or well.get("detected_start")
    if not s:
        return False
    try:
        s_dt = datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return False
    if s_dt > r_end:
        return False  # starts after the range ends
    is_ongoing = bool(well.get("is_ongoing"))
    e_str = (
        None if is_ongoing
        else (well.get("confirmed_end") or well.get("detected_end"))
    )
    if e_str:
        try:
            e_dt = datetime.strptime(e_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return True  # malformed end — be generous
        if e_dt < r_start:
            return False  # ends before the range starts
    # Ongoing wells with start <= r_end qualify (they extend to today).
    return True


def merit_only_overlaps_range(
    m, r_start: date, r_end: date,
) -> bool:
    """True if the Merit-only operation's dates intersect the range.

    Operates on a MeritOnlyRow (services.merit_sync). Same overlap
    semantics as well_overlaps_range but reading from the row's
    .start_date / .end_date attrs (strings) rather than well-dict
    keys. Ongoing ops (end_date None) extend to today.
    """
    s = getattr(m, "start_date", None)
    if not s:
        return False
    try:
        s_dt = datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return False
    if s_dt > r_end:
        return False
    e_str = getattr(m, "end_date", None)
    if e_str:
        try:
            e_dt = datetime.strptime(e_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return True
        if e_dt < r_start:
            return False
    return True


def get_vessel_range_code(vessel_id: int) -> str:
    """Read the per-vessel range code from session storage."""
    try:
        stored = app.storage.user.get("wells_range") or {}
    except Exception:
        # storage_secret unconfigured or other edge case — fall
        # back to default rather than crash.
        return RANGE_DEFAULT
    code = stored.get(str(vessel_id))
    return code or RANGE_DEFAULT


def set_vessel_range_code(vessel_id: int, code: str) -> None:
    """Persist the range code for a vessel."""
    try:
        stored = dict(app.storage.user.get("wells_range") or {})
        stored[str(vessel_id)] = code
        app.storage.user["wells_range"] = stored
    except Exception:
        pass


def well_matches_search(well: dict, q: str) -> bool:
    """Case-insensitive substring match on well_name OR vessel_name.

    Empty/whitespace query matches everything.
    """
    q = (q or "").strip().lower()
    if not q:
        return True
    name = (well.get("well_name") or "").lower()
    vessel = (well.get("vessel_name") or "").lower()
    return q in name or q in vessel


def well_matches_state(well: dict, state_code: str) -> bool:
    """Match against the well's cached merit_sync_state column.

    "all" matches everything. Wells with NULL state (unlinked
    vessels) match "all" but not specific-state filters except
    "unpushed" — semantically a well with no Merit pairing IS
    unpushed.
    """
    if state_code == "all":
        return True
    well_state = well.get("merit_sync_state")
    if state_code == "unpushed":
        return well_state in (None, "", "unpushed")
    return well_state == state_code