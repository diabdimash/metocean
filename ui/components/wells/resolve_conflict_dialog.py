"""
ui/components/wells/resolve_conflict_dialog.py
----------------------------------------------
Dialog for resolving a date conflict between MetOcean and Merit.

Shown for wells in `conflict` state. The conflict was already
classified by the Merit refresh button \u2014 we read it from the
cached sync state, don't re-fetch.

Two resolution paths, both with clear visual hierarchy:

  * Accept Merit's dates  \u2014 local-only update, safe, recommended
                            (top panel, green accent, primary action)
  * Push MetOcean's dates \u2014 destructive on Merit's side, requires
                            second confirmation (bottom panel, red
                            accent, secondary action)

Visual: matches the app's design language (white header + subtitle,
sectioned body, navy primary button for the safe path, danger-
colored button for the destructive path, second confirmation dialog
reused for the destructive action).
"""

import logging
from typing import Callable

from nicegui import ui

from services import merit_push, merit_sync
from ui.components.wells._push_runner import run_push
from ui.middleware.auth import current_session
from ui.styles import C

logger = logging.getLogger(__name__)


# Match the design tokens used in the other push dialogs.
_PRIMARY_BTN_STYLE = (
    f"background:{C['sidebar']}; color:#fff; border-radius:6px; "
    "font-size:13px; font-weight:500; height:34px; padding:0 16px;"
)
_SUCCESS_BTN_STYLE = (
    f"background:{C['success']}; color:#fff; border-radius:6px; "
    "font-size:13px; font-weight:500; height:34px; padding:0 16px;"
)
_DANGER_BTN_STYLE = (
    f"background:{C['danger']}; color:#fff; border-radius:6px; "
    "font-size:13px; font-weight:500; height:34px; padding:0 16px;"
)
_CANCEL_BTN_STYLE = (
    f"color:{C['text_muted']}; font-size:13px; font-weight:500; "
    "height:34px; padding:0 12px;"
)


def open_resolve_conflict_dialog(
    well: dict,
    on_refreshed: Callable[[], None] | None = None,
) -> None:
    """Open the conflict resolution dialog for a well."""
    session = current_session()
    if session is None or not session.merit_cookies:
        ui.notify("Not signed in \u2014 please log in again.", type="negative")
        return

    well_id = int(well["id"])
    well_name = well.get("well_name") or f"Well {well_id}"
    vessel_id = int(well.get("vessel_id"))

    # Get the conflict detail from the cached sync state. We don't
    # re-fetch \u2014 the conflict was just classified by the refresh
    # button, the dates are still fresh.
    summary = merit_sync.load_cached_sync(vessel_id)
    if summary is None:
        ui.notify(
            "No cached sync state for this vessel \u2014 click Refresh first.",
            type="warning",
        )
        return

    row = next((r for r in summary.metocean_wells if r.well_id == well_id), None)
    if row is None or row.sync_state != merit_sync.STATE_CONFLICT:
        ui.notify(
            f"This well is no longer in conflict state "
            f"(state: {row.sync_state if row else 'unknown'}).",
            type="warning",
        )
        return

    mo_start = well.get("confirmed_start") or ""
    mo_end   = well.get("confirmed_end") or "ongoing"
    merit_start = row.conflict_merit_start or ""
    merit_end   = row.conflict_merit_end or "ongoing"

    # ── Dialog shell ────────────────────────────────────────────
    dialog = ui.dialog().props("persistent").classes("w-full")
    with dialog, ui.card().style(
        "width: 560px; max-width: 95vw; padding: 0; "
        "border-radius: 8px; overflow: hidden;"
    ):
        # ── Header ──
        # Same white-bg + bottom-border pattern as the other dialogs.
        # Warning icon is the conflict signal; the title carries the
        # well name so the user knows what they're resolving.
        with ui.column().style(
            f"padding:16px 20px 14px; "
            f"border-bottom:1px solid {C['border']}; "
            "gap:4px; width:100%;"
        ):
            with ui.row().style(
                "align-items:center; gap:10px; width:100%;"
            ):
                ui.icon("warning").style(
                    f"font-size:18px; color:{C['danger']};"
                )
                ui.label("Resolve date conflict").style(
                    f"font-size:16px; font-weight:700; color:{C['text']};"
                )
            ui.label(
                f"{well_name} \u2014 MetOcean and Merit disagree on this "
                "well's dates. Pick which side should win."
            ).style(
                f"font-size:12px; color:{C['text_muted']};"
            )

        # ── Body ──
        with ui.column().style(
            "padding:18px 20px; gap:18px; width:100%; "
            "max-height:65vh; overflow-y:auto;"
        ):
            # Side-by-side date comparison. MetOcean on the left in
            # the app's primary blue; Merit on the right in #1f2937
            # (same as the Merit overlay color used in the sparklines
            # so the visual identity is consistent across the app).
            with ui.row().style("gap:12px; width:100%;"):
                _date_card(
                    title="MetOcean says",
                    start=mo_start,
                    end=mo_end,
                    accent=C["primary"],
                )
                _date_card(
                    title="Merit says",
                    start=merit_start,
                    end=merit_end,
                    accent="#1f2937",
                )

            # ── Resolution 1: Accept Merit's dates (RECOMMENDED) ──
            # Visually primary. Green accent + tinted background so
            # it reads as "this is the safe choice." The button uses
            # the success color directly.
            with ui.column().style(
                f"padding:14px 16px; gap:8px; width:100%; "
                f"border:1px solid {C['border']}; "
                f"border-left:3px solid {C['success']}; "
                f"background:{C['success_bg']}; "
                f"border-radius:6px;"
            ):
                with ui.row().style(
                    "align-items:center; gap:8px; width:100%;"
                ):
                    ui.icon("check_circle").style(
                        f"font-size:16px; color:{C['success']};"
                    )
                    ui.label("Accept Merit's dates").style(
                        f"font-size:13px; font-weight:700; color:{C['text']};"
                    )
                    # "Recommended" chip on the right edge
                    ui.element("div").style("flex:1;")
                    with ui.element("span").style(
                        f"padding:2px 8px; border-radius:4px; "
                        f"background:{C['success']}; color:#fff; "
                        f"font-size:9px; font-weight:700; "
                        f"letter-spacing:0.5px;"
                    ):
                        ui.label("RECOMMENDED").style(
                            "color:#fff; font-size:9px; font-weight:700;"
                        )
                ui.label(
                    "Updates MetOcean's dates to match Merit. No Merit "
                    "data is changed. The original AIS-detected dates "
                    "are preserved as historical record. Weather data "
                    "stays attached to this well."
                ).style(
                    f"font-size:11px; color:{C['text_muted']}; "
                    "line-height:1.5;"
                )

                async def do_accept():
                    await run_push(
                        label="Accepting Merit's dates\u2026",
                        dialog=dialog,
                        on_success=lambda _: on_refreshed() if on_refreshed else None,
                        push_fn=merit_push.accept_merit_dates,
                        push_kwargs={
                            "well_id":    well_id,
                            "cookies":    dict(session.merit_cookies),
                            "user_email": session.user_email,
                        },
                        success_notify="Merit's dates accepted.",
                    )

                with ui.row().style(
                    "width:100%; justify-content:flex-end;"
                ):
                    ui.button(
                        "Accept Merit's dates", icon="check",
                        on_click=do_accept,
                    ).props("unelevated").style(_SUCCESS_BTN_STYLE)

            # ── Resolution 2: Push MetOcean's dates (DESTRUCTIVE) ──
            # Visually secondary. Red accent on the left border but
            # the body background is muted (not the tinted danger_bg)
            # so it doesn't compete with the recommended panel above.
            # The button uses the full danger color \u2014 the visual
            # weight there is the warning.
            with ui.column().style(
                f"padding:14px 16px; gap:8px; width:100%; "
                f"border:1px solid {C['border']}; "
                f"border-left:3px solid {C['danger']}; "
                f"border-radius:6px;"
            ):
                with ui.row().style(
                    "align-items:center; gap:8px; width:100%;"
                ):
                    ui.icon("priority_high").style(
                        f"font-size:16px; color:{C['danger']};"
                    )
                    ui.label("Push MetOcean's dates to Merit").style(
                        f"font-size:13px; font-weight:700; color:{C['text']};"
                    )
                ui.label(
                    "Updates Merit's operation to use MetOcean's dates. "
                    "The Merit operator will see the new dates next time "
                    "they open this operation. Requires a second "
                    "confirmation."
                ).style(
                    f"font-size:11px; color:{C['text_muted']}; "
                    "line-height:1.5;"
                )

                async def do_push_confirmation():
                    # Second confirmation since this is destructive on
                    # Merit's side. If the user backs out we just stay
                    # in the resolve dialog.
                    if not await _second_confirm(
                        from_dates=f"{merit_start} \u2192 {merit_end}",
                        to_dates=f"{mo_start} \u2192 {mo_end}",
                    ):
                        return
                    await run_push(
                        label="Updating Merit dates\u2026",
                        dialog=dialog,
                        on_success=lambda _: on_refreshed() if on_refreshed else None,
                        push_fn=merit_push.push_metocean_dates,
                        push_kwargs={
                            "well_id":    well_id,
                            "cookies":    dict(session.merit_cookies),
                            "user_email": session.user_email,
                        },
                        success_notify="Merit dates updated.",
                    )

                with ui.row().style(
                    "width:100%; justify-content:flex-end;"
                ):
                    ui.button(
                        "Overwrite Merit\u2026", icon="warning",
                        on_click=do_push_confirmation,
                    ).props("unelevated").style(_DANGER_BTN_STYLE)

        # ── Footer ──
        with ui.row().style(
            f"padding:14px 20px; border-top:1px solid {C['border']}; "
            f"background:{C['surface_alt']}; "
            "width:100%; justify-content:flex-end; gap:10px; "
            "align-items:center;"
        ):
            ui.button("Cancel", on_click=dialog.close).props(
                "flat"
            ).style(_CANCEL_BTN_STYLE)

    dialog.open()


# ──────────────────────────────────────────────────────────────────
# Sub-components
# ──────────────────────────────────────────────────────────────────

def _date_card(
    *,
    title: str,
    start: str,
    end: str,
    accent: str,
) -> None:
    """Side-by-side comparison card showing one party's dates.

    The accent color tints the left border and the title text. Both
    cards have the same width (flex:1) so the comparison is
    symmetric \u2014 user shouldn't think one side is more important
    than the other just from layout.
    """
    with ui.column().style(
        f"flex:1; padding:12px 14px; "
        f"border:1px solid {C['border']}; "
        f"border-left:3px solid {accent}; "
        f"border-radius:6px; gap:6px; "
        f"background:#ffffff;"
    ):
        ui.label(title).style(
            f"font-size:10px; font-weight:700; color:{accent}; "
            "text-transform:uppercase; letter-spacing:0.5px;"
        )
        ui.label(f"{start}").classes("tabnum").style(
            f"font-size:14px; font-weight:600; color:{C['text']};"
        )
        ui.label(f"\u2192 {end}").classes("tabnum").style(
            f"font-size:12px; color:{C['text_muted']};"
        )


async def _second_confirm(
    *, from_dates: str, to_dates: str,
) -> bool:
    """Modal confirmation for the destructive (push-to-Merit) path.

    Returns True if the user confirms, False on cancel. Uses
    NiceGUI's dialog.submit() pattern \u2014 the dialog is awaitable
    and resolves to whatever submit() is called with.

    Visual matches the parent dialog: white header with title +
    subtitle, body explaining what will change, footer with cancel
    + danger button.
    """
    confirm_dialog = ui.dialog().props("persistent")
    with confirm_dialog, ui.card().style(
        "width: 460px; max-width: 95vw; padding: 0; "
        "border-radius: 8px; overflow: hidden;"
    ):
        # Header
        with ui.column().style(
            f"padding:16px 20px 14px; "
            f"border-bottom:1px solid {C['border']}; "
            "gap:4px; width:100%;"
        ):
            with ui.row().style(
                "align-items:center; gap:10px; width:100%;"
            ):
                ui.icon("warning").style(
                    f"font-size:18px; color:{C['danger']};"
                )
                ui.label("Overwrite Merit?").style(
                    f"font-size:16px; font-weight:700; color:{C['text']};"
                )
            ui.label(
                "This changes Merit's operation. Other Merit users will "
                "see the new dates."
            ).style(
                f"font-size:12px; color:{C['text_muted']};"
            )

        # Body \u2014 show the before/after change
        with ui.column().style(
            "padding:16px 20px; gap:12px; width:100%;"
        ):
            with ui.column().style("gap:4px;"):
                ui.label("CURRENT (Merit)").style(
                    f"font-size:9px; font-weight:700; "
                    f"color:{C['text_hint']}; letter-spacing:0.5px;"
                )
                ui.label(from_dates).classes("tabnum").style(
                    f"font-size:13px; color:{C['text']};"
                )
            with ui.column().style("gap:4px;"):
                ui.label("WILL BECOME").style(
                    f"font-size:9px; font-weight:700; "
                    f"color:{C['danger']}; letter-spacing:0.5px;"
                )
                ui.label(to_dates).classes("tabnum").style(
                    f"font-size:13px; font-weight:600; color:{C['text']};"
                )

        # Footer
        with ui.row().style(
            f"padding:14px 20px; border-top:1px solid {C['border']}; "
            f"background:{C['surface_alt']}; "
            "width:100%; justify-content:flex-end; gap:10px;"
        ):
            ui.button(
                "Cancel",
                on_click=lambda: confirm_dialog.submit(False),
            ).props("flat").style(_CANCEL_BTN_STYLE)
            ui.button(
                "Yes, overwrite Merit",
                on_click=lambda: confirm_dialog.submit(True),
            ).props("unelevated").style(_DANGER_BTN_STYLE)

    # NiceGUI dialogs are awaitable \u2014 resolves with submit()'s arg.
    result = await confirm_dialog
    return bool(result)