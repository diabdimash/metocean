"""
ui/pages/vessel_detail.py — Vessel timeline page.

Layout:
    Breadcrumb
    Compact header card
    2-row toolbar (Focus / Fetch)
    ┌ Wells list ┬ Map          ┐
    │            ├ Ribbon       ┤
    └            └              ┘

All interactive chrome uses raw HTML for pixel-accurate styling.
Python listens for emitted events via ui.on(...).
"""

import logging

from datetime import date, datetime, timedelta, timezone
from nicegui import ui, run

from core.config import get as cfg
from ui.layout import page_layout
from ui.fleet_styles import inject_fleet_css
from ui.vessel_detail_styles import inject_vd3_css
from ui.tokens import WELL_PALETTE
from ui.components.shared.cards import empty_state
from ui.components.shared.map_panel import create_map, select_day
from ui.components.vessel_detail.header import vd3_header
from ui.components.vessel_detail.toolbar import (
    vd3_toolbar, update_focus_feedback, set_fetch_feedback, sync_fetch_inputs,
)
from ui.components.vessel_detail.ribbon import vd3_ribbon, build_ribbon_data
from ui.components.vessel_detail.well_card import (
    well_card_v3, register_vd3_well_handlers,
)

from services.well_detection import find_extensions  # used as fallback only
from repositories.proposal_repo import (
    list_proposals_as_extensions,
    ignored_keys as _ignored_proposal_keys,
    sync_from_detection,
)
from services.analysis_service import fetch_positions, rerun_detection
from repositories.vessel_repo import (
    find_by_id, load_positions, position_date_range,
    get_detection_params, set_detection_params,
)
from repositories.well_repo import find_by_vessel

from ui.pages.vessel_detail_helpers import (
       latest_position_age_hours,
       focused_wells,
       short_iso,
   )

from ui.pages.vessel_detail_timeline import render_timeline_list
from ui.middleware.auth import audit_action


def _init_detection_params(vessel_id: int) -> dict:
    """Return a dict to spread into state with the resolved detection
    parameters for this vessel plus override-tracking fields.

    The resolver in vessel_repo gives us the effective values
    (per-vessel override → global default → hard-coded fallback) and
    a set of which keys are vessel-specific. We flatten that into
    state with the same field names the rest of the page already
    uses (state["speed_threshold"], etc.) plus two extras:
        param_overrides — set of keys with per-vessel overrides
        param_defaults  — dict of the global defaults (for reset UX)
    """
    p = get_detection_params(vessel_id)
    return {
        "speed_threshold":  p["speed_threshold"],
        "radius_nm":        p["radius_nm"],
        "min_days":         p["min_days"],
        "gap_days":         p["gap_days"],
        "param_overrides":  p["overrides"],
        "param_defaults":   p["defaults"],
    }


def _load_sync_status(vessel_id: int) -> dict:
    """Fetch this vessel's sync telemetry, returning an empty dict if
    nothing is recorded yet.

    Kept local-import to avoid coupling the page's module-level
    import block to the new repository if anyone slims this file
    later — the call site is one place.
    """
    from repositories.vessel_sync_repo import get as _get_sync_status
    return _get_sync_status(vessel_id) or {}


def register(app):
    @ui.page("/vessels/{vessel_id}")
    async def vessel_detail_v3(vessel_id: int):
        vessel = find_by_id(vessel_id)
        if not vessel:
            ui.navigate.to("/vessels")
            return

        inject_fleet_css()
        inject_vd3_css()

        pos_min, pos_max = position_date_range(vessel_id)
        today = date.today().strftime("%Y-%m-%d")
        range_from = pos_min or today
        range_to = pos_max or today

        all_wells = find_by_vessel(vessel_id)
        # Three complementary views of "extension" data:
        #
        # _live_exts_raw — what find_extensions sees on this load.
        #   Carries pending_id. Used as the full set for the
        #   visible_wells filter (so an ignored proposal's pending
        #   well is still hidden, doesn't reappear as a W5/W6 band).
        #
        # _live_exts — _live_exts_raw with ignored proposals filtered
        #   OUT. This is what well_numbering, ribbon overlays, and
        #   timeline badges consume. Ignored proposals shouldn't
        #   visually clutter the ribbon — the user dismissed them.
        #
        # proposals — the proposal-table records (active + ignored).
        #   Drives the well-card surfaces: active → inline panel,
        #   ignored → per-card bell.
        # Detection params resolved ONCE here (per-vessel override →
        # global → hard default) and reused both for find_extensions
        # below and for the state spread further down.
        # Use the same resolved radius as reload_all(), otherwise a
        # vessel with a radius override shows a different extension
        # set on first paint than after the first reload.
        _det_params = _init_detection_params(vessel_id)
        _live_exts_raw = find_extensions(
            vessel_id, float(_det_params["radius_nm"]),
        )
        # Keep the proposals table in step with what find_extensions
        # can see RIGHT NOW, so a pending well that just became an
        # extension (because the user confirmed its neighbour) gets an
        # actionable Accept/Ignore card immediately instead of only
        # after a manual detection rerun.
        #
        # prune=False is essential: this call is not authoritative
        # about the full evidence set the way a detection run is, so
        # it may only add/refresh — never delete. That protects
        # 'ignored' decisions from being wiped by a page refresh.
        try:
            sync_from_detection(
                vessel_id, _live_exts_raw, prune=False,
            )
        except Exception:
            # A proposals-table hiccup must never stop the page from
            # rendering; the cards just stay as they were.
            logging.getLogger(__name__).exception(
                "Proposal sync on page load failed for vessel %s",
                vessel_id,
            )
        _ignored_set = _ignored_proposal_keys(vessel_id)
        _live_exts = [
            e for e in _live_exts_raw
            if (e.get("confirmed_id"), e.get("direction"))
                not in _ignored_set
        ]
        # Identify pending wells whose ONLY remaining live extension
        # entries are ignored. These pending wells must be excluded
        # from the wells we hand to well_numbering — otherwise the
        # numbering helper sees them as standalone pending wells
        # (because their extension entries got filtered out of
        # _live_exts) and assigns them W5/W6/etc., which the ribbon +
        # timeline then render even though their cards are hidden.
        #
        # A pending well stays in all_wells_for_render iff at least
        # one of its live-extension entries is NOT ignored — i.e. it
        # is still genuine evidence for an active proposal.
        _pending_to_active_keys: dict = {}
        _pending_to_all_keys: dict = {}
        for _e in _live_exts_raw:
            _pid = _e.get("pending_id")
            _key = (_e.get("confirmed_id"), _e.get("direction"))
            _pending_to_all_keys.setdefault(_pid, set()).add(_key)
            if _key not in _ignored_set:
                _pending_to_active_keys.setdefault(_pid, set()).add(_key)
        _pending_ids_only_ignored = {
            _pid for _pid, _keys in _pending_to_all_keys.items()
            if _pid is not None and not _pending_to_active_keys.get(_pid)
        }
        all_wells_for_render = [
            w for w in all_wells
            if w.get("id") not in _pending_ids_only_ignored
        ]
        # visible_wells uses the FULL live set — even pending wells
        # that produced an ignored proposal should still hide. Otherwise
        # ignored proposals would unveil their pending wells as
        # standalone bands.
        ext_pending_ids = {e["pending_id"] for e in _live_exts_raw}
        visible_wells = [
            w for w in all_wells_for_render
            if w.get("id") not in ext_pending_ids
        ]
        proposals = list_proposals_as_extensions(vessel_id)

        state = {
            "vessel_id":        vessel_id,
            "vessel_name":      vessel["name"],
            "vessel":           vessel,
            "focus_from":       range_from,
            "focus_to":         range_to,
            "date_from":        range_from,
            "date_to":          range_to,
            "range_from":       range_from,
            "range_to":         range_to,
            "positions":        load_positions(
                                    vessel_id, range_from, range_to,
                                ),
            "all_wells":         all_wells_for_render,
            "wells":             visible_wells,
            # extensions carries pending_id — used by well_numbering,
            # ribbon overlays, timeline badges to classify which
            # pending wells are matched extensions vs standalone.
            "extensions":        _live_exts,
            # proposals carries proposal_id + status — used by the
            # per-card bell popovers (the user-facing interaction).
            "proposals":         proposals,
            "selected_day":     None,
            "selected_well_id": None,
            # Detection parameters — per-vessel override + global
            # default fallback (resolved by get_detection_params).
            # state["overrides"] is the set of param keys that are
            # vessel-specific (the rest follow the global). The
            # toolbar uses it to mark customised inputs.
            # Resolved once above (_det_params) so the radius used for
            # find_extensions on this same load is identical to the
            # one state carries into reload_all().
            **_det_params,
            "map":              None,
            "well_layers":      [],
            "day_layers":       [],
            # Ribbon + left-panel preferences
            "ribbon_range":     "all",    # "all" | "30d" | "60d" | "90d"
            "left_tab":         "wells",  # "wells" | "timeline"
            # Liveness indicator — refreshed on reload_all()
            "last_position_age_h":
                latest_position_age_hours(vessel_id),
            # Sync telemetry — read once at page load,
            # surfaced in the LIVE/STALE badge tooltip. Refreshed
            # alongside last_position_age_h on reload_all().
            "sync_status": _load_sync_status(vessel_id),
        }

        with page_layout(vessel["name"], active_nav="/vessels",
                         compact=True, show_header=False):

            # ─── Refreshable sections ───────────────────
            @ui.refreshable
            def header_panel():
                vd3_header(state)

            @ui.refreshable
            def wells_panel():
                _render_wells_panel(state)

            @ui.refreshable
            def map_panel():
                _render_map_panel(state)

            @ui.refreshable
            def ribbon_panel():
                data = build_ribbon_data(state)
                vd3_ribbon(state, data)

            # ─── Central reload ──────────────────────────
            def reload_all():
                """After fetch / rerun / focus-change — rebuild everything."""
                all_wells_db = find_by_vessel(vessel_id)
                # Same three-view split as on initial load:
                #   _live_raw      — full live extensions (for the
                #                    visible_wells filter so ignored
                #                    proposals' pending wells stay
                #                    hidden).
                #   state["extensions"] — _live_raw minus ignored
                #                    (for ribbon overlays / timeline
                #                    badges / well_numbering — the
                #                    user dismissed ignored ones so
                #                    they shouldn't clutter the bands).
                #   state["proposals"] — proposal-table records,
                #                    active+ignored, for the well-card
                #                    inline panels + per-card bell.
                _live_raw = find_extensions(vessel_id, state["radius_nm"])
                # Same non-destructive sync as on initial load — see
                # the comment there. Without this, confirming a well
                # turns its neighbour into an extension (hidden from
                # the Wells tab, drawn as an overlay on the timeline)
                # while the proposals table still knows nothing about
                # it, so no Accept/Ignore card appears until someone
                # reruns detection.
                try:
                    sync_from_detection(
                        vessel_id, _live_raw, prune=False,
                    )
                except Exception:
                    logging.getLogger(__name__).exception(
                        "Proposal sync on reload failed for vessel %s",
                        vessel_id,
                    )
                _ignored = _ignored_proposal_keys(vessel_id)
                state["extensions"] = [
                    e for e in _live_raw
                    if (e.get("confirmed_id"), e.get("direction"))
                        not in _ignored
                ]
                state["proposals"] = list_proposals_as_extensions(
                    vessel_id,
                )
                # Drop pending wells whose ONLY live extensions are
                # ignored — otherwise well_numbering renumbers them
                # W5/W6/... and the ribbon/timeline show those numbers
                # for wells whose cards are correctly hidden. See the
                # detailed comment at the initial-load site.
                _p2active: dict = {}
                _p2all: dict = {}
                for _e in _live_raw:
                    _pid = _e.get("pending_id")
                    _k = (_e.get("confirmed_id"), _e.get("direction"))
                    _p2all.setdefault(_pid, set()).add(_k)
                    if _k not in _ignored:
                        _p2active.setdefault(_pid, set()).add(_k)
                _pids_only_ignored = {
                    _pid for _pid, _ks in _p2all.items()
                    if _pid is not None and not _p2active.get(_pid)
                }
                state["all_wells"] = [
                    w for w in all_wells_db
                    if w.get("id") not in _pids_only_ignored
                ]
                ext_pending = {e["pending_id"] for e in _live_raw}
                focused = focused_wells(state)
                state["wells"] = [
                    w for w in focused if w.get("id") not in ext_pending
                ]
                state["positions"] = load_positions(
                    vessel_id, state["focus_from"], state["focus_to"],
                )
                state["map"] = None
                state["well_layers"] = []
                state["day_layers"] = []
                state["selected_day"] = None
                # Refresh liveness indicator too — after a Fetch, the
                # newest timestamp may have changed.
                state["last_position_age_h"] = (
                    latest_position_age_hours(vessel_id)
                )
                # Refresh sync telemetry too — after a manual Fetch
                # the success row in vessel_sync_status has been
                # updated, and we want the tooltip to reflect it.
                state["sync_status"] = _load_sync_status(vessel_id)

                header_panel.refresh()
                map_panel.refresh()
                wells_panel.refresh()
                ribbon_panel.refresh()

            state["_reload_all"] = reload_all
            state["_reload_wells"] = reload_all  # for well_card compat

            # ─── Toolbar event handlers ──────────────────
            def on_apply_focus(e):
                args = e.args or {}
                f = (args.get("from") or "").strip()
                t = (args.get("to") or "").strip()
                if not f or not t or f > t:
                    return
                state["focus_from"] = state["date_from"] = f
                state["focus_to"]   = state["date_to"]   = t
                update_focus_feedback(state)
                reload_all()

            def on_reset_focus(_e):
                state["focus_from"] = state["date_from"] = state["range_from"]
                state["focus_to"]   = state["date_to"]   = state["range_to"]
                update_focus_feedback(state)
                reload_all()

            def on_export_wells(_e):
                """Build an Excel of the in-focus wells and download.

                state["wells"] is the page's authoritative "what the
                user is looking at" list — focus-filtered, with
                extension-proposal pending wells removed. We export
                exactly that, ignoring any client payload: state is
                the single source of truth, so the file always
                matches the screen.
                """
                from services.well_export import (
                    build_wells_excel, build_filename,
                )
                wells = state.get("wells") or []
                if not wells:
                    ui.notify(
                        "Nothing to export — no wells in focus.",
                        type="warning",
                    )
                    return
                xlsx_bytes = build_wells_excel(
                    vessel=vessel,
                    wells=wells,
                    focus_from=state["focus_from"],
                    focus_to=state["focus_to"],
                )
                filename = build_filename(
                    vessel, state["focus_from"], state["focus_to"],
                )
                ui.download.content(
                    xlsx_bytes, filename,
                    media_type=(
                        "application/vnd.openxmlformats-"
                        "officedocument.spreadsheetml.sheet"
                    ),
                )
                ui.notify(
                    f"Exported {len(wells)} well"
                    f"{'s' if len(wells) != 1 else ''}.",
                    type="positive",
                )

            async def on_fetch(e):
                args = e.args or {}
                f = (args.get("from") or "").strip()
                t = (args.get("to") or "").strip()
                if not f or not t:
                    set_fetch_feedback(state, "Enter dates.",
                                       "var(--warning)")
                    return
                set_fetch_feedback(state, "Fetching positions…")

                result = await run.io_bound(fetch_positions, vessel_id, f, t)
                if not result["success"]:
                    set_fetch_feedback(
                        state,
                        f"Error: {result.get('error', '?')}",
                        "var(--danger)",
                    )
                    audit_action(
                        "vessel_fetch_positions",
                        target_type="vessel",
                        target_id=vessel_id,
                        success=False,
                        error_message=str(result.get("error", "?")),
                        details={"from": f, "to": t},
                    )
                    return

                audit_action(
                    "vessel_fetch_positions",
                    target_type="vessel",
                    target_id=vessel_id,
                    details={
                        "from": f, "to": t,
                        "inserted": result.get("inserted", 0),
                    },
                )
                
                set_fetch_feedback(
                    state,
                    f"{result['inserted']} new positions — detecting…",
                )

                pos_min, pos_max = position_date_range(vessel_id)
                if pos_min: state["range_from"] = pos_min
                if pos_max: state["range_to"]   = pos_max
                state["focus_from"] = state["date_from"] = min(
                    state["focus_from"], f,
                )
                state["focus_to"] = state["date_to"] = max(
                    state["focus_to"], t,
                )
                sync_fetch_inputs(state)

                det = await run.io_bound(
                    rerun_detection, vessel_id, f, t,
                    state["speed_threshold"], state["radius_nm"],
                    state["min_days"], state["gap_days"],
                )
                found = det["wells_found"]
                audit_action(
                    "detection_rerun",
                    target_type="vessel",
                    target_id=vessel_id,
                    details={
                        "from": f, "to": t,
                        "wells_found": found,
                        "trigger": "post_fetch",
                        # Detection parameters used for this run.
                        # Logged so an operator can see HOW a given
                        # rerun was configured, not just that one
                        # happened.
                        "speed_threshold": state["speed_threshold"],
                        "radius_nm":       state["radius_nm"],
                        "min_days":        state["min_days"],
                        "gap_days":        state["gap_days"],
                    },
                )
                set_fetch_feedback(
                    state,
                    f"Done — {found} well(s) found."
                    if found else "Done — no new wells.",
                    "var(--success)",
                )
                ui.notify(
                    f"{found} well(s) found." if found else "No new wells.",
                    type="positive",
                )
                update_focus_feedback(state)
                reload_all()

            async def on_rerun(_e):
                f, t = state["focus_from"], state["focus_to"]
                set_fetch_feedback(state, "Detecting…")
                det = await run.io_bound(
                    rerun_detection, vessel_id, f, t,
                    state["speed_threshold"], state["radius_nm"],
                    state["min_days"], state["gap_days"],
                )
                found = det["wells_found"]
                audit_action(
                    "detection_rerun",
                    target_type="vessel",
                    target_id=vessel_id,
                    details={
                        "from": f, "to": t,
                        "wells_found": found,
                        "trigger": "manual",
                        # See post_fetch audit above for rationale —
                        # capturing detection parameters as part of
                        # the rerun makes parameter changes auditable
                        # at the point they're applied, without
                        # generating a separate audit row for every
                        # field edit.
                        "speed_threshold": state["speed_threshold"],
                        "radius_nm":       state["radius_nm"],
                        "min_days":        state["min_days"],
                        "gap_days":        state["gap_days"],
                    },
                )
                set_fetch_feedback(
                    state,
                    f"Done — {found} well(s) found."
                    if found else "Done — no new wells.",
                    "var(--success)",
                )
                ui.notify(
                    f"{found} well(s) found." if found else "No new wells.",
                    type="positive",
                )
                reload_all()

            def _push_toolbar_param_update(refreshed: dict) -> None:
                """Push fresh param values to the toolbar inputs via JS.

                After a reset (or in principle after any server-side
                state change), the four input elements need to show
                the new values and refresh their customised-dot /
                reset-icon visibility. The toolbar's render is gated
                on initial page load, so a Python-side rebuild would
                require refreshing the whole header. Instead, we
                dispatch a small JS update that:
                    1) writes the new value to each input
                    2) re-runs the wireParamIndicators() function
                       (defined in toolbar.py) which walks the inputs
                       and shows/hides the customised dot + reset
                       icon based on current value vs default.
                A `window.__vd3_refresh_param_indicators` hook is
                installed by toolbar.py when the toolbar mounts.
                """
                speed   = refreshed["speed_threshold"]
                radius  = refreshed["radius_nm"]
                min_d   = refreshed["min_days"]
                gap_d   = refreshed["gap_days"]
                ui.run_javascript(f"""
                  (function() {{
                    const set = (id, v) => {{
                      const el = document.getElementById(id);
                      if (el) el.value = v;
                    }};
                    set("vt3-speed",  {speed});
                    set("vt3-radius", {radius});
                    set("vt3-min",    {min_d});
                    set("vt3-gap",    {gap_d});
                    if (typeof window.__vd3_refresh_param_indicators
                        === "function") {{
                      window.__vd3_refresh_param_indicators();
                    }}
                  }})();
                """)

            def on_params(e):
                """Persist per-vessel parameter overrides on edit.

                Each input emits `vd3_params` with the full set of
                current values. We compare against the cached values
                in `state`, persist only the changed ones to the DB,
                and emit one `vessel_parameter_change` audit row per
                changed param.

                The saved values affect future detection runs; the
                wells/timeline currently on screen reflect whatever
                params were used in the LAST rerun — the user needs
                to click Rerun detection to apply.
                """
                args = e.args or {}
                # Parse the incoming values. Bail on any parse error
                # to avoid persisting garbage.
                try:
                    new_vals = {
                        "speed_threshold": float(args.get("speed")),
                        "radius_nm":       float(args.get("radius")),
                        "min_days":        int(args.get("min_days")),
                        "gap_days":        int(args.get("gap_days")),
                    }
                except (TypeError, ValueError):
                    return

                # Diff against current state — only changed params
                # get persisted and audited. This matters because the
                # toolbar fires `vd3_params` on every input commit,
                # but a single field edit shouldn't audit all four.
                changes: dict = {}
                for key, new_val in new_vals.items():
                    old_val = state.get(key)
                    if old_val != new_val:
                        changes[key] = (old_val, new_val)
                if not changes:
                    return  # no-op edit (input touched but unchanged)

                # Persist the overrides for changed params only.
                set_detection_params(
                    vessel_id,
                    **{key: new_val for key, (_, new_val) in changes.items()},
                )

                # Refresh the override-tracking fields from the DB.
                # set_detection_params doesn't return — we re-read so
                # state stays consistent with the DB.
                refreshed = get_detection_params(vessel_id)
                for key in ("speed_threshold", "radius_nm",
                            "min_days", "gap_days"):
                    state[key] = refreshed[key]
                state["param_overrides"] = refreshed["overrides"]

                # One audit row per changed parameter.
                for key, (old_val, new_val) in changes.items():
                    audit_action(
                        "vessel_parameter_change",
                        target_type="vessel",
                        target_id=vessel_id,
                        details={
                            "param": key,
                            "old":   old_val,
                            "new":   new_val,
                        },
                    )

                set_fetch_feedback(
                    state,
                    "Click 'Rerun' to apply",
                    "var(--warning)",
                )

            def on_param_reset(e):
                """Reset one detection parameter to the global default.

                Fired by the small ↺ icon next to a customised input
                in the toolbar. Removes the per-vessel override
                (sets the DB column to NULL), updates state from the
                resolver (so the input picks up the global default),
                and audits the change with new=None.
                """
                args = e.args or {}
                param = args.get("param")
                if param not in (
                    "speed_threshold", "radius_nm",
                    "min_days", "gap_days",
                ):
                    return
                old_val = state.get(param)
                # Clear the override → the DB column goes NULL → the
                # resolver returns the global default on next read.
                set_detection_params(vessel_id, **{param: None})
                refreshed = get_detection_params(vessel_id)
                # Update all four (cheap; keeps state coherent).
                for key in ("speed_threshold", "radius_nm",
                            "min_days", "gap_days"):
                    state[key] = refreshed[key]
                state["param_overrides"] = refreshed["overrides"]

                # Audit as new=None to signal "reset to default" —
                # the audit formatter renders this as "reset to
                # default (X)" using the resolved global value.
                audit_action(
                    "vessel_parameter_change",
                    target_type="vessel",
                    target_id=vessel_id,
                    details={
                        "param": param,
                        "old":   old_val,
                        "new":   None,  # signals "reset to default"
                    },
                )

                set_fetch_feedback(
                    state,
                    "Reset-click 'Rerun' to apply",
                    "var(--warning)",
                )
                # Toolbar needs to re-render the input value + the
                # custom-indicator + reset icon for the reset param.
                # The toolbar is rebuilt via header_panel.refresh()
                # since it lives inside the header — but the toolbar
                # is its own block. Trigger a full reload of the
                # control bar via a small JS dispatch that updates
                # the input value in place — no Python refresh needed
                # because the rest of state is unchanged.
                _push_toolbar_param_update(refreshed)

            # ─── Ribbon event handlers ───────────────────
            def on_day_click(e):
                args = e.args or {}
                day_str = args.get("date")
                if not day_str:
                    return
                day_positions = [
                    p for p in state.get("positions", [])
                    if (p.get("position_utc") or "")[:10] == day_str
                ]
                m = state.get("map")
                if m and day_positions:
                    select_day(state, day_str, day_positions)
                else:
                    state["selected_day"] = day_str
                header_panel.refresh()
                ribbon_panel.refresh()

            def on_focus_change(e):
                args = e.args or {}
                f = args.get("from_date")
                t = args.get("to_date")
                if not f or not t or f > t:
                    return
                state["focus_from"] = state["date_from"] = f
                state["focus_to"]   = state["date_to"]   = t
                update_focus_feedback(state)
                reload_all()

            def on_band_click(e):
                args = e.args or {}
                try:
                    wid = int(args.get("well_id"))
                except (TypeError, ValueError):
                    return
                state["selected_well_id"] = wid
                w = next(
                    (x for x in state.get("all_wells", [])
                     if x.get("id") == wid),
                    None,
                )
                if w and state.get("map"):
                    try:
                        state["map"].run_map_method(
                            "flyTo", [w["lat"], w["lon"]], 11,
                        )
                    except Exception:
                        pass
                ribbon_panel.refresh()
                wells_panel.refresh()

            def on_range_change(e):
                """User clicked a 30d/60d/90d/All button in the ribbon."""
                args = e.args or {}
                new_range = args.get("range")
                if new_range not in ("all", "30d", "60d", "90d"):
                    return
                state["ribbon_range"] = new_range
                ribbon_panel.refresh()

            def on_left_tab(e):
                """User switched between Wells and Timeline tabs."""
                args = e.args or {}
                tab = args.get("tab")
                if tab not in ("wells", "timeline"):
                    return
                state["left_tab"] = tab
                wells_panel.refresh()

            # Register all events
            ui.on("vd3_apply_focus",   on_apply_focus)
            ui.on("vd3_reset_focus",   on_reset_focus)
            ui.on("vd3_export_wells",  on_export_wells)
            ui.on("vd3_fetch",         on_fetch)
            ui.on("vd3_rerun",         on_rerun)
            ui.on("vd3_params",        on_params)
            ui.on("vd3_param_reset",   on_param_reset)
            ui.on("vd3_day_click",     on_day_click)
            ui.on("vd3_focus_change",  on_focus_change)
            ui.on("vd3_band_click",    on_band_click)
            ui.on("vd3_range_change",  on_range_change)
            ui.on("vd3_left_tab",      on_left_tab)

            def focus_on_well(wid: int):
                """Tighten focus range to this well + fly map to it."""
                w = next(
                    (x for x in state.get("all_wells", [])
                     if x.get("id") == wid),
                    None,
                )
                if not w:
                    return
                # Set selected + tighten focus range
                state["selected_well_id"] = wid
                start = w.get("confirmed_start") or w["detected_start"]
                # Ongoing wells: focus range ends at "today", not the
                # stale detected_end.
                if w.get("is_ongoing"):
                    from datetime import date as _date
                    end = _date.today().strftime("%Y-%m-%d")
                else:
                    end = (
                        w.get("confirmed_end")
                        or w.get("detected_end")
                        or start
                    )
                state["focus_from"] = state["date_from"] = start
                state["focus_to"]   = state["date_to"]   = end
                update_focus_feedback(state)
                reload_all()
                # Fly map — map is fresh after reload, so defer slightly
                m = state.get("map")
                if m:
                    try:
                        m.run_map_method("flyTo", [w["lat"], w["lon"]], 11)
                    except Exception:
                        pass

            register_vd3_well_handlers(state, reload_all, focus_on_well)


            # ─── Render ──────────────────────────────────
            # Header is wrapped in a full-bleed container that
            # breaks out of page_layout's 60px gutter (same trick
            # the wells page uses for its sticky filter toolbar).
            with ui.element("div").classes("vd3-header-fullbleed"):
                header_panel()
            vd3_toolbar(state)

            with ui.element("div").classes("vd3-grid"):
                with ui.element("div").classes("vd3-left"):
                    wells_panel()
                with ui.element("div").classes("vd3-right"):
                    ribbon_panel()
                    map_panel()


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────

def _render_wells_panel(state: dict):
    """Left-panel dispatcher: tab switcher at top, then Wells or Timeline."""
    active_tab = state.get("left_tab", "wells")
    wells = state["wells"]
    all_wells = state.get("all_wells", [])
    n_conf = sum(1 for w in all_wells if w.get("status") == "confirmed")
    n_pend = sum(1 for w in all_wells if w.get("status") == "pending")

    with ui.element("div").classes("vd3-left-panel"):
        # ── Tab switcher ────────────────────────────
        def tab_cls(name: str) -> str:
            return "vd3-left-tab active" if active_tab == name else "vd3-left-tab"

        ui.html(f'''
          <div class="vd3-left-tabs">
            <button class="{tab_cls("wells")}" data-tab="wells">
              <span class="material-icons-outlined">place</span>Wells
            </button>
            <button class="{tab_cls("timeline")}" data-tab="timeline">
              <span class="material-icons-outlined">timeline</span>Timeline
            </button>
          </div>
        ''')
        # Wire tab buttons
        ui.run_javascript('''
          (function() {
            const tabs = document.querySelectorAll(".vd3-left-tab");
            tabs.forEach(t => {
              if (t.dataset.wired === "1") return;
              t.dataset.wired = "1";
              t.addEventListener("click", () =>
                emitEvent("vd3_left_tab", { tab: t.dataset.tab }));
            });
          })();
        ''')

        # ── Counts header (for Wells tab) ───────────
        if active_tab == "wells":
            ui.html(
                f'<div class="vd3-left-header">'
                f'<span class="vd3-left-title">Wells in focus'
                f'<span class="count-chip">{len(wells)}</span></span>'
                f'<div class="vd3-counts">'
                f'<span class="vd3-count confirmed">{n_conf} ✓</span>'
                f'<span class="vd3-count pending">{n_pend} ?</span>'
                f'</div></div>'
            )

        # ── Scrollable content ──────────────────────
        with ui.element("div").classes("vd3-left-scroll"):
            if active_tab == "wells":
                _render_wells_list(state)
            else:
                render_timeline_list(state)


def _render_wells_list(state: dict):
    """The Wells tab content — cards per well in focus."""
    wells = state["wells"]
    all_wells = state.get("all_wells", [])
    extensions = state.get("extensions", [])

    # Stable numbering via the shared helper — same numbers the ribbon,
    # timeline, and map use. A plain enumerate() over all_wells would let
    # a pending extension candidate shift the number of every well after
    # it. number_wells() pulls
    # matched extension candidates out before numbering, so they can't
    # shift anyone.
    from ui.components.shared.well_numbering import number_wells
    numbering = number_wells(all_wells, extensions)

    if not wells:
        empty_state(
            "No wells in this range."
            if state.get("positions") else "No positions.",
            "pin_drop",
        )
        return
    for w in wells:
        # number_for() returns the stable W-number for confirmed and
        # standalone-pending wells. Fall back to 1 only for the
        # defensive case of a well that isn't in the numbering at all
        # (shouldn't happen — state["wells"] is a subset of all_wells).
        idx = numbering.number_for(w.get("id")) or 1
        well_card_v3(w, idx, state)


def _render_map_panel(state: dict):
    with ui.element("div").classes("vd3-map-wrap"):
        create_map(state, "100%", style_variant="v3")

        # Chrome chips — always show; refresh_all re-renders the whole panel
        f_from = state.get("focus_from", "")
        f_to   = state.get("focus_to", "")
        sel    = state.get("selected_day")
        pts    = (
            sum(1 for p in state.get("positions", [])
                if (p.get("position_utc") or "")[:10] == sel)
            if sel else len(state.get("positions", []))
        )
        chips = (
            f'<span class="vd3-map-chip">'
            f'<span class="material-icons-outlined">date_range</span>'
            f'Focus: {short_iso(f_from)} → {short_iso(f_to)}</span>'
        )
        if sel:
            chips += (
                f'<span class="vd3-map-chip">'
                f'<span class="material-icons-outlined">today</span>'
                f'Day: {short_iso(sel)}</span>'
            )
        chips += (
            f'<span class="vd3-map-chip">'
            f'<span class="material-icons-outlined">scatter_plot</span>'
            f'{pts:,} pts</span>'
        )
        ui.html(f'<div class="vd3-map-chrome">{chips}</div>')

        ui.html(
            '<div class="vd3-map-legend-v3">'
            '<div class="title">LEGEND</div>'
            '<div class="row"><span class="swatch" '
            'style="background:#3b82f6;"></span>AIS position</div>'
            '<div class="row"><span class="swatch" '
            'style="background:#059669;border:2px solid #fff;"></span>'
            'Well candidate</div>'
            '</div>'
        )