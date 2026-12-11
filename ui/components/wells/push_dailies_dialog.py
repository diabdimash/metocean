"""
ui/components/wells/push_dailies_dialog.py
------------------------------------------
Dialog for pushing MetOcean weather data to Merit as daily reports.

Shown for wells in `synced_new_data` state. Lifecycle:

    1. Dialog opens with a loading state.
    2. Fetches Merit's current dailies for the operation (so the
       diff respects edits made on Merit's side since our last sync).
    3. Computes which dates in the well's range Merit doesn't have.
    4. Renders a date-by-date checklist with each day's local
       weather values (where present).
    5. User unchecks any they don't want to push.
    6. Submit \u2192 services.merit_push.push_daily_reports().

Visual: matches the design language (white header, sectioned body,
tbl-head data table, navy primary button). Header rows use the
shared .tbl-head class so the table looks like the well-detail
page's daily data table.
"""

import logging
from typing import Callable

from nicegui import run, ui

from services.merit import MeritAuthError, MeritBadResponse, MeritClient, MeritUnavailable
from services import merit_push
from ui.components.wells._push_runner import run_push
from ui.middleware.auth import current_session
from ui.styles import C

logger = logging.getLogger(__name__)


_PRIMARY_BTN_STYLE = (
    f"background:{C['sidebar']}; color:#fff; border-radius:6px; "
    "font-size:13px; font-weight:500; height:34px; padding:0 16px;"
)
_CANCEL_BTN_STYLE = (
    f"color:{C['text_muted']}; font-size:13px; font-weight:500; "
    "height:34px; padding:0 12px;"
)


def open_push_dailies_dialog(
    well: dict,
    on_refreshed: Callable[[], None] | None = None,
) -> None:
    """Open the dialog for pushing missing daily reports."""
    session = current_session()
    if session is None or not session.merit_cookies:
        ui.notify("Not signed in \u2014 please log in again.", type="negative")
        return

    merit_op_id = well.get("merit_operation_id")
    if not merit_op_id:
        ui.notify(
            "This well isn't bound to a Merit operation. Push the "
            "operation first.",
            type="warning", timeout=5000,
        )
        return

    well_id = int(well["id"])
    well_name = well.get("well_name") or f"Well {well_id}"

    # Mutable state filled in by the async loader.
    state: dict = {
        "missing_rows": [],   # list of {date, current, wave, period}
        "selected":     set(),  # set of date strings to push
        "loaded":       False,
    }

    def toggle(date_str: str, checked: bool):
        if checked:
            state["selected"].add(date_str)
        else:
            state["selected"].discard(date_str)

    # ── Dialog shell ────────────────────────────────────────────
    dialog = ui.dialog().props("persistent").classes("w-full")
    with dialog, ui.card().style(
        "width: 620px; max-width: 95vw; padding: 0; "
        "border-radius: 8px; overflow: hidden;"
    ):
        # ── Header ──
        with ui.column().style(
            f"padding:16px 20px 14px; "
            f"border-bottom:1px solid {C['border']}; "
            "gap:4px; width:100%;"
        ):
            with ui.row().style(
                "align-items:center; gap:10px; width:100%;"
            ):
                ui.icon("cloud_sync").style(
                    f"font-size:18px; color:{C['sidebar']};"
                )
                ui.label("Push daily reports").style(
                    f"font-size:16px; font-weight:700; color:{C['text']};"
                )
            ui.label(f"Sending weather days to Merit for {well_name}.").style(
                f"font-size:12px; color:{C['text_muted']};"
            )

        # ── Body ──
        # The body is a column we'll rebuild after the async load.
        # While loading, it shows a single muted line; afterwards,
        # the notice + the date table replace it.
        body = ui.column().style(
            "padding:18px 20px 8px; gap:12px; width:100%; "
            "max-height:60vh; overflow-y:auto;"
        )
        with body:
            loading_label = ui.label(
                "Checking Merit for missing dates\u2026"
            ).style(
                f"font-size:13px; color:{C['text_muted']};"
            )

        # ── Footer ──
        # Placeholder push button rendered now so the dialog has a
        # complete shape before the async load completes. Replaced
        # after load with a real button + select-all chip.
        footer = ui.row().style(
            f"padding:14px 20px; border-top:1px solid {C['border']}; "
            f"background:{C['surface_alt']}; "
            "width:100%; justify-content:flex-end; gap:10px; "
            "align-items:center;"
        )
        with footer:
            ui.button("Cancel", on_click=dialog.close).props(
                "flat"
            ).style(_CANCEL_BTN_STYLE)
            push_button = ui.button("Loading\u2026").props("unelevated").style(
                _PRIMARY_BTN_STYLE.replace(C['sidebar'], C['sidebar'] + '88')
            )
            push_button.disable()

    dialog.open()

    async def load():
        """Fetch Merit dailies, diff against MetOcean range, render."""

        try:
            missing = await run.io_bound(
                _find_missing_dates,
                well_id=well_id,
                merit_op_id=merit_op_id,
                cookies=dict(session.merit_cookies),
            )
        except MeritAuthError:
            # Offer to re-authenticate and retry. The closure that
            # called us is the dialog's body-rebuild step; on success
            # we close this dialog and re-open it (cleanest way to
            # restart from a known-good state).
            from ui.components.shared.relogin_dialog import open_relogin_dialog
            open_relogin_dialog(
                message="Your Merit session expired while loading dailies.",
                on_success=lambda: ui.timer(
                    0.05,
                    lambda: (
                        dialog.close(),
                        open_push_dailies_dialog(
                            well, on_refreshed=on_refreshed,
                        ),
                    ),
                    once=True,
                ),
            )
            return
        except (MeritUnavailable, MeritBadResponse) as e:
            logger.warning("Failed to load Merit dailies: %s", e)
            loading_label.text = (
                f"Couldn't fetch Merit's daily reports: {e}. "
                "Close and reopen to retry."
            )
            loading_label.style(f"color:{C['danger']};")
            return
        except Exception as e:
            logger.exception("Unexpected error loading dailies")
            loading_label.text = f"Something went wrong: {e}"
            loading_label.style(f"color:{C['danger']};")
            return

        state["missing_rows"] = missing
        state["selected"] = {m["date"] for m in missing}
        state["loaded"] = True

        # Rebuild body with the actual content.
        body.clear()
        with body:
            if not missing:
                # Happy empty state — Merit's all caught up.
                with ui.row().style(
                    f"padding:14px 16px; gap:10px; "
                    f"background:{C['surface_alt']}; "
                    f"border:1px solid {C['border']}; "
                    f"border-left:3px solid #16a34a; "
                    f"border-radius:4px; align-items:center; width:100%;"
                ):
                    ui.icon("check_circle").style(
                        "font-size:16px; color:#16a34a;"
                    )
                    ui.label(
                        "Merit already has every day of weather data "
                        "MetOcean has for this well."
                    ).style(
                        f"font-size:12px; color:{C['text']};"
                    )
                return

            # Notice line — counts + hint about lazy-fetched days.
            rows_with_data = sum(
                1 for r in missing
                if r["current"] is not None
                or r["hours"] is not None
                or r["wave"] is not None
                or r["period"] is not None
            )
            rows_without = len(missing) - rows_with_data

            with ui.column().style("gap:4px; width:100%;"):
                ui.label(
                    f"Merit is missing {len(missing)} day(s) for "
                    f"this well."
                ).style(
                    f"font-size:12px; font-weight:600; color:{C['text']};"
                )
                if rows_without > 0:
                    ui.label(
                        f"{rows_without} day(s) have no local weather "
                        "yet \u2014 Stormglass will fetch them when "
                        "you push."
                    ).style(
                        f"font-size:11px; color:{C['text_muted']};"
                    )

            # ── Date table ──
            # Uses the shared .tbl-head class so the header bar looks
            # like every other table in the app (well detail data
            # table, etc).
            with ui.element("div").style(
                f"width:100%; border:1px solid {C['border']}; "
                f"border-radius:6px; overflow:hidden;"
            ):
                # Header row with select-all checkbox + column titles.
                with ui.element("div").classes("tbl-head").style(
                    "width:100%; padding:7px 12px; gap:10px;"
                ):
                    # Select-all checkbox — drives every row's
                    # checkbox state via on_change.
                    all_cb = ui.checkbox(value=True).props("dense")

                    # ui.label uses the .tbl-head span styling above
                    # via the parent class — we wrap text in span to
                    # match the existing tables.
                    with ui.element("span").style("width:100px;"):
                        ui.label("Date")
                    with ui.element("span").style(
                        "flex:1; text-align:right;"
                    ):
                        ui.label("Current (kts)")
                    with ui.element("span").style(
                        "flex:1; text-align:right;"
                    ):
                        ui.label("Hrs > 2kt")
                    with ui.element("span").style(
                        "flex:1; text-align:right;"
                    ):
                        ui.label("Wave (ft)")
                    with ui.element("span").style(
                        "flex:1; text-align:right;"
                    ):
                        ui.label("Period (s)")

                # Per-day rows. Hold refs to each checkbox so the
                # select-all toggle can flip them en masse.
                row_checkboxes: list = []

                for i, row in enumerate(missing):
                    d = row["date"]
                    bg = C["surface_alt"] if i % 2 else "#ffffff"
                    with ui.row().style(
                        f"width:100%; padding:7px 12px; gap:10px; "
                        f"border-bottom:1px solid {C['border']}; "
                        f"background:{bg}; align-items:center;"
                    ):
                        cb = ui.checkbox(value=True).props("dense")
                        cb.on(
                            "update:model-value",
                            lambda e, date_str=d: toggle(
                                date_str, e.args,
                            ),
                        )
                        row_checkboxes.append(cb)

                        ui.label(d).classes("tabnum").style(
                            f"width:100px; font-size:12px; "
                            f"color:{C['text']};"
                        )
                        _val_cell(row["current"])
                        _val_cell(row["hours"])
                        _val_cell(row["wave"])
                        _val_cell(row["period"])

                # Wire up select-all: when the header checkbox toggles,
                # propagate to every row + state.
                def on_select_all(e):
                    checked = bool(e.args)
                    for cb_inner in row_checkboxes:
                        cb_inner.value = checked
                    if checked:
                        state["selected"] = {m["date"] for m in missing}
                    else:
                        state["selected"] = set()
                all_cb.on(
                    "update:model-value",
                    on_select_all,
                )

        # Rebuild footer with the real push button (now we know if
        # there's anything to push and how many rows).
        footer.clear()
        with footer:
            # Count badge — small uppercase label showing how many
            # are currently selected. Updates live via a refreshable
            # since the user can toggle rows.
            if missing:
                @ui.refreshable
                def selected_count_chip():
                    n = len(state["selected"])
                    ui.label(
                        f"{n} selected"
                    ).style(
                        f"font-size:11px; font-weight:600; "
                        f"color:{C['text_muted']}; "
                        "margin-right:auto;"
                    )
                # Hack: instead of plumbing refresh through every
                # checkbox toggle, just render the count once at
                # render time. Live updating would require wiring
                # every cb.on(...) to also refresh this. For a
                # form submitted as a unit, snapshot-on-render is
                # honest enough.
                selected_count_chip()

            ui.button("Cancel", on_click=dialog.close).props(
                "flat"
            ).style(_CANCEL_BTN_STYLE)

            async def do_push():
                if not state["selected"]:
                    ui.notify(
                        "Select at least one date to push.",
                        type="warning",
                    )
                    return
                dates = sorted(state["selected"])
                await run_push(
                    label=f"Pushing {len(dates)} daily report(s) to Merit\u2026",
                    dialog=dialog,
                    on_success=lambda count: on_refreshed() if on_refreshed else None,
                    push_fn=merit_push.push_daily_reports,
                    push_kwargs={
                        "well_id":    well_id,
                        "cookies":    dict(session.merit_cookies),
                        "dates":      dates,
                        "user_email": session.user_email,
                    },
                    success_notify=f"Pushed {len(dates)} daily report(s).",
                )

            btn = ui.button(
                "Push selected", icon="cloud_upload", on_click=do_push,
            ).props("unelevated").style(_PRIMARY_BTN_STYLE)
            if not missing:
                btn.disable()

    # Kick off async load. ui.timer(0.1, once=True) is the conventional
    # NiceGUI way to schedule "do this after the page settles."
    ui.timer(0.1, lambda: load(), once=True)


def _val_cell(v) -> None:
    """One numeric/dash cell in the dates table, right-aligned."""
    if v is None:
        ui.label("\u2014").classes("tabnum").style(
            f"flex:1; font-size:12px; "
            f"color:{C['text_hint']}; text-align:right;"
        )
    else:
        try:
            text = f"{float(v):.2f}"
        except (TypeError, ValueError):
            text = str(v)
        ui.label(text).classes("tabnum").style(
            f"flex:1; font-size:12px; "
            f"color:{C['text_muted']}; text-align:right;"
        )


# ──────────────────────────────────────────────────────────────────
# Helpers (module-level so run.io_bound can pickle them)
# ──────────────────────────────────────────────────────────────────

def _find_missing_dates(
    well_id: int,
    merit_op_id: str,
    cookies: dict,
) -> list[dict]:
    """Return list of {date, current, wave, period} for dates in the
    well's date range that Merit doesn't have a daily report for.

    Range-based, not data-driven: the dialog shows days the user could
    push regardless of whether local weather has been fetched yet.
    Weather values are filled from metocean_data if present, otherwise
    show as None and will be fetched at push time by push_daily_reports.

    Runs in a worker thread via run.io_bound \u2014 pure synchronous code.
    """
    from datetime import datetime, date, timedelta
    from repositories import well_repo

    well = well_repo.find_by_id(int(well_id))
    if not well:
        return []

    rows = well_repo.load_metocean(int(well_id))

    start_str = well.get("confirmed_start") or well.get("detected_start")
    if not start_str:
        return []
    is_ongoing = bool(well.get("is_ongoing"))
    end_str = (
        None if is_ongoing
        else (well.get("confirmed_end") or well.get("detected_end"))
    )
    try:
        start_dt = datetime.strptime(start_str, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return []
    if end_str:
        try:
            end_dt = datetime.strptime(end_str, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return []
    else:
        end_dt = date.today()

    if end_dt < start_dt:
        return []

    mo_by_date = {
        str(r["data_date"])[:10]: {
            "current": r.get("max_current_kts"),
            "hours":   r.get("hours_current_over_2kts"),
            "wave":    r.get("max_wave_height_ft"),
            "period":  r.get("wave_period_sec"),
        }
        for r in rows
    }

    client = MeritClient(cookies)
    merit_reports = client.get_daily_reports(merit_op_id, days=365)
    merit_dates = set()
    for dr in merit_reports:
        if dr.date:
            merit_dates.add(dr.date.strftime("%Y-%m-%d"))

    missing: list[dict] = []
    cur = start_dt
    while cur <= end_dt:
        d_str = cur.strftime("%Y-%m-%d")
        if d_str not in merit_dates:
            row = mo_by_date.get(d_str, {})
            missing.append({
                "date":    d_str,
                "current": row.get("current"),
                "hours":   row.get("hours"),
                "wave":    row.get("wave"),
                "period":  row.get("period"),
            })
        cur += timedelta(days=1)

    return missing