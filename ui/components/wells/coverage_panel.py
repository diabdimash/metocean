"""
ui/components/wells/coverage_panel.py — MetOcean coverage bar +
Merit overlay.

Right-column display on the wells-page well-row, AND the same
component is reused on the detail page (left rail) so the visual
treatment stays identical between the two surfaces.
"""

from nicegui import ui
from ui.styles import C


def coverage_panel(
    pct, days_with, total,
    *,
    merit_pct: int = 0,
    merit_days_with: int = 0,
    show_merit: bool = False,
):
    """Right-column coverage display for the well row.

    Shows: eyebrow label, single bar track with both coverages
    rendered on it (MetOcean solid fill + Merit outlined overlay,
    when show_merit is True), then percentages + day counts below.

    The bar track uses the SAME visual grammar as the sparklines:
        * MetOcean is the solid filled bar (severity colored)
        * Merit is an outlined bar (1px dark border, transparent)
    When values agree the outline traces the top of the fill; when
    they differ the outline extends past or stops short.

    Three visual states for the MetOcean fill (same as before):
      * days_with == 0  → "—" with dashed gray bar ("not yet fetched")
      * pct >= 80       → green
      * pct >= 40       → yellow
      * else            → red
    """
    never_fetched = (days_with == 0)
    if never_fetched:
        col = "#9ca3af"
        big_label = "—"
        bar_width = 100
        bar_extra = (
            "background-image:repeating-linear-gradient(45deg, "
            f"transparent, transparent 3px, {C['bg']} 3px, {C['bg']} 6px);"
        )
    else:
        col = (
            C["success"] if pct >= 80
            else C["warning"] if pct >= 40
            else C["danger"]
        )
        big_label = f"{pct}%"
        bar_width = pct
        bar_extra = ""

    # Build the subtitle text. Includes Merit's day count when the
    # overlay is on; otherwise just MetOcean's.
    if never_fetched and not show_merit:
        sub_label = f"Not yet fetched · 0 / {total} days"
    elif show_merit:
        # "171 / 158 of 181 days" — MetOcean first, then Merit,
        # then the well's duration as the denominator.
        sub_label = (
            f"{days_with} / {merit_days_with} of {total} days"
        )
    else:
        sub_label = f"{days_with} of {total} days"

    # Section eyebrow
    ui.label("WEATHER COVERAGE").style(
        f"font-size:9px; font-weight:700; "
        f"color:{C['text_muted']}; letter-spacing:0.5px;"
    )

    # Bar row: solid MetOcean fill + outlined Merit overlay (when
    # show_merit). Bar track is 8px tall (up from 6px) so the
    # outlined Merit rectangle has enough interior (~6px) for the
    # 1px border to read against the MetOcean fill.
    with ui.row().style(
        "align-items:center; gap:8px; margin-top:0px; width:100%;"
    ):
        # Bar track — relative-positioned so children can absolute-
        # position themselves at the same x.
        with ui.element("div").style(
            f"flex:1; position:relative; height:8px; border-radius:4px; "
            f"background:{C['border']}; overflow:visible; min-width:0;"
        ):
            # MetOcean solid fill (back layer). Inside an overflow:
            # hidden wrapper so the rounded corners clip the fill.
            with ui.element("div").style(
                "position:absolute; inset:0; "
                "border-radius:4px; overflow:hidden;"
            ):
                ui.element("div").style(
                    f"width:{bar_width}%; height:100%; "
                    f"background:{col}; "
                    f"border-radius:4px 0 0 4px; {bar_extra}"
                )

            # Merit outlined overlay (front layer). Only when
            # show_merit AND merit_pct > 0. Drawn AS A RECTANGLE
            # that spans 0% → merit_pct%, with a 1px dark border.
            # Same as the sparkline overlay grammar.
            if show_merit and merit_pct > 0:
                ui.element("div").style(
                    f"position:absolute; left:0; top:0; bottom:0; "
                    f"width:{merit_pct}%; "
                    f"background:transparent; "
                    f"border:1px solid #1f2937; "
                    f"border-radius:4px; "
                    f"box-sizing:border-box;"
                )

        # Percentages on the right. When overlay is on, show both
        # ("94% · 87%"). MetOcean's number stays severity-colored;
        # Merit's stays neutral so it doesn't fight the severity
        # signal. Compact.
        if show_merit:
            with ui.row().style(
                "align-items:baseline; gap:4px; flex-shrink:0;"
            ):
                ui.label(big_label).classes("tabnum").style(
                    f"font-size:12px; font-weight:700; color:{col}; "
                    "line-height:1;"
                )
                ui.label("·").style(
                    f"font-size:11px; color:{C['text_hint']};"
                )
                ui.label(f"{merit_pct}%").classes("tabnum").style(
                    f"font-size:12px; font-weight:700; "
                    f"color:#1f2937; line-height:1;"
                )
        else:
            ui.label(big_label).classes("tabnum").style(
                f"font-size:12px; font-weight:700; color:{col}; "
                "line-height:1; flex-shrink:0;"
            )

    # Day-count subtitle.
    ui.label(sub_label).classes("tabnum").style(
        f"font-size:10px; color:{C['text_muted']}; margin-top:0px;"
    )