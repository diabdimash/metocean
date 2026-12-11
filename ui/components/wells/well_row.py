"""
ui/components/wells/well_row.py — One well's row on the wells
list page (two-zone layout).

Top strip: identity, dates, duration, Merit toggle, sync badge,
activity chip.
Body grid (1fr 200px): sparklines on the left, coverage panel +
action button on the right.

Public entry point: render_well_row(...). Internal helpers
(merit overlay toggle, action panel, primary button) stay private
since they're only called from within this module.
"""

from nicegui import ui
from ui.styles import C
from repositories.well_repo import compute_duration
from repositories import audit_repo
from ui.components.shared.activity_chip import (
    activity_chip_for_well,
    activity_chip_prefetched,
    WELLS_PAGE_ACTIONS,
)
from ui.components.wells.constants import SYNC_STATE_ACCENT
from ui.components.wells.sync_badge import sync_badge
from ui.components.wells.coverage_panel import coverage_panel
from ui.components.wells.sparklines import weather_sparklines
from ui.components.wells.push_create_dialog import (
    open_push_create_dialog,
)
from ui.components.wells.push_dailies_dialog import (
    open_push_dailies_dialog,
)
from ui.components.wells.resolve_conflict_dialog import (
    open_resolve_conflict_dialog,
)


def render_well_row(
    well, idx, colour, coverage, data, is_last,
    is_linked=False, on_refreshed=None,
    audit_rows=None, merit_data=None,
    merit_coverage=0, merit_days_with=0,
    filter_state=None,
):
    """Single well in the two-zone layout.

    Body grid is always 1fr 200px:
        Sparklines (with optional Merit overlay) | Coverage + actions

    When the vessel is Merit-linked AND has cached Merit data, the
    Merit overlay appears in both the sparklines (outlined bars
    over the MetOcean fills) and the coverage panel (outlined
    coverage bar over the MetOcean fill bar). Same visual grammar
    in both places.

    The Merit eye-icon toggle for hiding the overlay sits inline
    in the top strip alongside name + dates + duration.

    Structure:
      [3px left accent border tied to sync state or palette colour]
      ┌────────────────────────────────────────────────────────┐
      │ Top strip: idx, name, [name≠merit], dates, duration,   │
      │            ...spacer..., sync badge, activity chip     │
      ├────────────────────────────────────────────────────────┤
      │ Body grid 1fr 240px:                                   │
      │   ┌─────────────────────┐  ┌─────────────────────────┐ │
      │   │  Sparklines or      │  │  WEATHER COVERAGE       │ │
      │   │  "no weather data"  │  │  85% (big number)       │ │
      │   │                     │  │  78 of 92 days          │ │
      │   │                     │  │  ┌────────────────────┐ │ │
      │   │                     │  │  │  Push to Merit     │ │ │
      │   │                     │  │  └────────────────────┘ │ │
      │   │                     │  │  View details          │ │
      │   └─────────────────────┘  └─────────────────────────┘ │
      └────────────────────────────────────────────────────────┘

    The accent (left border + index circle background) is the
    sync-state color when the vessel is Merit-linked, otherwise
    the palette color from WELL_PALETTE (matching the timeline
    bars above). This visually ties each row to its bar in the
    timeline.

    Args:
        well, idx, coverage, data, is_last, is_linked,
        on_refreshed, audit_rows: same as before.
        colour: kept as the caller-provided palette color for
                unlinked vessels. When linked, we override with
                the sync-state color (a row with state="conflict"
                should show red, not its palette index color).
    """
    start = well.get("confirmed_start") or well["detected_start"]
    is_ongoing = bool(well.get("is_ongoing"))
    end = (
        None if is_ongoing
        else well.get("confirmed_end") or well.get("detected_end")
    )
    name = well.get("well_name") or f"Well {idx}"
    duration = compute_duration(well)
    days_with = len(data) if data else 0

    # Accent color: sync state when linked, otherwise palette index.
    state = well.get("merit_sync_state") if is_linked else None
    if is_linked and state in SYNC_STATE_ACCENT:
        accent = SYNC_STATE_ACCENT[state]
    else:
        accent = colour

    border = "" if is_last else f"border-bottom:1px solid {C['border']};"
    with ui.element("div").classes("w-full").style(
        f"padding:14px 18px 16px; {border} "
        f"border-left:3px solid {accent}; width:100%;"
    ):
        # ── Merit overlay state ──
        # Computed once here so both the inline toggle button (in
        # the top strip) and the rendering below see the same flag.
        # State lives in filter_state["hide_merit_for_well"] keyed
        # by well_id — page-level, transient (clears on reload).
        if filter_state is not None:
            hide_merit_map = filter_state.get("hide_merit_for_well") or {}
            merit_hidden = bool(hide_merit_map.get(well["id"]))
        else:
            merit_hidden = False
        # Effective merit_data after applying the toggle.
        effective_merit = (
            [] if merit_hidden else (merit_data or [])
        )
        # Effective merit coverage values for the coverage panel.
        effective_merit_cov = 0 if merit_hidden else (merit_coverage or 0)
        effective_merit_days = (
            0 if merit_hidden else (merit_days_with or 0)
        )
        # Whether to render the Merit-related affordances at all.
        # We show the toggle whenever the vessel is linked and we
        # have either Merit data or a stored hide flag (so users
        # can un-hide a previously-muted overlay even before fresh
        # data arrives).
        show_merit_affordances = (
            is_linked
            and filter_state is not None
            and (merit_data or merit_hidden)
        )

        # ── Top strip ───────────────────────────────────────
        # Single row: identity, dates, duration, Merit toggle,
        # badges, activity chip.
        with ui.row().classes("w-full items-center").style(
            "gap:12px; margin-bottom:12px; width:100%;"
        ):
            # Index circle — flat color disc with the well number.
            ui.label(str(idx)).style(
                f"width:24px; height:24px; border-radius:12px; "
                f"background:{accent}; color:#fff; display:flex; "
                "align-items:center; justify-content:center; "
                "font-size:11px; font-weight:700; flex-shrink:0;"
            )
            # Name + optional NAME ≠ MERIT pill, wrapped so they
            # stay together if the row wraps.
            merit_wname = well.get("merit_well_name")
            name_differs = (
                is_linked
                and state in ("synced_current", "synced_new_data")
                and merit_wname
                and (merit_wname or "").strip()
                != (name or "").strip()
            )
            with ui.row().classes("items-center").style(
                "gap:6px; min-width:0;"
            ):
                ui.link(name, f"/wells/{well['id']}").style(
                    f"font-size:14px; font-weight:600; "
                    f"color:{C['text']}; text-decoration:none; "
                    "white-space:nowrap; overflow:hidden; "
                    "text-overflow:ellipsis;"
                )
                if name_differs:
                    pill = ui.element("span").style(
                        "padding:1px 6px; border-radius:3px; "
                        "background:#fef3c7; color:#92400e; "
                        "font-size:9px; font-weight:700; "
                        "letter-spacing:0.3px; "
                        "white-space:nowrap; flex-shrink:0; "
                        "border:1px solid #fde68a; cursor:help;"
                    )
                    with pill:
                        ui.label("NAME ≠ MERIT")
                    pill.tooltip(
                        f"MetOcean: {name}\n"
                        f"Merit:    {merit_wname}"
                    )

            # Date range. Ongoing → italic green "ongoing" on the right.
            if is_ongoing:
                with ui.row().classes("tabnum").style(
                    f"font-size:12px; color:{C['text_muted']}; "
                    "gap:6px; align-items:baseline; flex-shrink:0;"
                ):
                    ui.label(f"{start}  →").style("white-space:nowrap;")
                    ui.label("ongoing").style(
                        "font-style:italic; color:#16a34a;"
                    )
            else:
                end_str = end or "—"
                ui.label(f"{start}  →  {end_str}").classes("tabnum").style(
                    f"font-size:12px; color:{C['text_muted']}; "
                    "flex-shrink:0;"
                )

            # Duration pill
            duration_label = (
                f"{duration}d so far" if is_ongoing else f"{duration}d"
            )
            with ui.element("span").style(
                f"padding:2px 8px; border-radius:4px; "
                f"background:{C['surface_alt']}; flex-shrink:0;"
            ):
                ui.label(duration_label).classes("tabnum").style(
                    f"font-size:11px; font-weight:600; "
                    f"color:{C['text_muted']};"
                )

            # Merit overlay toggle — inline after the duration pill.
            # Eye icon: visible state = "currently shown, click to
            # hide", visibility_off state = "currently hidden, click
            # to show". Only renders when Merit affordances apply
            # (vessel linked + cached or stored-hidden state).
            if show_merit_affordances:
                _merit_overlay_toggle(
                    well_id=well["id"],
                    is_hidden=merit_hidden,
                    on_toggle=lambda wid=well["id"]: (
                        _toggle_merit_for_well(
                            wid, filter_state, on_refreshed
                        )
                    ),
                )

            # Spacer pushes badges + activity chip to the right edge.
            ui.element("div").style("flex:1;")

            # Sync badge — right side of the top strip.
            if is_linked:
                sync_badge(well.get("merit_sync_state"))

            # Activity chip — always rendered. If the well has any
            # recent audit activity (weather fetch, Merit push,
            # etc.), shows the standard user-avatar chip. Otherwise
            # renders a dashed-circle empty-state placeholder so
            # the column stays aligned across all rows.
            if audit_rows is not None:
                def _fetch_page(
                    page: int, size: int,
                    _wid=well["id"],
                ) -> dict:
                    return audit_repo.find_for_well(
                        _wid,
                        offset=page * size,
                        limit=size,
                        actions=WELLS_PAGE_ACTIONS,
                    )
                activity_chip_prefetched(
                    audit_rows, _fetch_page, chip_size="sm",
                )
            else:
                activity_chip_for_well(
                    well["id"], chip_size="sm",
                    actions=WELLS_PAGE_ACTIONS,
                )

        # ── Body grid ──────────────────────────────────────
        # Two columns: sparklines on the left, coverage + actions
        # on the right. Merit data overlays both:
        #   * sparklines — solid MetOcean + outlined Merit per day
        #   * coverage  — solid MetOcean fill + outlined Merit
        # Same visual grammar in both places so the eye reads them
        # as one consistent story.

        with ui.element("div").style(
            "display:grid; grid-template-columns:1fr 200px; "
            "gap:20px; margin-left:36px; width:calc(100% - 36px);"
        ):
            # ── Left: sparklines column ──
            # Render the sparklines whenever EITHER source has data
            # (after applying the Merit overlay toggle). This way a
            # Merit-linked well whose Stormglass data hasn't been
            # fetched yet still shows Merit's view — useful, and
            # the whole point of the side-by-side overlay. Empty
            # days on the MetOcean side render as tiny gray
            # placeholders; Merit-only rows show outlined bars over
            # empty positions.
            #
            # The cloud_off empty-state only appears when BOTH
            # sources are empty. The "View details →" link in the
            # right column remains the fetch-affordance — we don't
            # need to duplicate the nudge here.
            with ui.element("div").style("min-width:0; height:100%;"):
                if data or effective_merit:
                    weather_sparklines(
                        well, data, accent,
                        merit_data=effective_merit,
                    )
                else:
                    with ui.row().style(
                        "align-items:center; gap:6px; padding-top:2px;"
                    ):
                        ui.icon("cloud_off").style(
                            f"font-size:14px; color:{C['border']};"
                        )
                        ui.label(
                            "No weather data — fetch from well details"
                        ).style(
                            f"font-size:11px; color:{C['text_hint']};"
                        )

            # ── Right: coverage panel + action button + view-details ──
            with ui.element("div").style(
                f"display:flex; flex-direction:column; gap:10px; "
                f"padding-left:18px; border-left:1px solid {C['border']};"
            ):
                coverage_panel(
                    coverage, days_with, duration,
                    merit_pct=effective_merit_cov,
                    merit_days_with=effective_merit_days,
                    show_merit=bool(effective_merit),
                )
                _action_panel(well, is_linked, on_refreshed)


def _merit_overlay_toggle(
    *, well_id: int, is_hidden: bool, on_toggle,
):
    """Small clickable chip that mutes/unmutes the Merit overlay.

    Sits inline in the top strip of the well card, next to the
    duration pill. Reads as "MERIT" with an eye icon: visible
    state means "currently shown, click to hide"; visibility_off
    state means "currently hidden, click to show."

    The label color and icon both dim when hidden so the muted
    state is obvious at a glance. Tooltip explains the action.
    """
    if is_hidden:
        icon_name = "visibility_off"
        col = C["text_hint"]
        opacity = "0.6"
        tooltip = "Show Merit overlay"
    else:
        icon_name = "visibility"
        col = C["text_muted"]
        opacity = "1"
        tooltip = "Hide Merit overlay"

    # Same visual weight as the duration pill next to it: subtle
    # surface_alt background, rounded, compact padding. Reads as
    # part of the meta strip rather than a heavy control.
    btn = ui.element("span").style(
        f"display:inline-flex; align-items:center; gap:4px; "
        f"padding:2px 8px; border-radius:4px; "
        f"background:{C['surface_alt']}; "
        f"cursor:pointer; user-select:none; "
        f"opacity:{opacity}; flex-shrink:0;"
    )
    btn.tooltip(tooltip)
    with btn:
        ui.icon(icon_name).style(
            f"font-size:13px; color:{col};"
        )
        ui.label("MERIT").style(
            f"font-size:10px; font-weight:700; "
            f"color:{col}; letter-spacing:0.4px;"
        )
    btn.on("click", lambda _: on_toggle())


def _toggle_merit_for_well(well_id: int, filter_state: dict, on_refreshed):
    """Flip the per-well Merit-hidden flag and trigger a re-render.

    State shape: filter_state["hide_merit_for_well"] = {well_id: bool}.
    Page-level transient — cleared on reload.
    """
    hide_map = filter_state.setdefault("hide_merit_for_well", {})
    hide_map[well_id] = not hide_map.get(well_id, False)
    if on_refreshed:
        on_refreshed()


def _action_panel(well, is_linked, on_refreshed):
    """Right-column action button + view-details link.

    For unlinked vessels: no Merit action; just the "View details" link.
    For linked vessels:
      * state == None or "synced_current" → "Up to date" passive pill
      * "unpushed"        → primary "Push to Merit" button
      * "synced_new_data" → primary "Push data" button
      * "conflict"        → primary "Resolve" button
    Plus a quiet "View details →" link below in all cases.

    "Up to date" is purely visual balance — it occupies the space
    where the action button would be so synced wells don't have a
    big empty area where everyone else has a CTA.
    """
    state = well.get("merit_sync_state") if is_linked else None
    well_id = well["id"]

    def _open_unpushed():
        open_push_create_dialog(dict(well), on_refreshed=on_refreshed)
    def _open_new_data():
        open_push_dailies_dialog(dict(well), on_refreshed=on_refreshed)
    def _open_conflict():
        open_resolve_conflict_dialog(dict(well), on_refreshed=on_refreshed)

    # ── Action button (or up-to-date pill) ──
    with ui.element("div").style("display:flex; flex-direction:column; gap:6px;"):
        if not is_linked:
            # Unlinked vessels just get the view-details link.
            pass
        elif state == "unpushed":
            _primary_action_button(
                "Push to Merit", "cloud_upload",
                C["primary"], _open_unpushed,
            )
        elif state == "synced_new_data":
            _primary_action_button(
                "Push data", "cloud_sync",
                "#1d4ed8", _open_new_data,
            )
        elif state == "conflict":
            _primary_action_button(
                "Resolve", "warning",
                "#b91c1c", _open_conflict,
            )
        else:
            # synced_current or None — show a passive "Up to date"
            # pill. Purely visual balance: it lives where the CTA
            # would be on other rows so the right column doesn't
            # collapse to nothing.
            with ui.element("div").style(
                "display:inline-flex; align-items:center; gap:6px; "
                "justify-content:center; padding:7px 12px; "
                f"border-radius:5px; background:{C['surface_alt']}; "
                f"color:{C['text_muted']}; "
                f"border:1px solid {C['border']}; "
                "font-size:11px; font-weight:600;"
            ):
                ui.icon("check_circle").style(
                    f"font-size:14px; color:{C['success']};"
                )
                ui.label("Up to date")

        # Quiet "View details →" link below the action.
        ui.link("View details →", f"/wells/{well_id}").style(
            f"display:inline-flex; align-items:center; gap:4px; "
            f"justify-content:center; font-size:11px; "
            f"font-weight:600; color:{C['primary']}; "
            "text-decoration:none; padding:4px 12px;"
        )


def _primary_action_button(label, icon, color, on_click):
    """Full-width primary action button — used by the well row's
    action panel for unpushed / new-data / conflict states.

    The button color is the state's accent (blue for primary push,
    deeper blue for new-data push, red for conflict resolve). White
    text. Compact height to fit alongside the coverage panel.
    """
    ui.button(label, icon=icon, on_click=on_click).props(
        "unelevated dense no-caps"
    ).style(
        f"background:{color}; color:#fff; width:100%; "
        f"border-radius:5px; height:32px; "
        f"font-size:11px; font-weight:700; letter-spacing:0.2px;"
    )