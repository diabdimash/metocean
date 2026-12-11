"""
ui/components/fleet/vessel_row.py — Rich vessel row for the fleet list.

Renders one row and the sticky header. All click handlers are wired to
state callbacks so the page stays in charge of refreshing.

Row layout:
  marker · name+meta · status · activity · confirmed · pending ·
  [coords*] · [positions**] · monitoring · actions

  *Coords column visible only on screens ≥1800px.
  **Positions column visible only on screens ≥1800px.

Interaction model:
  - Clicking anywhere on the row body FLIES THE MAP to the vessel
    (and highlights the row). It does NOT open the drawer.
  - The split button on the right has two parts:
      * Left half (wide): "Open page" → navigates to /vessels/{id}
      * Right half (narrow): eye icon → opens the drawer
  - The well-name link in the status sub-line (when at-well) navigates
    to /wells/{id}; stopPropagation prevents the row click from also
    flying the map.

Each row carries a data-vessel-id attribute so JS can address it
deterministically -- used for reverting the monitoring switch on a
failed DB write, and available for future surgical operations that
don't want to round-trip through a full list refresh.

Column names use the Path C hybrid scheme: full words ("Confirmed",
"Pending"), "Activity 30d" with subtitle, "Monitoring" instead of
"Live" (the toggle controls scheduler tracking, not "is the vessel
live right now").

Coordinates column shows lat/lon and the calendar date only -- the
"X ago" duplicate from the previous design lived in the status
sub-line already, so it's gone from here.
"""

from nicegui import ui
from ui.fleet_styles import STATUS_META
from ui.components.fleet.helpers import esc as _esc
from services.vessel_service import toggle_monitoring
from ui.middleware.auth import audit_action


def sparkline_svg(data: list[int], width: int = 96, height: int = 26,
                  accent: str = "var(--accent)") -> str:
    """
    30-bar sparkline.
      0 → thin gray bar (transit / no data)
      1 → half-height amber bar (idle / slow)
      2 → full-height accent bar (at-well / stationary)
    """
    if not data:
        return f'<svg width="{width}" height="{height}"></svg>'
    n = len(data)
    bar_w = width / n
    colors = ["#cbd5e1", "#fbbf24", accent]
    bars = []
    for i, v in enumerate(data):
        if v == 0:
            h = 3
        elif v == 1:
            h = height * 0.45
        else:
            h = height
        bars.append(
            f'<rect x="{i * bar_w:.2f}" y="{height - h:.2f}" '
            f'width="{max(1, bar_w - 1):.2f}" height="{h:.2f}" '
            f'fill="{colors[v]}" rx="0.5"/>'
        )
    return (
        f'<svg width="{width}" height="{height}" '
        f'style="display:block">{"".join(bars)}</svg>'
    )


def format_relative(mins: int | None) -> str:
    if mins is None:
        return "—"
    if mins < 1: return "just now"
    if mins < 60: return f"{mins}m ago"
    if mins < 60 * 24: return f"{mins // 60}h ago"
    return f"{mins // (60 * 24)}d ago"


def fleet_list_header():
    """Render the sticky header row above the vessel list.

    IMPORTANT: every cell here is created with `ui.element("div")`
    (NOT `ui.html("<div>...</div>")`) so the column-marker class
    sits on the GRID CHILD div directly. With `ui.html()`, NiceGUI
    wraps the literal HTML in its own div -- that wrapper becomes
    the grid child, and any class on the inner div the responsive
    @media rules try to target is one level too deep. The result
    was: data cells hid correctly (their class was on the grid
    child) but header labels stayed visible because their class
    was buried inside a wrapper. Using ui.element() puts the class
    on the grid child where the CSS selectors expect it.
    """
    with ui.element("div").classes("vessel-row-v2 header"):
        ui.element("div")  # marker (no header text)
        with ui.element("div"):
            ui.html("Vessel")
        with ui.element("div"):
            ui.html("Status")
        # Activity header. Class .vr-spark-col matches the data row
        # so the @media rule at <1024px hides both together.
        with ui.element("div").classes("vr-spark-col"):
            ui.html("Activity <span class='hdr-sub'>30d</span>")
        with ui.element("div").style("text-align:center"):
            ui.html("Confirmed")
        with ui.element("div").style("text-align:center"):
            ui.html("Pending")
        # Coordinates header (visible only ≥1500px) -- class on the
        # grid child so the @media display:none actually hides this cell.
        with ui.element("div").classes("vr-coords-col"):
            ui.html("Last position")
        # Positions header (visible only ≥2200px)
        with ui.element("div").classes("vr-positions-col").style("text-align:center"):
            ui.html("Positions")
        with ui.element("div").style("text-align:center"):
            ui.html("Monitoring")
        ui.element("div")  # actions (no header text)


def fleet_vessel_row(v: dict, state: dict, on_open, on_select_map):
    """
    Render a single vessel row.

    on_open(vid)        — open the detail drawer (triggered only by
                          the eye icon in the split button)
    on_select_map(lat, lon, vid) — highlight + fly the map; this is
                          what a row click does now.
    """
    is_selected = state.get("selected_id") == v["id"]
    classes = "vessel-row-v2"
    if is_selected: classes += " selected"

    meta = STATUS_META.get(v.get("status"), STATUS_META["offline"])

    # data-vessel-id lets us address this specific row from JS for
    # surgical operations -- e.g. reverting the monitoring switch
    # when its DB write fails (see _live_switch below). Also useful
    # for tests that need to find a specific row deterministically.
    row = ui.element("div").classes(classes).props(f'data-vessel-id="{v["id"]}"')

    def _on_row_click(_):
        state["selected_id"] = v["id"]
        # Snapshot the position now so a later DB refresh that mutates
        # `v` in-place can't change what we fly to.
        lat = v.get("last_lat")
        lon = v.get("last_lon")
        on_select_map(lat, lon, v["id"])
        # Row click no longer opens the drawer -- the eye icon does.

    row.on("click", _on_row_click)

    with row:
        # Marker
        with ui.element("div").classes("vr-marker").style(
            f"background:{meta['dot']};"
        ):
            ui.html('<span class="material-icons-outlined">directions_boat</span>')

        # Name column
        with ui.element("div").classes("vr-name-col"):
            with ui.element("div").classes("vr-name-top"):
                ui.html(f'<span class="vr-name" title="{_esc(v["name"])}">{_esc(v["name"])}</span>')
                if v.get("flag"):
                    ui.html(f'<span class="vr-flag">{_esc(v["flag"])}</span>')
            # meta: type · IMO · MMSI
            # Build the meta HTML by concatenating each segment WITH
            # its preceding separator embedded inside the same span.
            # That way hiding the MMSI piece via CSS also hides its
            # leading "· " without leaving an orphaned separator.
            pieces = []
            if v.get("vessel_type"):
                pieces.append(f'<span class="vr-meta-type">{_esc(v["vessel_type"])}</span>')
            # IMO with leading separator if any prior segment exists.
            prefix = ' <span class="sep">·</span> ' if pieces else ''
            pieces.append(
                f'<span class="vr-meta-imo">{prefix}IMO {_esc(v["imo"])}</span>'
            )
            # MMSI with leading separator -- the whole span hides at
            # narrow widths via .vr-meta-mmsi.
            if v.get("mmsi"):
                pieces.append(
                    f'<span class="vr-meta-mmsi"> <span class="sep">·</span> '
                    f'MMSI {_esc(v["mmsi"])}</span>'
                )
            ui.html(f'<div class="vr-meta">{"".join(pieces)}</div>')

        # Status column
        with ui.element("div").classes("vr-status-col"):
            ui.html(
                f'<div class="status-pill" style="background:{meta["bg"]}; color:{meta["fg"]}">'
                f'<span class="status-dot" style="background:{meta["dot"]}"></span>'
                f'{meta["label"]}</div>'
            )
            # sub-line
            status = v.get("status")
            cw = v.get("current_well")
            cw_id = v.get("current_well_id")
            # Defensive numeric coercion: if last_speed/last_heading
            # ever come through as something other than a number,
            # the f-string format specs below would TypeError. float()
            # / int() with a fallback keeps the row from blowing up
            # on bad data.
            try:
                speed = float(v.get("last_speed") or 0)
            except (TypeError, ValueError):
                speed = 0.0
            try:
                course = int(v.get("last_heading") or v.get("last_course") or 0)
            except (TypeError, ValueError):
                course = 0
            if cw:
                # Well name becomes a link to /wells/{id} when we have
                # the id. stopPropagation prevents the row's click
                # handler from also flying the map on a vessel we're
                # about to leave.
                if cw_id:
                    well_html = (
                        f'<a class="vr-well-link" href="/wells/{cw_id}" '
                        f'onclick="event.stopPropagation()" '
                        f'title="{_esc(cw)}">{_esc(cw)}</a>'
                    )
                else:
                    well_html = f'<span title="{_esc(cw)}">{_esc(cw)}</span>'
                ui.html(
                    f'<div class="vr-well-line">'
                    '<span class="material-icons-outlined">pin_drop</span>'
                    f'{well_html}</div>'
                )
            elif status == "transit":
                ui.html(
                    f'<div class="vr-well-line">'
                    '<span class="material-icons-outlined">navigation</span>'
                    f'{speed:.1f} kts · {course}°</div>'
                )
            else:
                rel = format_relative(v.get("mins_ago"))
                ui.html(
                    f'<div class="vr-well-line muted">'
                    '<span class="material-icons-outlined">schedule</span>'
                    f'{rel}</div>'
                )

        # Sparkline (caption "30d" moved to the column header)
        with ui.element("div").classes("vr-spark-col"):
            ui.html(sparkline_svg(v.get("sparkline") or []))

        # Confirmed metric
        cc = "var(--success)" if v.get("confirmed_count") else "var(--text-hint)"
        ui.html(
            f'<div class="vr-metric">'
            f'<div class="vr-metric-value" style="color:{cc}">{v.get("confirmed_count", 0)}</div>'
            f'<div class="vr-metric-label">Confirmed</div></div>'
        )
        # Pending metric
        pc = "var(--warning)" if v.get("pending_count") else "var(--text-hint)"
        ui.html(
            f'<div class="vr-metric">'
            f'<div class="vr-metric-value" style="color:{pc}">{v.get("pending_count", 0)}</div>'
            f'<div class="vr-metric-label">Pending</div></div>'
        )

        # Coordinates column (hidden < 1800px via .vr-coords-col).
        # Shows just coords + date. The "X ago" text lives in the
        # status sub-line above.
        with ui.element("div").classes("vr-coords-col vr-pos-col"):
            lat, lon = v.get("last_lat"), v.get("last_lon")
            if lat is not None and lon is not None:
                ui.html(
                    f'<div class="vr-pos-coords">'
                    '<span class="material-icons-outlined" '
                    'style="font-size:12px">place</span>'
                    f'{lat:.3f}, {lon:.3f}</div>'
                )
                ts = (v.get("last_position_utc") or "")[:10]
                if ts:
                    ui.html(f'<div class="vr-pos-region">{_esc(ts)}</div>')
            else:
                ui.html(
                    '<div class="vr-pos-coords" '
                    'style="color:var(--text-hint)">—</div>'
                )

        # Positions metric (hidden < 1800px via .vr-positions-col)
        with ui.element("div").classes("vr-positions-col vr-positions-cell"):
            ui.html(
                f'<div class="vr-pos-count-value">'
                f'{v.get("position_count", 0):,}</div>'
                f'<div class="vr-pos-count-label">Positions</div>'
            )

        # Live switch (column header reads "Monitoring")
        with ui.element("div").classes("vr-live-col"):
            _live_switch(v, state)

        # Actions -- split button. Rendered as two <a> elements
        # inside a single rounded container (the .vr-split-btn).
        # Using <a> instead of <button> avoids Quasar's global
        # <button> styling that was making the button look broken
        # (extra padding, uppercase letter spacing, etc.).
        #
        # The first anchor uses a real href so the browser handles
        # navigation natively -- no JS routing roundtrip. The second
        # is a JS-only action (open drawer), so it has no href but
        # has role="button" + click handler.
        with ui.element("div").classes("vr-actions-col"):
            with ui.element("div").classes("vr-split-btn"):
                # Just "Open" text -- no trailing arrow icon. The
                # eye icon on the right half is the only icon in
                # this split button; less visual noise reads more
                # like one button than two stacked icons + text.
                open_link = ui.html(
                    f'<a class="vr-split-main" href="/vessels/{v["id"]}" '
                    'title="Open vessel page">'
                    '<span class="vr-split-text">Open</span>'
                    '</a>'
                )
                # Even though <a href=> handles navigation natively,
                # stop propagation so the row's click handler
                # (which flies the map) doesn't fire as the user
                # leaves the page.
                open_link.on(
                    "click.stop",
                    lambda _e=None: None,
                )
                ui.html('<span class="vr-split-divider"></span>')
                peek_link = ui.html(
                    '<a class="vr-split-side" role="button" tabindex="0" '
                    'title="Quick view" aria-label="Quick view">'
                    '<span class="material-icons-outlined">visibility</span>'
                    '</a>'
                )
                peek_link.on(
                    "click.stop",
                    lambda _e=None, vid=v["id"]: on_open(vid),
                )


def _live_switch(v: dict, state: dict):
    """Custom iOS-style switch that mutates live_monitoring.

    Visual update is optimistic and happens natively: clicking the
    label toggles the inner checkbox via the browser, and CSS
    :checked styles the track + thumb accordingly. The Python
    handler then writes to the DB. If the write fails, we notify
    the user and revert the checkbox via a small JS call -- without
    that revert, a failed write would leave the UI lying about
    what's persisted until the next reload_all().

    The revert relies on data-vessel-id on the row so multiple
    rows can fail in parallel without addressing the wrong switch.
    """
    checked = "checked" if v.get("live_monitoring") else ""
    html = (
        f'<label class="ios-switch">'
        f'<input type="checkbox" {checked} '
        f'onclick="event.stopPropagation()">'
        f'<span class="ios-track" style="pointer-events:none;">'
        f'<span class="ios-thumb"></span></span>'
        f'</label>'
    )
    el = ui.html(html)

    def _on_change(e):
        old_val = bool(v.get("live_monitoring"))
        new_val = not old_val
        try:
            toggle_monitoring(v["id"], new_val)
        except Exception as exc:
            # Revert the optimistic checkbox toggle. The native
            # label-click behavior already flipped the checkbox in
            # the DOM, so we have to put it back manually.
            selector = f'[data-vessel-id="{v["id"]}"] .ios-switch input'
            old_js = "true" if old_val else "false"
            ui.run_javascript(
                f"const el = document.querySelector('{selector}');"
                f"if (el) el.checked = {old_js};"
            )
            ui.notify(
                f"Couldn't update monitoring: {exc}",
                type="negative",
                position="bottom-right",
            )
            return

        # DB write succeeded -- mirror to local state and audit.
        # Order matters: state mutation only AFTER the DB confirms,
        # so a failed write doesn't leave v lying about persisted
        # state.
        v["live_monitoring"] = 1 if new_val else 0
        audit_action(
            "vessel_toggle_monitoring",
            target_type="vessel",
            target_id=v.get("id"),
            details={"live_monitoring": bool(new_val)},
        )

    el.on("click.stop", _on_change)