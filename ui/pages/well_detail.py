"""
ui/pages/well_detail.py — Detail page for a single confirmed well
(/wells/{well_id}).

Two-column Inspector layout:
  * 320px left rail — title tile, operation card, weather-coverage
    card with fetch button, peak conditions card, last-activity
    card pinned to the bottom.
  * 1fr main column — nav strip (back link, Merit refresh, Prev/
    Next siblings), per-metric charts with Merit overlay, daily
    data table.

Public entry point: well_detail_page(well). Called from
ui.pages.wells.register's /wells/{well_id} route handler after it
validates the well exists and is in the "confirmed" status.
"""

from nicegui import ui, run

from services.stormglass import fetch_metocean_for_well
from ui.layout import page_layout
from ui.styles import C
from ui.components.shared.cards import card, empty_state
from repositories.well_repo import (
    find_confirmed, find_confirmed_by_vessel, load_metocean,
    compute_duration,
)
from repositories import rig_link_repo
from repositories import merit_daily_repo
from services import merit_sync
from ui.middleware.auth import audit_action

from ui.components.shared.activity_chip import (
    activity_chip_for_well, WELL_DETAIL_ACTIONS,
)
from ui.components.shared.well_dates import short_date
from ui.components.wells.sync_badge import sync_badge
from ui.components.wells.refresh_button import refresh_button
from ui.components.wells.coverage_panel import coverage_panel
from ui.components.wells.detail_rail import (
    rail_section, rail_row, peak_tile,
)
from ui.components.wells.sparklines import merit_to_metocean_keys
from ui.components.wells.weather_chart import (
    weather_charts_overlay, weather_table,
)


def well_detail_page(well):
    """Full weather detail for a single well."""
    well_id = well["id"]
    is_ongoing = bool(well.get("is_ongoing"))
    duration = max(compute_duration(well), 1)
    # Note: weather data and coverage % are read inside their own
    # refreshables below, not at page-load. This lets the "Fetch
    # weather" button refresh the coverage bar and chart section
    # independently without re-rendering the whole page header.

    title = well["well_name"] or "Unnamed well"
    start = well["confirmed_start"] or well["detected_start"] or "—"
    end = (
        None if is_ongoing
        else (well["confirmed_end"] or well["detected_end"])
    )

    # Counts for the toolbar subtitle ("N confirmed · M vessels").
    # These mirror the wells-page top strip so the user feels the
    # same global signal across pages.
    _all_confirmed = find_confirmed()
    _confirmed_count = len(_all_confirmed)
    _vessel_count = len({
        w["vessel_id"] for w in _all_confirmed
        if w.get("vessel_id") is not None
    })

    with page_layout(
        "Wells",
        "",
        active_nav="/wells",
        show_header=False,
    ):

        # ── Top toolbar (full-page width) ──
        # Replaces page_layout's default title row. Matches the
        # WellDetailInspector reference's UtilityBarA exactly:
        #
        #   ┌────────────────────────────────────────────────────────┐
        #   │ Wells  16 confirmed · 4 vessels      ← Wells › Aquila › 7-BR-91A-RJS │
        #   └────────────────────────────────────────────────────────┘
        #
        # Sticky to the top of the scroll container. White
        # background, 1px border-bottom. Negative left/right
        # margins (-100px) overcome page_layout's body padding
        # (20px 100px) so the bar extends edge-to-edge; the
        # internal padding then restores the same horizontal
        # gutter so labels line up with the grid content below.
        # `margin-top: -20px` cancels the body's top padding so
        # the toolbar sits flush against the top of the body
        # column.
        with ui.element("div").style(
            f"background:#fff; "
            f"border-bottom:1px solid {C['border']}; "
            # Span the full content area regardless of the body
            # container's horizontal padding. `width:calc(100% +
            # 200px)` with `margin-left:-100px` extends 100px to
            # each side, exactly cancelling the body's
            # `padding:20px 100px`. `margin-top:-20px` cancels the
            # body's top padding so the toolbar sits flush.
            "position:relative; "
            "width:calc(100% + 200px); "
            "margin:-20px -100px 16px -100px; "
            "padding:14px 100px 12px; "
            "box-sizing:border-box;"
        ):
            with ui.row().style(
                "width:100%; align-items:baseline; gap:16px; "
                "flex-wrap:wrap;"
            ):
                # ── Left: "Wells" h1 + counts subtitle ──
                ui.label("Wells").style(
                    f"font-size:20px; font-weight:700; "
                    f"color:{C['text']}; letter-spacing:-0.3px; "
                    "margin:0; line-height:1;"
                )
                ui.label(
                    f"{_confirmed_count} confirmed "
                    f"\u00b7 {_vessel_count} vessels"
                ).style(
                    f"font-size:12px; color:{C['text_muted']}; "
                    "font-weight:500; line-height:1;"
                )

                # Spacer pushes the breadcrumb to the right edge.
                ui.element("div").style("flex:1;")

                # ── Right: breadcrumb ──
                # "\u2190 Wells" link + "\u203a" sep + vessel link +
                # "\u203a" sep + well name (plain text).
                with ui.row().style(
                    "align-items:center; gap:0; white-space:nowrap;"
                ):
                    # ← Wells — same visual format as the nav strip
                    # back link below (icon + label, inline-flex,
                    # 13px / 500 / primary blue).
                    with ui.link(target="/wells").style(
                        "text-decoration:none; "
                        f"color:{C['primary']}; font-size:13px; "
                        "font-weight:500; "
                        "display:inline-flex; align-items:center; "
                        "gap:4px; white-space:nowrap;"
                    ):
                        ui.icon("arrow_back").style(
                            f"font-size:16px; color:{C['primary']};"
                        )
                        ui.label("Wells").style(
                            f"color:{C['primary']}; font-size:13px; "
                            "font-weight:500;"
                        )
                    ui.label("\u203a").style(
                        f"color:{C['text_hint']}; margin:0 8px; "
                        "font-size:13px;"
                    )
                    if well.get("vessel_id"):
                        ui.link(
                            well["vessel_name"] or "Vessel",
                            f"/vessels/{well['vessel_id']}",
                        ).style(
                            "text-decoration:none; "
                            f"color:{C['primary']}; font-size:13px; "
                            "font-weight:500;"
                        )
                    else:
                        ui.label(well["vessel_name"] or "Vessel").style(
                            f"color:{C['text_muted']}; "
                            "font-size:13px; font-weight:500;"
                        )
                    ui.label("\u203a").style(
                        f"color:{C['text_hint']}; margin:0 8px; "
                        "font-size:13px;"
                    )
                    ui.label(title).style(
                        f"color:{C['text']}; "
                        "font-size:13px; font-weight:500;"
                    )

        # ── Compute prev/next siblings for the nav strip ──
        # The actual nav strip is rendered INSIDE the main column
        # (per the inspector reference), not above the grid.
        #
        # Prev/Next: arrows to navigate to the previous/next well
        # IN THE SAME VESSEL, by start-date ASC. Disabled at the
        # ends. Useful for reviewing multiple wells on one vessel
        # back-to-back without round-tripping through /wells.
        siblings = (
            find_confirmed_by_vessel(int(well["vessel_id"]))
            if well.get("vessel_id") else []
        )
        cur_pos = next(
            (i for i, w in enumerate(siblings) if w["id"] == well_id),
            None,
        )
        # Use explicit `is not None` rather than truthy `cur_pos` —
        # otherwise `cur_pos == 0` (the first well) would fail the
        # check and incorrectly return None for prev_well even when
        # we wanted it.
        prev_well = (
            siblings[cur_pos - 1]
            if cur_pos is not None and cur_pos > 0
            else None
        )
        next_well = (
            siblings[cur_pos + 1]
            if cur_pos is not None and cur_pos + 1 < len(siblings)
            else None
        )

        # ── Inspector grid: 320px rail + 1fr main column ──
        #
        # Mirrors the WellDetailInspector reference exactly:
        #
        #   Left rail (320px):
        #     - Title tile        4px accent + vessel eyebrow + well
        #                          name + status/ongoing badges
        #     - Operation         Started / Ended / Duration / etc.
        #     - Weather coverage  MO + Merit overlay + Fetch button
        #     - Peak conditions   Flattened tiles, no card-in-card
        #
        #   Main column (1fr):
        #     - Nav strip         "\u2190 Wells" back link + Merit
        #                          refresh chip + Prev/Next buttons
        #     - Charts            One per metric, MetOcean fill +
        #                          Merit line overlay
        #     - Daily data table
        #
        # No full "Wells \u203a Vessel \u203a Well" breadcrumb above
        # the grid — the title tile carries the well name, and the
        # "\u2190 Wells" link inside the main column gives single-click
        # navigation back. Removes the duplication the previous layout
        # had (page_layout title + above-grid breadcrumb + title tile
        # all naming the same well).


        # ── Refreshables ──
        # Coverage card (left rail) and weather_section (main column)
        # are both wrapped in ui.refreshable so the fetch button
        # below and the Merit refresh chip in the breadcrumb row
        # update them independently. Defined BEFORE the layout so
        # both columns can call them at the right grid position.
        @ui.refreshable
        def coverage_section():
            fresh = load_metocean(well_id)
            mo_count = len(fresh)
            mo_pct = min(100, int(mo_count / duration * 100))
            # Merit-side coverage from the cache.
            merit_rows_for_cov = merit_daily_repo.load_for_well(well_id)
            me_count = len(merit_rows_for_cov)
            me_pct = min(100, int(me_count / duration * 100))
            # The wells-page coverage panel already does this exact
            # overlay rendering. Reuse it so the visual treatment is
            # identical between the list and detail pages.
            coverage_panel(
                mo_pct, mo_count, duration,
                merit_pct=me_pct,
                merit_days_with=me_count,
                show_merit=bool(merit_rows_for_cov),
            )

        @ui.refreshable
        def weather_section():
            data = load_metocean(well_id)
            merit_rows = merit_daily_repo.load_for_well(well_id)
            merit_data = merit_to_metocean_keys(merit_rows)

            if not data and not merit_data:
                with card():
                    empty_state(
                        "No weather data yet. Click Fetch above.",
                        "cloud",
                    )
                return

            # Single chart per metric with MetOcean fill + Merit
            # line overlay. Replaces the previous two-section
            # rendering (parallel MetOcean and Merit chart blocks).
            weather_charts_overlay(well, data, merit_data)

            # Daily data table — MetOcean-only (the chart is the
            # comparison surface; the table is the precise-read
            # surface for our data). If both are absent, fall back
            # to whatever side has data.
            if data:
                weather_table(data, well)
            elif merit_data:
                # Merit-only fallback when MetOcean has nothing.
                weather_table(merit_data, well)

        # Fetch handler — declared up here so coverage_section AND
        # weather_section both refresh on success.
        #
        # The fetch_msg label gets created INSIDE the rail card
        # body further down (so it sits visually with the fetch
        # button). We use a dict as a forward reference so the
        # handler closes over the holder, and we assign the actual
        # ui.label into holder["el"] inside the rail card.
        fetch_msg_holder: dict = {"el": None}

        def _set_fetch_msg(text: str, color: str | None = None):
            """Update the fetch-status label if it exists."""
            el = fetch_msg_holder.get("el")
            if el is None:
                return
            el.set_text(text)
            colour = color or C["text_muted"]
            el.style(
                f"font-size:11px; color:{colour}; "
                "display:inline-block; margin-top:2px;"
            )

        async def fetch():
            _set_fetch_msg("Fetching\u2026")
            try:
                result = await run.io_bound(
                    fetch_metocean_for_well, well_id,
                )
            except Exception as e:
                _set_fetch_msg("\u2717 Error fetching.", C["danger"])
                ui.notify("Fetch failed.", type="negative")
                audit_action(
                    "stormglass_fetch_manual",
                    target_type="well",
                    target_id=well_id,
                    success=False,
                    error_message=f"{type(e).__name__}: {e}",
                )
                return
            if result["success"]:
                _set_fetch_msg(
                    f"\u2713 {result['fetched']} day(s) fetched.",
                    C["success"],
                )
                ui.notify("Updated.", type="positive")
                audit_action(
                    "stormglass_fetch_manual",
                    target_type="well",
                    target_id=well_id,
                    details={
                        "fetched": result.get("fetched", 0),
                        "errors":  result.get("errors", 0),
                    },
                )
            else:
                _set_fetch_msg(
                    f"\u2717 {result['errors']} error(s).",
                    C["danger"],
                )
                audit_action(
                    "stormglass_fetch_manual",
                    target_type="well",
                    target_id=well_id,
                    success=False,
                    error_message=f"{result.get('errors', 0)} error(s)",
                    details={
                        "fetched": result.get("fetched", 0),
                        "errors":  result.get("errors", 0),
                    },
                )
            coverage_section.refresh()
            peaks_section.refresh()
            weather_section.refresh()

        # ── The grid ──
        # Two columns: 320px left rail, 1fr main column.
        # `align-items: stretch` (the default for CSS grid) so the
        # left rail column stretches vertically to match the main
        # column's height. Inside the rail column, the last card
        # ("Last activity") uses `margin-top: auto` to anchor to
        # the bottom — the remaining vertical space distributes as
        # extra gap above it.
        with ui.element("div").style(
            "display:grid; grid-template-columns:320px 1fr; "
            "gap:20px; width:100%;"
        ):
            # ── LEFT RAIL ──
            # `height:100%` so the column fills its grid cell; the
            # cell already stretches to match the main column.
            with ui.column().style(
                "gap:12px; width:100%; height:100%;"
            ):
                # ── Title tile ──
                # First card in the rail. Matches the inspector
                # reference: 4px top accent band (full width of
                # the card edges) colored by sync state, vessel
                # eyebrow with directions_boat icon, well name
                # (h1, 20px bold), sync badge + ongoing pill on a
                # wrap row. Uses sync_badge with merit_sync_state
                # (NOT status_badge with well["status"]) so the
                # badge reads "Synced / New data / Conflict / Not
                # in Merit" — the Merit-sync signal the user
                # cares about on this page.
                merit_sync_state = well.get("merit_sync_state")
                sync_accent_map = {
                    "synced_current":  C["success"],
                    "synced_new_data": C["primary"],
                    "conflict":        C["danger"],
                    "unpushed":        C["text_muted"],
                }
                tile_accent = sync_accent_map.get(
                    merit_sync_state, C["sidebar"],
                )

                with ui.element("div").style(
                    f"background:#fff; border:1px solid {C['border']}; "
                    "border-radius:8px; overflow:hidden; "
                    "box-shadow:0 1px 0 rgba(16,24,40,0.03); "
                    "width:100%;"
                ):
                    # 4px top accent strip — spans card width.
                    ui.element("div").style(
                        f"height:4px; background:{tile_accent};"
                    )
                    # Inner content — padded so labels line up
                    # with rail rows below.
                    with ui.column().style(
                        "padding:14px 16px 16px; gap:8px; width:100%;"
                    ):
                        # Vessel eyebrow
                        with ui.row().style(
                            "align-items:center; gap:6px;"
                        ):
                            ui.icon("directions_boat").style(
                                f"font-size:13px; "
                                f"color:{C['text_muted']};"
                            )
                            ui.label(
                                (well["vessel_name"] or "").upper()
                            ).style(
                                f"font-size:11px; font-weight:700; "
                                f"color:{C['text_muted']}; "
                                "letter-spacing:0.5px;"
                            )
                        # Well name — the per-record h1
                        ui.label(title).style(
                            f"font-size:20px; font-weight:700; "
                            f"color:{C['text']}; "
                            "letter-spacing:-0.2px; line-height:1.2;"
                        )
                        # Sync badge + ongoing pill on a wrap row
                        with ui.row().style(
                            "align-items:center; gap:8px; "
                            "margin-top:4px; flex-wrap:wrap;"
                        ):
                            sync_badge(merit_sync_state)
                            if is_ongoing:
                                with ui.row().style(
                                    "align-items:center; gap:4px; "
                                    "padding:3px 9px; "
                                    "border-radius:4px; "
                                    "background:#dcfce7; "
                                    "font-size:11px; "
                                    "font-weight:700;"
                                ):
                                    ui.element("div").style(
                                        "width:7px; height:7px; "
                                        "border-radius:4px; "
                                        "background:#16a34a;"
                                    )
                                    ui.label("Ongoing").style(
                                        "color:#15803d; "
                                        "font-size:11px; "
                                        "font-weight:700;"
                                    )

                # Operation card
                with rail_section("Operation", icon="schedule"):
                    with ui.column().style("gap:0; padding:0;"):
                        rail_row("Started", short_date(start))
                        if is_ongoing:
                            rail_row(
                                "Ended",
                                f"ongoing ({duration}d so far)",
                            )
                        else:
                            rail_row("Ended", short_date(end or "\u2014"))
                            rail_row("Duration", f"{duration} days")
                        conf = well.get("confidence")
                        rail_row(
                            "Confidence",
                            f"{int(conf * 100)}%" if conf else "\u2014",
                        )
                        # Coordinates — guard against missing/None
                        # lat/lon (defensive: confirmed wells should
                        # always have them, but a future schema
                        # change or partial row could cause a
                        # TypeError otherwise).
                        lat = well.get("lat")
                        lon = well.get("lon")
                        if lat is not None and lon is not None:
                            coord_str = f"{lat:.3f}, {lon:.3f}"
                        else:
                            coord_str = "\u2014"
                        rail_row("Coordinates", coord_str, last=True)

                # Weather coverage card — MetOcean fill + Merit
                # outline overlay (when Merit has data). The
                # coverage_section refreshable handles the bar +
                # numbers; the fetch button hangs below.
                with rail_section("Weather coverage", icon="cloud_done"):
                    with ui.column().style(
                        "padding:12px 16px 14px; gap:10px; width:100%;"
                    ):
                        coverage_section()
                        # Fetch button — full width per the designer
                        # reference. Triggers Stormglass and refreshes
                        # both the coverage card and the chart section.
                        ui.button(
                            "Fetch weather",
                            icon="cloud_download",
                            on_click=fetch,
                        ).props("unelevated").classes("w-full").style(
                            f"background:{C['sidebar']}; color:#fff; "
                            "border-radius:5px; font-size:12px; "
                            "font-weight:600; height:34px; "
                            "padding:0 12px;"
                        )
                        # Status line (Fetching\u2026 / \u2713 / \u2717).
                        # Hidden until the fetch handler sets text.
                        # Stored in fetch_msg_holder so the handler
                        # can update it from outside this scope.
                        fetch_msg_holder["el"] = ui.label("").style(
                            "display:none;"
                        )

                # Peak conditions card — refreshable so it picks up
                # fresh peaks after a fetch. MetOcean-only; Merit's
                # peaks are readable off the chart line in the main
                # column.
                @ui.refreshable
                def peaks_section():
                    rows = load_metocean(well_id)
                    if not rows:
                        return  # Render nothing if no data; the
                                # coverage card already hints to fetch.
                    metrics = [
                        ("max_current_kts",
                         "Current",        "kts", 2.0, 3.5, "#2563eb"),
                        ("hours_current_over_2kts",
                         "Hours > 2kt",    "hrs", 4,   8,   "#0891b2"),
                        ("max_wave_height_ft",
                         "Wave height",    "ft",  10,  20,  "#059669"),
                        ("wave_period_sec",
                         "Wave period",    "s",   None, None, "#7c3aed"),
                    ]
                    # Find which metrics actually have data so we can
                    # know which is the LAST one (to suppress its
                    # bottom border).
                    rendered: list = []
                    for (
                        key, label, unit, warn, danger, accent
                    ) in metrics:
                        valid = [
                            r[key] for r in rows
                            if r.get(key) is not None
                        ]
                        if not valid:
                            continue
                        rendered.append(
                            (label, max(valid), unit,
                             warn, danger, accent)
                        )
                    if not rendered:
                        return
                    with rail_section(
                        "Peak conditions", icon="trending_up",
                    ):
                        # No inner padding column — tiles are
                        # full-width flat rows separated by 1px
                        # borders, like a list. The rail section
                        # is the only card.
                        for i, (
                            label, peak, unit, warn, danger, accent
                        ) in enumerate(rendered):
                            peak_tile(
                                label, peak, unit,
                                warn, danger, accent,
                                last=(i == len(rendered) - 1),
                            )

                peaks_section()

                # ── Last activity card ──
                # Compact rail card pinned to the BOTTOM of the
                # left rail. `margin-top:auto` makes it consume
                # any leftover vertical space above it, so the
                # rail column visually stretches to match the
                # main column's height (which is usually taller
                # due to the charts). Both columns line up at the
                # bottom edge — no awkward whitespace under the
                # rail.
                #
                # The chip itself opens the paginated history
                # popover (same component used elsewhere).
                last_activity_card = rail_section(
                    "Last activity", icon="history",
                )
                last_activity_card.style("margin-top:auto;")
                with last_activity_card:
                    with ui.row().style(
                        "padding:12px 14px; gap:8px; "
                        "align-items:center; width:100%;"
                    ):
                        activity_chip_for_well(
                            well_id, chip_size="sm",
                            actions=WELL_DETAIL_ACTIONS,
                        )
                        ui.label("click for history").style(
                            f"font-size:11px; color:{C['text_hint']};"
                        )

            # ── MAIN COLUMN ──
            with ui.column().style(
                "gap:12px; width:100%; min-width:0;"
            ):
                # ── Nav strip ──
                # Per the inspector reference: "\u2190 Wells" back
                # link on the left, spacer, Merit refresh chip,
                # then Prev well / Next well buttons on the right.
                # Sits inside the main column so it lines up with
                # the chart cards below.
                with ui.row().style(
                    "align-items:center; gap:8px; "
                    "padding:0 2px 2px; width:100%;"
                ):
                    # Back link — ui.link used as a context manager
                    # so we can place a material icon (arrow_back)
                    # next to the "Wells" label. NiceGUI's ui.link
                    # renders an <a> element; with an empty default
                    # text and children added via `with`, the icon
                    # and label flow inside the anchor.
                    with ui.link(target="/wells").style(
                        "text-decoration:none; "
                        f"color:{C['primary']}; font-size:13px; "
                        "font-weight:500; "
                        "display:inline-flex; align-items:center; "
                        "gap:4px; white-space:nowrap;"
                    ):
                        ui.icon("arrow_back").style(
                            f"font-size:16px; color:{C['primary']};"
                        )
                        ui.label("Wells").style(
                            f"color:{C['primary']}; font-size:13px; "
                            "font-weight:500;"
                        )

                    # Flex spacer pushes everything else to the right.
                    ui.element("div").style("flex:1;")

                    # Merit refresh chip — only when the vessel is
                    # linked. Refreshes all three rail refreshables.
                    vessel_id_for_refresh = well.get("vessel_id")
                    if vessel_id_for_refresh:
                        link_for_refresh = rig_link_repo.find_by_vessel_id(
                            int(vessel_id_for_refresh)
                        )
                        if link_for_refresh is not None:
                            sync_summary_for_refresh = (
                                merit_sync.load_cached_sync(
                                    int(vessel_id_for_refresh)
                                )
                            )
                            refresh_button(
                                vessel_id=int(vessel_id_for_refresh),
                                last_checked_utc=(
                                    sync_summary_for_refresh.checked_at_utc
                                    if sync_summary_for_refresh else None
                                ),
                                on_refreshed=lambda: (
                                    coverage_section.refresh(),
                                    peaks_section.refresh(),
                                    weather_section.refresh(),
                                ),
                            )

                    # Prev / Next buttons — white bordered pills
                    # with material chevron icons, per the inspector
                    # reference. Inert placeholders at the ends keep
                    # the same shape but use opacity:0.6.
                    _btn_style = (
                        f"text-decoration:none; background:#fff; "
                        f"border:1px solid {C['border']}; "
                        f"color:{C['text_2']}; "
                        "border-radius:4px; padding:5px 10px; "
                        "font-size:11px; font-weight:500; "
                        "white-space:nowrap; "
                        "display:inline-flex; align-items:center; "
                        "gap:4px;"
                    )
                    _btn_disabled_style = (
                        f"background:#fff; "
                        f"border:1px solid {C['border']}; "
                        f"color:{C['text_hint']}; "
                        "border-radius:4px; padding:5px 10px; "
                        "font-size:11px; font-weight:500; "
                        "white-space:nowrap; "
                        "opacity:0.55; "
                        "display:inline-flex; align-items:center; "
                        "gap:4px;"
                    )
                    if prev_well:
                        # Prefer the prev well's actual name; fall
                        # back to its 1-indexed sibling position
                        # (cur_pos is 0-indexed so the prev is at
                        # `cur_pos - 1`, which is 1-indexed
                        # `cur_pos`).
                        prev_name = (
                            prev_well.get("well_name")
                            or f"Well {cur_pos}"
                        )
                        with ui.link(
                            target=f"/wells/{prev_well['id']}",
                        ).style(_btn_style).tooltip(
                            f"\u2190 {prev_name}"
                        ):
                            ui.icon("chevron_left").style(
                                f"font-size:14px; color:{C['text_2']};"
                            )
                            ui.label("Prev well").style(
                                f"color:{C['text_2']}; font-size:11px; "
                                "font-weight:500;"
                            )
                    else:
                        with ui.row().style(_btn_disabled_style):
                            ui.icon("chevron_left").style(
                                f"font-size:14px; "
                                f"color:{C['text_hint']};"
                            )
                            ui.label("Prev well").style(
                                f"color:{C['text_hint']}; "
                                "font-size:11px; font-weight:500;"
                            )

                    if next_well:
                        # Next is at 0-indexed cur_pos + 1 = 1-indexed
                        # cur_pos + 2.
                        next_name = (
                            next_well.get("well_name")
                            or f"Well {cur_pos + 2}"
                        )
                        with ui.link(
                            target=f"/wells/{next_well['id']}",
                        ).style(_btn_style).tooltip(
                            f"{next_name} \u2192"
                        ):
                            ui.label("Next well").style(
                                f"color:{C['text_2']}; font-size:11px; "
                                "font-weight:500;"
                            )
                            ui.icon("chevron_right").style(
                                f"font-size:14px; color:{C['text_2']};"
                            )
                    else:
                        with ui.row().style(_btn_disabled_style):
                            ui.label("Next well").style(
                                f"color:{C['text_hint']}; "
                                "font-size:11px; font-weight:500;"
                            )
                            ui.icon("chevron_right").style(
                                f"font-size:14px; "
                                f"color:{C['text_hint']};"
                            )

                # Charts + data table
                weather_section()