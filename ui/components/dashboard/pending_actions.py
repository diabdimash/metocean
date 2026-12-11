"""
ui/components/dashboard/pending_actions.py
==========================================
Section 01 — Pending actions.

Four bins in a horizontal grid:
  1. Confirm detections    (warning) → /vessels (pending filter)
  2. Create in Merit       (primary) → /wells (unpushed filter)
  3. Push daily reports    (deep blue) → /wells (synced_new_data)
  4. Resolve conflicts     (danger) → /wells (conflict filter)

Each bin shows:
  - numbered step badge + uppercase title
  - hero count (big number)
  - top-3 sample items (vessel · well, secondary detail)
  - "+N more" line when count > sample
  - CTA link to the relevant filtered page

Empty bins flip to a calmer state: gray step badge, hint message,
no CTA.
"""

from nicegui import ui

from ui.components.dashboard.constants import D, BIN_SPECS
from services.dashboard_service import DashboardData


def pending_actions_section(data: DashboardData):
    """Render the entire pending-actions section. Pure presentation;
    data is the DashboardData computed in repo.load_dashboard_data().

    The outer .dash-section wrapper is important: dash-root has
    gap:32 between its children. Without this wrapper, the section
    header AND the bin-grid would BOTH be direct children of
    dash-root -- so the 32px gap would fire between the title and
    its own cards, doubling the visual gap. The wrapper collapses
    each section to ONE dash-root child, so the gap only fires
    between sections."""
    with ui.element("section").classes("dash-section"):
        _section_header(
            num="01",
            title="Pending actions",
            hint=D.section_hint["pending"],
        )
        with ui.element("div").classes("dash-bin-grid"):
            for spec in BIN_SPECS:
                count = getattr(data, f"{spec['key']}_count")
                items = getattr(data, spec["key"])
                _bin(spec, count=count, items=items)


def _bin(spec: dict, count: int, items: list[dict]) -> None:
    """One column. spec drives presentation; (count, items) drive content."""
    is_empty = count == 0
    tone     = spec["tone"]

    with ui.element("div").classes("dash-bin"):
        # ── Step badge + title ──
        with ui.element("div").classes("dash-bin-head"):
            step_classes = "dash-bin-step is-empty" if is_empty else "dash-bin-step"
            step_style   = "" if is_empty else f"background:{tone};"
            ui.html(
                f'<span class="{step_classes}" style="{step_style}">'
                f'{spec["step"]}</span>'
            )
            ui.html(f'<span class="dash-bin-title">{_escape(spec["title"])}</span>')

        # ── Hero count ──
        with ui.element("div").classes("dash-bin-count"):
            num_cls = "num is-empty" if is_empty else "num"
            ui.html(f'<span class="{num_cls}">{count}</span>')
            ui.html(
                f'<span class="unit">'
                f'{"all clear" if is_empty else ("item" if count == 1 else "items")}'
                f'</span>'
            )

        # ── Items list ──
        with ui.element("div").classes("dash-bin-items"):
            if is_empty:
                ui.html(
                    f'<div class="dash-bin-empty">'
                    f'<span class="material-icons-outlined">check_circle</span>'
                    f'{_escape(spec["empty_msg"])}.'
                    f'</div>'
                )
            else:
                for it in items:
                    with ui.element("div").classes("dash-bin-item"):
                        ui.html(
                            f'<span class="primary" title="{_escape(it["primary"])}">'
                            f'{_escape(it["primary"])}</span>'
                        )
                        ui.html(
                            f'<span class="secondary">'
                            f'{_escape(it["secondary"])}</span>'
                        )
                if count > len(items):
                    ui.html(
                        f'<span class="dash-bin-more">'
                        f'+{count - len(items)} more'
                        f'</span>'
                    )

        # ── CTA (hidden when empty -- the empty hint replaces it) ──
        if not is_empty:
            ui.html(
                f'<a class="dash-bin-cta" href="{spec["href"]}" '
                f'style="color:{tone};">'
                f'{_escape(spec["cta"])}'
                f'<span class="material-icons-outlined">arrow_forward</span>'
                f'</a>'
            )


# ─────────────────────────────────────────────────────────────────
# Shared section header (also used by exceedance + system_health)
# ─────────────────────────────────────────────────────────────────

def _section_header(num: str, title: str, hint: str | None = None,
                    right_slot=None) -> None:
    with ui.element("header").classes("dash-section-header"):
        with ui.element("div").classes("dsh-row"):
            ui.html(f'<span class="dsh-num">{_escape(num)}</span>')
            ui.html(f'<h2 class="dsh-title">{_escape(title)}</h2>')
            ui.html('<div class="dsh-spacer"></div>')
            if right_slot:
                right_slot()
        if hint:
            ui.html(f'<p class="dsh-hint">{_escape(hint)}</p>')


def _escape(s) -> str:
    if s is None:
        return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


# Expose the section header so the other section files can share it
# without duplicating the markup.
section_header = _section_header