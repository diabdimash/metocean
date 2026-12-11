"""
ui/components/wells/skeleton.py — Placeholder skeleton sections for
the wells page.

Renders a minimal "ghost" representation of each vessel section that
appears IMMEDIATELY on page load. The real vessel sections swap in
after a brief delay (one frame, via ui.timer) so the user sees
content shape right away rather than a blank page during the initial
render of all the SVGs and queries.

Design contract:
  - Same vertical rhythm as a real vessel card (vessel header bar +
    panel + a few well rows). Sizing rough -- doesn't need to match
    pixel-perfect, just feel like "this is where a section will go".
  - Animated shimmer effect via CSS-only @keyframes. No JS.
  - Cheap to render: minimal DOM, no per-well-data, no queries.

The injected stylesheet uses inject_once so multiple page navigations
don't pile up duplicate <style> blocks (NiceGUI's add_head_html
appends rather than deduplicating).
"""

from nicegui import ui
from ui.styles import C
from ui.components.shared.cards import card
from ui.components.wells.inject_once import inject_once


_SKELETON_CSS = """
<style>
  @keyframes wells-skel-shimmer {
    0%   { background-position: -400px 0; }
    100% { background-position: 400px 0; }
  }
  .wells-skel {
    background: linear-gradient(
      90deg,
      #f1f5f9 0%,
      #e2e8f0 50%,
      #f1f5f9 100%
    );
    background-size: 800px 100%;
    animation: wells-skel-shimmer 1.4s linear infinite;
    border-radius: 4px;
  }
  /* Slightly different shade for the bigger blocks so they don't
     look like one continuous gray rectangle. */
  .wells-skel.dim {
    background: linear-gradient(
      90deg,
      #f8fafc 0%,
      #eef2f6 50%,
      #f8fafc 100%
    );
    background-size: 800px 100%;
    animation: wells-skel-shimmer 1.4s linear infinite;
  }
</style>
"""


def render_skeleton_sections(vessel_count: int) -> None:
    """Render N skeleton placeholders matching the wells page's
    vessel-section visual rhythm.

    Args:
        vessel_count: how many placeholders to draw. Match this to
                      the number of vessels the user is about to see
                      so the page doesn't visually shift when real
                      content swaps in.
    """
    inject_once("wells-skel-css", _SKELETON_CSS)

    # Cap the placeholder count -- if there are 40 vessels we don't
    # need to render 40 skeletons. The user will scroll, real content
    # will already be in place by then.
    n = min(vessel_count, 4)
    for _ in range(n):
        _skeleton_vessel_card()


def _skeleton_vessel_card() -> None:
    """One placeholder vessel section, sized roughly to match the
    real thing's vertical real estate."""
    with card().style("margin-bottom:12px; gap:0;"):
        # Header bar: vessel name + counts on the left, refresh chip
        # on the right.
        with ui.row().classes("w-full items-center").style(
            f"padding:12px 16px; border-bottom:1px solid {C['border']}; "
            "background:#ffffff; gap:12px; width:100%;"
        ):
            # Boat icon placeholder
            ui.html('<div class="wells-skel" '
                    'style="width:18px; height:18px; border-radius:50%;"></div>')
            # Vessel name placeholder
            ui.html('<div class="wells-skel" '
                    'style="width:180px; height:14px;"></div>')
            ui.element("div").style("flex:1;")
            # Count text placeholder
            ui.html('<div class="wells-skel" '
                    'style="width:90px; height:11px;"></div>')

        # Panel: range toolbar + timelines (one taller block to suggest
        # the timeline area).
        with ui.element("div").style(
            f"background:#fafbfc; "
            f"border-bottom:1px solid {C['border']}; "
            "padding:14px 16px; width:100%;"
        ):
            # Range toolbar placeholder row
            with ui.row().classes("w-full items-center").style(
                "gap:8px; margin-bottom:14px;"
            ):
                ui.html('<div class="wells-skel" '
                        'style="width:160px; height:12px;"></div>')
                ui.element("div").style("flex:1;")
                # 3 pill placeholders + a year picker
                for _ in range(3):
                    ui.html('<div class="wells-skel" '
                            'style="width:54px; height:22px; border-radius:4px;"></div>')
                ui.html('<div class="wells-skel" '
                        'style="width:88px; height:22px; border-radius:4px;"></div>')

            # Timeline track placeholder (one bar to suggest the wells)
            ui.html('<div class="wells-skel dim" '
                    'style="width:100%; height:48px;"></div>')

        # 2 well-row placeholders. Real sections often have more, but
        # 2 is enough to suggest the rhythm without overcommitting
        # to a count we don't know.
        for i in range(2):
            with ui.element("div").style(
                f"padding:14px 16px; "
                f"border-bottom:{('1px solid ' + C['border']) if i == 0 else 'none'}; "
                "display:grid; grid-template-columns:1fr 200px; gap:16px;"
            ):
                with ui.element("div").style(
                    "display:flex; flex-direction:column; gap:10px;"
                ):
                    # Title + meta row
                    with ui.row().style("gap:8px; align-items:center;"):
                        ui.html('<div class="wells-skel" '
                                'style="width:140px; height:14px;"></div>')
                        ui.html('<div class="wells-skel" '
                                'style="width:80px; height:11px;"></div>')
                    # Sparkline rows
                    for _ in range(4):
                        ui.html('<div class="wells-skel dim" '
                                'style="width:100%; height:18px;"></div>')

                # Right column: coverage block
                with ui.element("div").style(
                    "display:flex; flex-direction:column; gap:8px;"
                ):
                    ui.html('<div class="wells-skel" '
                            'style="width:100%; height:14px;"></div>')
                    ui.html('<div class="wells-skel dim" '
                            'style="width:100%; height:90px; border-radius:6px;"></div>')
                    ui.html('<div class="wells-skel" '
                            'style="width:60%; height:11px;"></div>')