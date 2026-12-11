"""
ui/components/wells/weather_chart.py — Charts and daily-data table
for the well detail page.

Two responsibilities:
  * weather_charts_overlay — per-metric ECharts cards with MetOcean
    fill + Merit line overlay; uses connectNulls:false so missing
    days show as real gaps in the line.
  * weather_table — expandable daily-data table at the bottom of
    the detail page. MetOcean-only by default; the detail page
    falls back to Merit data if there's no MetOcean to show.

The `_val` helper formats one cell of the table and is the only
function in this module marked private (it's coupled to
weather_table's specific column layout, not generally useful).
"""

from nicegui import ui
from ui.styles import C
from ui.components.shared.cards import card
from ui.components.shared.well_dates import well_date_range


def weather_charts_overlay(
    well: dict,
    data: list[dict],
    merit_data: list[dict],
):
    """Per-metric chart cards with MetOcean fill + Merit line overlay.

    Same visual grammar as the wells-page sparklines: MetOcean is
    the "solid" representation (filled line area in severity color),
    Merit is the "outline" reference (black line on top, no fill).

    Missing days: the x-axis spans the WELL'S FULL DATE RANGE
    (start \u2192 end, or start \u2192 today for ongoing wells), not just
    the union of dates that have data. For each x position, each
    series provides a value or `null` looked up by date. ECharts
    breaks the line on null (connectNulls:false), so when either
    side has no record for a day, that side shows a visible gap
    at that x-position \u2014 even if NEITHER side has data, the day
    still appears on the axis as a blank column.

    When `merit_data` is empty, the chart renders just the
    MetOcean series (no legend, no black line).
    """
    # X-axis is the well's full date range, NOT just dates with
    # data. This means days completely missing from both series
    # still occupy x-positions, and the line(s) show real gaps.
    all_dates = well_date_range(well)
    if not all_dates:
        # Fall back to whatever dates are present (degenerate well
        # without a usable start). Same behavior as the old chart.
        mo_dates = {
            str(r["data_date"])[:10] for r in data
            if r.get("data_date")
        }
        me_dates = {
            str(r["data_date"])[:10] for r in merit_data
            if r.get("data_date")
        }
        all_dates = sorted(mo_dates | me_dates)

    # Normalize keys with str(...)[:10] so the lookup matches whether
    # data_date is stored as a clean "YYYY-MM-DD" string, has a time
    # suffix, or has been hydrated as a date object somewhere upstream.
    mo_by_date = {
        str(r["data_date"])[:10]: r for r in data
        if r.get("data_date")
    }
    me_by_date = {
        str(r["data_date"])[:10]: r for r in merit_data
        if r.get("data_date")
    }
    has_merit = bool(me_by_date)

    # X-axis labels: MM-DD (matches the original single-series chart)
    x_labels = [d[5:] for d in all_dates]

    # Thresholds come from the single source of truth: core.exceedance_thresholds.
    # The dashboard's exceedance section reads the same values, so a threshold
    # change in /settings affects both the chart mark-lines below AND the
    # dashboard tallies. Wave period has no exceedance threshold (it's a
    # characteristic, not a danger metric -- see DEFAULTS docstring); the
    # chart keeps it visually with no warn/danger lines.
    from core.exceedance_thresholds import get as _th
    try:
        cur_w,   cur_s   = _th("current",       "watch"), _th("current",       "severe")
    except Exception:
        cur_w,   cur_s   = 2.0,  3.5
    try:
        hrs_w,   hrs_s   = _th("current_hours", "watch"), _th("current_hours", "severe")
    except Exception:
        hrs_w,   hrs_s   = 6.0, 12.0
    try:
        wave_w,  wave_s  = _th("wave",          "watch"), _th("wave",          "severe")
    except Exception:
        wave_w,  wave_s  = 10.0, 20.0

    charts = [
        ("Current (kts)",     "max_current_kts",
         "#2563eb", cur_w,  cur_s),
        ("Hours > 2kt (hrs)", "hours_current_over_2kts",
         "#0891b2", hrs_w,  hrs_s),
        ("Wave height (ft)",  "max_wave_height_ft",
         "#059669", wave_w, wave_s),
        ("Wave period (s)",   "wave_period_sec",
         "#7c3aed", None,   None),
    ]

    for title, key, colour, warn, danger in charts:
        # MetOcean series — value or None per x position
        mo_values = [
            (mo_by_date[d].get(key) if d in mo_by_date else None)
            for d in all_dates
        ]
        # Merit series — value or None per x position. ECharts treats
        # None as a break in the line (connectNulls defaults to false).
        me_values = [
            (me_by_date[d].get(key) if d in me_by_date else None)
            for d in all_dates
        ]

        # Threshold lines (warn/danger). Wave period has no
        # thresholds so the list ends up empty for that chart.
        mark_lines = []
        if warn is not None:
            mark_lines.append({
                "yAxis": warn,
                "lineStyle": {"color": "#d97706"},
                "label": {
                    "formatter": f"warn {warn}",
                    "fontSize": 9,
                    "color": "#d97706",
                    "position": "insideEndTop",
                },
            })
        if danger is not None:
            mark_lines.append({
                "yAxis": danger,
                "lineStyle": {"color": "#dc2626"},
                "label": {
                    "formatter": f"danger {danger}",
                    "fontSize": 9,
                    "color": "#dc2626",
                    "position": "insideEndTop",
                },
            })

        # Build the series list — always include MetOcean; Merit
        # only when we have data for it.
        series = [
            {
                "name": "MetOcean",
                "type": "line",
                "data": mo_values,
                # smooth=False: straight-line segments. With
                # connectNulls also false, a missing day creates
                # a clean break between two adjacent points instead
                # of a smooth curve that papers over the gap.
                # Single-day gaps are visually unambiguous now.
                "smooth": False,
                "symbol": "none",
                "lineStyle": {"width": 1.5, "color": colour},
                "areaStyle": {
                    "color": {
                        "type": "linear",
                        "x": 0, "y": 0, "x2": 0, "y2": 1,
                        "colorStops": [
                            {"offset": 0,
                             "color": f"{colour}30"},
                            {"offset": 1,
                             "color": f"{colour}05"},
                        ],
                    },
                    # When the line breaks on null, the area fill
                    # should NOT span to the next point either.
                    "origin": "auto",
                },
                # Threshold guides hang off MetOcean's series so they
                # appear once (not duplicated when Merit is added).
                "markLine": {
                    "silent": True,
                    "lineStyle": {"width": 1, "type": "dashed"},
                    "data": mark_lines,
                },
                # connectNulls explicitly false — break line on
                # missing days. (Default is false, but being
                # explicit is clearer about intent.)
                "connectNulls": False,
            }
        ]
        if has_merit:
            series.append({
                "name": "Merit",
                "type": "line",
                "data": me_values,
                "smooth": False,        # crisp line, not eased
                "symbol": "circle",     # show a dot on each Merit point
                "symbolSize": 3,
                "lineStyle": {
                    "width": 1.5,
                    "color": "#1f2937",
                    "type": "solid",
                },
                "itemStyle": {"color": "#1f2937"},
                # No areaStyle — Merit is the reference line, not
                # the primary series. Breaks on null without
                # interpolation.
                "connectNulls": False,
                "z": 5,  # draw above MetOcean fill
            })

        # Legend only when both series are present.
        legend = (
            {
                "data": ["MetOcean", "Merit"],
                "right": 12,
                "top": 6,
                "textStyle": {
                    "fontSize": 10,
                    "color": "#6b7280",
                },
                "icon": "rect",
                "itemWidth": 10,
                "itemHeight": 4,
            }
            if has_merit
            else {"show": False}
        )

        with card().style("margin-bottom:8px;"):
            ui.echart({
                "tooltip": {
                    "trigger": "axis",
                    "textStyle": {"fontSize": 11},
                },
                "legend": legend,
                # Bumped `top` from 30 to 48 so the title (which
                # sits at top:8) has clear breathing room above the
                # plot area. Previous value packed the title right
                # against the highest y-axis label.
                "grid": {
                    "left": 48, "right": 24,
                    "top": 48, "bottom": 28,
                },
                "title": {
                    "text": title,
                    "textStyle": {
                        "fontSize": 12,
                        "fontWeight": 600,
                        "color": "#374151",
                    },
                    "left": 12,
                    "top": 10,
                },
                "xAxis": {
                    "type": "category",
                    "data": x_labels,
                    "axisLabel": {"fontSize": 9, "color": "#9ca3af"},
                    "axisLine": {"lineStyle": {"color": "#e5e7eb"}},
                },
                "yAxis": {
                    "type": "value",
                    "axisLabel": {"fontSize": 10, "color": "#9ca3af"},
                    "splitLine": {
                        "lineStyle": {"color": "#f3f4f6"},
                    },
                },
                "series": series,
            }).style("height:190px; width:100%;")


def weather_table(data, well):
    """Expandable daily data table.

    Columns mirror what we push to Merit (current, hrs > 2kt, wave
    height, wave period). Wind isn't here (see m011).
    """
    with card():
        with ui.expansion(
            f"Daily data  ·  {len(data)} records",
            icon="table_chart",
        ).props("dense").classes("w-full").style("width:100%;"):
            with ui.element("div").classes("w-full tbl-head").style(
                "width:100%;"
            ):
                for lbl, w in [
                    ("Date", "width:100px;"),
                    ("Max current", "width:100px;text-align:right;"),
                    ("Hrs > 2kt", "width:90px;text-align:right;"),
                    ("Max wave", "width:100px;text-align:right;"),
                    ("Period", "width:90px;text-align:right;"),
                ]:
                    ui.label(lbl).style(
                        f"{w} font-size:10px; font-weight:600; "
                        f"letter-spacing:0.5px; color:{C['text_hint']};"
                    )
            for i, row in enumerate(data):
                bg = C["surface_alt"] if i % 2 else C["surface"]
                with ui.row().classes("w-full items-center").style(
                    f"padding:7px 16px; gap:0; "
                    f"border-bottom:1px solid {C['border']}; "
                    f"background:{bg}; width:100%;"
                ):
                    ui.label(row["data_date"]).classes(
                        "mono tabnum"
                    ).style(
                        f"width:100px; font-size:12px; "
                        f"color:{C['text']};"
                    )
                    _val(
                        row["max_current_kts"],
                        "width:100px;", " kts", 2.0, 3.5,
                    )
                    _val(
                        row["hours_current_over_2kts"],
                        "width:90px;", " hrs", 4, 8,
                    )
                    _val(
                        row["max_wave_height_ft"],
                        "width:100px;", " ft", 10, 20,
                    )
                    _val(
                        row["wave_period_sec"],
                        "width:90px;", " s",
                    )


def _val(v, w, sfx="", warn=None, danger=None):
    """Render one cell of the weather table with severity coloring.

    Private to this module — coupled to weather_table's column
    layout (the `w` arg is raw CSS, not a generic styling param).
    """
    if v is None:
        ui.label("—").style(
            f"{w} text-align:right; font-size:12px; "
            f"color:{C['border']};"
        )
        return
    col = C["text"]
    if danger and v >= danger:
        col = C["danger"]
    elif warn and v >= warn:
        col = C["warning"]
    ui.label(f"{v}{sfx}").classes("tabnum").style(
        f"{w} font-size:12px; font-weight:500; "
        f"color:{col}; text-align:right;"
    )