"""
ui/pages/vessels.py — Fleet overview.

Orchestrates: KPI strip, toolbar, vessel list, fleet map, detail drawer.
All data comes from vessel_repo.find_all_for_fleet().

Ordering note: every refreshable must exist before it's called, and every
state callback must be installed before any refreshable that might rely
on it is called. Structure:
    1) declare all @ui.refreshable defs
    2) create drawer_refresh instance
    3) define reload_all / refresh_list_only callbacks
    4) stash everything into state
    5) finally, do the initial render

Refreshables (all three rebuild on reload_all, only top+list rebuild on
filter changes via refresh_list_only):
    top_refresh — KPI strip + toolbar
    list_inner  — vessel list rows + header
    map_inner   — entire fleet_map() body, INCLUDING the markers dict
                  and the fly_to/highlight closures. Without this
                  refresh, those closures stay bound to the original
                  data forever and add-vessel / remove-vessel silently
                  leave the map out of sync.
"""

from nicegui import app, ui

from ui.layout import page_layout
from ui.fleet_styles import inject_fleet_css, inject_screen_size_debug
from ui.components.shared.dialogs import open_add_vessel
from ui.components.fleet.kpi_strip import fleet_kpi_strip, compute_kpis
from ui.components.fleet.toolbar import fleet_toolbar
from ui.components.fleet.vessel_row import fleet_vessel_row, fleet_list_header
from ui.components.fleet.map import fleet_map
from ui.components.fleet.drawer import vessel_drawer_refreshable
from ui.styles import C
from repositories.vessel_repo import find_all_for_fleet


def register(app_):

    @ui.page("/vessels")
    async def vessels_page(filter: str = "all"):
        # `filter` query param lets the dashboard's "Confirm
        # detections" CTA deep-link to vessels with pending wells.
        # Accepted: all | live | offline | pending. Anything else
        # falls back to 'all'.
        valid_filters = {"all", "live", "offline", "pending"}
        initial_filter = filter if filter in valid_filters else "all"

        inject_fleet_css()
        # Debug pill -- shows current window size + responsive tier in
        # the bottom-right corner. Useful when verifying breakpoints
        # while resizing the browser. Append ?nodebug to the URL to
        # hide it without removing this call.
        inject_screen_size_debug()

        # Layout preference (split | list | map). Inlined here after
        # the tweaks_panel module was deleted -- read_prefs() used to
        # provide this but also returned density/accent which are no
        # longer used.
        try:
            saved_layout = app.storage.user.get("fleet_layout", "split")
        except Exception:
            saved_layout = "split"
        if saved_layout not in ("split", "list", "map"):
            saved_layout = "split"


        state = {
            "all":              find_all_for_fleet(),
            "data":             [],
            "q":                "",
            "filter":           initial_filter,
            "selected_id":      None,
            "drawer_vessel_id": None,
            "layout":           saved_layout,
        }

        def apply_filters():
            q = (state.get("q") or "").strip().lower()
            f = state.get("filter", "all")
            result = []
            for v in state["all"]:
                if q and not (
                    q in (v.get("name") or "").lower()
                    or q in (v.get("imo") or "").lower()
                    or q in (v.get("vessel_type") or "").lower()
                    or q in (v.get("mmsi") or "").lower()
                ):
                    continue
                if f == "all":
                    pass
                elif f == "pending":
                    if not v.get("pending_count"):
                        continue
                elif f == "offline":
                    if v.get("status") not in ("offline", "stale"):
                        continue
                else:
                    if v.get("status") != f:
                        continue
                result.append(v)
            state["data"] = result

        state["_persist"] = (
            lambda k, v: app.storage.user.__setitem__(f"fleet_{k}", v)
        )

        # Prime initial data before we start rendering
        apply_filters()
        state["counts"] = compute_kpis(state["all"])


        with page_layout(
            "Vessels", active_nav="/vessels",
            show_header=False, compact=True,
        ):
 
            # Slim white sticky header bar -- replaces the big default
            # title block from page_layout(show_header=True). Mirrors
            # the wells / vessel-detail pages so the three Vessels-area
            # screens share the same chrome look. Just "Vessels" +
            # count -- nothing else here; the existing KPI strip and
            # toolbar stay as separate blocks below.
            #
            # The negative top margin pulls the sticky bar flush against
            # the viewport top (cancels page_layout's top padding). The
            # bleed-margin trick (`width: calc(100% + 120px); margin:
            # 0 -60px`) extends the bar edge-to-edge past
            # page_layout's 60px compact gutter.
            with ui.element("div").style("margin-top:-20px; width:100%;"):
                with ui.element("div").style(
                    "position:sticky; top:0; z-index:10; "
                    "background:#ffffff; "
                    f"border-bottom:1px solid {C['border']}; "
                    "width:calc(100% + 120px); "
                    "margin:0 -60px 18px -60px; "
                    "padding:12px 60px; "
                    "box-sizing:border-box;"
                ):
                    with ui.row().style(
                        "align-items:baseline; gap:10px;"
                    ):
                        ui.label("Vessels").style(
                            f"font-size:18px; font-weight:700; "
                            f"color:{C['text']}; letter-spacing:-0.2px;"
                        )
                        # Vessel count -- recomputed on every render so
                        # it stays in sync if vessels are added/removed.
                        ui.label(
                            f"{len(state['all'])} vessels"
                        ).classes("tabnum").style(
                            f"font-size:12px; color:{C['text_muted']};"
                        )

            # ── 1) Declare all refreshables up-front (bodies won't run yet)
            @ui.refreshable
            def top_refresh():
                fleet_toolbar(
                    state,
                    on_add=lambda: open_add_vessel(
                        on_added=state["_reload_all"]
                    ),
                )

            # The previous content_refresh tore down and recreated
            # the entire grid on every layout switch, which prevented
            # the CSS grid-template-columns transition from running.
            # The replacement keeps both panes mounted at all times
            # and animates the resize via the [data-layout] attribute
            # selectors in fleet_styles.py. Only the LIST contents
            # need to re-render on filter changes, so list rendering
            # lives in its own @ui.refreshable.
            @ui.refreshable
            def list_inner():
                _render_list(state)

            # The map is refreshable so reload_all() can rebuild the
            # markers and the fly_to / highlight closures when the
            # vessel list changes (add/remove vessel). Otherwise the
            # closures would keep pointing at the old marker set.
            @ui.refreshable
            def map_inner():
                fleet_map(state, compact=True)

            drawer_refresh = vessel_drawer_refreshable(state)

            def reload_all():
                state["all"] = find_all_for_fleet()
                apply_filters()
                state["counts"] = compute_kpis(state["all"])
                # The map's markers dict will be rebuilt by
                # map_inner.refresh(). Drop tracking of the
                # previously-highlighted marker so highlight() in
                # the NEW closure doesn't try to unpin a marker that
                # no longer exists. (highlight() handles None
                # gracefully via markers.get(), but clearing the key
                # here is the cleaner contract.)
                state.pop("_map_last_highlighted", None)
                top_refresh.refresh()
                list_inner.refresh()
                map_inner.refresh()
                drawer_refresh.refresh()

            def refresh_list_only():
                apply_filters()
                state["counts"] = compute_kpis(state["all"])
                top_refresh.refresh()
                list_inner.refresh()

            def apply_layout():
                """Swap the data-layout attribute via JS.

                No Python-side DOM rebuild -- CSS handles the resize
                animation. The [data-layout="..."] selector in
                fleet_styles.py retargets the grid-template-columns
                based on the new value.
                """
                layout = state.get("layout", "split")
                ui.run_javascript(
                    "document.querySelectorAll('.fleet-content').forEach("
                    "el => el.dataset.layout = '" + layout + "');"
                )

            state["_reload_all"]     = reload_all
            state["_refresh"]        = refresh_list_only
            state["_relayout"]       = apply_layout
            state["_drawer_refresh"] = drawer_refresh.refresh

            # First render: top strip + the stable always-mounted
            # content grid. Order matters: the MAP is mounted BEFORE
            # the list so state["_fleet_map_fly_to"] is wired before
            # any row click handler can fire. The CSS uses
            # `order` to swap the visual order back to list-first
            # in split layout.
            top_refresh()

            content_root = ui.element("div").classes("fleet-content")
            content_root.props(f'data-layout="{state["layout"]}"')
            with content_root:
                # Map pane mounted first -- runs fleet_map() which
                # sets state["_fleet_map_fly_to"]. CSS `order` will
                # place it visually on the right in split layout.
                with ui.element("div").classes("fleet-map-pane"):
                    map_inner()
                with ui.element("div").classes("fleet-list-pane"):
                    list_inner()

            drawer_refresh()


def _render_list(state):
    """Render the vessel list (header + rows) inside the list pane."""
    data = state.get("data", [])
    if not data:
        with ui.element("div").classes("vessel-list"):
            ui.html(
                '<div class="fleet-list-empty">'
                '<span class="material-icons-outlined">directions_boat</span>'
                '<div>No vessels match your filters.</div></div>'
            )
        return

    with ui.element("div").classes("vessel-list"):
        fleet_list_header()

        def on_open(vid):
            state["drawer_vessel_id"] = vid
            if state.get("_drawer_refresh"):
                state["_drawer_refresh"]()

        def on_select_map(lat, lon, vid):
            # Order: fly + highlight FIRST, list refresh LAST.
            #
            # Reasoning: fly_to and highlight just queue messages
            # for the leaflet element (cheap, non-destructive). The
            # list refresh tears down and rebuilds the row DOM,
            # including the row whose click handler is currently
            # executing. Doing the destructive thing last means the
            # in-flight handler isn't operating on a DOM node
            # that's about to be removed. At 30 rows this is
            # invisible either way, but it's structurally the
            # cleaner ordering -- and the user sees the map start
            # moving immediately, which feels snappier than the old
            # "row blinks, then map moves."
            fly = state.get("_fleet_map_fly_to")
            if fly and lat is not None and lon is not None:
                fly(lat, lon)
            hi = state.get("_fleet_map_highlight")
            if hi:
                hi(vid)
            if state.get("_refresh"):
                state["_refresh"]()

        for v in data:
            fleet_vessel_row(v, state, on_open, on_select_map)