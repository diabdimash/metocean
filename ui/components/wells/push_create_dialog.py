"""
ui/components/wells/push_create_dialog.py
-----------------------------------------
Dialog for pushing an unpushed well as a new Merit operation.

Pre-fills from:
  * the well (name, dates, coords)
  * the rig_link defaults (operator, bop_height, slip_joint_*, rkb_*)

The user must supply water_depth (MetOcean doesn't track it). Other
fields are editable.

On submit: services.merit_push.push_new_operation(). Success closes
the dialog and triggers on_refreshed.

Visual: matches the app's design language (label-above-input, no
Quasar floating-label collision, sectioned form, navy primary button).
See ui/components/shared/form_field.py for the field rendering
primitives.
"""

import logging
from typing import Callable

from nicegui import ui

from repositories import rig_link_repo
from services import merit_push
from services.merit import MeritClient, MeritAuthError, MeritBadResponse, MeritUnavailable
from ui.components.wells._push_runner import run_push
from ui.components.shared.form_field import (
    form_field, form_select, form_section, form_field_inline,
)
from ui.middleware.auth import current_session
from ui.styles import C

logger = logging.getLogger(__name__)


# Button styles — match the navy primary used elsewhere in the
# app. Defined here so changes are one place to edit.
_PRIMARY_BTN_STYLE = (
    f"background:{C['sidebar']}; color:#fff; border-radius:6px; "
    "font-size:13px; font-weight:500; height:34px; padding:0 16px;"
)
_CANCEL_BTN_STYLE = (
    f"color:{C['text_muted']}; font-size:13px; font-weight:500; "
    "height:34px; padding:0 12px;"
)


def open_push_create_dialog(
    well: dict,
    on_refreshed: Callable[[], None] | None = None,
) -> None:
    """Open the dialog for creating a Merit operation from an unpushed well.

    Args:
        well: the well row (dict from well_repo.find_by_id).
        on_refreshed: called on success — typically a ui.refreshable's .refresh.
    """
    session = current_session()
    if session is None or not session.merit_cookies:
        ui.notify(
            "Not signed in — please refresh and log in again.",
            type="negative",
        )
        return

    vessel_id = well.get("vessel_id")
    link = rig_link_repo.find_by_vessel_id(int(vessel_id)) if vessel_id else None
    if link is None:
        ui.notify(
            "This vessel is not linked to a Merit rig. Link it first "
            "from the vessel drawer.",
            type="negative", timeout=6000,
        )
        return

    # Pre-fill values from well + link
    well_id = int(well["id"])
    default_name = str(well.get("well_name") or f"Well {well_id}")
    # API number defaults to well name (Merit sometimes uses them
    # interchangeably; the user is free to edit).
    default_api = default_name
    latch = well.get("confirmed_start") or well.get("detected_start") or ""
    # For ongoing wells, the unlatch date is conceptually NULL.
    # Pre-fill empty so the user doesn't accidentally push a stale date.
    is_ongoing = bool(well.get("is_ongoing"))
    if is_ongoing:
        unlatch = ""
    else:
        unlatch = well.get("confirmed_end") or ""

    # Fetch operator list. One Merit HTTP call. Graceful degrade:
    # on failure, fall back to a read-only display of the link's
    # default operator (user can still push, can't switch).
    operators: list = []
    operator_fetch_failed = False
    try:
        client = MeritClient(dict(session.merit_cookies))
        operators = client.list_operators()
    except (MeritAuthError, MeritBadResponse, MeritUnavailable) as e:
        logger.warning("Failed to fetch operator list: %s", e)
        operator_fetch_failed = True
    except Exception:
        logger.exception("Unexpected error fetching operator list")
        operator_fetch_failed = True

    operator_options: dict[int, str] = {}
    if operators:
        for op in sorted(operators, key=lambda o: (o.name or "").lower()):
            operator_options[int(op.id)] = f"{op.name} (#{op.id})"
    if (
        link.default_operator_id is not None
        and int(link.default_operator_id) not in operator_options
    ):
        operator_options[int(link.default_operator_id)] = (
            f"{link.default_operator_name} (#{link.default_operator_id})"
        )

    # ── Dialog shell ────────────────────────────────────────────
    dialog = ui.dialog().props("persistent").classes("w-full")
    with dialog, ui.card().style(
        "width: 560px; max-width: 95vw; padding: 0; "
        "border-radius: 8px; overflow: hidden;"
    ):
        # ── Header ──
        # White bg, bottom border, title + subtitle. No tinted strip;
        # matches the app's surface treatment elsewhere.
        with ui.column().style(
            f"padding:16px 20px 14px; "
            f"border-bottom:1px solid {C['border']}; "
            "gap:4px; width:100%;"
        ):
            with ui.row().style(
                "align-items:center; gap:10px; width:100%;"
            ):
                ui.icon("cloud_upload").style(
                    f"font-size:18px; color:{C['sidebar']};"
                )
                ui.label("Push to Merit").style(
                    f"font-size:16px; font-weight:700; color:{C['text']};"
                )
            ui.label(
                f"Create a new operation on rig \u201C{link.merit_rig_name}.\u201D"
            ).style(
                f"font-size:12px; color:{C['text_muted']};"
            )

        # ── Body ──
        with ui.column().style(
            "padding:18px 20px; gap:16px; width:100%; "
            "max-height:65vh; overflow-y:auto;"
        ):
            if is_ongoing:
                # Inline notice for ongoing wells — leave unlatch blank
                # gets translated to "ongoing" on Merit's side.
                with ui.row().style(
                    f"padding:8px 12px; gap:8px; "
                    f"background:{C['surface_alt']}; "
                    f"border:1px solid {C['border']}; "
                    f"border-left:3px solid #16a34a; "
                    f"border-radius:4px; align-items:center; width:100%;"
                ):
                    ui.icon("info").style(
                        "font-size:14px; color:#16a34a;"
                    )
                    ui.label(
                        "This well is ongoing. Leave the unlatch "
                        "date blank to push as ongoing on Merit."
                    ).style(
                        f"font-size:11px; color:{C['text']};"
                    )

            # ── Section 1: well identity ──
            form_section("Well")
            with ui.row().style("gap:10px; width:100%;"):
                well_name_in = form_field(
                    "Well name",
                    value=default_name,
                    required=True,
                    width="calc(50% - 5px)",
                )
                well_api_in = form_field(
                    "API number",
                    value=default_api,
                    required=True,
                    width="calc(50% - 5px)",
                )
            with ui.row().style("gap:10px; width:100%;"):
                latch_in = form_field(
                    "Latch date",
                    value=latch,
                    placeholder="YYYY-MM-DD",
                    required=True,
                    help_text="When the rig latched the BOP.",
                    width="calc(50% - 5px)",
                )
                unlatch_in = form_field(
                    "Unlatch date",
                    value=unlatch,
                    placeholder="YYYY-MM-DD",
                    help_text=(
                        "Blank = ongoing on Merit." if is_ongoing
                        else "When the rig unlatched."
                    ),
                    width="calc(50% - 5px)",
                )
            water_depth_in = form_field(
                "Water depth",
                value="",
                placeholder="Meters",
                required=True,
                input_type="number",
                help_text=(
                    "MetOcean doesn't track this \u2014 please enter it."
                ),
            )

            # ── Section 2: operator ──
            form_section("Operator")
            if operator_fetch_failed:
                # Couldn't fetch the live list — show the rig-link's
                # default as a read-only line and explain.
                form_field_inline(
                    "Operator",
                    f"{link.default_operator_name} "
                    f"(#{link.default_operator_id})",
                )
                ui.label(
                    "\u26A0 Couldn't load the operator list from Merit. "
                    "Pushing will use the rig's default operator."
                ).style(
                    f"font-size:11px; color:{C['warning']};"
                )
                operator_select = None  # sentinel for do_push
            else:
                operator_select = form_select(
                    "Operator",
                    options=operator_options,
                    value=(
                        int(link.default_operator_id)
                        if link.default_operator_id is not None
                        else None
                    ),
                    required=True,
                )

            # ── Section 3: rig-level defaults ──
            # Subtitle explains these are pre-filled from the rig
            # link and rarely need changing. Stays at the bottom of
            # the form so the eye lands on the well-level fields first.
            form_section(
                "Rig defaults",
                "Pre-filled from the rig link \u2014 adjust only if this "
                "well differs.",
            )
            with ui.row().style("gap:10px; width:100%;"):
                bop_in = form_field(
                    "BOP height",
                    value=link.default_bop_height,
                    input_type="number",
                    help_text="10\u2013100",
                    width="calc(33% - 7px)",
                )
                sjl_in = form_field(
                    "Slip joint length",
                    value=link.default_slip_joint_length,
                    input_type="number",
                    width="calc(33% - 7px)",
                )
                sjs_in = form_field(
                    "Slip joint stroke",
                    value=link.default_slip_joint_stroke,
                    input_type="number",
                    width="calc(33% - 7px)",
                )
            with ui.row().style("gap:10px; width:100%;"):
                rkw_in = form_field(
                    "RKB to wellhead",
                    value=link.default_rkb_to_wellhead,
                    input_type="number",
                    width="calc(33% - 7px)",
                )
                rkf_in = form_field(
                    "RKB to flexball",
                    value=link.default_rkb_to_flexball,
                    input_type="number",
                    width="calc(33% - 7px)",
                )
                fbt_in = form_field(
                    "Flexball to telescope",
                    value=link.default_flexball_to_telescope,
                    input_type="number",
                    width="calc(33% - 7px)",
                )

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

            async def do_push():
                # Light client-side validation: catch the empty
                # required fields before bothering the backend.
                # Backend still validates authoritatively, but this
                # gives a snappier path for the common mistake
                # (forgot water depth).
                missing = []
                if not (well_name_in.value or "").strip():
                    missing.append("Well name")
                if not (well_api_in.value or "").strip():
                    missing.append("API number")
                if not (latch_in.value or "").strip():
                    missing.append("Latch date")
                if not str(water_depth_in.value or "").strip():
                    missing.append("Water depth")
                if missing:
                    ui.notify(
                        f"Please fill in: {', '.join(missing)}",
                        type="warning",
                    )
                    return

                overrides = {
                    "well_name":             well_name_in.value.strip(),
                    "well_api_number":       well_api_in.value.strip(),
                    "latch_date":            latch_in.value.strip() or None,
                    "unlatch_date":          unlatch_in.value.strip() or None,
                    "water_depth":           water_depth_in.value,
                    "bop_height":            bop_in.value,
                    "slip_joint_length":     sjl_in.value,
                    "slip_joint_stroke":     sjs_in.value,
                    "rkb_to_wellhead":       rkw_in.value,
                    "rkb_to_flexball":       rkf_in.value,
                    "flexball_to_telescope": fbt_in.value,
                }
                # Only include operator_id when the picker was
                # rendered (fetch succeeded). When None (fetch
                # failed) the backend falls back to the rig-link's
                # default_operator_id.
                if operator_select is not None and operator_select.value:
                    overrides["operator_id"] = int(operator_select.value)

                await run_push(
                    label="Creating operation in Merit\u2026",
                    dialog=dialog,
                    on_success=lambda op_id: on_refreshed() if on_refreshed else None,
                    push_fn=merit_push.push_new_operation,
                    push_args=(),
                    push_kwargs={
                        "well_id":    well_id,
                        "cookies":    dict(session.merit_cookies),
                        "overrides":  overrides,
                        "user_email": session.user_email,
                    },
                    success_notify="Operation pushed to Merit.",
                )

            ui.button(
                "Push to Merit", icon="cloud_upload", on_click=do_push,
            ).props("unelevated").style(_PRIMARY_BTN_STYLE)

    dialog.open()