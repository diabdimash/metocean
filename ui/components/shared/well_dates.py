"""
ui/components/shared/well_dates.py — Date helpers used by both
the wells list page (sparklines) and the well detail page
(charts, rail rows).

Lives in shared/ because two unrelated pages depend on these.
"""

from datetime import date, datetime, timedelta


def well_date_range(well: dict) -> list[str]:
    """All YYYY-MM-DD dates from the well's start through its end
    (or today if ongoing). Used as the x-axis basis for sparklines
    and detail-page charts so missing days show up as gaps instead
    of invisibly skipped positions.

    Returns an empty list if the well has no usable start.
    """
    start_str = (
        well.get("confirmed_start") or well.get("detected_start")
    )
    if not start_str:
        return []
    try:
        start_d = datetime.strptime(start_str[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return []

    is_ongoing = bool(well.get("is_ongoing"))
    if is_ongoing:
        end_d = date.today()
    else:
        end_str = (
            well.get("confirmed_end") or well.get("detected_end")
        )
        if not end_str:
            return []
        try:
            end_d = datetime.strptime(end_str[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return []

    if end_d < start_d:
        return []

    span = (end_d - start_d).days + 1
    return [
        (start_d + timedelta(days=i)).strftime("%Y-%m-%d")
        for i in range(span)
    ]


def short_date(s: str) -> str:
    """Format a YYYY-MM-DD into 'Mar 14, 2025' for the rail rows.

    Passes through anything that doesn't parse so '\u2014' or other
    sentinels render unchanged. Uses str(.day) instead of strftime's
    %-d / %#d because those are platform-specific.
    """
    try:
        d = datetime.strptime(s, "%Y-%m-%d")
        return f"{d.strftime('%b')} {d.day}, {d.year}"
    except (TypeError, ValueError):
        return s