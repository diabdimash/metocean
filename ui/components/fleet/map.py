"""
ui/components/fleet/map.py — Leaflet fleet map.

Custom chrome (title bar, legend, zoom controls) lives outside Leaflet.
Markers are circleMarkers colored by vessel status.

Public callbacks installed on state:
  state["_fleet_map_fly_to"]    = fn(lat, lon)
      Atomic setView call -- one Leaflet transition, lands at the
      target every time. The previous two-step set_center+set_zoom
      pattern race-conditioned: set_zoom would interrupt the pan
      mid-flight, leaving the map at whatever intermediate position
      the pan had reached.
  state["_fleet_map_highlight"] = fn(vessel_id)
      Re-binds the selected marker's tooltip as permanent so the
      label stays visible regardless of hover or zoom level. Un-pins
      the previously-highlighted marker (tracked in
      state["_map_last_highlighted"]) so sticky labels don't
      accumulate across multiple row clicks.

This module is wrapped in a @ui.refreshable by the page so the
markers dict and the fly_to/highlight closures rebuild when the
underlying data changes (e.g. after add-vessel). Without that, the
closures captured at first render keep pointing at stale data
forever -- newly-added vessels have no markers, deleted vessels
still do, and clicking a new vessel's row hits markers.get(vid)
→ None and silently no-ops.
"""

from nicegui import ui
from datetime import datetime, timezone
from ui.fleet_styles import STATUS_META


# Tooltip options used at every bind call. Centralized so
# "permanent vs transient" is a single field flip and the rest of
# the options can't drift between bind sites.
_TT_TRANSIENT = {
    "permanent": False,
    "direction": "right",
    "offset": [10, 0],
    "className": "fleet-marker-label",
}
_TT_PERSISTENT = {**_TT_TRANSIENT, "permanent": True}

# Zoom level at or above which the JS fallback opens every tooltip.
# Best-effort: depends on NiceGUI exposing the Leaflet map instance
# as el._leaflet_map on the container, which isn't guaranteed across
# versions. If undefined, the JS bails silently; highlight() still
# works because it re-binds tooltips directly via run_method.
_ZOOM_LABEL_THRESHOLD = 6


def fleet_map(state: dict, compact: bool = True):
    """Render the fleet map panel and install the fly_to / highlight
    callbacks on state."""
    vessels = state.get("data", [])
    with_pos = [v for v in vessels if v.get("last_lat") is not None]

    # Local id→vessel lookup so highlight() doesn't have to re-iterate
    # the vessels list on every call. Built from with_pos (the data
    # the markers were built from), so it stays in sync with the
    # marker set. If state["data"] later changes underneath us, the
    # page is responsible for calling map_inner.refresh() which
    # rebuilds this whole function with a fresh dict.
    vessels_by_id = {v["id"]: v for v in with_pos}

    with ui.element("div").classes("fleet-map-wrap"):
        # ─── Toolbar ─────────────────────────────────
        with ui.element("div").classes("fleet-map-toolbar"):
            ui.html(
                '<div class="fleet-map-title">'
                '<span class="material-icons-outlined">public</span>'
                'Fleet position</div>'
            )
            utc_now = datetime.now(timezone.utc).strftime("%H:%M")
            ui.html(
                f'<div class="fleet-map-meta">'
                f'{len(with_pos)} on map · live @ {utc_now} UTC</div>'
            )
            ui.element("div").style("flex:1;")
            zoom_in   = ui.html('<button class="btn-row-icon" title="Zoom in">'
                                '<span class="material-icons-outlined">add</span></button>')
            zoom_out  = ui.html('<button class="btn-row-icon" title="Zoom out">'
                                '<span class="material-icons-outlined">remove</span></button>')
            reset_btn = ui.html('<button class="btn-row-icon" title="Reset view">'
                                '<span class="material-icons-outlined">center_focus_weak</span></button>')

        # ─── Canvas ──────────────────────────────────
        canvas_cls = "fleet-map-canvas-wrap" + (" compact" if compact else "")
        with ui.element("div").classes(canvas_cls):
            if not with_pos:
                ui.html(
                    '<div style="display:flex;align-items:center;justify-content:center;'
                    'height:100%;flex-direction:column;gap:8px;color:var(--text-hint);">'
                    '<span class="material-icons-outlined" style="font-size:40px;'
                    'color:var(--border-strong)">map</span>'
                    '<div style="font-size:12px">No position data yet</div></div>'
                )
                # Install no-op callbacks so row clicks don't crash
                # when no vessel has a position yet.
                state["_fleet_map_fly_to"]    = lambda *a, **kw: None
                state["_fleet_map_highlight"] = lambda *a, **kw: None
                return

            lats = [v["last_lat"] for v in with_pos]
            lons = [v["last_lon"] for v in with_pos]
            center = (sum(lats) / len(lats), sum(lons) / len(lons))

            m = ui.leaflet(center=center, zoom=4).style(
                "width:100%; height:100%; border-radius:0;"
            )
            m.clear_layers()

            m.tile_layer(
                url_template="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                options={
                    "attribution": "© OpenStreetMap",
                    "subdomains": "abc",
                    "maxZoom": 19,
                },
            )

            # Build circle markers
            markers: dict[int, object] = {}
            for v in with_pos:
                meta = STATUS_META.get(v.get("status"), STATUS_META["offline"])
                is_sel = v["id"] == state.get("selected_id")
                mk = m.generic_layer(
                    name="circleMarker",
                    args=[
                        [v["last_lat"], v["last_lon"]],
                        {
                            "radius":      7 if is_sel else 5,
                            "color":       "#ffffff",
                            "weight":      1.5,
                            "fillColor":   meta["dot"],
                            "fillOpacity": 0.95,
                        },
                    ],
                )
                markers[v["id"]] = mk

            async def _bind_labels():
                await m.initialized()
                for v in with_pos:
                    mk = markers[v["id"]]
                    is_sel = v["id"] == state.get("selected_id")
                    opts = _TT_PERSISTENT if is_sel else _TT_TRANSIENT
                    mk.run_method("bindTooltip", v["name"], opts)

                if len(with_pos) > 1:
                    m.run_map_method(
                        "fitBounds",
                        [[min(lats) - 1, min(lons) - 1],
                         [max(lats) + 1, max(lons) + 1]],
                        {"padding": [30, 30]},
                    )

            ui.timer(0.1, _bind_labels, once=True)

            # Best-effort zoom-end handler -- opens all tooltips at
            # zoom >= threshold, closes transient ones below. Depends
            # on el._leaflet_map being set by NiceGUI. If it isn't,
            # bails silently; highlight() still works either way.
            ui.run_javascript(
                "setTimeout(function() {"
                "  document.querySelectorAll('.leaflet-container').forEach(function(el) {"
                "    if (el._moZoomLabelsBound) return;"
                "    var map = el._leaflet_map;"
                "    if (!map) return;"
                "    el._moZoomLabelsBound = true;"
                "    var apply = function() {"
                f"      var big = map.getZoom() >= {_ZOOM_LABEL_THRESHOLD};"
                "      map.eachLayer(function(l) {"
                "        var t = l.getTooltip && l.getTooltip();"
                "        if (!t) return;"
                "        if (big) { l.openTooltip(); }"
                "        else if (!t.options.permanent) { l.closeTooltip(); }"
                "      });"
                "    };"
                "    map.on('zoomend', apply);"
                "    apply();"
                "  });"
                "}, 350);"
            )

            # ─── Legend ──────────────────────────────
            legend_rows = "".join(
                f'<div class="fleet-map-legend-row">'
                f'<span class="fleet-map-legend-dot" style="background:{m2["dot"]}"></span>'
                f'<span>{m2["label"]}</span></div>'
                for s, m2 in STATUS_META.items()
            )
            ui.html(
                f'<div class="fleet-map-legend">'
                f'<div class="fleet-map-legend-title">STATUS</div>'
                f'{legend_rows}'
                f'</div>'
            )

            # Wire zoom controls
            zoom_in.on("click",  lambda _e=None: m.run_map_method("zoomIn"))
            zoom_out.on("click", lambda _e=None: m.run_map_method("zoomOut"))

            def _reset(_e=None):
                if len(with_pos) > 1:
                    m.run_map_method(
                        "fitBounds",
                        [[min(lats) - 1, min(lons) - 1],
                         [max(lats) + 1, max(lons) + 1]],
                        {"padding": [30, 30]},
                    )
                else:
                    # Atomic setView for the single-vessel case too,
                    # for the same reason fly_to uses it.
                    m.run_map_method("setView", list(center), 4)
            reset_btn.on("click", _reset)

            def fly_to(lat, lon):
                if lat is None or lon is None:
                    return
                # Single atomic setView. Two-step set_center+set_zoom
                # was racing: set_center starts a pan animation, then
                # set_zoom arrives mid-animation and the zoom snaps
                # around the pan's intermediate position rather than
                # the target. setView with both args lands at the
                # right place every time.
                m.run_map_method("setView", [lat, lon], 10)

            def highlight(vid):
                """Make the selected vessel's label stick; un-pin
                the previously-selected one.

                Re-binding the tooltip with permanent:True is what
                makes the label persist. openTooltip alone on a
                non-permanent tooltip is at the mercy of Leaflet's
                hover lifecycle -- it'll close on the next mouse
                move or map interaction. bindTooltip on an
                already-bound layer replaces the tooltip entirely,
                so this also clears any stale state from the
                initial bind."""
                mk = markers.get(vid)
                sel_v = vessels_by_id.get(vid)
                if not mk or not sel_v:
                    return

                # Un-pin previous selection. Tracked in state so it
                # survives across calls. The check `prev_vid != vid`
                # avoids a redundant rebind when the user re-clicks
                # the same row.
                prev_vid = state.get("_map_last_highlighted")
                if prev_vid is not None and prev_vid != vid:
                    prev_mk = markers.get(prev_vid)
                    prev_v  = vessels_by_id.get(prev_vid)
                    if prev_mk and prev_v:
                        prev_mk.run_method(
                            "bindTooltip", prev_v["name"], _TT_TRANSIENT,
                        )

                # Pin this marker.
                mk.run_method("bindTooltip", sel_v["name"], _TT_PERSISTENT)
                mk.run_method("openTooltip")
                state["_map_last_highlighted"] = vid

            state["_fleet_map_fly_to"]    = fly_to
            state["_fleet_map_highlight"] = highlight