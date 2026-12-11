"""
ui/components/shared/rig_link_dialog.py
---------------------------------------
Dialog for creating, editing, and removing a vessel ↔ Merit-rig link.

Three modes, one dialog:

    If no link exists:
        LINK MODE — user picks a Merit rig from a dropdown; we fetch
        that rig's most recent operation to pre-populate the rig-level
        defaults (bop_height, slip_joint_*, rkb_*). User reviews /
        edits / confirms. Clicking Save creates a rig_links row.

    If a link exists:
        EDIT MODE — form is pre-filled with the saved defaults. User
        can change any value and click Save to update. "Unlink"
        button available.

    Unlink confirmation:
        A small secondary dialog asking "are you sure". On confirm,
        deletes the rig_links row. Operations already pushed to Merit
        are unaffected (we don't call Merit at all).

Architecture:

    This component owns none of the data. It takes:
        * a `vessel` dict (from the fleet/vessel repo)
        * an `on_changed` callback to notify the caller when the link
          state changes (so the calling page can refresh its UI)

    It uses services.merit via a fresh MeritClient (cookies from the
    current session). All Merit calls go through `run.io_bound` so
    the UI stays responsive.

    Audit entries are written for every link / update / unlink action.

Usage (from vessels page):

    from ui.components.shared.rig_link_dialog import open_rig_link_dialog
    open_rig_link_dialog(vessel, on_changed=reload_fleet)
"""

import logging
from typing import Callable

from nicegui import run, ui

from repositories import rig_link_repo
from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritClient,
    MeritUnavailable,
    Operator,
    Rig,
)
from ui.middleware.auth import audit_action, current_session
from ui.styles import C

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Public entry point
# ──────────────────────────────────────────────────────────────────

def open_rig_link_dialog(
    vessel: dict,
    on_changed: Callable[[], None] | None = None,
) -> None:
    """Open the link/edit/unlink dialog for a vessel.

    Args:
        vessel: dict with at least 'id' and 'name' keys.
        on_changed: called after a successful save or unlink so the
                    calling page can refresh its display.
    """
    vessel_id = int(vessel["id"])
    vessel_name = str(vessel.get("name") or f"Vessel {vessel_id}")
    existing = rig_link_repo.find_by_vessel_id(vessel_id)

    _RigLinkDialog(
        vessel_id=vessel_id,
        vessel_name=vessel_name,
        existing=existing,
        on_changed=on_changed,
    ).open()


# ──────────────────────────────────────────────────────────────────
# Dialog implementation
# ──────────────────────────────────────────────────────────────────

class _RigLinkDialog:
    """Stateful dialog. One instance per open() call.

    Holds references to all form inputs so the Save handler can read
    their current values. Uses fetched Merit data (rigs, operators,
    most-recent-operation) as the source of truth for dropdowns and
    defaults.
    """

    def __init__(
        self,
        vessel_id: int,
        vessel_name: str,
        existing,
        on_changed: Callable[[], None] | None,
    ):
        self.vessel_id = vessel_id
        self.vessel_name = vessel_name
        self.existing = existing     # RigLink | None
        self.on_changed = on_changed

        # Fetched data (populated asynchronously after open)
        self.rigs: list[Rig] = []
        self.operators: list[Operator] = []

        # Currently selected rig (for LINK mode) — drives pre-population
        self.selected_rig_id: str | None = (
            existing.merit_rig_id if existing else None
        )

        # UI references — populated by _render_* methods
        self.dialog: ui.dialog | None = None
        self.content_slot: ui.element | None = None
        self.rig_select: ui.select | None = None
        self.operator_select: ui.select | None = None
        self.bop_input = None
        self.sjl_input = None
        self.sjs_input = None
        self.rkbw_input = None
        self.rkbf_input = None
        self.fbt_input = None
        self.status_el = None
        self.save_btn = None

    # ── Open / setup ────────────────────────────────────────────

    def open(self) -> None:
        """Build and show the dialog, then kick off the async fetch."""
        self.dialog = ui.dialog().props("persistent")
        with self.dialog, ui.card().style(
            "width:540px; max-width:90vw; padding:0; "
            "border-radius:10px; overflow:hidden;"
        ):
            # Header
            with ui.row().classes("w-full items-center").style(
                f"padding:14px 18px; border-bottom:1px solid {C['border']}; "
                f"background:{C['sidebar']}; color:#fff; "
                "gap:10px; margin:0;"
            ):
                ui.icon("link").style("font-size:20px;")
                ui.label(
                    "Edit Merit link" if self.existing else "Link to Merit rig"
                ).style(
                    "font-size:15px; font-weight:600; flex:1;"
                )
                ui.label(self.vessel_name).style(
                    "font-size:12px; opacity:0.7;"
                )

            # Body slot (populated by _render_body)
            self.content_slot = ui.element("div").style(
                "padding:16px 18px;"
            )

            # Footer
            with ui.row().classes("w-full items-center").style(
                f"padding:12px 18px; border-top:1px solid {C['border']}; "
                f"background:{C['bg']}; gap:8px; margin:0;"
            ):
                self.status_el = ui.label("").style(
                    f"font-size:12px; color:{C['text_muted']}; flex:1;"
                )
                if self.existing:
                    ui.button(
                        "Unlink…", icon="link_off",
                        on_click=self._confirm_unlink,
                    ).props("outline dense").style(
                        f"color:{C['danger']}; border-radius:5px; "
                        "font-size:12px;"
                    )
                ui.button("Cancel", on_click=self.dialog.close).props(
                    "outline dense"
                ).style(
                    f"color:{C['text_muted']}; border-radius:5px; "
                    "font-size:12px;"
                )
                self.save_btn = ui.button(
                    "Save", icon="save", on_click=self._on_save,
                ).props("dense unelevated").style(
                    f"background:{C['primary']}; color:#fff; "
                    "border-radius:5px; font-size:12px;"
                )
                # Save is disabled until we've loaded rigs + selected one
                self.save_btn.disable()

        self.dialog.open()

        # Fire the async data load
        ui.timer(0.05, self._fetch_initial_data, once=True)

    # ── Data fetching ───────────────────────────────────────────

    async def _fetch_initial_data(self):
        """Fetch rigs + operators in parallel-ish; populate dropdowns.

        On failure, show an error message in the body and disable save.
        """
        self._show_loading("Loading rigs and operators from Merit…")

        client = self._make_client()
        if client is None:
            return


        try:
            rigs = await run.io_bound(client.list_rigs)
            operators = await run.io_bound(client.list_operators)
        except MeritAuthError:
            # Session expired -- open the re-login dialog. On success
            # we retry the same data fetch so the user picks up where
            # they left off without having to re-open this dialog.
            # on_success expects a sync callable; we schedule the
            # async retry via ui.timer (same pattern this class uses
            # for the initial load above). Without the timer wrapper
            # the coroutine would never be awaited.
            from ui.components.shared.relogin_dialog import open_relogin_dialog
            open_relogin_dialog(
                message="Your Merit session expired while loading rigs.",
                on_success=lambda: ui.timer(
                    0.05, self._fetch_initial_data, once=True,
                ),
            )
            return
        except MeritUnavailable:
            self._show_error(
                "Merit is currently unreachable. Please try again in "
                "a moment."
            )
            return
        except MeritBadResponse as e:
            self._show_error(f"Unexpected response from Merit: {e}")
            return
        except Exception:
            logger.exception("Rig link dialog: unexpected error fetching data")
            self._show_error("Something went wrong. Please try again.")
            return

        self.rigs = rigs
        self.operators = operators

        # Render the actual form
        self._render_form()

        # If we're in EDIT mode, the form is already populated with
        # saved defaults from self.existing. No need to prefetch.
        # In LINK mode, if the user picks a rig, we'll fetch its most
        # recent operation to pre-populate fields.

    async def _fetch_rig_defaults(self, rig_id: str):
        """When user selects a rig (LINK mode), fetch the most recent
        operation on that rig and pre-fill the form.

        If the rig has no operations, we leave fields empty and the user
        must type them in manually (uncommon — most rigs have prior work).
        """
        if not rig_id:
            return
        self._set_status("Loading rig defaults from most recent operation…")

        client = self._make_client()
        if client is None:
            return


        try:
            ops = await run.io_bound(client.list_operations, rig_id)
        except MeritAuthError:
            # Less critical path -- rig defaults pre-fill, user can
            # type manually. Still offer the relogin dialog so they
            # don't lose progress on the form.
            from ui.components.shared.relogin_dialog import open_relogin_dialog
            open_relogin_dialog(
                message="Your Merit session expired while loading rig defaults.",
                on_success=lambda: ui.timer(
                    0.05, lambda: self._fetch_rig_defaults(rig_id),
                    once=True,
                ),
            )
            self._set_status("", is_error=False)
            return
        except MeritUnavailable:
            self._set_status(
                "Merit is unreachable.", is_error=True,
            )
            return
        except Exception:
            logger.exception("Failed to list operations for pre-fill")
            self._set_status("Could not fetch rig defaults.", is_error=True)
            return

        if not ops:
            self._set_status(
                "No prior operations on this rig — please fill values manually.",
                is_warning=True,
            )
            self.save_btn.enable()
            return

        # Use the most recent operation (list_operations returns desc by latchdate)
        most_recent = ops[0]
        try:
            detail = await run.io_bound(client.get_operation, most_recent.id)
        except Exception:
            logger.exception("Failed to fetch operation detail for pre-fill")
            self._set_status(
                "Could not fetch rig defaults.", is_error=True,
            )
            return

        # Populate form fields
        self._set_value(self.bop_input,  detail.bop_height)
        self._set_value(self.sjl_input,  detail.slip_joint_length)
        self._set_value(self.sjs_input,  detail.slip_joint_stroke)
        self._set_value(self.rkbw_input, detail.rkb_to_wellhead)
        self._set_value(self.rkbf_input, detail.rkb_to_flexball)
        self._set_value(self.fbt_input,  detail.flexball_to_telescope)

        # Operator dropdown — try to select the matching one
        if detail.operator_id:
            match_name = next(
                (o.name for o in self.operators if o.id == detail.operator_id),
                None,
            )
            if match_name:
                self.operator_select.set_value(match_name)

        self._set_status(
            f"Defaults loaded from '{detail.well_name}'. "
            f"Review and save.",
        )
        self.save_btn.enable()

    # ── Rendering ──────────────────────────────────────────────

    def _show_loading(self, msg: str) -> None:
        self.content_slot.clear()
        with self.content_slot:
            with ui.row().classes("w-full items-center justify-center").style(
                "padding:40px 0; gap:12px;"
            ):
                ui.spinner(size="lg").style(f"color:{C['primary']};")
                ui.label(msg).style(
                    f"font-size:13px; color:{C['text_muted']};"
                )

    def _show_error(self, msg: str) -> None:
        self.content_slot.clear()
        with self.content_slot:
            with ui.row().classes("w-full items-center").style(
                f"padding:12px 14px; background:{C['danger']}12; "
                f"border:1px solid {C['danger']}40; border-radius:6px; gap:8px;"
            ):
                ui.icon("error_outline").style(
                    f"color:{C['danger']}; font-size:18px;"
                )
                ui.label(msg).style(f"font-size:12px; color:{C['danger']};")

    def _render_form(self) -> None:
        """Draw the full form (rig dropdown + operator dropdown + defaults)."""
        self.content_slot.clear()

        is_edit = self.existing is not None
        rig_options = {r.id: r.name for r in self.rigs}
        operator_options = [o.name for o in self.operators]

        with self.content_slot:
            # ── Rig selection ─────────────────────────────────
            ui.label("Merit rig").style(
                f"font-size:11px; font-weight:600; color:{C['text_muted']}; "
                "letter-spacing:0.3px; margin-bottom:4px;"
            )
            self.rig_select = ui.select(
                options=rig_options,
                value=(
                    self.existing.merit_rig_id if is_edit else None
                ),
                label=None,
                on_change=self._on_rig_change,
                with_input=True,
            ).props(
                "outlined dense" + (" readonly" if is_edit else "")
            ).classes("w-full").style("margin-bottom:4px;")

            if is_edit:
                ui.label(
                    f"Rig cannot be changed. To link to a different rig, "
                    f"unlink first."
                ).style(
                    f"font-size:10px; color:{C['text_hint']}; "
                    "margin-bottom:12px; font-style:italic;"
                )
            else:
                # Warn if a rig the user might pick is already linked
                linked_rig_ids = {
                    r.merit_rig_id for r in rig_link_repo.list_all()
                }
                if linked_rig_ids:
                    ui.label(
                        f"{len(linked_rig_ids)} rig(s) already linked to "
                        "other vessels — those cannot be selected."
                    ).style(
                        f"font-size:10px; color:{C['text_hint']}; "
                        "margin-bottom:12px;"
                    )
                else:
                    ui.element("div").style("margin-bottom:8px;")

            # ── Operator ──────────────────────────────────────
            ui.label("Operator").style(
                f"font-size:11px; font-weight:600; color:{C['text_muted']}; "
                "letter-spacing:0.3px; margin-bottom:4px;"
            )
            initial_op_name = (
                self.existing.default_operator_name if is_edit else None
            )
            self.operator_select = ui.select(
                options=operator_options,
                value=initial_op_name,
                label=None,
                with_input=True,   # searchable
            ).props("outlined dense").classes("w-full").style(
                "margin-bottom:14px;"
            )

            # ── Rig defaults ──────────────────────────────────
            ui.label("Rig configuration defaults").style(
                f"font-size:11px; font-weight:600; color:{C['text_muted']}; "
                "letter-spacing:0.3px; margin-bottom:6px;"
            )
            ui.label(
                "Used when pushing new wells to Merit. Review values "
                "carefully — they become part of every operation record."
            ).style(
                f"font-size:10px; color:{C['text_hint']}; "
                "margin-bottom:10px;"
            )

            # Two-column grid of numeric inputs
            with ui.element("div").style(
                "display:grid; grid-template-columns:1fr 1fr; "
                "gap:10px 14px; margin-bottom:8px;"
            ):
                self.bop_input = self._make_number(
                    "BOP height (m)",
                    self.existing.default_bop_height if is_edit else None,
                )
                self.sjl_input = self._make_number(
                    "Slip joint length (m)",
                    self.existing.default_slip_joint_length if is_edit else None,
                )
                self.sjs_input = self._make_number(
                    "Slip joint stroke (m)",
                    self.existing.default_slip_joint_stroke if is_edit else None,
                )
                self.rkbw_input = self._make_number(
                    "RKB to wellhead (m)",
                    self.existing.default_rkb_to_wellhead if is_edit else None,
                )
                self.rkbf_input = self._make_number(
                    "RKB to flexball (m)",
                    self.existing.default_rkb_to_flexball if is_edit else None,
                )
                self.fbt_input = self._make_number(
                    "Flexball to telescope (m)",
                    self.existing.default_flexball_to_telescope if is_edit else None,
                )

            # Footer info line (when editing) — chip + display name +
            # human-readable timestamps. Shows who linked the rig and
            # when, and the last-edit timestamp.
            if is_edit:
                ui.element("div").style(
                    f"height:1px; background:{C['border']}; "
                    "margin:12px 0 10px;"
                )
                from ui.components.shared.user_chip import (
                    user_chip, display_name_for,
                )
                from ui.components.shared.audit_format import (
                    format_relative_time, format_absolute_time,
                )
                linked_email = self.existing.linked_by_email or ""
                linked_when_abs = format_absolute_time(
                    self.existing.linked_at_utc
                )
                edited_when_rel = format_relative_time(
                    self.existing.updated_at_utc
                )
                with ui.row().style(
                    "align-items:center; gap:6px; "
                    f"font-size:11px; color:{C['text_hint']}; "
                    "line-height:1.4;"
                ):
                    ui.label("Linked by").style(
                        f"font-size:11px; color:{C['text_hint']};"
                    )
                    user_chip(linked_email, size="xs", tooltip=True)
                    ui.label(
                        f"{display_name_for(linked_email)} on "
                        f"{linked_when_abs} · last edited "
                        f"{edited_when_rel}"
                    ).style(
                        f"font-size:11px; color:{C['text_hint']};"
                    )

        # In EDIT mode, enable Save immediately since data is already valid.
        # In LINK mode, save stays disabled until user picks a rig and we
        # pre-populate or they type manually (they can click save to accept
        # whatever's in the form).
        if is_edit:
            self.save_btn.enable()
        # If LINK mode with a rig already selected (unusual), fetch defaults.
        if not is_edit and self.selected_rig_id:
            ui.timer(
                0.05,
                lambda: self._fetch_rig_defaults(self.selected_rig_id),
                once=True,
            )

    def _make_number(self, label: str, value: float | None):
        """One numeric input cell inside the grid."""
        with ui.column().style("gap:3px;"):
            ui.label(label).style(
                f"font-size:10px; color:{C['text_muted']};"
            )
            inp = ui.number(
                value=value if value is not None else 0.0,
                format="%.3f",
                step=0.1,
                min=0,
            ).props("outlined dense").classes("w-full")
            return inp

    # ── Event handlers ─────────────────────────────────────────

    def _on_rig_change(self, e):
        """User picked a rig in LINK mode — pre-populate defaults."""
        new_id = e.value
        if not new_id or new_id == self.selected_rig_id:
            return
        # Guard against picking a rig that's already linked to a different
        # vessel — we filtered earlier but belt-and-suspenders.
        other = rig_link_repo.find_by_rig_id(new_id)
        if other and other.metocean_vessel_id != self.vessel_id:
            self._set_status(
                f"This rig is already linked to vessel id "
                f"{other.metocean_vessel_id}. Pick a different rig.",
                is_error=True,
            )
            self.save_btn.disable()
            return
        self.selected_rig_id = new_id
        # Fetch the rig's defaults from its most recent operation
        ui.timer(
            0.05, lambda: self._fetch_rig_defaults(new_id), once=True,
        )

    async def _on_save(self):
        """Validate form, write to DB, audit, close dialog."""
        # Read current field values
        rig_id = self.selected_rig_id or self.rig_select.value
        if not rig_id:
            self._set_status("Please select a Merit rig.", is_error=True)
            return

        operator_name = self.operator_select.value
        if not operator_name:
            self._set_status("Please select an operator.", is_error=True)
            return
        op_match = next(
            (o for o in self.operators if o.name == operator_name),
            None,
        )
        if not op_match:
            self._set_status(
                "Unknown operator — please pick from the list.",
                is_error=True,
            )
            return

        rig_match = next((r for r in self.rigs if r.id == rig_id), None)
        rig_name = rig_match.name if rig_match else (
            self.existing.merit_rig_name if self.existing else "Unknown"
        )

        # Collect defaults
        try:
            vals = {
                "bop_height":            float(self.bop_input.value or 0),
                "slip_joint_length":     float(self.sjl_input.value or 0),
                "slip_joint_stroke":     float(self.sjs_input.value or 0),
                "rkb_to_wellhead":       float(self.rkbw_input.value or 0),
                "rkb_to_flexball":       float(self.rkbf_input.value or 0),
                "flexball_to_telescope": float(self.fbt_input.value or 0),
            }
        except (TypeError, ValueError):
            self._set_status(
                "All numeric fields must be valid numbers.",
                is_error=True,
            )
            return

        session = current_session()
        user_email = session.user_email if session else "<unknown>"

        self.save_btn.disable()
        self._set_status("Saving…")

        if self.existing:
            # EDIT — update defaults
            try:
                rig_link_repo.update_defaults(
                    vessel_id=self.vessel_id,
                    default_operator_id=op_match.id,
                    default_operator_name=op_match.name,
                    default_bop_height=vals["bop_height"],
                    default_slip_joint_length=vals["slip_joint_length"],
                    default_slip_joint_stroke=vals["slip_joint_stroke"],
                    default_rkb_to_wellhead=vals["rkb_to_wellhead"],
                    default_rkb_to_flexball=vals["rkb_to_flexball"],
                    default_flexball_to_telescope=vals["flexball_to_telescope"],
                )
            except Exception as e:
                logger.exception("Rig link update failed")
                audit_action(
                    "rig_link_update",
                    target_type="rig_link",
                    target_id=self.vessel_id,
                    success=False,
                    error_message=str(e),
                )
                self._set_status(f"Save failed: {e}", is_error=True)
                self.save_btn.enable()
                return
            audit_action(
                "rig_link_update",
                target_type="rig_link",
                target_id=self.vessel_id,
                details={
                    "merit_rig_id":  rig_id,
                    "operator_id":   op_match.id,
                    "operator_name": op_match.name,
                    **vals,
                },
            )
            ui.notify("Link updated.", type="positive")
        else:
            # LINK — create new row
            try:
                rig_link_repo.create(
                    metocean_vessel_id=self.vessel_id,
                    merit_rig_id=rig_id,
                    merit_rig_name=rig_name,
                    default_operator_id=op_match.id,
                    default_operator_name=op_match.name,
                    default_bop_height=vals["bop_height"],
                    default_slip_joint_length=vals["slip_joint_length"],
                    default_slip_joint_stroke=vals["slip_joint_stroke"],
                    default_rkb_to_wellhead=vals["rkb_to_wellhead"],
                    default_rkb_to_flexball=vals["rkb_to_flexball"],
                    default_flexball_to_telescope=vals["flexball_to_telescope"],
                    linked_by_email=user_email,
                )
            except Exception as e:
                logger.exception("Rig link create failed")
                audit_action(
                    "rig_link_create",
                    target_type="rig_link",
                    target_id=self.vessel_id,
                    success=False,
                    error_message=str(e),
                    details={"merit_rig_id": rig_id},
                )
                self._set_status(f"Link failed: {e}", is_error=True)
                self.save_btn.enable()
                return
            audit_action(
                "rig_link_create",
                target_type="rig_link",
                target_id=self.vessel_id,
                details={
                    "merit_rig_id":   rig_id,
                    "merit_rig_name": rig_name,
                    "operator_id":    op_match.id,
                    "operator_name":  op_match.name,
                    **vals,
                },
            )
            ui.notify(f"Linked to {rig_name}.", type="positive")

        self.dialog.close()
        if self.on_changed:
            self.on_changed()

    def _confirm_unlink(self):
        """Secondary confirmation before deleting the link."""
        with ui.dialog() as confirm, ui.card().style(
            "padding:20px; width:400px; border-radius:8px;"
        ):
            ui.label("Unlink from Merit?").style(
                f"font-size:15px; font-weight:600; color:{C['text']}; "
                "margin-bottom:8px;"
            )
            ui.label(
                f"This will remove the MetOcean-side link to "
                f"'{self.existing.merit_rig_name}'. Operations already "
                "pushed to Merit are not affected. You can re-link later."
            ).style(
                f"font-size:12px; color:{C['text_muted']}; "
                "line-height:1.4; margin-bottom:16px;"
            )
            with ui.row().classes("w-full justify-end").style("gap:8px;"):
                ui.button(
                    "Cancel", on_click=confirm.close,
                ).props("outline dense").style(
                    f"color:{C['text_muted']}; border-radius:5px;"
                )

                async def do_unlink():
                    try:
                        rig_link_repo.delete_by_vessel_id(self.vessel_id)
                    except Exception as e:
                        logger.exception("Unlink failed")
                        audit_action(
                            "rig_link_delete",
                            target_type="rig_link",
                            target_id=self.vessel_id,
                            success=False,
                            error_message=str(e),
                        )
                        ui.notify(f"Unlink failed: {e}", type="negative")
                        confirm.close()
                        return
                    audit_action(
                        "rig_link_delete",
                        target_type="rig_link",
                        target_id=self.vessel_id,
                        details={
                            "merit_rig_id":   self.existing.merit_rig_id,
                            "merit_rig_name": self.existing.merit_rig_name,
                        },
                    )
                    ui.notify("Unlinked.", type="positive")
                    confirm.close()
                    self.dialog.close()
                    if self.on_changed:
                        self.on_changed()

                ui.button(
                    "Unlink", icon="link_off", on_click=do_unlink,
                ).props("unelevated dense").style(
                    f"background:{C['danger']}; color:#fff; "
                    "border-radius:5px;"
                )
        confirm.open()

    # ── Helpers ────────────────────────────────────────────────

    def _make_client(self) -> MeritClient | None:
        """Build a MeritClient from the current session, or show an error."""
        session = current_session()
        if session is None or not session.merit_cookies:
            self._show_error(
                "Not signed in. Please refresh and log in again."
            )
            return None
        try:
            return MeritClient(session.merit_cookies)
        except Exception as e:
            logger.exception("Failed to create MeritClient")
            self._show_error(f"Could not initialize Merit client: {e}")
            return None

    def _set_status(
        self,
        msg: str,
        *,
        is_error: bool = False,
        is_warning: bool = False,
    ) -> None:
        if self.status_el is None:
            return
        color = (
            C["danger"] if is_error
            else C["warning"] if is_warning
            else C["text_muted"]
        )
        self.status_el.style(f"font-size:12px; color:{color}; flex:1;")
        self.status_el.set_text(msg)

    def _set_value(self, input_el, value):
        """Safely set a ui.number's value (None-safe)."""
        if input_el is None:
            return
        try:
            input_el.set_value(float(value) if value is not None else 0.0)
        except (TypeError, ValueError):
            pass