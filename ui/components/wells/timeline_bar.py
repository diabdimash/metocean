"""
ui/components/wells/timeline_bar.py — MetOcean operations strip
shown below the Merit comparison timeline on /wells.

Proportional bar timeline: each well renders as a colored block
positioned by start/end dates within a clamped viewport, with a
month-tick axis below. Bars that extend past the viewport are
clipped via overflow:hidden.

Aligns horizontally with the Merit comparison strip above (both
reserve a 62px left gutter for track labels) so the month axis
ticks line up across both views.
"""

from datetime import datetime
from nicegui import ui
from ui.styles import C
from ui.tokens import WELL_PALETTE


def timeline_bar(wells, range_start=None, range_end=None, idx_by_id=None):
    """Proportional timeline showing well blocks on a date axis.

    When `range_start` and `range_end` are provided (as `date`
    objects), the timeline viewport is clamped to that window:
    bars are positioned and clipped relative to [range_start,
    range_end] rather than the data's natural extent. Bars that
    extend past either edge are drawn cut off at the visible edge.
    The month axis ticks are drawn within the clamped window.

    When the range is None, falls back to the original behavior
    (timeline spans the data's natural date range) for any caller
    that hasn't been updated.

    `idx_by_id` (optional) — {well_id: original_idx} map for stable
    well numbering. When provided, "W{n}" labels and palette colors
    use these indices instead of the position within `wells`. This
    keeps a well's identity stable across time-range filter changes
    even when its siblings get filtered out.
    """
    today_str = datetime.utcnow().strftime("%Y-%m-%d")
    starts, ends, ongoings = [], [], []
    for w in wells:
        s = w.get("confirmed_start") or w["detected_start"]
        is_ongoing = bool(w.get("is_ongoing"))
        # Ongoing wells extend to today rather than collapsing to
        # start.
        if is_ongoing:
            e = today_str
        else:
            e = w.get("confirmed_end") or w.get("detected_end") or s
        starts.append(datetime.strptime(s, "%Y-%m-%d"))
        ends.append(datetime.strptime(e, "%Y-%m-%d"))
        ongoings.append(is_ongoing)

    # Resolve viewport bounds. When the caller passes a range, use
    # those bounds verbatim; otherwise derive from data (legacy
    # behavior for any caller not yet updated).
    if range_start is not None and range_end is not None:
        view_start = datetime(
            range_start.year, range_start.month, range_start.day,
        )
        view_end = datetime(
            range_end.year, range_end.month, range_end.day,
        )
    else:
        if not starts:
            return  # No data to show, no viewport to compute
        view_start = min(starts)
        view_end = max(ends)
    total = max((view_end - view_start).days, 1)

    with ui.element("div").classes("w-full").style(
        # No outer bg/border — host panel provides them. We just
        # supply padding so the section breathes.
        f"padding:12px 14px 8px; width:100%;"
    ):
        # Dedicated METOCEAN OPERATIONS header — mirrors the
        # design's MetOceanTimeline section. Tells the user what
        # the strip below is for and clarifies that bar colors
        # match the well-row index badges (distinct from the Merit
        # comparison above, which uses sync-state colors).
        with ui.row().classes("items-center").style(
            "gap:8px; margin-bottom:6px;"
        ):
            ui.icon("timeline").style(
                f"font-size:13px; color:{C['text_muted']};"
            )
            ui.label("METOCEAN OPERATIONS").style(
                f"font-size:9px; font-weight:700; "
                f"color:{C['text_muted']}; letter-spacing:0.5px;"
            )
            ui.label(
                "Detected wells, palette matches row badges"
            ).style(
                f"font-size:11px; color:{C['text_muted']};"
            )

        # Bar container — wrapped in a row with a 62px left spacer
        # to match the Merit comparison tracks above (which reserve
        # 62px for the "MERIT" / "METOCEAN" labels). The 62 here
        # MUST equal the width in merit_timeline's _render_track
        # and _render_axis (currently 62px); they're the same offset.
        # Without this alignment, the MetOcean Operations bar
        # starts at a different x position than the bars in the
        # Merit tracks above, and the month-axis ticks don't line
        # up.
        #
        # We use a vertical column inside the alignment row so the
        # bar and the month-axis ticks share the same x-origin.
        with ui.row().classes("items-center").style(
            "gap:8px; width:100%; align-items:flex-start;"
        ):
            ui.element("div").style("width:62px; flex-shrink:0;")
            with ui.element("div").style("flex:1; min-width:0;"):
                with ui.element("div").style(
                    f"position:relative; height:34px; width:100%; "
                    f"background:{C['surface_alt']}; border-radius:5px; "
                    f"border:1px solid {C['border']}; overflow:hidden;"
                ):
                    for filtered_idx, w in enumerate(wells, 1):
                        s, e = starts[filtered_idx - 1], ends[filtered_idx - 1]
                        ongoing = ongoings[filtered_idx - 1]
                        # Stable index: lookup the well's original
                        # position if the caller supplied a map,
                        # otherwise fall back to its position
                        # within `wells`.
                        idx = (
                            idx_by_id[w["id"]] if idx_by_id is not None
                            else filtered_idx
                        )
                        # Compute the bar's absolute position
                        # relative to the viewport. If the bar
                        # starts before the viewport, left is
                        # negative — overflow:hidden clips the
                        # offscreen part. If it ends after the
                        # viewport, right edge is clipped the same
                        # way.
                        left = (s - view_start).days / total * 100
                        width = max((e - s).days / total * 100, 2)
                        # Skip bars entirely outside the viewport.
                        # This is belt-and-suspenders since the
                        # caller already filters via
                        # well_overlaps_range, but it protects
                        # against bars rendering far offscreen.
                        if (left + width) < 0 or left > 100:
                            continue
                        colour = WELL_PALETTE[(idx - 1) % len(WELL_PALETTE)]
                        name = w.get("well_name") or f"W{idx}"

                        # Ongoing wells: dashed right border +
                        # tooltip says "ongoing"
                        if ongoing:
                            right_border = (
                                f"border-right:1.5px dashed {colour}80; "
                            )
                            tooltip = (
                                f"{name}\n"
                                f"{s.strftime('%b %d, %Y')} → ongoing\n"
                                f"{(e - s).days}d so far"
                            )
                        else:
                            right_border = f"border-right:1px solid {colour}30; "
                            tooltip = (
                                f"{name}\n"
                                f"{s.strftime('%b %d, %Y')} → "
                                f"{e.strftime('%b %d, %Y')}\n"
                                f"{(e - s).days} days"
                            )

                        ui.element("div").style(
                            f"position:absolute; left:{left}%; "
                            f"width:{width}%; top:0; height:100%; "
                            f"background:{colour}18; "
                            f"border-left:2.5px solid {colour}; "
                            f"{right_border}"
                        ).tooltip(tooltip)
                        # Only render the label if there's enough
                        # visible width AND the label's natural
                        # position is on-screen.
                        if width > 8 and 0 <= left <= 95:
                            ui.element("div").style(
                                f"position:absolute; left:{left + 0.5}%; "
                                f"top:9px; font-size:10px; font-weight:600; "
                                f"color:{colour}; white-space:nowrap; "
                                "pointer-events:none; "
                                "text-overflow:ellipsis; overflow:hidden; "
                                f"max-width:{width - 1}%;"
                            ).props(f'innerHTML="{name}"')

                # Month tick axis — inside the same column as the
                # bar so it shares the 62px left offset, matching
                # the Merit comparison's tick alignment above. Tick
                # labels are center-anchored (translateX(-50%)) so
                # each tick text sits centered on its date position;
                # merit_timeline does the same so the two axes look
                # identical.
                with ui.element("div").style(
                    "position:relative; height:16px; width:100%; "
                    "margin-top:3px;"
                ):
                    cur = view_start.replace(day=1)
                    while cur <= view_end:
                        if cur >= view_start:
                            pos = (cur - view_start).days / total * 100
                            if 0 <= pos <= 100:
                                ui.element("div").style(
                                    f"position:absolute; left:{pos}%; top:0; "
                                    f"font-size:9px; color:{C['text_hint']}; "
                                    "white-space:nowrap; "
                                    "transform:translateX(-50%);"
                                ).props(
                                    f'innerHTML="{cur.strftime("%b %y")}"'
                                )
                        if cur.month == 12:
                            cur = cur.replace(year=cur.year + 1, month=1)
                        else:
                            cur = cur.replace(month=cur.month + 1)