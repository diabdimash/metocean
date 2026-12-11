"""
ui/components/wells/detail_rail.py — Rail-card primitives for the
well detail page's left rail (Inspector layout).

Three components:
  * rail_section — container card with eyebrow header
  * rail_row     — key/value row with right-aligned value
  * peak_tile    — single peak-condition row with severity pill

These belong to the detail page; the wells list page doesn't use
them. Kept under components/wells/ rather than its own subdir
because they're tightly bound to /wells/{id}'s visual language.
"""

from nicegui import ui
from ui.styles import C


def rail_section(label: str, icon: str | None = None):
    """Container for a rail card. Returns an entered ui.element for
    children to fill. Caller uses:

        with rail_section("Operation", "schedule"):
            ...

    Each section is a white card with a thin top border, an eyebrow
    header bar (icon + uppercase label on a faint background), and
    a body area where the caller renders content. Matches the
    designer's RailSection JSX component visually.
    """
    card_el = ui.element("div").style(
        f"background:#fff; border:1px solid {C['border']}; "
        f"border-radius:8px; overflow:hidden; "
        "box-shadow:0 1px 0 rgba(16,24,40,0.03); width:100%;"
    )
    with card_el:
        with ui.row().style(
            f"align-items:center; gap:8px; padding:9px 14px; "
            f"background:#fafbfc; "
            f"border-bottom:1px solid {C['border']}; width:100%;"
        ):
            if icon:
                ui.icon(icon).style(
                    f"font-size:14px; color:{C['text_muted']};"
                )
            ui.label(label.upper()).style(
                f"font-size:10px; font-weight:700; "
                f"color:{C['text_muted']}; letter-spacing:0.5px;"
            )
    return card_el


def rail_row(k: str, v: str, *, mono: bool = True, last: bool = False):
    """Key/value row inside a rail section body.

    Key on left (muted), value on right (mono if numeric). Bottom
    border between rows; suppressed for the last row.
    """
    border = (
        "" if last else f"border-bottom:1px solid {C['border']};"
    )
    val_font = (
        "font-family:'SF Mono', Consolas, monospace; font-size:11px;"
        if mono else "font-size:12px;"
    )
    with ui.row().style(
        f"display:flex; padding:9px 14px; gap:10px; "
        f"width:100%; align-items:baseline; {border}"
    ):
        ui.label(k).style(
            f"font-size:12px; color:{C['text_muted']}; "
            "min-width:96px; flex-shrink:0;"
        )
        ui.label(v).classes("tabnum").style(
            f"flex:1; text-align:right; color:{C['text']}; "
            f"{val_font}"
        )


def peak_tile(label: str, peak: float, unit: str,
              warn: float | None, danger: float | None,
              accent: str,
              *, last: bool = False):
    """One peak-conditions row inside the Peak section.

    Flat list row (no card-in-card): the peak section is the
    container, each tile is just a horizontal row with a 3px left
    accent stripe, small uppercase label + big value + severity
    pill. Rows separated by a thin bottom border (suppressed for
    the last row).

    For metrics with no thresholds (wave period), `warn` and
    `danger` are both None and the severity pill is omitted.
    """
    if warn is not None and danger is not None:
        if peak >= danger:
            sev_col = C["danger"]
            sev_label = "DANGER"
        elif peak >= warn:
            sev_col = C["warning"]
            sev_label = "WARN"
        else:
            sev_col = C["success"]
            sev_label = "SAFE"
        show_sev = True
    else:
        show_sev = False
        sev_col = C["text_muted"]
        sev_label = ""

    border = (
        "" if last else f"border-bottom:1px solid {C['border']};"
    )
    with ui.row().style(
        f"display:flex; align-items:center; gap:12px; "
        f"padding:10px 12px 10px 11px; "
        f"border-left:3px solid {accent}; "
        f"{border} width:100%;"
    ):
        with ui.column().style("gap:2px; flex:1; min-width:0;"):
            ui.label(label.upper()).style(
                f"font-size:10px; font-weight:700; "
                f"color:{C['text_muted']}; letter-spacing:0.4px;"
            )
            with ui.row().style(
                "align-items:baseline; gap:4px;"
            ):
                ui.label(f"{peak:.1f}").classes("tabnum").style(
                    f"font-size:18px; font-weight:700; "
                    f"color:{C['text']}; line-height:1;"
                )
                ui.label(unit).style(
                    f"font-size:11px; color:{C['text_muted']};"
                )
        if show_sev:
            # Severity pill — colored background tint + dot
            # indicator + label.
            with ui.row().style(
                f"align-items:center; gap:3px; "
                f"padding:2px 7px; border-radius:3px; "
                f"background:{sev_col}15; flex-shrink:0;"
            ):
                ui.element("div").style(
                    f"width:6px; height:6px; border-radius:3px; "
                    f"background:{sev_col};"
                )
                ui.label(sev_label).style(
                    f"font-size:9px; font-weight:700; "
                    f"color:{sev_col}; letter-spacing:0.4px;"
                )