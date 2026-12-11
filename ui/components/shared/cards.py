"""
ui/components/cards.py — Card containers and stat displays.
Uses ui.card() for correct NiceGUI/Quasar layout participation.
"""

from nicegui import ui
from ui.styles import C


def card():
    """White bordered card, full width. Returns the card element as context manager."""
    return ui.card().props("flat").classes("w-full").style(
        f"background:{C['surface']}; border:1px solid {C['border']}; "
        "border-radius:6px; padding:0; width:100%;"
    )


def card_header(title: str, subtitle: str = None, right_slot=None):
    """Card header with title, optional subtitle, optional right content."""
    with ui.row().classes("w-full items-center justify-between").style(
        f"padding:10px 16px; border-bottom:1px solid {C['border']}; width:100%;"
    ):
        with ui.column().style("gap:1px;"):
            ui.label(title).style(
                f"font-size:12px; font-weight:600; color:{C['text']};"
            )
            if subtitle:
                ui.label(subtitle).style(
                    f"font-size:11px; color:{C['text_hint']};"
                )
        if right_slot:
            right_slot()


def stat_row(items: list[dict]):
    """Horizontal row of KPI stat cards. Each: {label, value, note?, color?}."""
    with ui.row().classes("w-full").style("gap:10px; width:100%;"):
        for item in items:
            accent = item.get("color", C["border"])
            with ui.element("div").style(
                f"background:{C['surface']}; border:1px solid {C['border']}; "
                f"border-top:2px solid {accent}; "
                "border-radius:5px; padding:12px 16px; flex:1; min-width:0;"
            ):
                ui.label(item["label"].upper()).style(
                    f"font-size:10px; font-weight:600; letter-spacing:0.6px; "
                    f"color:{C['text_hint']}; margin-bottom:5px;"
                )
                ui.label(str(item["value"])).classes("tabnum").style(
                    f"font-size:22px; font-weight:700; color:{C['text']}; "
                    "line-height:1;"
                )
                if item.get("note"):
                    ui.label(item["note"]).style(
                        f"font-size:11px; color:{C['text_muted']}; margin-top:3px;"
                    )


def empty_state(message: str, icon: str = "inbox"):
    with ui.column().classes("w-full items-center").style(
        "padding:40px 20px; gap:8px;"
    ):
        ui.icon(icon).style(f"font-size:28px; color:{C['border_strong']};")
        ui.label(message).style(
            f"font-size:12px; color:{C['text_muted']}; text-align:center;"
        )


def status_badge(status: str):
    """Coloured status badge."""
    colors = {
        "pending":   (C["warning_bg"], C["warning"]),
        "confirmed": (C["success_bg"], C["success"]),
        "rejected":  (C["danger_bg"],  C["danger"]),
        "running":   (C["info_bg"],    C["info"]),
        "complete":  (C["success_bg"], C["success"]),
        "failed":    (C["danger_bg"],  C["danger"]),
    }
    bg, fg = colors.get(status.lower(), ("#f3f4f6", C["text_muted"]))
    ui.label(status.capitalize()).style(
        f"display:inline-block; padding:1px 7px; border-radius:3px; "
        f"font-size:11px; font-weight:500; background:{bg}; color:{fg};"
    )


def confidence_bar(value: float):
    pct = int((value or 0) * 100)
    col = C["success"] if pct >= 80 else C["warning"] if pct >= 50 else C["danger"]
    with ui.row().style("align-items:center; gap:8px;"):
        ui.label(f"{pct}%").classes("tabnum").style(
            f"font-size:16px; font-weight:700; color:{col};"
        )
        with ui.element("div").style(
            f"width:80px; height:7px; background:{C['border']}; "
            "border-radius:4px; overflow:hidden;"
        ):
            ui.element("div").style(
                f"width:{pct}%; height:100%; background:{col}; border-radius:4px;"
            )


def flag_pills(flags: list[dict], max_shown: int = 3):
    if not flags:
        return
    with ui.row().style("flex-wrap:wrap; gap:6px; width:100%;"):
        for fl in flags[:max_shown]:
            col = fl.get("colour", C["text_muted"])
            ui.label(fl["label"]).style(
                f"flex:1; padding:5px 10px; border-radius:4px; "
                f"font-size:11px; font-weight:500; color:{col}; "
                f"background:{col}10; border:1px solid {col}18; "
                "text-align:center;"
            )