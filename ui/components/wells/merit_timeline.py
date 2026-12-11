"""
ui/components/wells/merit_timeline.py
-------------------------------------
Dual-timeline comparison strip for a linked vessel.

Shows two horizontal tracks on the same date axis:
    Top:    MetOcean's confirmed wells (colored by sync state)
    Bottom: Merit's operations on the linked rig

Bars are drawn proportionally on a shared date axis so matching
date ranges visually align vertically. Bars are pure display
(no click-through). Hovers show tooltips with names and
exact dates.

Used at the top of each vessel's section on /wells, between the
vessel header and the well-row list.
"""

from datetime import datetime, timedelta, date
from nicegui import ui

from services.merit_sync import (
    STATE_CONFLICT,
    STATE_SYNCED_CURRENT,
    STATE_SYNCED_NEW,
    STATE_UNPUSHED,
    SyncSummary,
)
from ui.styles import C


# State → bar color for the MetOcean track
_STATE_COLORS = {
    STATE_UNPUSHED:       "#9ca3af",   # neutral gray
    STATE_SYNCED_CURRENT: "#059669",   # green
    STATE_SYNCED_NEW:     "#2563eb",   # blue
    STATE_CONFLICT:       "#dc2626",   # red
}

# Merit bar styling
_MERIT_COLOR         = "#8b5cf6"   # purple — distinct from any MetOcean state
_MERIT_ONLY_COLOR    = "#a1a1aa"   # darker gray for Merit-only (less prominent)
_MERIT_ONGOING_COLOR = "#f59e0b"   # amber — Merit op with unlatchDate=null


def merit_timeline(
    summary: SyncSummary,
    range_start: date | None = None,
    range_end:   date | None = None,
    idx_by_id:   dict[int, int] | None = None,
) -> None:
    """Render the dual timeline for a vessel's sync summary.

    If there's nothing to show (no wells, no Merit ops), renders a
    compact empty state instead.

    When `range_start` and `range_end` are provided (as `date`
    objects from the wells page's time-range filter), the timeline
    viewport is clamped to that window. Bars are positioned and
    clipped relative to those bounds — bars extending past either
    edge are drawn cut off by overflow:hidden on the track. This
    matches the behavior of the bottom `_timeline_bar` so both
    timelines stay aligned visually.

    When the range is None, falls back to the original behavior
    (timeline spans the union of MetOcean wells and Merit ops).

    `idx_by_id` (optional) — {well_id: stable_index} map. When
    provided, the "W{n}" fallback label uses the well's original
    vessel-wide index instead of its position within the (possibly
    filtered) summary list. Matches the bottom timeline + well rows.
    """
    if not summary.metocean_wells and not summary.merit_only:
        # Unusual — vessel is linked but has no wells and Merit has no ops.
        # Show a subtle prompt and bail.
        with ui.element("div").style(
            f"padding:14px 16px; border-top:1px solid {C['border']}; "
            f"border-bottom:1px solid {C['border']}; "
            "font-size:12px; color:var(--text-muted); font-style:italic;"
        ):
            ui.label(
                "No wells to compare yet. Confirm a well to see its "
                "sync status with Merit."
            )
        return

    # ── Date range / viewport selection ──────────────────────────
    #
    # Two paths:
    #
    #   1. Caller provided explicit (range_start, range_end) via the
    #      wells page time-range filter. We use those bounds verbatim
    #      as the viewport. Bars are positioned relative to it and
    #      clipped by overflow:hidden on the track. Bars wholly
    #      outside the viewport get filtered by their _build_*
    #      functions (or simply drawn off-screen and clipped).
    #
    #   2. No caller-provided range. Derive from data: union of
    #      MetOcean wells and Merit operations, with a small margin.
    #
    # Ongoing handling: when deriving from data, ongoing ops have
    # end_date=None; we substitute "today" so the bar's drawn extent
    # (which _build_merit_bars clamps to today for ongoing) fits
    # within the viewport.
    today_dt = datetime.utcnow()

    if range_start is not None and range_end is not None:
        # Caller-provided viewport. Use as-is.
        view_start = datetime(
            range_start.year, range_start.month, range_start.day,
        )
        view_end = datetime(
            range_end.year, range_end.month, range_end.day,
        )
    else:
        all_starts: list[datetime] = []
        all_ends: list[datetime] = []
        for w in summary.metocean_wells:
            s = _parse(w.start_date)
            e = _parse(w.end_date) or today_dt  # ongoing → today
            if s: all_starts.append(s)
            if e: all_ends.append(e)
            # Also consider the conflict_merit_end side of conflict
            # wells — the Merit-side bar can extend beyond the well's
            # own dates.
            cs = _parse(getattr(w, "conflict_merit_start", None))
            ce_raw = getattr(w, "conflict_merit_end", None)
            ce = _parse(ce_raw) if ce_raw else today_dt
            if cs: all_starts.append(cs)
            if ce: all_ends.append(ce)
        for m in summary.merit_only:
            s = _parse(m.start_date)
            e = _parse(m.end_date) if m.end_date else today_dt
            if s: all_starts.append(s)
            if e: all_ends.append(e)

        if not all_starts or not all_ends:
            return  # No valid dates anywhere — bail gracefully.

        view_start = min(all_starts)
        view_end = max(all_ends)
        # Add a small visual margin (5% each side) so bars at the
        # edges don't touch the container border.
        margin = max(timedelta(days=7), (view_end - view_start) * 0.04)
        view_start = view_start - margin
        view_end = view_end + margin

    # Keep the local names that downstream code uses.
    range_start = view_start
    range_end = view_end
    total_days = max(1, (range_end - range_start).days)

    # ── Layout ────────────────────────────────────────────────────
    #
    # Collapsible. The body (tracks + axis) is wrapped in a div whose
    # display flips between 'block' and 'none' on title click. We use
    # pure CSS via a class toggle rather than NiceGUI reactivity
    # because the body is dense — re-rendering it on every collapse
    # toggle would flicker. JS toggles are instant.
    #
    # Each instance gets a unique id so multiple vessel sections on
    # /wells don't interfere when toggled independently.
    import uuid
    _uid = f"mt_{uuid.uuid4().hex[:8]}"
    body_id = f"{_uid}_body"
    chev_id = f"{_uid}_chev"

    with ui.element("div").classes("w-full").style(
        # Host panel provides the panel bg and outer borders; we
        # just provide internal padding and a thin bottom divider
        # to separate from the MetOcean operations section below.
        f"padding:8px 14px 10px; "
        f"border-bottom:1px solid {C['border']}; "
        f"width:100%;"
    ):
        # Title row — clickable to toggle the body.
        with ui.row().classes("w-full items-center").style(
            "gap:8px; margin-bottom:8px; width:100%; "
            "cursor:pointer; user-select:none;"
        ).on("click", js_handler=(
            # Toggle .mt-collapsed on the body and rotate the chevron.
            f"() => {{"
            f"  const b = document.getElementById('{body_id}');"
            f"  const c = document.getElementById('{chev_id}');"
            f"  if (!b || !c) return;"
            f"  const collapsed = b.classList.toggle('mt-collapsed');"
            f"  c.style.transform = collapsed ? 'rotate(-90deg)' : 'rotate(0deg)';"
            f"}}"
        )):
            # Chevron — rotates on collapse.
            ui.html(
                f'<span id="{chev_id}" class="material-icons-outlined" '
                f'style="font-size:16px; color:{C["text_muted"]}; '
                f'transition:transform 0.15s ease;">expand_more</span>'
            )
            ui.label("MERIT COMPARISON").style(
                f"font-size:9px; font-weight:700; color:{C['text_muted']}; "
                "letter-spacing:0.5px;"
            )
            ui.label("How Merit's view differs from ours").style(
                f"font-size:11px; color:{C['text_muted']};"
            )
            ui.element("div").style("flex:1;")
            _legend()

        # Body — the three rendered things (two tracks + axis).
        # Wrapped in a div with our toggle class so it can collapse.
        # inject_once: this is called once per linked vessel; without
        # dedup we'd ship the same tiny <style> 5-10 times per render.
        from ui.components.wells.inject_once import inject_once
        inject_once(
            "mt-collapsed",
            "<style>.mt-collapsed { display: none !important; }</style>",
        )
        with ui.element("div").props(f'id="{body_id}"').classes("w-full").style(
            "width:100%;"
        ):
            # MetOcean track. idx is 1-based, matches what
            # _timeline_bar (the bottom MetOcean-only view) and
            # _well_row both use, so unnamed wells get the same
            # "W{n}" label everywhere.
            #
            # Stable indexing: when `idx_by_id` is supplied (by the
            # wells page after the time-range filter), look each
            # well's number up there. Otherwise fall back to the
            # filtered position. Same fallback pattern as the bottom
            # timeline.
            def _stable_idx(row, fallback: int) -> int:
                if idx_by_id is not None:
                    return idx_by_id.get(row.well_id, fallback)
                return fallback

            _render_track(
                label="MetOcean",
                items=[
                    _MetOceanBar.from_well(w, _stable_idx(w, idx))
                    for idx, w in enumerate(summary.metocean_wells, 1)
                ],
                range_start=range_start,
                total_days=total_days,
            )

            # Merit track. Same idx_by_id pattern flows in via the
            # closure-captured helper that _build_merit_bars now
            # consults for its index lookups.
            _render_track(
                label="Merit",
                items=_build_merit_bars(summary, idx_by_id=idx_by_id),
                range_start=range_start,
                total_days=total_days,
            )

            # Month axis
            _render_axis(range_start, range_end, total_days)


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

class _Bar:
    """One rectangle on the timeline."""
    def __init__(
        self,
        *,
        start: datetime,
        end: datetime,
        label: str,
        color: str,
        border_color: str | None = None,
        tooltip: str = "",
        dashed_right: bool = False,  # for ongoing ops
    ):
        self.start = start
        self.end = end
        self.label = label
        self.color = color
        self.border_color = border_color or color
        self.tooltip = tooltip
        self.dashed_right = dashed_right


class _MetOceanBar(_Bar):
    @classmethod
    def from_well(cls, w, idx: int) -> "_MetOceanBar":
        """Build a MetOcean-track bar for the well.

        `idx` is the 1-based position within the vessel's confirmed
        wells. Used for the `W{idx}` fallback label when the well has
        no explicit name — matches what the bottom timeline shows so
        the two views stay in sync.
        """
        s = _parse(w.start_date)
        e = _parse(w.end_date)
        # Ongoing wells have no end_date — draw to today and mark
        # with a dashed right border to signal "still going."
        # Matches the convention used on the Merit track and on the
        # standalone _timeline_bar (MetOcean-only view).
        is_ongoing = (s is not None) and (e is None)
        if is_ongoing:
            e = datetime.utcnow()
        if not s or not e:
            # Shouldn't happen (confirmed wells have at least a start),
            # but if it does, render a placeholder 1-day bar on
            # whichever end we have.
            s = s or e or datetime.now()
            e = e or s + timedelta(days=1)
        color = _STATE_COLORS.get(w.sync_state, "#9ca3af")
        label = w.well_name or f"W{idx}"
        state_label = {
            STATE_UNPUSHED:       "not in Merit",
            STATE_SYNCED_CURRENT: "synced",
            STATE_SYNCED_NEW:     "new data to push",
            STATE_CONFLICT:       "conflict",
        }.get(w.sync_state, w.sync_state)
        end_str_for_tip = w.end_date if w.end_date else "ongoing"
        tip = (
            f"{label}\n"
            f"{w.start_date} → {end_str_for_tip}\n"
            f"Status: {state_label}"
        )
        if w.sync_state == STATE_CONFLICT and w.conflict_merit_start:
            tip += (
                f"\nMerit has: {w.conflict_merit_start} → "
                f"{w.conflict_merit_end or 'ongoing'}"
            )
        if w.sync_state == STATE_SYNCED_NEW and w.new_data_day_count:
            tip += f"\n{w.new_data_day_count} new day(s) to upload"
        return cls(
            start=s, end=e, label=label, color=color,
            tooltip=tip,
            dashed_right=is_ongoing,
        )


def _build_merit_bars(
    summary: SyncSummary,
    idx_by_id: dict[int, int] | None = None,
) -> list[_Bar]:
    """Build Merit-side bars from: Merit ops matched to wells (including
    conflict partners) + Merit-only ops.

    For matched ops we reconstruct the Merit dates from the well's
    conflict fields or from merit_operation_id (for synced wells, Merit's
    dates equal MetOcean's dates by definition).

    `idx_by_id` (optional) — overrides the positional fallback so a
    well's "W{n}" label matches its stable vessel-wide index.
    """
    bars: list[_Bar] = []
    today_dt = datetime.utcnow()
    # 1-based positional index. We need this for the fallback label
    # so a nameless well's Merit-side bar reads "W{idx}" matching the
    # MetOcean track and the bottom timeline. When idx_by_id is
    # provided, prefer the well's stable index; otherwise fall back
    # to position within the filtered summary list.
    for pos_idx, w in enumerate(summary.metocean_wells, 1):
        idx = (
            idx_by_id.get(w.well_id, pos_idx)
            if idx_by_id is not None
            else pos_idx
        )
        if w.sync_state in (STATE_SYNCED_CURRENT, STATE_SYNCED_NEW):
            # Merit has the same dates as MetOcean.
            # For ongoing wells (no end_date), Merit's op is also
            # ongoing (we matched by start-date-only for ongoing
            # wells, so Merit's unlatchDate is null too). Draw to
            # today with dashed-right to signal ongoing.
            s = _parse(w.start_date)
            e = _parse(w.end_date)
            is_ongoing = (s is not None) and (e is None)
            if is_ongoing:
                e = today_dt
            if s and e:
                # Use Merit's well name on the Merit-side bar so the
                # label matches what Merit actually has. Falls back
                # to MetOcean's name if Merit's not captured yet
                # (e.g. an old well not yet re-synced after m009).
                # Final fallback is W{idx} so nameless wells render
                # the same label as the MetOcean track + bottom bar.
                merit_label = (
                    w.merit_well_name
                    or w.well_name
                    or f"W{idx}"
                )
                bars.append(_Bar(
                    start=s, end=e,
                    label=merit_label,
                    color=_MERIT_COLOR,
                    dashed_right=is_ongoing,
                    tooltip=(
                        f"{merit_label}  "
                        f"(Merit op {w.merit_operation_id[:8] if w.merit_operation_id else '?'}…)\n"
                        f"{w.start_date} → "
                        f"{w.end_date if w.end_date else 'ongoing'}\n"
                        f"In sync with MetOcean"
                    ),
                ))
        elif w.sync_state == STATE_CONFLICT and w.conflict_merit_start:
            s = _parse(w.conflict_merit_start)
            e_str = w.conflict_merit_end
            ongoing = not e_str
            # Ongoing conflict-side Merit op: draw to today, same
            # reasoning as the Merit-only ongoing path below.
            e = _parse(e_str) if e_str else datetime.utcnow()
            if s and e:
                # Label the bar with Merit's well name when available,
                # falling back to MetOcean's, then to W{idx} so
                # nameless wells stay consistent across all timelines.
                # The bar represents MERIT's operation — using Merit's
                # name reflects what the Merit-side record actually
                # says. Empty op-id shouldn't ever happen on a
                # conflict but guard anyway.
                merit_label = (
                    w.conflict_merit_well_name
                    or w.well_name
                    or f"W{idx}"
                )
                op_id_short = (
                    w.conflict_merit_op_id[:8]
                    if w.conflict_merit_op_id else "?"
                )
                bars.append(_Bar(
                    start=s, end=e,
                    label=merit_label,
                    color=_MERIT_COLOR,
                    border_color="#dc2626",   # red border for conflict
                    dashed_right=ongoing,
                    tooltip=(
                        f"{merit_label}  (Merit op {op_id_short}…)\n"
                        f"{w.conflict_merit_start} → "
                        f"{w.conflict_merit_end or 'ongoing'}\n"
                        f"Conflicts with MetOcean well dates "
                        f"({w.start_date} → "
                        f"{w.end_date or 'ongoing'})"
                    ),
                ))
    # Merit-only ops — distinct color
    for m in summary.merit_only:
        s = _parse(m.start_date)
        ongoing = not m.end_date
        e = _parse(m.end_date) if m.end_date else None
        if not s:
            continue
        if e is None:
            # Ongoing — draw to today (matches what we used for the
            # range calc, so the bar fits within the visible area).
            # The dashed-right border signals "ongoing", so users
            # can tell it from a closed bar at today's date.
            e = today_dt
        bars.append(_Bar(
            start=s, end=e,
            label=m.well_name,
            color=_MERIT_ONLY_COLOR,
            border_color=_MERIT_ONGOING_COLOR if ongoing else _MERIT_ONLY_COLOR,
            dashed_right=ongoing,
            tooltip=(
                f"{m.well_name}\n"
                f"{m.start_date} → {m.end_date or 'ongoing'}\n"
                f"Exists in Merit only"
            ),
        ))
    return bars


def _render_track(
    *,
    label: str,
    items: list[_Bar],
    range_start: datetime,
    total_days: int,
) -> None:
    """Render one horizontal track of bars."""
    with ui.row().classes("w-full items-center").style(
        "gap:8px; margin-bottom:4px; width:100%;"
    ):
        ui.label(label).style(
            f"width:62px; font-size:10px; font-weight:600; "
            f"color:{C['text_muted']}; letter-spacing:0.3px; "
            "flex-shrink:0;"
        )

        # Bar container
        with ui.element("div").style(
            f"position:relative; height:26px; flex:1; "
            f"background:{C['surface_alt']}; border-radius:4px; "
            f"border:1px solid {C['border']}; overflow:hidden;"
        ):
            for bar in items:
                _render_bar(bar, range_start, total_days)

            if not items:
                ui.element("div").style(
                    "position:absolute; inset:0; display:flex; "
                    "align-items:center; justify-content:center; "
                    "font-size:10px; color:#9ca3af; font-style:italic;"
                ).props('innerHTML="no data"')


def _render_bar(
    bar: _Bar,
    range_start: datetime,
    total_days: int,
) -> None:
    """Draw one bar on the track.

    The viewport is [range_start, range_start + total_days]. A bar
    whose lifespan extends past either edge is clipped at the edge,
    so the visible portion alone is computed for both `left` and
    `width`. Without this clamping, the bar's apparent end-date
    would be shifted because we'd be using the bar's full width but
    a clamped-to-zero left position.
    """
    range_end = range_start + timedelta(days=total_days)
    # Visible portion: intersect the bar's lifespan with the viewport.
    visible_start = max(bar.start, range_start)
    visible_end   = min(bar.end,   range_end)
    if visible_end <= visible_start:
        # Bar is entirely outside the viewport (the caller's filter
        # should have caught this, but be safe).
        return
    left_days  = (visible_start - range_start).days
    width_days = max(1, (visible_end - visible_start).days)
    left_pct  = left_days / total_days * 100
    width_pct = max(0.5, width_days / total_days * 100)

    # Track whether each edge was clipped — when so, render that
    # edge with a softer style so the user can tell "this bar
    # extends past the visible range" vs "this bar's actual
    # start/end is here."
    clipped_left  = bar.start  < range_start
    clipped_right = bar.end    > range_end

    # Base style
    border_style = (
        "1.5px dashed " if bar.dashed_right else "1.5px solid "
    ) + bar.border_color
    bar_style = (
        f"position:absolute; "
        f"left:{left_pct}%; width:{width_pct}%; "
        "top:3px; height:20px; "
        f"background:{bar.color}25; "
    )
    # Left edge: thick when this is the actual start; thin/faded
    # when it's a clip indicator.
    if clipped_left:
        bar_style += f"border-left:1px dotted {bar.border_color}60; "
    else:
        bar_style += f"border-left:2px solid {bar.border_color}; "
    bar_style += (
        f"border-top:1px solid {bar.border_color}60; "
        f"border-bottom:1px solid {bar.border_color}60; "
    )
    # Right edge: ongoing → dashed; clipped → dotted/faded; normal → solid
    if clipped_right:
        bar_style += f"border-right:1px dotted {bar.border_color}60; "
    elif bar.dashed_right:
        bar_style += f"border-right:{border_style}; "
    else:
        bar_style += f"border-right:1px solid {bar.border_color}60; "
    bar_style += "border-radius:2px; overflow:hidden; cursor:default;"

    el = ui.element("div").style(bar_style)
    el.tooltip(bar.tooltip)

    # Inline label only if wide enough
    if width_pct > 7 and bar.label:
        with el:
            ui.element("div").style(
                f"font-size:9px; font-weight:600; color:{bar.border_color}; "
                "padding:3px 5px; white-space:nowrap; overflow:hidden; "
                "text-overflow:ellipsis; line-height:1.3; "
                "pointer-events:none;"
            ).props(f'innerHTML="{_esc(bar.label)}"')


def _render_axis(range_start: datetime, range_end: datetime, total_days: int) -> None:
    """Month tick labels below the two tracks."""
    with ui.row().classes("w-full").style(
        "gap:8px; margin-top:2px; align-items:flex-start; width:100%;"
    ):
        # Spacer to align with track labels
        ui.element("div").style("width:62px; flex-shrink:0;")
        with ui.element("div").style(
            "position:relative; height:14px; flex:1;"
        ):
            # Month markers at the first of each month within range
            cur = range_start.replace(day=1)
            # Advance to first month fully inside range
            if cur < range_start:
                cur = _add_month(cur)
            while cur <= range_end:
                if cur >= range_start:
                    pos = (cur - range_start).days / total_days * 100
                    ui.element("div").style(
                        f"position:absolute; left:{pos}%; top:0; "
                        f"font-size:9px; color:{C['text_hint']}; "
                        "white-space:nowrap; transform:translateX(-50%);"
                    ).props(
                        f'innerHTML="{cur.strftime("%b %y")}"'
                    )
                cur = _add_month(cur)


def _legend() -> None:
    """Small inline legend for the sync states."""
    with ui.row().style(
        "gap:10px; align-items:center; font-size:10px; "
        f"color:{C['text_muted']};"
    ):
        for color, label in [
            (_STATE_COLORS[STATE_SYNCED_CURRENT], "synced"),
            (_STATE_COLORS[STATE_SYNCED_NEW],     "new data"),
            (_STATE_COLORS[STATE_CONFLICT],       "conflict"),
            (_STATE_COLORS[STATE_UNPUSHED],       "not in Merit"),
            (_MERIT_ONLY_COLOR,                   "Merit-only"),
        ]:
            with ui.row().style("align-items:center; gap:3px;"):
                ui.element("div").style(
                    f"width:8px; height:8px; background:{color}; "
                    "border-radius:1px;"
                )
                ui.label(label)


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _add_month(d: datetime) -> datetime:
    if d.month == 12:
        return d.replace(year=d.year + 1, month=1, day=1)
    return d.replace(month=d.month + 1, day=1)


def _esc(s) -> str:
    if s is None:
        return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))