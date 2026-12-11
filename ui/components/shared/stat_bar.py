"""ui/components/stat_bar.py — Centered stat pill bar."""

from nicegui import ui
from ui.styles import C


def stat_bar(stats: list[dict]):
    """
    Render a centered rounded bar with stats separated by dividers.

    Each stat: {"icon": str, "value": int|str, "label": str, "color": str}
    """
    with ui.row().classes("w-full justify-center").style("width:100%;"):
        with ui.element("div").style(
            f"display:inline-flex; align-items:center; "
            f"background:{C['surface']}; border:1px solid {C['border']}; "
            "border-radius:24px; padding:0; overflow:hidden;"
        ):
            for i, s in enumerate(stats):
                if i > 0:
                    # Divider
                    ui.element("div").style(
                        f"width:1px; height:24px; background:{C['border']};"
                    )
                with ui.row().style(
                    "align-items:center; gap:6px; padding:10px 20px;"
                ):
                    ui.icon(s["icon"]).style(
                        f"font-size:18px; color:{s['color']};"
                    )
                    ui.label(str(s["value"])).classes("tabnum").style(
                        f"font-size:16px; font-weight:700; "
                        f"color:{s['color']};"
                    )
                    ui.label(s["label"]).style(
                        f"font-size:12px; color:{C['text_muted']};"
                    )
