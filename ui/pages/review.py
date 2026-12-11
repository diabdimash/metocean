"""ui/pages/review.py — Analysis overview. Uses repos."""

from nicegui import ui
from ui.layout import page_layout
from ui.styles import C
from ui.components.shared.cards import card, empty_state
from ui.components.shared.stat_bar import stat_bar
from repositories.analysis_repo import load_overview

ROW_GRID = (
    "display:grid; "
    "grid-template-columns: 36px 1fr 100px 70px 140px 36px; "
    "align-items:center; gap:0; column-gap:12px;"
)
HDR = f"font-size:11px; font-weight:600; letter-spacing:0.3px; color:{C['text_hint']};"
INP = "width:160px;"
STATUS_MAP = {"complete": C["success"], "running": C["info"], "failed": C["danger"], "pending": C["warning"]}


def register(app):
    @ui.page("/review")
    async def review_overview():
        data = load_overview()
        tp = sum(v["pending_wells"] for v in data)
        tc = sum(v["confirmed_wells"] for v in data)
        tj = sum(len(v["jobs"]) for v in data)
        state = {"all": data, "filtered": list(data), "search": "", "status": "All", "date_from": "", "date_to": "", "sort": "newest"}

        with page_layout("Analysis"):
            stat_bar([
                {"icon": "error_outline", "value": tp, "label": "pending", "color": C["warning"] if tp else C["text_hint"]},
                {"icon": "check_circle", "value": tc, "label": "confirmed", "color": C["success"] if tc else C["text_hint"]},
                {"icon": "assessment", "value": tj, "label": "analyses", "color": C["primary"]},
                {"icon": "directions_boat", "value": len(data), "label": "vessels", "color": C["sidebar"]},
            ])

            # ── Search + filter toggle + sort ──────────────
            with ui.row().classes("w-full items-center").style(
                "width:100%; gap:10px;"
            ):
                search = ui.input(
                    placeholder="Search vessel…"
                ).style("width:260px;").props("dense outlined clearable")

                filter_toggle = ui.button(
                    "Filters", icon="tune"
                ).props("dense outline").style(
                    f"color:{C['text_muted']}; border-radius:6px; "
                    "font-size:12px; height:34px; padding:0 14px;"
                )

                ui.element("div").style("flex:1;")

                ui.label("Sort").style(
                    f"font-size:11px; color:{C['text_hint']};"
                )
                sort_sel = ui.select(
                    ["Newest", "Oldest", "Most wells"], value="Newest"
                ).props("dense outlined").style("width:130px;")

            # ── Collapsible filter panel ───────────────────
            filter_panel = ui.card().props("flat").classes("w-full")
            filter_panel.style(
                f"background:{C['surface']}; border:1px solid {C['border']}; "
                "border-radius:6px; padding:12px 16px; width:100%; display:none;"
            )
            with filter_panel:
                with ui.row().classes("w-full items-center").style(
                    "width:100%; gap:14px; flex-wrap:wrap;"
                ):
                    ui.label("Status").style(
                        f"font-size:11px; color:{C['text_hint']};"
                    )
                    status_sel = ui.select(
                        ["All", "Complete", "Running", "Failed"],
                        value="All",
                    ).props("dense outlined").style("width:130px;")

                    ui.label("From").style(
                        f"font-size:11px; color:{C['text_hint']};"
                    )
                    date_from_inp = ui.input(
                        placeholder="Start date"
                    ).props('dense outlined type="date"').style("width:150px;")

                    ui.label("To").style(
                        f"font-size:11px; color:{C['text_hint']};"
                    )
                    date_to_inp = ui.input(
                        placeholder="End date"
                    ).props('dense outlined type="date"').style("width:150px;")

                    ui.button(
                        "Clear", icon="clear",
                        on_click=lambda: _clear_filters(
                            state, status_sel, date_from_inp,
                            date_to_inp, apply_filters,
                        ),
                    ).props("dense flat").style(
                        f"color:{C['text_hint']}; font-size:12px; height:34px;"
                    )

            def toggle_panel():
                if filter_panel.style.get("display") == "none":
                    filter_panel.style(remove="display:none;")
                    filter_toggle.style(
                        f"color:{C['primary']}; border-color:{C['primary']}; "
                        "border-radius:6px; font-size:12px; height:34px; "
                        "padding:0 14px;"
                    )
                else:
                    filter_panel.style(add="display:none;")
                    filter_toggle.style(
                        f"color:{C['text_muted']}; border-radius:6px; "
                        "font-size:12px; height:34px; padding:0 14px;"
                    )
            filter_toggle.on("click", toggle_panel)

            # ── Wire up filters (read .value, not e.args) ──
            def apply_filters():
                _apply(state)
                vessel_cards.refresh()

            def on_search(e):
                state["search"] = e.args if isinstance(e.args, str) else ""
                apply_filters()

            search.on("update:model-value", on_search)
            sort_sel.on("update:model-value",
                        lambda: _upd(state, "sort", sort_sel.value.lower(), apply_filters))
            status_sel.on("update:model-value",
                          lambda: _upd(state, "status", status_sel.value or "All", apply_filters))
            date_from_inp.on("update:model-value",
                             lambda: _upd(state, "date_from", date_from_inp.value or "", apply_filters))
            date_to_inp.on("update:model-value",
                           lambda: _upd(state, "date_to", date_to_inp.value or "", apply_filters))

            @ui.refreshable
            def vessel_cards():
                fl = state["filtered"]
                if not fl:
                    with card(): empty_state("No analyses match filters." if state["search"] or state["status"] != "All" else "No analyses yet.", "assessment")
                    return
                for v in fl: _vessel_card(v)
            vessel_cards()


def _upd(state, key, val, cb): state[key] = val if val else ""; cb()
def _clear_filters(state, status, df, dt, cb):
    state.update({"status": "All", "date_from": "", "date_to": ""})
    status.set_value("All"); df.set_value(""); dt.set_value(""); cb()

def _apply(state):
    q = (state["search"] or "").strip().lower()
    st, df, dt = state["status"], state.get("date_from", ""), state.get("date_to", "")
    filtered = []
    for v in state["all"]:
        if q and q not in v["name"].lower() and q not in (v["imo"] or "").lower(): continue
        if st != "All":
            has = any(j["status"] == st.lower() for j in v["jobs"])
            if st == "Running" and v["live_monitoring"]: has = True
            if not has: continue
        if df or dt:
            if not any((not df or j["date_from"] >= df) and (not dt or j["date_to"] <= dt) for j in v["jobs"]): continue
        filtered.append(v)
    s = state["sort"]
    if s == "newest": filtered.sort(key=lambda v: max((j.get("created_utc") or "" for j in v["jobs"]), default=""), reverse=True)
    elif s == "oldest": filtered.sort(key=lambda v: min((j.get("created_utc") or "z" for j in v["jobs"]), default="z"))
    elif s == "most wells": filtered.sort(key=lambda v: v["pending_wells"] + v["confirmed_wells"], reverse=True)
    state["filtered"] = filtered


def _vessel_card(v):
    has = v["jobs"] or v["live_monitoring"]
    with ui.card().props("flat").classes("w-full").style(f"background:{C['surface']}; border:1px solid {C['border']}; border-radius:6px; padding:0; width:100%;"):
        with ui.row().classes("w-full items-center justify-between").style(f"padding:14px 16px; width:100%; {'border-bottom:1px solid ' + C['border'] + ';' if has else ''}"):
            with ui.row().style("align-items:center; gap:10px;"):
                with ui.element("div").style(f"width:36px; height:36px; border-radius:7px; background:{C['sidebar']}; flex-shrink:0; display:flex; align-items:center; justify-content:center;"):
                    ui.icon("directions_boat").style("font-size:18px; color:rgba(255,255,255,0.65);")
                with ui.column().style("gap:1px;"):
                    ui.label(v["name"]).style(f"font-size:14px; font-weight:600; color:{C['text']};")
                    ui.label(f"IMO {v['imo']}  ·  {v.get('vessel_type') or '—'}").classes("mono").style(f"font-size:11px; color:{C['text_hint']};")
            with ui.row().style("align-items:center; gap:6px;"):
                if v["live_monitoring"]:
                    with ui.element("span").style(f"display:inline-flex; align-items:center; gap:4px; padding:3px 10px; border-radius:4px; background:{C['success_bg']}; color:{C['success']}; font-size:11px; font-weight:600;"):
                        ui.element("span").style(f"width:6px; height:6px; border-radius:50%; background:{C['success']}; animation:pulse-dot 2s infinite;")
                        ui.label("Live")
                if v["pending_wells"]:
                    ui.label(f"{v['pending_wells']} pending").style(f"padding:3px 10px; border-radius:4px; font-size:11px; font-weight:600; background:{C['warning_bg']}; color:{C['warning']};")
                if v["confirmed_wells"]:
                    ui.label(f"{v['confirmed_wells']} confirmed").style(f"padding:3px 10px; border-radius:4px; font-size:11px; font-weight:600; background:{C['success_bg']}; color:{C['success']};")
        if has:
            with ui.element("div").classes("w-full").style(f"{ROW_GRID} padding:8px 16px; width:100%; background:{C['surface_alt']}; border-bottom:1px solid {C['border']};"):
                ui.element("div")
                for lbl in ["Analysis","Status","Wells","Completed",""]:
                    st = HDR + ("text-align:center;" if lbl in ("Status","Wells") else "")
                    ui.label(lbl).style(st) if lbl else ui.element("div")
        if v["live_monitoring"]:
            _row("wifi", C["success"], "Live monitoring", f"{v['earliest_position'] or '—'} → Today", "Live", C["success"], v["live_wells_count"], None, f"/review/live/{v['id']}")
        for j in v["jobs"]:
            sc = STATUS_MAP.get(j["status"], C["text_muted"])
            _row("history", C["primary"], "Backdate analysis", f"{j['date_from']}  →  {j['date_to']}", j["status"].capitalize(), sc, j["wells_found"] or 0, (j.get("completed_utc") or "")[:16].replace("T", " "), f"/review/job/{j['id']}")
        if not has:
            with ui.element("div").style("padding:12px 16px; width:100%;"): ui.label("No analyses — run one from Vessels page.").style(f"font-size:12px; color:{C['text_muted']};")


def _row(icon, ic, label, dates, status, sc, wells, completed, href):
    with ui.element("a").props(f'href="{href}"').classes("w-full").style(
        f"display:block; text-decoration:none; width:100%; border-bottom:1px solid {C['border']}; transition:background 0.12s; cursor:pointer;"
    ).on("mouseenter", js_handler=f"(e) => {{ e.currentTarget.style.background='{C['surface_alt']}'; }}"
    ).on("mouseleave", js_handler="(e) => { e.currentTarget.style.background='transparent'; }"):
        with ui.element("div").classes("w-full").style(f"{ROW_GRID} padding:12px 16px; width:100%;"):
            with ui.element("div").style(f"width:32px; height:32px; border-radius:6px; background:{ic}10; display:flex; align-items:center; justify-content:center;"):
                ui.icon(icon).style(f"font-size:16px; color:{ic};")
            with ui.column().style("gap:1px; min-width:0;"):
                ui.label(label).style(f"font-size:13px; font-weight:500; color:{C['text']};")
                ui.label(dates).classes("mono tabnum").style(f"font-size:11px; color:{C['text_hint']};")
            ui.label(status).style(f"font-size:11px; font-weight:600; text-align:center; padding:3px 10px; border-radius:4px; background:{sc}12; color:{sc}; justify-self:center;")
            wc = C["success"] if wells else C["text_hint"]
            ui.label(str(wells) if wells else "—").classes("tabnum").style(f"font-size:14px; font-weight:600; color:{wc}; text-align:center;")
            ui.label(completed).classes("mono tabnum").style(f"font-size:11px; color:{C['text_hint']};") if completed else ui.element("div")
            ui.icon("chevron_right").style(f"font-size:18px; color:{C['text_hint']}; justify-self:end;")