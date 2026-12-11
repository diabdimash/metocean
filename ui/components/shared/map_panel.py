"""
ui/components/map_panel.py — Leaflet map rendering.
"""

from nicegui import ui
from ui.styles import C
from ui.components.shared.well_card import parse_meta
from ui.tokens import WELL_PALETTE
from repositories.well_repo import compute_duration


def _esc(s) -> str:
    if s is None: return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;"))


_DEFAULT_TILE_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
_CARTO_LIGHT_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"


def create_map(state, height, style_variant: str = "default"):
    """
    Args:
        state          — page state dict (must include 'positions', etc.)
        height         — css height for the container
        style_variant  — 'default' (OSM tiles, plain ring) or 'v3' (CARTO
                         light tiles, colored circle-with-label markers,
                         no wrapper border — caller provides the frame).
    """
    positions = state["positions"]
    if not positions:
        with ui.element("div").classes("w-full").style(
            f"background:{C['surface']}; border:1px solid {C['border']}; "
            f"border-radius:5px; height:{height}; width:100%; "
            "display:flex; align-items:center; justify-content:center;"
        ):
            ui.icon("cloud_off").style(f"font-size:24px; color:{C['border_strong']};")
            ui.label("No AIS positions in this range.").style(f"font-size:12px; color:{C['text_muted']};")
        return

    lats = [p["lat"] for p in positions]
    lons = [p["lon"] for p in positions]
    center = (sum(lats)/len(lats), sum(lons)/len(lons))
    state["_map_style"] = style_variant

    # v3 skips the wrapper styling (caller provides .vd3-map-wrap)
    if style_variant == "v3":
        wrap_style = f"position:relative; width:100%; height:{height};"
        map_style = "width:100%; height:100%;"
        tile_url = _CARTO_LIGHT_URL
        tile_opts = {
            "attribution": "© OpenStreetMap © CARTO",
            "subdomains": "abcd", "maxZoom": 19,
        }
    else:
        wrap_style = f"position:relative; width:100%; height:{height};"
        map_style = (
            f"width:100%; height:100%; "
            f"border-radius:5px; border:1px solid {C['border']};"
        )
        tile_url = _DEFAULT_TILE_URL
        tile_opts = {"attribution": "© OpenStreetMap"}

    with ui.element("div").classes("w-full").style(wrap_style):
        m = ui.leaflet(center=center, zoom=8).style(map_style)
        m.clear_layers()
        m.tile_layer(url_template=tile_url, options=tile_opts)
        state["map"] = m
        draw_track(state)
        draw_stationary(state)
        draw_wells(state)
        m.run_map_method("fitBounds", [
            [min(lats)-0.05, min(lons)-0.05],
            [max(lats)+0.05, max(lons)+0.05],
        ])

        # v3 caller renders its own legend + chrome chips via .vd3-map-*
        if style_variant != "v3":
            # Legend (bottom-left, content-width only)
            with ui.element("div").style(
                "position:absolute; bottom:8px; left:8px; z-index:999; "
                "display:inline-flex; align-items:center; gap:10px; "
                f"background:rgba(255,255,255,0.92); backdrop-filter:blur(6px); "
                f"border:1px solid {C['border']}; border-radius:5px; padding:5px 12px;"
            ):
                for col, lbl in [
                    (C["text_hint"], "Track"),
                    (C["info"], "Stationary"),
                    (C["danger"], "Cluster"),
                    ("#e59500", "Day"),
                ]:
                    with ui.row().style("align-items:center; gap:3px;"):
                        ui.element("span").style(
                            f"width:7px; height:7px; border-radius:50%; "
                            f"background:{col};"
                        )
                        ui.label(lbl).style(
                            f"font-size:10px; color:{C['text_muted']};"
                        )

            # Day info (bottom-right)
            day_lbl = ui.label("").style(
                "position:absolute; bottom:10px; right:12px; z-index:999; "
                f"font-size:11px; color:{C['text_hint']}; font-style:italic; "
                f"background:rgba(255,255,255,0.85); padding:3px 8px; "
                "border-radius:4px;"
            )
            state["_day_lbl"] = day_lbl


def draw_track(state):
    m, pos = state.get("map"), sorted(state["positions"], key=lambda p: p["position_utc"])
    if not m or len(pos) < 2: return
    coords = [[p["lat"], p["lon"]] for p in pos]
    if len(coords) > 2000:
        step = len(coords) // 2000 + 1
        coords = coords[::step]
    m.generic_layer(name="polyline", args=[coords, {
        "color": "#64748b", "weight": 2.5, "opacity": 0.6,
        "dashArray": "6,4",
    }])


def draw_stationary(state):
    m, spd = state.get("map"), state["speed_threshold"]
    if not m: return
    dots = [p for p in state["positions"] if (p.get("speed") or 0) <= spd]
    if len(dots) > 400:
        step = len(dots) // 400 + 1
        dots = dots[::step]
    for p in dots:
        m.generic_layer(name="circleMarker", args=[
            [p["lat"], p["lon"]],
            {"radius": 3, "color": C["info"], "fillColor": C["info"], "fillOpacity": 0.45, "weight": 0},
        ])


def draw_wells(state):
    m, wells = state.get("map"), state["wells"]
    if not m: return
    r_m = state["radius_nm"] * 1852
    v3 = state.get("_map_style") == "v3"
    all_wells = state.get("all_wells") or wells

    # Stable well numbering via the shared helper — same numbers the
    # ribbon and timeline use. global_idx maps well id -> stable number.
    # state["wells"] is already the visible set (matched extension
    # candidates filtered out upstream), so the map naturally shows no
    # markers for them; we just need their target wells numbered right.
    from ui.components.shared.well_numbering import number_wells
    _numbering = number_wells(all_wells, state.get("extensions", []))
    global_idx = {
        w.get("id"): _numbering.number_for(w.get("id"))
        for w in all_wells
        if _numbering.number_for(w.get("id")) is not None
    }

    new_layers = []
    v3_js_wells = []  # collected specs to install via run_javascript

    for local_idx, well in enumerate(wells, 1):
        idx = global_idx.get(well.get("id"), local_idx)
        col = WELL_PALETTE[(idx-1) % len(WELL_PALETTE)]
        meta = parse_meta(well.get("notes"))

        # Radius ring — identical for both variants, JSON-serializable so
        # generic_layer works fine.
        circle = m.generic_layer(name="circle", args=[
            [well["lat"], well["lon"]], r_m,
            {
                "color": col, "fillColor": col,
                "fillOpacity": 0.12 if v3 else 0.1,
                "weight": 1.5,
            },
        ])
        new_layers.append(circle)

        if v3:
            # v3 markers are installed via ui.run_javascript because
            # L.divIcon is a JS constructor that can't be expressed as
            # JSON — so it can't go through NiceGUI's generic_layer or
            # run_method. We collect the specs here and emit one JS
            # block after the loop that creates all the markers in a
            # named LayerGroup so they can be cleared on re-render.
            is_sel = state.get("selected_well_id") == well.get("id")
            name = _esc(well.get("well_name") or f"Well {idx}")
            is_ongoing = bool(well.get("is_ongoing"))
            if is_ongoing:
                end_str = "<i style=\"color:#16a34a;\">ongoing</i>"
                duration_label = f"{compute_duration(well)}d+"
            else:
                end_str = well.get("detected_end") or "—"
                duration_label = f"{compute_duration(well)}d"
            pct = int((well.get("confidence") or 0) * 100)
            tooltip_html = (
                f"<b style=\"color:{col};\">W{idx} · {name}</b><br>"
                f"<span style=\"color:#6b7280;font-size:11px;\">"
                f"{well.get('detected_start', '')} &rarr; {end_str}<br>"
                f"{duration_label} &middot; {pct}% confidence</span>"
            )
            v3_js_wells.append({
                "lat":       well["lat"],
                "lon":       well["lon"],
                "color":     col,
                "label":     f"W{idx}",
                "selected":  bool(is_sel),
                "well_id":   well.get("id"),
                "tooltip":   tooltip_html,
            })
        else:
            # Default: plain L.marker with popup + permanent W-label tooltip
            marker = m.marker(latlng=(well["lat"], well["lon"]))
            flags = meta.get("flags", [])
            flag_html = "".join(
                f"<div style='color:{fl.get('colour','#6b7280')};font-size:11px;'>"
                f"{fl['label']}</div>"
                for fl in flags[:3]
            )
            is_ongoing_pop = bool(well.get("is_ongoing"))
            if is_ongoing_pop:
                end_label_pop = "<i style=\"color:#16a34a;\">ongoing</i>"
                duration_pop = f"{compute_duration(well)}d+"
            else:
                end_label_pop = well.get("detected_end") or "—"
                duration_pop = f"{compute_duration(well)}d"
            marker.run_method(
                ":bindPopup",
                f"<div style='font-family:sans-serif;min-width:180px;'>"
                f"<b style='font-size:14px;color:{col};'>W{idx}</b>"
                f"<br><span style='color:#6b7280;font-size:11px;'>"
                f"{well['detected_start']} → {end_label_pop}<br>"
                f"{duration_pop} · {int((well.get('confidence') or 0)*100)}%</span>"
                f"<div style='margin-top:4px;'>{flag_html}</div>"
                f"<div style='margin-top:4px;font-weight:600;color:{col};'>"
                f"{well['status'].capitalize()}</div></div>",
            )
            marker.run_method(
                ":bindTooltip",
                f"W{idx}",
                {
                    "permanent": True,
                    "direction": "right",
                    "offset": [12, 0],
                    "className": "well-tooltip",
                },
            )
            new_layers.append(marker)

    state["well_layers"] = new_layers

    if v3 and v3_js_wells:
        _install_v3_markers(m, v3_js_wells)


def _install_v3_markers(leaflet_el, wells_spec: list):
    """Install divIcon well markers on the map via direct JS.

    We can't express L.divIcon in JSON, so we bypass NiceGUI's
    generic_layer and use ui.run_javascript with a small installer
    script that:
      1. Looks up the leaflet map via NiceGUI's `getElement(id)` helper
         (retries a few times in case the leaflet Vue component hasn't
         finished mounting yet).
      2. Maintains a named LayerGroup `map.__vd3WellLayerGroup` where
         all v3 well markers live — on each call we clear + re-add,
         so refreshes don't accumulate duplicates.
      3. For each well, creates a L.marker with a L.divIcon whose HTML
         is `<div class="well-marker-v3" ...>W1</div>` — the marker IS
         the colored disc + label in one element.
    """
    import json as _json
    payload = _json.dumps(wells_spec)
    ui.run_javascript(f"""
      (function() {{
        const specs = {payload};
        let tries = 0;
        function install() {{
          const el = getElement({leaflet_el.id});
          const map = el && (el.map || el.leafletMap
              || (el.$refs && el.$refs.map && el.$refs.map.map));
          if (!map || !window.L) {{
            if (++tries < 40) return setTimeout(install, 50);
            return;
          }}
          if (!map.__vd3WellLayerGroup) {{
            map.__vd3WellLayerGroup = L.layerGroup().addTo(map);
          }}
          map.__vd3WellLayerGroup.clearLayers();
          specs.forEach(w => {{
            const selCls = w.selected ? ' selected' : '';
            const icon = L.divIcon({{
              className: '',
              html: '<div class="well-marker-v3' + selCls + '" '
                  + 'style="background:' + w.color + '">' + w.label + '</div>',
              iconSize:  [24, 24],
              iconAnchor: [12, 12],
            }});
            const marker = L.marker([w.lat, w.lon], {{
              icon: icon,
              keyboard: false,
            }});
            marker.bindTooltip(w.tooltip, {{
              direction: 'top',
              offset: [0, -12],
              className: 'well-marker-hover',
            }});
            marker.on('click', () => {{
              if (typeof emitEvent === 'function') {{
                emitEvent('vd3_band_click', {{ well_id: w.well_id }});
              }}
            }});
            marker.addTo(map.__vd3WellLayerGroup);
          }});
        }}
        install();
      }})();
    """)


def select_day(state, day_str, day_positions):
    m = state.get("map")
    if not m: return
    for layer in state.get("day_layers", []):
        try: m.remove_layer(layer)
        except: pass
    if state["selected_day"] == day_str:
        state["selected_day"] = None; state["day_layers"] = []
        lbl = state.get("_day_lbl")
        if lbl: lbl.set_text("Select a day to zoom")
        return
    state["selected_day"] = day_str
    new_layers = []
    for p in day_positions:
        layer = m.generic_layer(name="circleMarker", args=[
            [p["lat"], p["lon"]],
            {"radius": 6, "color": "#e59500", "fillColor": "#e59500", "fillOpacity": 0.8, "weight": 1.5},
        ])
        new_layers.append(layer)
    state["day_layers"] = new_layers
    if day_positions:
        lats = [p["lat"] for p in day_positions]
        lons = [p["lon"] for p in day_positions]
        pad = 0.008
        m.run_map_method("fitBounds", [[min(lats)-pad,min(lons)-pad],[max(lats)+pad,max(lons)+pad]])
    n_s = sum(1 for p in day_positions if (p.get("speed") or 0) <= state["speed_threshold"])
    lbl = state.get("_day_lbl")
    if lbl: lbl.set_text(f"{day_str} · {len(day_positions)} pos · {n_s} stationary (click to deselect)")