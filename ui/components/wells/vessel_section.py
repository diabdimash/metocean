"""
ui/components/wells/vessel_section.py — Per-vessel rendering on
the wells list page.

Public entry point: render_vessel_sections(by_vessel, filter_state).
Iterates by vessel (already grouped by the page) and for each one
renders the vessel-header, timeline strip, and well list, all
inside a ui.refreshable so the Merit refresh button can repaint
just that section without touching siblings.

Internal helpers:
  * _vessel_section_refreshable — wraps a single vessel in its
    own refreshable
  * _vessel_section — the actual per-vessel layout (header,
    panel with Merit comparison + MetOcean timeline, then the
    well-row list)
  * _range_toolbar — pill bar for picking the time-range filter
  * _not_yet_synced_prompt / _unlinked_prompt — placeholder rows
"""

from dataclasses import replace as _dc_replace
from datetime import date as _date_cls

from nicegui import ui
from ui.styles import C
from ui.components.shared.cards import card, empty_state
from ui.tokens import WELL_PALETTE
from repositories.well_repo import (
    find_confirmed_by_vessel,
    compute_duration,
    metocean_day_counts_for_wells, load_metocean_for_wells,
)
from repositories import rig_link_repo
from repositories import merit_daily_repo
from repositories import audit_repo
from services import merit_sync

from ui.components.shared.activity_chip import (
    WELLS_PAGE_ACTIONS,
    activity_chip_for_vessel,
)
from ui.components.wells.constants import (
    RANGE_DEFAULT,
    RANGE_OPTIONS,
    STATE_FILTER_OPTIONS,
)
from ui.components.wells.range_filter import (
    years_with_data,
    resolve_range,
    well_overlaps_range,
    merit_only_overlaps_range,
    get_vessel_range_code,
    set_vessel_range_code,
    well_matches_search,
    well_matches_state,
)
from ui.components.wells.sync_badge import sync_state_summary_chip
from ui.components.wells.merit_timeline import merit_timeline
from ui.components.wells.refresh_button import refresh_button
from ui.components.wells.sparklines import merit_to_metocean_keys
from ui.components.wells.timeline_bar import timeline_bar
from ui.components.wells.well_row import render_well_row


def render_vessel_sections(
    by_vessel: dict[str, list[dict]],
    filter_state: dict,
) -> None:
    """Render the filtered list of vessel sections."""
    selected_vessel = filter_state.get("vessel", "all")
    search_q = (filter_state.get("search") or "").strip().lower()
    state_code = filter_state.get("state", "all")

    # Apply vessel filter at the top — fastest cut.
    if selected_vessel != "all" and selected_vessel in by_vessel:
        vessels_to_show = {selected_vessel: by_vessel[selected_vessel]}
    elif selected_vessel != "all":
        vessels_to_show = {}
    else:
        vessels_to_show = dict(by_vessel)

    # Quick global-empty check. If search/state match nothing
    # anywhere, show a single page-level empty state.
    if search_q or state_code != "all":
        any_match = any(
            (well_matches_search(w, search_q)
             and well_matches_state(w, state_code))
            for vwells in vessels_to_show.values()
            for w in vwells
        )
        if not any_match:
            with card():
                empty_state(
                    "No wells match the current filters.",
                    "filter_alt_off",
                )
                if search_q:
                    ui.label(
                        f"Search: '{search_q}'"
                    ).style(
                        f"font-size:11px; color:{C['text_muted']}; "
                        "text-align:center; margin-bottom:4px;"
                    )
                if state_code != "all":
                    state_label = next(
                        (l for c, l in STATE_FILTER_OPTIONS
                         if c == state_code),
                        state_code,
                    )
                    ui.label(
                        f"State: {state_label}"
                    ).style(
                        f"font-size:11px; color:{C['text_muted']}; "
                        "text-align:center; margin-bottom:12px;"
                    )
            return

    # Per-vessel render. Skip vessels with zero matches.
    for vessel_name, vessel_wells in vessels_to_show.items():
        if search_q or state_code != "all":
            any_match = any(
                (well_matches_search(w, search_q)
                 and well_matches_state(w, state_code))
                for w in vessel_wells
            )
            if not any_match:
                continue
        _vessel_section_refreshable(
            vessel_name, vessel_wells,
            search_q=search_q,
            state_code=state_code,
            filter_state=filter_state,
        )


def _vessel_section_refreshable(
    vessel_name, wells,
    search_q: str = "",
    state_code: str = "all",
    filter_state: dict | None = None,
):
    """Wrap _vessel_section in a ui.refreshable so the Merit
    refresh button can trigger a redraw of just this section.

    `search_q` and `state_code` are page-level filters from the
    sticky toolbar. They're captured by the closure so that a
    Merit refresh (which re-reads wells from the DB) keeps the
    same filter applied — without this, refreshing would briefly
    show all wells then re-filter on the next page refresh.

    `filter_state` is the full page-level filter dict, captured
    by the closure so the inner refreshable has access to the
    per-well Merit-overlay hide flags (and any other transient
    page state) without needing a re-read on every redraw.

    Performance: the FIRST call to inner() uses the wells passed
    in by the caller (already loaded by find_confirmed() at the
    page handler level). Subsequent calls -- triggered by the
    per-vessel Merit refresh button -- re-query from the DB so
    the post-refresh data reflects fresh sync state. The flag
    `_first_render` toggles after the first call.
    """
    # All wells in `wells` are from the same vessel (the caller
    # groups by vessel before calling us). Capture the vessel_id
    # once so the refresh closure can do a single bulk query
    # rather than N find_by_id calls.
    vessel_id = wells[0].get("vessel_id") if wells else None

    # Closure state — a mutable flag tracks whether this is the
    # initial render. Using a list-of-one-bool because nonlocal
    # would require Python 3.x semantics that NiceGUI's @refreshable
    # decorator might handle inconsistently across refresh calls.
    state = {"first": True}

    @ui.refreshable
    def inner():
        if state["first"]:
            # First render: use the pre-loaded wells from the page
            # handler. This avoids a redundant query that returns
            # the exact same data as find_confirmed() already gave
            # us. With N vessels this saves N queries per page load.
            refreshed = wells
            state["first"] = False
        elif vessel_id is not None:
            # Subsequent renders (Merit refresh button): re-query
            # from DB to see the new sync state. One query that
            # returns this vessel's wells, vs. N find_by_id calls.
            refreshed = find_confirmed_by_vessel(vessel_id)
        else:
            # Edge case: empty wells list. Shouldn't happen since
            # the caller only calls us with at least one well, but
            # be defensive.
            refreshed = []
        _vessel_section(
            vessel_name, refreshed,
            on_refreshed=inner.refresh,
            search_q=search_q,
            state_code=state_code,
            filter_state=filter_state,
        )
    inner()


def _vessel_section(
    vessel_name, wells, on_refreshed=None,
    search_q: str = "",
    state_code: str = "all",
    filter_state: dict | None = None,
):
    """One vessel block with timeline + well cards.

    If the vessel is linked to Merit (via rig_link_repo), also shows:
        * The Merit comparison strip (dual timeline) above the
          internal timeline
        * A refresh button in the vessel header
        * Per-well sync state badges on each well row

    `search_q` and `state_code` are page-level filters that compose
    with the per-vessel time-range filter via AND. A well must
    match all three to render in the list below the timelines.

    `filter_state` is the full page-level filter dict. We pass it
    through to the well rows so the per-card Merit-overlay toggle
    has somewhere to read/write its hide flag.
    """
    # Defensive resort. find_confirmed() already orders ASC, but
    # a future caller path or refactor could change that — and the
    # rest of this function (timeline rendering, numbering) depends
    # on the wells being in chronological order. A no-op when the
    # input is already sorted.
    # Confirmed wells should always have a confirmed_start;
    # detected_start is the fallback for the rare case where it
    # wasn't populated. The empty-string final fallback prevents a
    # TypeError if both are NULL.
    wells = sorted(
        wells,
        key=lambda w: (
            w.get("confirmed_start")
            or w.get("detected_start")
            or ""
        ),
    )

    vid = wells[0].get("vessel_id") if wells else None
    rig_link = rig_link_repo.find_by_vessel_id(vid) if vid else None

    # ── Time-range filter ──
    # Read the per-vessel range code, resolve to concrete dates,
    # then split the wells list into:
    #   * all_wells (the unfiltered list — needed for "All time"
    #     resolution and the years-with-data picker so the user
    #     can still navigate to a year that has no overlap with
    #     the current selection)
    #   * shown_wells (the filtered list rendered below the
    #     timelines AND used as the source-of-truth for the
    #     timeline bars; the bars get clipped by the timeline's
    #     own viewport, but filtering up-front avoids drawing
    #     bars that would be 0% wide)
    range_code = get_vessel_range_code(vid) if vid else RANGE_DEFAULT
    r_start, r_end = resolve_range(range_code, wells)
    all_wells = wells
    # Apply ALL three filters (time-range, search, state) in one
    # pass. They compose with AND — a well must match each filter
    # to render. The two page-level filters (search, state) are
    # passed in by the caller; the time-range filter is per-vessel
    # and lives in app.storage.user.
    shown_wells = [
        w for w in wells
        if well_overlaps_range(w, r_start, r_end)
        and well_matches_search(w, search_q)
        and well_matches_state(w, state_code)
    ]

    # Stable per-well index. A well's number is its position in
    # the vessel's full timeline (ASC by start), and stays the
    # same regardless of which time-range filter is active.
    # Without this, switching from "Last 6 months" to "All time"
    # would renumber the survivors (W1, W2 → W3, W4 for the same
    # wells), shifting palette colors and breaking visual identity.
    original_idx_by_id: dict[int, int] = {
        w["id"]: i for i, w in enumerate(all_wells, 1)
    }

    # Load cached sync state once per vessel. Returned as
    # SyncSummary or None.
    sync_summary = (
        merit_sync.load_cached_sync(vid)
        if (vid and rig_link)
        else None
    )

    # gap:0 collapses the Quasar card's default flex gap between
    # children so vessel header → range toolbar → timelines → rows
    # all sit flush against each other. Each child controls its
    # own spacing via padding + border-bottom.
    #
    # The id="vessel-{vid}" anchor matches what the jump-strip
    # links to (#vessel-{vid}). Sticky toolbar (~80-100px tall)
    # would otherwise overlap the top of the section — `scroll-
    # margin-top` offsets the scroll target so the section
    # heading isn't obscured.
    vessel_card = card().style(
        "margin-bottom:12px; gap:0; "
        "scroll-margin-top:120px;"
    )
    if vid:
        vessel_card = vessel_card.props(f'id="vessel-{vid}"')
    with vessel_card:
        # Vessel header — single row, white background, compact.
        # No sidebar-tinted bg and no heavy refresh button; the
        # activity chip sits right after
        # the sync-counts cluster for quick "who last touched this?"
        # readability.
        with ui.row().classes("w-full items-center").style(
            f"padding:12px 16px; border-bottom:1px solid {C['border']}; "
            f"background:#ffffff; gap:12px; width:100%;"
        ):
            ui.icon("directions_boat").style(
                f"font-size:18px; color:{C['sidebar']};"
            )
            ui.label(vessel_name).style(
                f"font-size:14px; font-weight:700; color:{C['text']};"
            )

            # Sync summary chip — only if linked and we have a
            # cached sync.
            if sync_summary is not None:
                sync_state_summary_chip(sync_summary.counts)

            # Vessel-level activity chip — "who did the last thing
            # on this vessel?" Shows up as a small avatar with
            # popover. The popover history is filtered to VESSEL-
            # level actions (re-detection, monitor toggle, sync
            # refresh, rig link). Falls back gracefully when there's
            # no audit row.
            if vid:
                activity_chip_for_vessel(int(vid), chip_size="sm")

            ui.element("div").style("flex:1;")

            # Count text — plain (no chip background, designer's
            # approach is to keep it as quiet text).
            if len(shown_wells) == len(all_wells):
                count_text = f"{len(all_wells)} of {len(all_wells)} wells"
            else:
                count_text = (
                    f"{len(shown_wells)} of "
                    f"{len(all_wells)} wells"
                )
            ui.label(count_text).style(
                f"font-size:11px; color:{C['text_muted']};"
            )

            # Refresh chip ("↻ 1h ago") — only when linked.
            if vid and rig_link is not None:
                refresh_button(
                    vessel_id=vid,
                    last_checked_utc=(
                        sync_summary.checked_at_utc if sync_summary else None
                    ),
                    on_refreshed=(on_refreshed or (lambda: None)),
                )

            # Open vessel link — same visual format as the detail
            # page's "← Wells" / vessel breadcrumb links: 13px /
            # 500 / primary blue, inline-flex with a material
            # arrow icon to mirror the back-link styling.
            if vid:
                with ui.link(target=f"/vessels/{vid}").style(
                    "text-decoration:none; "
                    f"color:{C['primary']}; font-size:13px; "
                    "font-weight:500; "
                    "display:inline-flex; align-items:center; "
                    "gap:4px; white-space:nowrap;"
                ):
                    ui.label("Open vessel").style(
                        f"color:{C['primary']}; font-size:13px; "
                        "font-weight:500;"
                    )
                    ui.icon("arrow_forward").style(
                        f"font-size:16px; color:{C['primary']};"
                    )
        # ── Timelines panel ──────────────────────────────
        # Single visual frame containing: range bar, Merit
        # comparison (if linked), and MetOcean operations timeline.
        # Designer's pattern: one shared panel so the three sections
        # read as a unified "this vessel's timeline view" block
        # rather than three separate widgets.
        with ui.element("div").style(
            f"background:#fafbfc; "
            f"border-bottom:1px solid {C['border']}; width:100%;"
        ):
            # Range-filter toolbar. Lives at the top of the panel
            # so the user reads "this vessel → showing this range
            # → here's what's in that range." Only shown when vid
            # is set (defensive — should always be set in practice).
            if vid:
                _range_toolbar(
                    vid, range_code, all_wells,
                    on_refreshed=on_refreshed,
                )

            # Merit comparison strip — only if linked AND we have
            # a cached sync. If linked but never synced, show a
            # subtle prompt to click Refresh.
            if rig_link is not None:
                if sync_summary is not None:
                    # Build a range-filtered copy of the sync
                    # summary so the dual timeline only draws bars
                    # for wells/ops overlapping the current
                    # viewport. Without this, the timeline would
                    # draw bars for ALL wells in the cached sync —
                    # even ones we filtered out of the list below —
                    # and they'd overlap each other since they're
                    # all positioned within the clamped viewport.
                    #
                    # We use dataclasses.replace to keep the rest
                    # of the summary (rig_name, counts,
                    # checked_at_utc) intact. counts stays as the
                    # unfiltered counts so the vessel-header chip
                    # shows the true vessel-wide state, not the
                    # filtered view.
                    shown_well_ids = {w["id"] for w in shown_wells}
                    filtered_metocean = [
                        row for row in sync_summary.metocean_wells
                        if row.well_id in shown_well_ids
                    ]
                    filtered_merit_only = [
                        m for m in sync_summary.merit_only
                        if merit_only_overlaps_range(m, r_start, r_end)
                    ]
                    filtered_summary = _dc_replace(
                        sync_summary,
                        metocean_wells=filtered_metocean,
                        merit_only=filtered_merit_only,
                    )
                    merit_timeline(
                        filtered_summary,
                        range_start=r_start, range_end=r_end,
                        idx_by_id=original_idx_by_id,
                    )
                else:
                    _not_yet_synced_prompt(rig_link.merit_rig_name)
            elif vid:
                _unlinked_prompt(vid)

            # MetOcean-only timeline (single track, palette colors).
            # Same range clamping as the dual timeline above. Has
            # its own header section ("METOCEAN OPERATIONS / Detected
            # wells, palette matches row badges") via timeline_bar.
            timeline_bar(
                shown_wells,
                range_start=r_start, range_end=r_end,
                idx_by_id=original_idx_by_id,
            )

        # If the filter excluded everything, show a placeholder
        # where the well list would normally be.
        if not shown_wells:
            with ui.element("div").style(
                f"padding:32px 16px; text-align:center; "
                f"color:{C['text_muted']}; font-size:13px;"
            ):
                ui.icon("filter_alt_off").style(
                    f"font-size:24px; color:{C['text_hint']}; "
                    "display:block; margin:0 auto 8px;"
                )
                ui.label(
                    "No wells in the selected time range."
                ).style("font-style:italic;")
                if len(all_wells) > 0:
                    ui.label(
                        f"This vessel has {len(all_wells)} well(s) "
                        "outside this range — switch to a wider "
                        "range to see them."
                    ).style(
                        f"font-size:11px; color:{C['text_hint']}; "
                        "margin-top:4px;"
                    )
            return  # Nothing left to render

        # Well rows.
        #
        # Performance note: rendering N well rows used to issue
        # 3*N queries (coverage count, weather rows, audit rows)
        # at the request rate of one round-trip per row. For a
        # typical vessel with 4-8 wells this was fine. For the
        # whole-page render the costs added up: ~108 queries for
        # the example fleet of 9 vessels.
        #
        # Batched: three bulk queries (one per data type) replace
        # the per-row queries. Each returns {well_id: data} and the
        # per-row code reads from the dict.
        well_ids = [w["id"] for w in shown_wells]
        day_counts = metocean_day_counts_for_wells(well_ids)
        data_by_id = load_metocean_for_wells(well_ids)

        # Merit cache rows. Bulk-load alongside MetOcean
        # data — single query, dict of {well_id: list[rows]}. Empty
        # list for wells without cached Merit data (unlinked, or
        # never synced since the cache was introduced). The per-row
        # code below renders the Merit overlay only when this dict
        # has data AND the vessel is Merit-linked.
        merit_data_by_id = merit_daily_repo.load_bulk_for_wells(well_ids)
        # Companion count query — same pattern as
        # metocean_day_counts_for_wells. Used for the Merit
        # coverage bar rendered next to the MetOcean coverage bar.
        merit_day_counts = merit_daily_repo.day_counts_for_wells(well_ids)

        # Audit rows for the activity chip. Now prefetched for ALL
        # wells, not just Merit-linked ones — every well shows an
        # activity chip (or its empty-state placeholder), so the
        # batch query is always useful. The filter keeps the chip's
        # view scoped to WELLS_PAGE_ACTIONS (Merit ops + weather
        # fetches); other audit kinds stay hidden.
        audit_by_id = audit_repo.find_for_wells(
            well_ids, limit_per=1,
        )
        allowed = set(WELLS_PAGE_ACTIONS)
        for wid_str, rows in list(audit_by_id.items()):
            audit_by_id[wid_str] = [
                r for r in rows if r.get("action") in allowed
            ]

        # Numbering uses the well's STABLE original index (its
        # position in the unfiltered vessel timeline). A well stays
        # "Well 3" regardless of which range filter hides or shows
        # its siblings. Palette color follows the stable index too.
        for w in shown_wells:
            orig_idx = original_idx_by_id[w["id"]]
            colour = WELL_PALETTE[(orig_idx - 1) % len(WELL_PALETTE)]
            # Compute duration for the percentage; bulk fetcher
            # returned raw counts so we divide here.
            duration = max(compute_duration(w), 1)
            count = day_counts.get(w["id"], 0)
            cov = min(100, int(count / duration * 100))
            data = data_by_id.get(w["id"], [])
            merit_data = merit_to_metocean_keys(
                merit_data_by_id.get(w["id"], [])
            )
            # Merit coverage parallels MetOcean coverage: the count
            # is "days Merit has cached for this well" divided by
            # the well's total duration. Both bars get rendered
            # together in coverage_panel as an overlay (solid
            # MetOcean fill, outlined Merit border) using the same
            # visual grammar as the sparklines above.
            merit_count = merit_day_counts.get(w["id"], 0)
            merit_cov = min(100, int(merit_count / duration * 100))
            is_last = (w is shown_wells[-1])
            render_well_row(
                w, orig_idx, colour, cov, data, is_last,
                is_linked=(rig_link is not None),
                on_refreshed=on_refreshed,
                audit_rows=audit_by_id.get(str(w["id"]), []),
                merit_data=merit_data,
                merit_coverage=merit_cov,
                merit_days_with=merit_count,
                filter_state=filter_state,
            )


def _range_toolbar(
    vessel_id: int,
    current_code: str,
    all_wells: list[dict],
    on_refreshed=None,
) -> None:
    """Compact toolbar for picking the time-range filter.

    Renders the three fixed options as small pill-shaped toggle
    buttons matching the rest of the app's compact-label aesthetic
    (e.g. the status badges on review.py, the sync state chip).
    Plus a year picker dropdown for jumping to a specific calendar
    year — only shown when the vessel data spans ≥ 2 years.

    Selecting any option persists to app.storage.user, then triggers
    the on_refreshed callback so the parent ui.refreshable
    re-renders the whole vessel section.

    Visual contract: the toolbar is short (24px tall), low-key
    (gray inactive, navy active), no Quasar default elevation or
    wide padding. Designed to feel like a filter, not a primary
    action.
    """
    if on_refreshed is None:
        on_refreshed = lambda: None

    def _apply(code: str) -> None:
        if not code:
            return
        set_vessel_range_code(vessel_id, code)
        on_refreshed()

    with ui.row().classes("w-full items-center").style(
        # Tight padding — designer's pattern. The panel above and
        # the Merit comparison below provide visual separation via
        # their borders; we don't need our own.
        f"padding:6px 14px; "
        "gap:8px; width:100%; flex-wrap:nowrap;"
    ):
        # Date-range label (e.g. "Nov 25 — May 26"). Reads as
        # caption text on the left, then pills float right.
        # Designer's pattern: orient first, control second.
        r_start_lbl, r_end_lbl = resolve_range(current_code, all_wells)
        def _fmt_month(d):
            # Full month name + 4-digit year, e.g. "January 2025".
            # Used in the date-range header above the timelines.
            if isinstance(d, _date_cls):
                return d.strftime("%B %Y")
            return ""
        ui.label(
            f"{_fmt_month(r_start_lbl)} to {_fmt_month(r_end_lbl)}"
        ).classes("tabnum").style(
            f"font-size:12px; font-weight:700; color:{C['text']};"
        )

        ui.element("div").style("flex:1;")

        # Pills float right — matches the designer's RangePills layout.

        # Pill-style chips. We use ui.element('span') with explicit
        # styling rather than ui.button — Quasar buttons have
        # built-in elevation, ripple, and large default padding
        # that don't match the surrounding pill aesthetic. A styled
        # span with on-click is closer to what we want.
        for code, label in RANGE_OPTIONS:
            is_active = (current_code == code)
            if is_active:
                bg = C["sidebar"]
                fg = "#ffffff"
                border = C["sidebar"]
            else:
                bg = "#ffffff"
                fg = C["text_muted"]
                border = C["border"]
            chip = ui.element("span").style(
                f"display:inline-flex; align-items:center; "
                f"padding:3px 9px; border-radius:4px; "
                f"background:{bg}; color:{fg}; "
                f"border:1px solid {border}; "
                f"font-size:11px; font-weight:600; "
                f"cursor:pointer; user-select:none; "
                f"transition:background 0.12s, color 0.12s;"
            )
            with chip:
                ui.label(label)
            chip.on("click", lambda _, c=code: _apply(c))

        # Year picker. Only show when there are ≥ 2 years of data
        # (single-year case is already covered by "All time").
        # Two design quirks of ui.select made this trickier than
        # the vessel dropdown:
        #   * Quasar's `label="Year"` is a FLOATING label — it
        #     shows above the value once a value is selected,
        #     producing two-line layout "Year / 2025" inside the
        #     wrapper. We don't want that. Solution: drop the
        #     label prop and render "Year:" as a static prefix
        #     inside the wrapper. Selected value shows alone next
        #     to it.
        #   * When the wrapper goes to the active (navy) state,
        #     the wrapper's `color: white` doesn't cascade through
        #     Quasar's internal q-field__native element. Add the
        #     `wells-pill-select-active` class (defined in the
        #     shared CSS in filter_toolbar) when active to force
        #     white on Quasar's inner text + icon.
        years = years_with_data(all_wells)
        if len(years) >= 2:
            current_year = None
            if current_code.startswith("year:"):
                try:
                    current_year = int(current_code.split(":", 1)[1])
                except (ValueError, IndexError):
                    pass

            is_year_active = current_code.startswith("year:")
            if is_year_active:
                wrap_bg = C["sidebar"]
                wrap_fg = "#ffffff"
                wrap_border = C["sidebar"]
            else:
                wrap_bg = "#ffffff"
                wrap_fg = C["text_muted"]
                wrap_border = C["border"]

            year_options: dict[str, str] = {
                f"year:{y}": str(y) for y in years
            }

            # The scoped CSS that fixes Quasar's vertical-centering
            # inside our pill wrappers (defined in filter_toolbar).
            # Same key as filter_toolbar so that whichever renders
            # first wins, and the other is a free no-op. Critical
            # on a multi-vessel page since this function runs once
            # per vessel.
            from ui.components.wells.inject_once import inject_once
            inject_once("wells-pill-select", """
                <style>
                  .wells-pill-select .q-field__control,
                  .wells-pill-select .q-field__native,
                  .wells-pill-select .q-field__inner {
                    min-height: 0 !important;
                    padding: 0 !important;
                    line-height: 1.2 !important;
                  }
                  .wells-pill-select .q-field__marginal {
                    height: auto !important;
                  }
                  .wells-pill-select .q-field--dense .q-field__bottom {
                    display: none !important;
                  }
                  .wells-pill-select-active .q-field__native,
                  .wells-pill-select-active .q-field__native > * {
                    color: #ffffff !important;
                  }
                  .wells-pill-select-active .q-icon {
                    color: #ffffff !important;
                  }
                </style>
            """)

            classes = "wells-pill-select"
            if is_year_active:
                classes += " wells-pill-select-active"

            with ui.element("div").classes(classes).style(
                f"display:inline-flex; align-items:center; gap:4px; "
                f"background:{wrap_bg}; "
                f"border:1px solid {wrap_border}; border-radius:4px; "
                f"padding:0 8px; height:24px; min-width:88px;"
            ):
                # Static "Year:" prefix — replaces Quasar's
                # floating label so we always see "Year: <value>"
                # on one line.
                ui.label("Year:").style(
                    f"font-size:11px; font-weight:600; "
                    f"color:{wrap_fg}; flex-shrink:0;"
                )
                ui.select(
                    options=year_options,
                    value=(
                        f"year:{current_year}"
                        if current_year in years
                        else None
                    ),
                    on_change=lambda e: _apply(e.value) if e.value else None,
                ).props(
                    'borderless dense options-dense hide-bottom-space'
                ).style(
                    f"flex:1; font-size:11px; font-weight:600; "
                    f"color:{wrap_fg};"
                )


def _not_yet_synced_prompt(rig_name: str) -> None:
    """Subtle prompt shown when vessel is linked but sync has never run."""
    with ui.element("div").style(
        f"padding:12px 16px; border-top:1px solid {C['border']}; "
        f"border-bottom:1px solid {C['border']}; "
        "display:flex; align-items:center; gap:8px;"
    ):
        ui.icon("sync_problem").style(
            f"font-size:16px; color:{C['text_muted']};"
        )
        ui.label(
            f"Linked to Merit rig '{rig_name}'. Click Refresh to see "
            "the sync state."
        ).style(
            f"font-size:12px; color:{C['text_muted']};"
        )


def _unlinked_prompt(vessel_id: int) -> None:
    """Subtle prompt shown when vessel has no Merit link."""
    with ui.element("div").style(
        f"padding:12px 16px; border-top:1px solid {C['border']}; "
        f"border-bottom:1px solid {C['border']}; "
        "display:flex; align-items:center; gap:8px;"
    ):
        ui.icon("link_off").style(
            f"font-size:16px; color:{C['text_hint']};"
        )
        ui.label(
            "Not linked to a Merit rig — link from the vessel drawer "
            "to see sync state for these wells."
        ).style(
            f"font-size:12px; color:{C['text_hint']}; font-style:italic;"
        )
