"""
ui/components/wells/sparklines.py — Per-day sparkline rendering
for the wells page.

PERFORMANCE NOTE:
This file was rewritten in 2026-05 to fix a major slowness on the
wells page. The previous implementation rendered each day-column
as a NiceGUI `ui.element` (a Vue component with WebSocket binding).
For a vessel section with 4 metrics × ~90 days × 2-3 elements per
day, that's ~1000+ ui elements per well. For a 9-vessel page with
20 wells, it was generating ~20,000 ui elements — overwhelming Vue
mount cost in the browser.

The rewrite collapses each metric row to a SINGLE `ui.html()` call.
One html block = one Vue component, no matter how complex the HTML
inside. Tooltips moved from Quasar's `ui.tooltip` (which requires
a bound element per tooltip) to plain HTML `title` attributes
(browser-native, free).

Renders four metric rows (Current, Hours > 2kt, Wave ht, Period)
with day-column bars. Supports an overlay mode where Merit cache
values render as outlined rectangles on top of the MetOcean solid
fills, using a shared y-axis so the eye can read both series at
each x-position.

Also houses:
  * severity_color — threshold-based color for any value
  * merit_to_metocean_keys — translate Merit cache rows into rows
    keyed by MetOcean's column names, so the same rendering code
    works for both data sources.
"""

from nicegui import ui
from ui.styles import C
from ui.components.wells.constants import METRIC_LABELS, THRESHOLDS
from ui.components.shared.well_dates import well_date_range


def severity_color(val, warn, danger):
    """Return color based on severity thresholds."""
    if danger and val >= danger:
        return C["danger"]
    if warn and val >= warn:
        return C["warning"]
    return C["success"]


def merit_to_metocean_keys(merit_rows: list[dict]) -> list[dict]:
    """Translate Merit cache rows into MetOcean-keyed row dicts.

    The cache stores Merit's column names (max_surface_current,
    max_wave_height, wave_period, current_duration). The rendering
    functions (sparklines, summary cards, charts) expect MetOcean's
    column names (max_current_kts, max_wave_height_ft,
    wave_period_sec, hours_current_over_2kts).

    Aliasing here lets us reuse all the rendering code unchanged
    for both data sources. Units are NOT converted — Merit stores
    in the same numeric values we push to it (knots, feet,
    seconds, hours).

    Rows with no `data_date` are skipped — they couldn't anchor in
    the chart x-axis anyway.
    """
    out = []
    for r in merit_rows:
        d = r.get("data_date")
        if not d:
            continue
        out.append({
            "data_date":               d,
            "max_current_kts":         r.get("max_surface_current"),
            "max_wave_height_ft":      r.get("max_wave_height"),
            "wave_period_sec":         r.get("wave_period"),
            "hours_current_over_2kts": r.get("current_duration"),
        })
    return out


def weather_sparklines(well, data, accent, merit_data=None):
    """Four metric rows with mini bar charts (Current, Hrs > 2kt,
    Wave ht, Period).

    PERFORMANCE: builds the entire 4-metric block as ONE html
    string and ships it through a single ui.html() call. Previous
    implementation used ~720 ui.elements per well; this uses ~1.
    """
    has_merit = bool(merit_data)

    # Pre-compute the date range once — used by all four metric rows.
    # Falls back to the union of series dates if the well has no
    # usable start date.
    all_dates_default = well_date_range(well)

    # Build the full HTML for all four metric rows in one go.
    rows_html = []
    for metric, (label, unit) in METRIC_LABELS.items():
        warn, danger = THRESHOLDS.get(metric, (None, None))

        mo_by_date = {
            str(r["data_date"])[:10]: r.get(metric)
            for r in data
            if r.get("data_date")
        }
        if has_merit:
            me_by_date = {
                str(r["data_date"])[:10]: r.get(metric)
                for r in merit_data
                if r.get("data_date")
            }
        else:
            me_by_date = {}

        all_dates = all_dates_default or sorted(
            set(mo_by_date) | set(me_by_date)
        )

        all_vals = [
            v for v in
            (list(mo_by_date.values()) + list(me_by_date.values()))
            if v is not None
        ]
        max_val = max(all_vals) if all_vals else 0

        mo_valid = [v for v in mo_by_date.values() if v is not None]
        mo_max = max(mo_valid) if mo_valid else 0

        # Build the day-columns HTML inline. Each day = one <div>
        # containing 0-2 inner <div>s for bars. Plain HTML title
        # attribute for tooltip (browser-native, free).
        container_width = 4 if has_merit else 3
        day_columns = []
        for d in all_dates:
            mo_v = mo_by_date.get(d)
            me_v = me_by_date.get(d) if has_merit else None

            # Both missing → bare-width gap column with tooltip.
            if mo_v is None and (not has_merit or me_v is None):
                day_columns.append(
                    f'<div title="{d} · no data" '
                    f'style="width:{container_width}px; height:24px; '
                    f'flex-shrink:0;"></div>'
                )
                continue

            # Tooltip text — both values when overlay, plus delta.
            if has_merit:
                mo_s = f"{mo_v:.1f} {unit}" if mo_v is not None else "—"
                me_s = f"{me_v:.1f} {unit}" if me_v is not None else "—"
                delta_s = ""
                if mo_v is not None and me_v is not None:
                    delta = mo_v - me_v
                    delta_s = f" · Δ {delta:+.1f}"
                tooltip = (
                    f"{d} · MetOcean {mo_s} · Merit {me_s}{delta_s}"
                )
            else:
                mo_s = f"{mo_v:.1f} {unit}" if mo_v is not None else "—"
                tooltip = f"{d} · {mo_s}"

            # Escape quotes in tooltip for the HTML attribute.
            tooltip_attr = tooltip.replace('"', '&quot;')

            # MetOcean bar (always rendered; height 0 + transparent
            # when value is None so Merit-only days still occupy
            # their x-position).
            if mo_v is None:
                mo_bar_html = ""
            else:
                mo_h = max(2, int(mo_v / max(max_val, 0.01) * 22))
                mo_color = severity_color(mo_v, warn, danger)
                mo_bar_html = (
                    f'<div style="position:absolute;left:0;right:0;'
                    f'bottom:0;height:{mo_h}px;background:{mo_color};'
                    f'border-radius:1px;"></div>'
                )

            # Merit outline bar (only in overlay mode + Merit has data).
            me_bar_html = ""
            if has_merit and me_v is not None:
                me_h = max(2, int(me_v / max(max_val, 0.01) * 22))
                me_bar_html = (
                    f'<div style="position:absolute;left:0;right:0;'
                    f'bottom:0;height:{me_h}px;background:transparent;'
                    f'border:1px solid #1f2937;border-radius:1px;'
                    f'box-sizing:border-box;"></div>'
                )

            day_columns.append(
                f'<div title="{tooltip_attr}" '
                f'style="position:relative;width:{container_width}px;'
                f'height:24px;flex-shrink:0;">'
                f'{mo_bar_html}{me_bar_html}</div>'
            )

        # Max value label (right side).
        if mo_valid:
            max_col = severity_color(mo_max, warn, danger)
            max_html = (
                f'<div class="tabnum" style="font-size:11px;'
                f'color:{max_col};flex-shrink:0;width:60px;'
                f'text-align:right;font-variant-numeric:tabular-nums;">'
                f'{mo_max:.1f} {unit}</div>'
            )
        else:
            me_valid = [v for v in me_by_date.values() if v is not None]
            if me_valid:
                me_max = max(me_valid)
                max_html = (
                    f'<div class="tabnum" style="font-size:11px;'
                    f'color:#1f2937;flex-shrink:0;width:60px;'
                    f'text-align:right;font-variant-numeric:tabular-nums;">'
                    f'{me_max:.1f} {unit}</div>'
                )
            else:
                # No data at all → empty placeholder so column widths
                # stay aligned across rows.
                max_html = (
                    f'<div style="width:60px;flex-shrink:0;"></div>'
                )

        rows_html.append(
            f'<div style="display:flex;align-items:center;gap:8px;'
            f'height:26px;">'
            f'<div style="width:56px;font-size:11px;font-weight:500;'
            f'color:{C["text_hint"]};flex-shrink:0;">{label}</div>'
            f'<div style="display:flex;align-items:flex-end;gap:1px;'
            f'height:24px;flex:1;min-width:0;">'
            f'{"".join(day_columns)}</div>'
            f'{max_html}'
            f'</div>'
        )

    # Wrap all four metric rows in a single column container.
    # ui.html ships ONE Vue component containing the entire block.
    # The old implementation shipped hundreds.
    ui.html(
        f'<div style="display:flex;flex-direction:column;'
        f'justify-content:space-between;height:100%;">'
        f'{"".join(rows_html)}'
        f'</div>'
    )