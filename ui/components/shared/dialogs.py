"""
ui/components/dialogs.py — Shared dialog windows.
All business logic delegated to services. No direct SQL.
"""

from nicegui import ui, run
from ui.styles import C

BTN = (
    f"background:{C['sidebar']}; color:#fff; border-radius:6px; "
    "font-size:12px; font-weight:500; height:34px; padding:0 16px;"
)


def open_add_vessel(on_added=None):
    """Dialog to look up and add a vessel by IMO.
    on_added: optional callback after successful add (instead of page reload).
    """
    with ui.dialog() as d, ui.card().style(
        "padding:0; width:360px; border-radius:8px; overflow:hidden;"
    ):
        with ui.column().classes("w-full").style("padding:20px; gap:14px;"):
            ui.label("Add vessel").style(
                f"font-size:16px; font-weight:600; color:{C['text']};"
            )
            imo = ui.input(
                placeholder="Enter IMO number, e.g. 9709738"
            ).classes("w-full").props("dense outlined")
            msg = ui.label("").style(
                "font-size:12px; padding:4px 10px; border-radius:4px; "
                "min-height:0px; display:none;"
            )

            def show_msg(text, error=False):
                col = C["danger"] if error else C["text_muted"]
                bg = C["danger_bg"] if error else C["surface_alt"]
                msg.set_text(text)
                msg.style(
                    f"font-size:12px; padding:4px 10px; border-radius:4px; "
                    f"color:{col}; background:{bg}; display:block;"
                )

            with ui.row().style(
                "justify-content:flex-end; gap:8px; width:100%;"
            ):
                ui.button("Cancel", on_click=d.close).props(
                    "dense outline"
                ).style(
                    f"color:{C['sidebar']}; border-radius:6px; "
                    "font-size:12px; font-weight:500; height:34px; "
                    "padding:0 16px;"
                )

                async def do_add():
                    val = imo.value.strip()
                    if not val:
                        show_msg("Enter an IMO number.", error=True)
                        return
                    show_msg("Looking up vessel…")
                    from services.vessel_service import add_vessel
                    from ui.middleware.auth import audit_action
                    result = await run.io_bound(add_vessel, val)
                    if not result["success"]:
                        audit_action(
                            "vessel_add",
                            target_type="vessel",
                            target_id=val,  # IMO — no vessel id yet
                            success=False,
                            error_message=result.get("error"),
                        )
                        show_msg(result["error"], error=True)
                        return
                    new_vessel = result["vessel"]
                    audit_action(
                        "vessel_add",
                        target_type="vessel",
                        target_id=new_vessel.get("id"),
                        details={
                            "imo":  new_vessel.get("imo"),
                            "name": new_vessel.get("name"),
                            "mmsi": new_vessel.get("mmsi"),
                        },
                    )
                    d.close()
                    ui.notify(
                        f"Added {result['vessel']['name']}", type="positive"
                    )
                    if on_added:
                        on_added()

                ui.button("Add", on_click=do_add).props(
                    "dense unelevated"
                ).style(BTN)
    d.open()


def open_backdate(vessel_id: int, vessel_name: str):
    """Dialog to run a backdate analysis on a vessel."""
    from datetime import date, timedelta

    today = date.today()
    with ui.dialog() as d, ui.card().style(
        "padding:0; width:440px; border-radius:8px; overflow:hidden;"
    ):
        with ui.column().classes("w-full").style("padding:20px; gap:12px;"):
            ui.label("Run backdate analysis").style(
                f"font-size:16px; font-weight:600; color:{C['text']};"
            )
            ui.label(vessel_name).style(
                f"font-size:13px; color:{C['text_muted']};"
            )
            ui.label(
                "Fetch historical AIS positions and detect "
                "stationary drilling events."
            ).style(
                f"font-size:12px; color:{C['text_muted']}; line-height:1.5;"
            )
            with ui.row().classes("w-full").style("gap:10px;"):
                df = ui.input(
                    "From",
                    value=(today - timedelta(days=180)).strftime("%Y-%m-%d"),
                ).style("flex:1;").props("dense outlined")
                dt = ui.input(
                    "To", value=today.strftime("%Y-%m-%d"),
                ).style("flex:1;").props("dense outlined")
            prog = ui.column().style("gap:4px;")
            msg = ui.label("").style(
                f"font-size:12px; color:{C['text_muted']}; min-height:16px;"
            )
            with ui.row().style(
                "justify-content:flex-end; gap:8px; width:100%;"
            ):
                cb = ui.button("Cancel", on_click=d.close).props(
                    "dense outline"
                ).style(
                    f"color:{C['sidebar']}; border-radius:6px; "
                    "font-size:12px; font-weight:500; height:34px; "
                    "padding:0 16px;"
                )
                rb = ui.button(
                    "Start", icon="play_arrow"
                ).props("dense unelevated").style(BTN)

                async def submit():
                    f, t = df.value.strip(), dt.value.strip()
                    if not f or not t:
                        msg.set_text("Both dates required.")
                        return
                    rb.props("disable")
                    cb.props("disable")
                    with prog:
                        sp = ui.spinner(size="sm").style(
                            f"color:{C['primary']};"
                        )
                        pl = ui.label("Fetching positions…").style(
                            f"font-size:12px; color:{C['text_muted']};"
                        )

                    from services.analysis_service import run_backdate
                    result = await run.io_bound(
                        run_backdate, vessel_id, f, t
                    )
                    sp.delete()
                    pl.delete()

                    if result["success"]:
                        msg.set_text(
                            f"Done — {result['wells_found']} well(s)."
                        )
                        ui.notify(
                            f"{result['wells_found']} well(s)."
                            if result["wells_found"]
                            else "No new wells.",
                            type="positive",
                        )
                        jid = result["job_id"]
                        ui.timer(
                            1.5,
                            lambda: (
                                d.close(),
                                ui.navigate.to(f"/review/job/{jid}"),
                            ),
                            once=True,
                        )
                    else:
                        msg.set_text(f"Error: {result['error']}")
                        rb.props(remove="disable")
                        cb.props(remove="disable")

                rb.on("click", submit)
    d.open()


def open_position_map(name: str, lat: float, lon: float, timestamp: str):
    """Dialog showing a vessel's latest position on a Leaflet map."""
    with ui.dialog() as d, ui.card().style(
        "padding:0; width:600px; height:480px; "
        "border-radius:8px; overflow:hidden;"
    ):
        with ui.row().classes(
            "w-full items-center justify-between"
        ).style(
            f"padding:12px 16px; border-bottom:1px solid {C['border']}; "
            "width:100%;"
        ):
            with ui.column().style("gap:1px;"):
                ui.label(name).style(
                    f"font-size:14px; font-weight:600; color:{C['text']};"
                )
                t = (timestamp or "")[:16].replace("T", " ")
                ui.label(
                    f"{lat:.5f}, {lon:.5f}  ·  {t} UTC"
                ).classes("mono tabnum").style(
                    f"font-size:11px; color:{C['text_muted']};"
                )
            ui.button(icon="close", on_click=d.close).props(
                "flat dense round"
            ).style(f"color:{C['text_hint']};")

        m = ui.leaflet(center=(lat, lon), zoom=10).style(
            "width:100%; height:100%; flex:1;"
        )
        m.clear_layers()
        m.tile_layer(
            url_template="https://{s}.tile.openstreetmap.org/"
            "{z}/{x}/{y}.png",
            options={"attribution": "© OSM"},
        )
        m.marker(latlng=(lat, lon))
    d.open()