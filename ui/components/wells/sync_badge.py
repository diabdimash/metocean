"""
ui/components/wells/sync_badge.py
---------------------------------
Small colored status badge for Merit sync state.

Rendered inline on each well card on /wells. Compact — fits alongside
the existing duration and coverage chips. Colors match the palette
used elsewhere in the app.
"""

from nicegui import ui

from services.merit_sync import (
    STATE_CONFLICT,
    STATE_SYNCED_CURRENT,
    STATE_SYNCED_NEW,
    STATE_UNPUSHED,
)
from ui.styles import C


# state → (bg_color, fg_color, label, icon, tooltip)
_BADGE_STYLES = {
    STATE_UNPUSHED: (
        "#f3f4f6", "#6b7280",
        "Not in Merit", "cloud_off",
        "This well hasn't been pushed to Merit yet.",
    ),
    STATE_SYNCED_CURRENT: (
        "#ecfdf5", "#047857",
        "Synced", "check_circle",
        "MetOcean and Merit agree on dates, and Merit has all the daily reports MetOcean does.",
    ),
    STATE_SYNCED_NEW: (
        "#eff6ff", "#1d4ed8",
        "New data", "cloud_upload",
        "Dates match, but MetOcean has daily weather data Merit doesn't have yet.",
    ),
    STATE_CONFLICT: (
        "#fef2f2", "#b91c1c",
        "Conflict", "warning",
        "A Merit operation exists near these dates but the dates don't match.",
    ),
}


def sync_badge(state: str | None) -> None:
    """Render the sync state badge inline.

    Renders nothing if `state` is None — caller is expected to check
    "is this vessel linked to Merit" before calling.
    """
    if not state:
        return
    style = _BADGE_STYLES.get(state)
    if style is None:
        return
    bg, fg, label, icon, tooltip = style

    with ui.element("span").style(
        f"display:inline-flex; align-items:center; gap:4px; "
        f"padding:3px 8px; border-radius:4px; "
        f"background:{bg}; color:{fg}; "
        "font-size:11px; font-weight:600; "
        "white-space:nowrap; flex-shrink:0;"
    ):
        ui.icon(icon).style("font-size:13px;")
        ui.label(label)
        ui.tooltip(tooltip).style(
            "background:#1e2a3a; color:#fff; font-size:11px; "
            "max-width:260px;"
        )


def sync_state_summary_chip(counts: dict[str, int]) -> None:
    """Render a compact summary chip showing per-state counts.

    Example output: "3 synced · 1 conflict · 2 not in Merit"

    Used in the vessel section header above the well list so the user
    can scan the overall state of a vessel at a glance.
    """
    parts = []
    if counts.get(STATE_SYNCED_CURRENT, 0):
        parts.append(
            (counts[STATE_SYNCED_CURRENT], "synced", "#047857")
        )
    if counts.get(STATE_SYNCED_NEW, 0):
        parts.append(
            (counts[STATE_SYNCED_NEW], "new data", "#1d4ed8")
        )
    if counts.get(STATE_CONFLICT, 0):
        parts.append(
            (counts[STATE_CONFLICT], "conflict", "#b91c1c")
        )
    if counts.get(STATE_UNPUSHED, 0):
        parts.append(
            (counts[STATE_UNPUSHED], "not in Merit", "#6b7280")
        )
    if not parts:
        return

    with ui.row().style(
        "align-items:center; gap:8px; flex-wrap:wrap;"
    ):
        for n, label, col in parts:
            with ui.element("span").style(
                f"display:inline-flex; align-items:center; gap:3px; "
                f"padding:2px 7px; border-radius:3px; "
                f"background:{col}18; color:{col}; "
                "font-size:10px; font-weight:600;"
            ):
                ui.label(f"{n}")
                ui.label(label)