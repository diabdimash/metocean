"""
ui/components/dashboard/utility_bar.py
======================================
Slim sticky title bar. Mirrors the wells / vessel-detail bar pattern:
white background, bottom border, edge-to-edge via negative-margin
bleed (since page_layout already applied 60px horizontal padding).

The "Updated at" timestamp moved OUT of the bar and into the page
content (bottom-right under the sections), because:
  - The bar is rendered ONCE per page mount (outside @ui.refreshable)
    to avoid re-wrapping its bleed margins on every refresh.
  - The timestamp needs to update when the user clicks refresh; if
    it lived in the bar it wouldn't update without an awkward
    bar-rerender.
"""

from datetime import datetime, timezone

from nicegui import ui
from ui.styles import C


def dashboard_utility_bar(on_refresh):
    """Render the sticky utility bar.

    Args:
        on_refresh: callable invoked when the user clicks Refresh.
    """
    # Format day without leading zero, cross-platform safe.
    # The %-d / %#d modifier is platform-specific (Linux uses -, Windows
    # uses #, neither portable). Build the string manually instead.
    now = datetime.now(timezone.utc)
    today_label = f"{now.strftime('%A, %B')} {now.day}"

    # Outer div: -20px margin-top cancels page_layout's 20px top
    # padding so the bar sits flush against the viewport top.
    # The inner bar uses the same -60px horizontal bleed pattern
    # as the wells page (page_layout's 60px gutter pushed out so
    # the bar reaches the page edges).
    with ui.element("div").style("margin-top:-20px; width:100%;"):
        with ui.element("div").style(
            "position:sticky; top:0; z-index:10; "
            "background:#ffffff; "
            f"border-bottom:1px solid {C['border']}; "
            "width:calc(100% + 120px); "
            "margin:0 -60px 28px -60px; "
            "padding:12px 60px; "
            "box-sizing:border-box;"
        ):
            with ui.row().classes("w-full items-center").style(
                "gap:14px; width:100%;"
            ):
                # Title + today's date.
                with ui.row().style(
                    "align-items:baseline; gap:10px; flex-shrink:0;"
                ):
                    ui.label("Dashboard").style(
                        f"font-size:18px; font-weight:700; "
                        f"color:{C['text']}; letter-spacing:-0.2px;"
                    )
                    ui.label(today_label).classes("tabnum").style(
                        f"font-size:12px; color:{C['text_muted']};"
                    )

                # Spacer pushes the refresh button to the right edge.
                ui.element("div").style("flex:1;")

                # Refresh button. <a> not <button> so we don't
                # inherit Quasar's button defaults.
                with ui.element("a").classes("dash-refresh-btn").style(
                    "display:inline-flex; align-items:center; gap:5px; "
                    f"padding:6px 12px; border-radius:5px; "
                    f"border:1px solid {C['border']}; background:#fff; "
                    f"font-size:12px; font-weight:600; "
                    f"color:{C['text_muted']}; "
                    "cursor:pointer; text-decoration:none; "
                    "transition:background 120ms, color 120ms;"
                ).on("click", lambda _: on_refresh()):
                    ui.html(
                        '<span class="material-icons-outlined" '
                        'style="font-size:14px;">refresh</span>'
                    )
                    ui.label("Refresh")

    # Hover style for the refresh button. Inline styles can't do
    # :hover, so a tiny stylesheet block does it.
    ui.add_head_html(
        f"<style>"
        f".dash-refresh-btn:hover {{"
        f"  background: {C['surface_alt']} !important;"
        f"  color: {C['text']} !important;"
        f"}}"
        f"</style>"
    )