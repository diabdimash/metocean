"""
ui/components/dashboard/weather_exceedance.py
=============================================
Section 02 — Weather exceedance.

A table with one row per active vessel, showing:
  - vessel name + well count + Merit-linked flag
  - operating days (denominator-ish stat)
  - per-metric: a two-color bar (watch + severe), counts, and total

The bars scale to the WORST vessel in the fleet for each metric --
so the worst vessel reaches 100% and the rest are relative. That's
the reference v4 behavior: makes the highest-risk vessel jump out
without losing the absolute counts in the labels next to the bar.

Thresholds come from `core.exceedance_thresholds` (single source).
The grid template (column count) is also data-driven via the CSS
variable `--exceed-cols`, so the table layout matches whatever
metrics are currently active without the CSS having to know.
"""

from nicegui import ui

from core.exceedance_thresholds import metric_spec, all_metrics
from services.dashboard_service import DashboardData
from ui.components.dashboard.constants import D
from ui.components.dashboard.pending_actions import section_header


def weather_exceedance_section(data: DashboardData):
    # Outer .dash-section wrapper collapses the header + table into
    # one dash-root child. See pending_actions_section() docstring.
    with ui.element("section").classes("dash-section"):
        section_header(
            num="02",
            title="Weather exceedance",
            hint=D.section_hint["exceedance"],
        )

        # Build the grid-template-columns string for the table. First
        # two columns are fixed (vessel + op days); each metric gets
        # a 1fr.
        metrics = all_metrics()
        cols_template = "220px 90px " + " ".join(["1fr"] * len(metrics))

        with ui.element("div").classes("dash-ex-card").style(
            f"--exceed-cols: {cols_template};"
        ):
            _render_header(metrics)
            if not data.exceedance_rows:
                ui.html(
                    '<div class="dash-ex-empty">'
                    'No confirmed wells with weather data in the last 365 days.'
                    '</div>'
                )
                return
            for row in data.exceedance_rows:
                _render_row(row, metrics=metrics, scale=data.exceedance_scale)


def _render_header(metrics: list[str]):
    """Header row: column labels + threshold values inline."""
    with ui.element("div").classes("dash-ex-header"):
        ui.html('<span>Vessel</span>')
        ui.html('<span class="right">Op days</span>')
        for metric in metrics:
            spec = metric_spec(metric)
            ui.html(
                f'<div class="colhead">'
                f'<span>{_esc(spec["label"])}</span>'
                f'<span class="thresholds">'
                f'watch ≥ {_fmt(spec["watch"])} {spec["unit"]}'
                f' &nbsp;·&nbsp; '
                f'severe ≥ {_fmt(spec["severe"])} {spec["unit"]}'
                f'</span>'
                f'</div>'
            )


def _render_row(row: dict, metrics: list[str], scale: dict):
    with ui.element("div").classes("dash-ex-row"):
        # Vessel name + meta
        with ui.element("div").classes("dash-ex-vessel"):
            ui.html(f'<span class="name">{_esc(row["vessel"])}</span>')
            wells_phrase = (
                f'{row["wells_count"]} well'
                + ("" if row["wells_count"] == 1 else "s")
            )
            link_phrase = "Merit-linked" if row["merit_linked"] else "unlinked"
            ui.html(
                f'<span class="meta">{wells_phrase} · {link_phrase}</span>'
            )

        # Op days
        ui.html(f'<span class="dash-ex-opdays">{row["operating_days"]}</span>')

        # One cell per metric
        for metric in metrics:
            cell = row[metric]
            _render_cell(
                watch=cell["watch"],
                severe=cell["severe"],
                fleet_max=scale.get(metric, 1),
            )


def _render_cell(watch: int, severe: int, fleet_max: int):
    total = watch + severe
    pct = lambda n: (n / fleet_max * 100) if fleet_max > 0 else 0

    with ui.element("div").classes("dash-ex-cell"):
        # Bar (watch slice first, then severe slice).
        bar_parts = []
        if watch > 0:
            bar_parts.append(
                f'<div class="fill-watch" '
                f'style="width:{pct(watch):.2f}%" '
                f'title="Watch · {watch} d"></div>'
            )
        if severe > 0:
            bar_parts.append(
                f'<div class="fill-severe" '
                f'style="width:{pct(severe):.2f}%" '
                f'title="Severe · {severe} d"></div>'
            )
        ui.html(f'<div class="dash-ex-bar">{"".join(bar_parts)}</div>')

        # Numbers row: WATCH · SEVERE · total
        watch_v_class  = "v on" if watch else "v off"
        severe_v_class = "v on" if severe else "v off"
        total_class    = "total has" if total else "total none"
        ui.html(
            f'<div class="dash-ex-numbers">'
            f'  <span class="num-warn">'
            f'    <span class="{watch_v_class}">{watch}</span>'
            f'    <span class="lbl">watch</span>'
            f'  </span>'
            f'  <span class="num-severe">'
            f'    <span class="{severe_v_class}">{severe}</span>'
            f'    <span class="lbl">severe</span>'
            f'  </span>'
            f'  <span class="grow"></span>'
            f'  <span class="{total_class}">{total} d total</span>'
            f'</div>'
        )


def _esc(s) -> str:
    if s is None:
        return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


def _fmt(n) -> str:
    """Drop trailing .0 from thresholds (so 20 not 20.0)."""
    if isinstance(n, float) and n.is_integer():
        return str(int(n))
    return str(n)