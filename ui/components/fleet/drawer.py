"""
ui/components/vessel_drawer.py — Right-side slide-in vessel detail.

Rendered via @ui.refreshable. Shows when state["drawer_vessel_id"] is set.
"""

from nicegui import ui

from ui.fleet_styles import STATUS_META
from ui.components.fleet.vessel_row import sparkline_svg, format_relative
from repositories.well_repo import find_by_vessel, compute_duration
from services.vessel_service import toggle_monitoring
from services.analysis_service import fetch_positions as svc_fetch_positions
from services.well_detection import find_extensions
from core.config import get as cfg
from ui.middleware.auth import audit_action
from repositories import rig_link_repo
from ui.components.shared.rig_link_dialog import open_rig_link_dialog


def vessel_drawer_refreshable(state: dict):
    """
    Returns a refreshable function. Call it once inside the page and then
    call `.refresh()` whenever drawer_vessel_id / vessel data changes.
    """

    @ui.refreshable
    def render():
        vid = state.get("drawer_vessel_id")
        if not vid:
            return
        vessel = next((x for x in state.get("all", []) if x["id"] == vid), None)
        if not vessel:
            return
        _render_drawer(vessel, state)

    return render


def _render_drawer(v: dict, state: dict):
    meta = STATUS_META.get(v.get("status"), STATUS_META["offline"])
    accent = state.get("accent", "#2563eb")

    # Scrim
    scrim = ui.element("div").classes("vessel-drawer-scrim")
    scrim.on("click", lambda _e=None: _close(state))

    # Drawer
    with ui.element("div").classes("vessel-drawer"):
        # ── Header ─────────────────────────────────
        with ui.element("div").classes("vd-header"):
            with ui.element("div").classes("vd-title-block"):
                ui.html('<div class="vd-eyebrow">VESSEL</div>')
                ui.html(f'<div class="vd-title">{_esc(v["name"])}</div>')
                parts = []
                if v.get("vessel_type"): parts.append(_esc(v["vessel_type"]))
                parts.append(f"IMO {_esc(v['imo'])}")
                if v.get("flag"): parts.append(_esc(v["flag"]))
                ui.html(f'<div class="vd-sub">{" · ".join(parts)}</div>')
            close_btn = ui.html(
                '<button class="vd-close">'
                '<span class="material-icons-outlined">close</span></button>'
            )
            close_btn.on("click", lambda _e=None: _close(state))

        # ── Status bar ────────────────────────────
        with ui.element("div").classes("vd-statusbar"):
            ui.html(
                f'<div class="status-pill" style="background:{meta["bg"]}; color:{meta["fg"]}">'
                f'<span class="status-dot" style="background:{meta["dot"]}"></span>'
                f'{meta["label"]}</div>'
            )
            if v.get("current_well"):
                ui.html(
                    '<div class="vd-well">'
                    '<span class="material-icons-outlined">pin_drop</span>'
                    f'{_esc(v["current_well"])}</div>'
                )
            ui.element("div").style("flex:1;")
            ui.html('<div class="vd-live-label">LIVE</div>')
            _drawer_live_switch(v)

        # ── Stat tiles ────────────────────────────
        with ui.element("div").classes("vd-stats"):
            _stat_tile("Confirmed", v.get("confirmed_count", 0), "var(--success)")
            _stat_tile("Pending",   v.get("pending_count", 0),   "var(--warning)")
            _stat_tile("Positions", f"{v.get('position_count', 0):,}", "var(--text)")
            _stat_tile("Last seen", format_relative(v.get("mins_ago")), "var(--text)", value_size=15)

        # ── 30-day activity ───────────────────────
        with ui.element("div").classes("vd-section"):
            with ui.element("div").classes("vd-section-head"):
                ui.html('<div class="vd-section-title">30-day activity</div>')
                ui.html(
                    '<div style="display:flex;gap:10px;font-size:9.5px;'
                    'color:var(--text-muted);font-family:SF Mono,monospace;">'
                    f'<span><i style="display:inline-block;width:7px;height:7px;'
                    f'background:{accent};vertical-align:middle;margin-right:3px;"></i>at well</span>'
                    '<span><i style="display:inline-block;width:7px;height:7px;'
                    'background:#fbbf24;vertical-align:middle;margin-right:3px;"></i>idle</span>'
                    '<span><i style="display:inline-block;width:7px;height:7px;'
                    'background:#cbd5e1;vertical-align:middle;margin-right:3px;"></i>transit</span>'
                    '</div>'
                )
            with ui.element("div").classes("vd-spark-wrap"):
                ui.html(sparkline_svg(v.get("sparkline") or [],
                                      width=440, height=56, accent=accent))

        # ── Recent wells ─────────────────────────
        with ui.element("div").classes("vd-section"):
            with ui.element("div").classes("vd-section-head"):
                ui.html('<div class="vd-section-title">Recent wells</div>')
                link = ui.html(
                    f'<a href="#" style="color:{accent};font-size:11px;font-weight:500;">'
                    'Open full page →</a>'
                )
                link.on("click.prevent",
                        lambda _e=None, vid=v["id"]: ui.navigate.to(f"/vessels/{vid}"))
            # Filter out pending "wells" that are really extensions of
            # confirmed wells -- they get inserted into the wells table
            # with status='pending' but conceptually belong to the
            # parent confirmed well. Same filter pattern the
            # /vessels/{id} detail page applies. Without this the user
            # sees the same well twice (once as confirmed, once as a
            # phantom pending entry).
            wells = find_by_vessel(v["id"])
            try:
                radius_nm = float(cfg("detection_radius_nm") or 0.3)
                exts = find_extensions(v["id"], radius_nm)
                ext_pending_ids = {e["pending_id"] for e in exts}
                wells = [w for w in wells if w.get("id") not in ext_pending_ids]
            except Exception:
                # Best-effort filter -- if find_extensions blows up
                # for any reason, fall back to the unfiltered list
                # rather than hiding the section entirely.
                pass

            # Assign W1, W2... fallback indexes to wells without a name.
            # Indexed by display order (find_by_vessel sorts by start
            # date) so the numbering is stable across loads.
            for idx, w in enumerate(wells, start=1):
                if not (w.get("well_name") or "").strip():
                    w["_display_name"] = f"W{idx}"
                else:
                    w["_display_name"] = w["well_name"]

            if not wells:
                ui.html('<div class="vd-empty">No wells detected yet.</div>')
            else:
                with ui.element("div").classes("vd-wells-list"):
                    for w in wells[:6]:
                        _well_row(w)

        # ── Position ─────────────────────────────
        # Two-line card (from mockup):
        #   Row 1: lat / lon in larger monospace numbers
        #   Row 2: chips for Speed / Heading / Last fix -- only the
        #          chips with values render so vessels without AIS
        #          show just an empty-state message.
        with ui.element("div").classes("vd-section"):
            ui.html('<div class="vd-section-head">'
                    '<div class="vd-section-title">Position</div></div>')
            lat = v.get("last_lat")
            lon = v.get("last_lon")
            speed = v.get("last_speed")
            heading = v.get("last_heading") or v.get("last_course")

            if lat is None or lon is None:
                ui.html(
                    '<div class="vd-pos-card vd-pos-card--empty">'
                    '<span class="material-icons-outlined">location_off</span>'
                    '<span>No position data yet</span>'
                    '</div>'
                )
            else:
                mins_ago = v.get("mins_ago")
                rel = format_relative(mins_ago) if mins_ago is not None else None

                chips = []
                if speed is not None:
                    chips.append(
                        '<div class="vd-pos-chip">'
                        '<span class="vd-pos-chip-label">Speed</span>'
                        f'<span class="vd-pos-chip-value">{(speed or 0):.1f} <em>kts</em></span>'
                        '</div>'
                    )
                if heading is not None:
                    chips.append(
                        '<div class="vd-pos-chip">'
                        '<span class="vd-pos-chip-label">Heading</span>'
                        f'<span class="vd-pos-chip-value">{int(heading)}<em>°</em></span>'
                        '</div>'
                    )
                if rel:
                    chips.append(
                        '<div class="vd-pos-chip">'
                        '<span class="vd-pos-chip-label">Last fix</span>'
                        f'<span class="vd-pos-chip-value">{_esc(rel)}</span>'
                        '</div>'
                    )

                chips_html = "".join(chips)
                ui.html(
                    '<div class="vd-pos-card">'
                    '  <div class="vd-pos-card-coords">'
                    '    <span class="material-icons-outlined">place</span>'
                    f'    <span class="vd-pos-lat">{lat:.4f}°</span>'
                    '    <span class="vd-pos-sep">,</span>'
                    f'    <span class="vd-pos-lon">{lon:.4f}°</span>'
                    '  </div>'
                    f'  <div class="vd-pos-card-chips">{chips_html}</div>'
                    '</div>'
                )

        # ── Merit link status ────────────────────
        _render_merit_section(v, state)

        # ── Footer ────────────────────────────────
        with ui.element("div").classes("vd-footer"):
            fetch_btn = ui.html(
                '<button class="btn-ghost-fleet">'
                '<span class="material-icons-outlined">cloud_download</span>'
                'Fetch last 7d</button>'
            )
            fetch_btn.on("click", lambda _e=None, vid=v["id"]: _fetch_last_week(vid, state))

            ui.element("div").style("flex:1;")

            open_btn = ui.html(
                f'<button class="btn-fleet-primary" style="background:{accent}">'
                'Open full view'
                '<span class="material-icons-outlined">arrow_forward</span></button>'
            )
            open_btn.on("click", lambda _e=None, vid=v["id"]: ui.navigate.to(f"/vessels/{vid}"))


def _stat_tile(label, value, color, value_size=22):
    with ui.element("div").classes("vd-stat"):
        ui.html(f'<div class="vd-stat-label">{label}</div>')
        ui.html(
            f'<div class="vd-stat-value" style="color:{color};'
            f'font-size:{value_size}px">{value}</div>'
        )


def _well_row(w: dict):
    status = w.get("status", "pending")
    color = {
        "confirmed": "var(--success)",
        "pending":   "var(--warning)",
        "rejected":  "var(--danger)",
    }.get(status, "var(--text-hint)")
    start = w.get("confirmed_start") or w.get("detected_start") or ""
    is_ongoing = bool(w.get("is_ongoing"))
    # Use compute_duration so ongoing wells show "Nd so far" instead of
    # whatever stale value sits in duration_days (often NULL).
    days  = compute_duration(w) if (start and w) else (w.get("duration_days") or 0)
    conf  = w.get("confidence")
    # _display_name is set by the caller above when assigning
    # W1/W2... fallback indexes; falls back to well_name or a
    # final default if neither is set.
    name  = w.get("_display_name") or w.get("well_name") or "Unnamed well"

    meta_parts = [start[:10]]
    if days:
        meta_parts.append(f"{days}d so far" if is_ongoing else f"{days}d")
    if conf is not None: meta_parts.append(f"confidence {int(conf * 100)}%")

    with ui.element("div").classes("vd-well-item"):
        ui.html(f'<div class="vd-well-bar" style="background:{color}"></div>')
        with ui.element("div").classes("vd-well-main"):
            ui.html(f'<div class="vd-well-name">{_esc(name)}</div>')
            ui.html(f'<div class="vd-well-meta">{" · ".join(meta_parts)}</div>')
        ui.html(f'<div class="vd-well-badge {status}">{status}</div>')


def _drawer_live_switch(v: dict):
    checked = "checked" if v.get("live_monitoring") else ""
    el = ui.html(
        f'<label class="ios-switch">'
        f'<input type="checkbox" {checked} '
        f'onclick="event.stopPropagation()">'
        f'<span class="ios-track" style="pointer-events:none;">'
        f'<span class="ios-thumb"></span></span>'
        f'</label>'
    )

    def _toggle(_e=None):
        new_val = not bool(v.get("live_monitoring"))
        v["live_monitoring"] = 1 if new_val else 0
        toggle_monitoring(v["id"], new_val)
        audit_action(
            "vessel_toggle_monitoring",
            target_type="vessel",
            target_id=v.get("id"),
            details={"live_monitoring": bool(new_val)},
        )

    el.on("click.stop", _toggle)


def _close(state: dict):
    state["drawer_vessel_id"] = None
    if state.get("_drawer_refresh"):
        state["_drawer_refresh"]()


def _fetch_last_week(vid: int, state: dict):
    """Quick action: fetch the last 7 days of positions for this vessel."""
    from datetime import date, timedelta
    today = date.today()
    date_from = (today - timedelta(days=7)).isoformat()
    date_to = today.isoformat()
    ui.notify(f"Fetching {date_from} → {date_to}…", type="info")
    try:
        result = svc_fetch_positions(vid, date_from, date_to)
        if result.get("success"):
            ui.notify(
                f"Fetched {result.get('inserted', 0)} new position(s).",
                type="positive",
            )
            # trigger full page reload
            if state.get("_reload_all"):
                state["_reload_all"]()
        else:
            ui.notify(f"Fetch failed: {result.get('error', 'unknown')}", type="negative")
    except Exception as e:
        ui.notify(f"Fetch error: {e}", type="negative")


def _esc(s) -> str:
    if s is None: return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def _render_merit_section(v: dict, state: dict) -> None:
    """Show Merit link status for this vessel with a Link / Edit button.

    Three visual states depending on whether a rig_link row exists:
        Not linked:  "Not linked to Merit" + [Link to Merit] button
        Linked:      "Linked to <rig name> · <operator>" + [Edit link] button

    Clicking either button opens the rig_link_dialog. After any change,
    we trigger the page-level reload so the drawer re-renders with
    the new state.
    """
    link = rig_link_repo.find_by_vessel_id(int(v["id"]))

    with ui.element("div").classes("vd-section"):
        with ui.element("div").classes("vd-section-head"):
            ui.html('<div class="vd-section-title">Merit</div>')

        if link is None:
            # Not linked
            with ui.element("div").style(
                "display:flex; align-items:center; gap:10px; "
                "padding:4px 0; width:100%;"
            ):
                ui.html(
                    '<div style="flex:1; display:flex; align-items:center; '
                    'gap:8px; font-size:12px; color:var(--text-muted);">'
                    '<span class="material-icons-outlined" '
                    'style="font-size:16px; color:var(--text-hint);">'
                    'link_off</span>'
                    'Not linked to any Merit rig.'
                    '</div>'
                )
                link_btn = ui.html(
                    '<button class="btn-ghost-fleet">'
                    '<span class="material-icons-outlined">link</span>'
                    'Link to Merit</button>'
                )
                link_btn.on(
                    "click",
                    lambda _e=None, vv=v: open_rig_link_dialog(
                        vv,
                        on_changed=state.get("_reload_all"),
                    ),
                )
        else:
            # Linked — show summary
            with ui.element("div").style(
                "display:flex; align-items:center; gap:10px; "
                "padding:4px 0; width:100%;"
            ):
                with ui.element("div").style(
                    "flex:1; display:flex; flex-direction:column; gap:2px; "
                    "min-width:0;"
                ):
                    with ui.element("div").style(
                        "display:flex; align-items:center; gap:6px; "
                        "font-size:12px; color:var(--text); font-weight:500;"
                    ):
                        ui.html(
                            '<span class="material-icons-outlined" '
                            'style="font-size:16px; color:var(--success);">'
                            'link</span>'
                        )
                        ui.label(link.merit_rig_name).style(
                            "overflow:hidden; text-overflow:ellipsis; "
                            "white-space:nowrap;"
                        )
                    ui.label(
                        f"Operator: {link.default_operator_name or '—'}"
                    ).style(
                        "font-size:10px; color:var(--text-muted); "
                        "padding-left:22px;"
                    )
                edit_btn = ui.html(
                    '<button class="btn-ghost-fleet">'
                    '<span class="material-icons-outlined">edit</span>'
                    'Edit link</button>'
                )
                edit_btn.on(
                    "click",
                    lambda _e=None, vv=v: open_rig_link_dialog(
                        vv,
                        on_changed=state.get("_reload_all"),
                    ),
                )