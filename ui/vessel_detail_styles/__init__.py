"""
ui/vessel_detail_styles/ — Sectioned CSS for the /vessels/{id} page.

Structure:
    00_chrome.css      — base, breadcrumb, header card, live badge, toolbar
    10_layout.css      — split grid, left panel, tabs, timeline
    20_ribbon.css      — ribbon container, well marker, ribbon
    30_well_card.css   — well cards + flags
    40_map_hover.css   — leaflet hover tooltip on v3 markers

Files are loaded in numeric order and concatenated on every call.
Add a new section by dropping a new .css file in the folder and
listing it in _CSS_FILES below.
"""

from pathlib import Path
from nicegui import ui

_DIR = Path(__file__).parent

_CSS_FILES = [
    "00_chrome.css",
    "10_layout.css",
    "20_ribbon.css",
    "30_well_card.css",
    "40_map_hover.css",
]


def inject_vd3_css():
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="https://fonts.googleapis.com/icon?family=Material+Icons+Outlined"/>'
    )
    css = "\n".join(
        (_DIR / name).read_text(encoding="utf-8") for name in _CSS_FILES
    )
    ui.add_head_html(f"<style>{css}</style>")
