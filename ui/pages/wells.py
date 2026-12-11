"""
ui/pages/wells.py — Wells overview grouped by vessel.

Registers two routes:
  /wells              — list page (vessel sections, filter toolbar,
                        timelines, per-well rows).
  /wells/{well_id}    — detail page (delegates to well_detail_page).

The body of each page is rendered by components / page modules:
  * Filter toolbar:    ui.components.wells.filter_toolbar
  * Vessel sections:   ui.components.wells.vessel_section
  * Skeleton:          ui.components.wells.skeleton  (placeholder)
  * Detail page:       ui.pages.well_detail

This file is intentionally slim: route handling + the list page's
sticky toolbar wrapper + the skeleton-then-real-content swap.

Perceived performance
---------------------
On navigation to /wells, the page handler:
  1. Runs find_confirmed() (~1ms, cheap)
  2. Builds the sticky toolbar + filter cluster IMMEDIATELY
  3. Renders SKELETON sections (cheap, no per-vessel DB work)
  4. Returns. The browser shows the skeleton.
  5. A ui.timer fires ~50ms after mount → flips render_real=True →
     refreshes the results section → real vessel sections swap in.

Without the skeleton flow, steps 2-5 ran in step 2 (all on the
critical path), making the user wait for ~9 vessel sections worth
of DOM construction before seeing anything. With it, the user sees
shape + filters in under ~100ms and content fills in by ~400ms.
"""

from collections import defaultdict

from nicegui import ui

from ui.layout import page_layout
from ui.styles import C
from ui.components.shared.cards import card, empty_state
from repositories.well_repo import find_confirmed, find_by_id

from ui.components.wells.filter_toolbar import render_filter_toolbar
from ui.components.wells.vessel_section import render_vessel_sections
from ui.components.wells.skeleton import render_skeleton_sections
from ui.pages.well_detail import well_detail_page


def register(app):
    @ui.page("/wells")
    async def wells_list(state: str = "all"):
        # `state` query param lets the dashboard's pending-action CTAs
        # deep-link into a pre-filtered wells page. Accepted values:
        #   all, unpushed, synced_current, synced_new_data, conflict.
        # Anything unrecognized falls back to 'all' so a bad link
        # doesn't break the page.
        valid_states = {
            "all", "unpushed", "synced_current",
            "synced_new_data", "conflict",
        }
        initial_state = state if state in valid_states else "all"

        wells = find_confirmed()
        if not wells:
            with page_layout("Wells", active_nav="/wells"):
                with card():
                    empty_state("No confirmed wells yet.", "pin_drop")
            return

        # Group by vessel — we use a list of tuples so we preserve
        # insertion order (which is find_confirmed()'s sort order).
        by_vessel: dict[str, list[dict]] = defaultdict(list)
        for w in wells:
            by_vessel[w["vessel_name"]].append(w)

        # Page-level filter state. These are TRANSIENT — they reset
        # to defaults on every page load. The per-vessel time-range
        # filter is separately persisted in app.storage.user.
        #
        # We use a single dict so nested closures can mutate it (a
        # bare `nonlocal` would need a name per variable and gets
        # awkward with multiple inputs).
        filter_state: dict = {
            "search":  "",            # substring, case-insensitive
            "vessel":  "all",         # vessel name, or "all"
            "state":   initial_state, # sync state code, or "all"
                                      # (pre-seeded from ?state= query param)
        }

        # Page-render-phase flag. Starts False so the first render
        # paints skeletons (cheap, sub-100ms). A ui.timer flips it
        # to True ~50ms after mount and refreshes the section, which
        # then renders the real vessel sections.
        #
        # Reusing a single dict (rather than a bare bool) keeps the
        # closure mutation straightforward without needing nonlocal.
        render_phase = {"skeleton": True}

        # show_header=False — we render our own sticky page bar that
        # combines title + counts + filters in one row (designer's
        # UtilityBarA pattern). compact=True reduces page_layout's
        # outer padding from 100px → 60px so we have a comfortable
        # side gutter without going edge-to-edge.
        with page_layout(
            "Wells", active_nav="/wells",
            show_header=False, compact=True,
        ):
            # Cancel page_layout's top/bottom padding (we manage our
            # own vertical rhythm) but keep the 60px horizontal
            # padding for a comfortable side gutter. Negative top
            # margin pulls the sticky bar against the top of the
            # viewport; padding-top:0 on the wrapper avoids double
            # vertical padding.
            with ui.element("div").style(
                "margin-top:-20px; width:100%;"
            ):
                # Full-width sticky toolbar — extends edge-to-edge
                # via -60px horizontal margins (overcomes the
                # compact body padding of 20px 60px). The internal
                # 60px padding restores the gutter so the content
                # (title + counts + filters) aligns with the left
                # and right edges of the vessel cards below it.
                # Matches the detail-page toolbar's visual
                # treatment (no border-radius, just a bottom
                # border) so the two pages feel consistent.
                with ui.element("div").style(
                    f"position:sticky; top:0; z-index:10; "
                    f"background:#ffffff; "
                    f"border-bottom:1px solid {C['border']}; "
                    "width:calc(100% + 120px); "
                    "margin:0 -60px 18px -60px; "
                    "padding:12px 60px; "
                    "box-sizing:border-box;"
                ):
                    with ui.row().classes("w-full items-center").style(
                        "gap:14px; width:100%;"
                    ):
                        # Title + counts cluster (left)
                        with ui.row().style(
                            "align-items:baseline; gap:10px; flex-shrink:0;"
                        ):
                            ui.label("Wells").style(
                                f"font-size:18px; font-weight:700; "
                                f"color:{C['text']}; letter-spacing:-0.2px;"
                            )
                            ui.label(
                                f"{len(wells)} confirmed · "
                                f"{len(by_vessel)} vessels"
                            ).classes("tabnum").style(
                                f"font-size:12px; color:{C['text_muted']};"
                            )

                        # Spacer pushes filters to the right
                        ui.element("div").style("flex:1;")

                        # Filters (search, state pills, vessel dropdown)
                        render_filter_toolbar(
                            by_vessel,
                            filter_state,
                            on_change=lambda: results_section.refresh(),
                        )

                # Content area below — no extra padding (page_layout's
                # 60px gutter is enough; we add vertical padding via
                # the sticky bar's margin-bottom above).
                @ui.refreshable
                def results_section():
                    if render_phase["skeleton"]:
                        # Initial render — paint skeletons so the
                        # user has visual confirmation that the
                        # page is loading. Cheap (no per-vessel
                        # queries, no SVG, no Quasar components).
                        render_skeleton_sections(len(by_vessel))
                    else:
                        # Real content — the timer fired, swap in
                        # the actual vessel sections. This is what
                        # used to run synchronously at page-handler
                        # time.
                        render_vessel_sections(by_vessel, filter_state)
                results_section()

                def _swap_to_real():
                    """Promote skeleton → real content.

                    Called once, ~50ms after the page mounts. Sets
                    the phase flag and refreshes the section. The
                    skeleton DOM gets torn down and replaced with
                    the real vessel sections.

                    A 50ms delay (vs. 0ms) gives the browser one
                    paint cycle to actually render the skeleton
                    before we start the heavier real-content work.
                    If we used delay=0 the skeleton would never be
                    perceived -- it'd flash so briefly the user
                    sees only the slow real render."""
                    render_phase["skeleton"] = False
                    results_section.refresh()

                # Fire once, after a one-frame delay. ui.timer with
                # once=True is the canonical NiceGUI pattern for
                # "do this after the page has mounted in the
                # client." 0.05s = ~3 frames at 60fps; gives the
                # browser enough time to paint the skeleton.
                ui.timer(0.05, _swap_to_real, once=True)

    @ui.page("/wells/{well_id}")
    async def well_detail(well_id: int):
        well = find_by_id(well_id)
        # The wells page is the surface for CONFIRMED wells specifically.
        # Pending and rejected wells live on the vessel detail page in
        # the proposal queue — they don't have a coherent rendering here
        # (no coverage, no weather summary, no sync state, no push
        # actions). Without this guard the URL would render a partly-
        # working page, which is more confusing than no page at all.
        if not well or well.get("status") != "confirmed":
            with page_layout("Well not found", active_nav="/wells"):
                with card():
                    empty_state(
                        "This well isn't available on the wells page. "
                        "Pending and rejected wells live on their "
                        "vessel's review page.",
                        "search_off",
                    )
                    if well and well.get("vessel_id"):
                        # Helpful out: link to the vessel detail if we
                        # know which vessel this was on.
                        ui.link(
                            f"← Open {well.get('vessel_name') or 'vessel'}",
                            f"/vessels/{well['vessel_id']}",
                        ).style(
                            f"font-size:12px; color:{C['primary']}; "
                            "margin:12px 16px;"
                        )
            return
        well_detail_page(well)