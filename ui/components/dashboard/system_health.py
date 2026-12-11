"""
ui/components/dashboard/system_health.py
========================================
Section 03 — System health.

A grid of small status cells, two rows × four columns. Each cell:
  - colored dot (green/amber/red) with pulse animation when not OK
  - label (system name)
  - state badge (Operational / Degraded / Offline) in the tone color
  - detail line (e.g. "Last fetch 9m ago", "Stale 3d")

Data comes from repo._load_system_health which infers status from
recency of recorded activity rather than active probes — that's all
the dashboard needs without making extra API calls every refresh.
"""

from nicegui import ui

from ui.components.dashboard.constants import D
from services.dashboard_service import DashboardData
from ui.components.dashboard.pending_actions import section_header


def system_health_section(data: DashboardData):
    # Outer .dash-section wrapper collapses the header + grid into one
    # dash-root child. See pending_actions_section() docstring.
    with ui.element("section").classes("dash-section"):
        section_header(
            num="03",
            title="System health",
            hint=D.section_hint["system"],
            right_slot=_admin_link,
        )

        systems = data.systems or []
        # Layout in a 4-wide grid; figure out which cells should DROP
        # their right and bottom borders so the outer card border
        # isn't doubled at edges.
        with ui.element("div").classes("dash-sys-grid"):
            n = len(systems)
            for i, sys in enumerate(systems):
                classes = "dash-sys-cell"
                # No right border on the last cell of each visual row.
                if (i % 4) == 3:
                    classes += " no-right"
                # No bottom border on the cells that sit in the LAST
                # visual row (last group of up to 4 cells).
                last_row_start = (n - 1) - ((n - 1) % 4)
                if i >= last_row_start:
                    classes += " no-bottom"
                _render_cell(sys, classes)


def _render_cell(sys: dict, classes: str) -> None:
    status = sys.get("status", "warn")
    tone = {
        "ok":   D.sys_ok,
        "warn": D.sys_warn,
        "down": D.sys_down,
    }.get(status, D.sys_warn)
    label = D.sys_status_label.get(status, status.title())

    with ui.element("div").classes(classes):
        ui.html(
            f'<span class="dash-sys-dot {status}" '
            f'style="background:{tone};"></span>'
        )
        with ui.element("div").classes("dash-sys-body"):
            ui.html(
                f'<div class="dash-sys-label">'
                f'{_esc(sys.get("label", ""))}</div>'
            )
            ui.html(
                f'<div class="dash-sys-state" style="color:{tone};">'
                f'{_esc(label)}</div>'
            )
            ui.html(
                f'<div class="dash-sys-detail">'
                f'{_esc(sys.get("detail", ""))}</div>'
            )


def _admin_link():
    """The right-slot in this section's header — a quick link to the
    full admin scheduler page so analysts can dig in."""
    from ui.styles import C
    ui.html(
        f'<a href="/settings" '
        f'style="font-size:12px; font-weight:600; color:{C["primary"]}; '
        f'text-decoration:none; cursor:pointer; '
        f'display:inline-flex; align-items:center; gap:4px;">'
        f'Admin scheduler '
        f'<span class="material-icons-outlined" style="font-size:14px;">'
        f'arrow_forward</span>'
        f'</a>'
    )


def _esc(s) -> str:
    if s is None:
        return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))