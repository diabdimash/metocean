"""
ui/components/tweaks_panel.py — Floating customization popover.

Persists layout / density / accent to app.storage.user.
Accent is applied globally via CSS variable override.
"""

from nicegui import app, ui


ACCENTS = [
    ("Ocean",  "#2563eb"),
    ("Teal",   "#0891b2"),
    ("Forest", "#059669"),
    ("Rust",   "#d97706"),
    ("Plum",   "#7c3aed"),
]


def apply_accent(color: str):
    """Push accent color into the page as --accent via runtime JS."""
    ui.run_javascript(
        f"document.documentElement.style.setProperty('--accent', '{color}');"
    )


def tweaks_fab_and_panel(state: dict):
    """
    Render a floating settings button. Clicking it shows/hides the panel.
    """
    # Floating button to toggle panel
    fab = ui.html(
        '<button class="tweaks-fab" title="Customize">'
        '<span class="material-icons-outlined">tune</span></button>'
    )

    panel_container = ui.element("div")

    def render_panel():
        panel_container.clear()
        if not state.get("tweaks_open"):
            return
        with panel_container:
            with ui.element("div").classes("tweaks-panel"):
                # Head
                with ui.element("div").classes("tweaks-head"):
                    ui.html('<span>Tweaks</span>')
                    close = ui.html(
                        '<button class="tweaks-close">'
                        '<span class="material-icons-outlined">close</span></button>'
                    )
                    close.on("click", lambda _e=None: _toggle(state, render_panel))

                with ui.element("div").classes("tweaks-body"):
                    # Layout
                    with ui.element("div").classes("tweak-row"):
                        ui.html('<div class="tweak-label">Layout</div>')
                        with ui.element("div").classes("tweak-options"):
                            for key, label in [("split", "Split"), ("list", "List"), ("map", "Map")]:
                                active = state.get("layout") == key
                                b = ui.html(
                                    f'<button class="tweak-option{" active" if active else ""}">'
                                    f'{label}</button>'
                                )
                                b.on("click", lambda _e=None, k=key: _set_layout(state, k, render_panel))

                    # Density
                    with ui.element("div").classes("tweak-row"):
                        ui.html('<div class="tweak-label">Density</div>')
                        with ui.element("div").classes("tweak-options"):
                            for key, label in [("compact", "Dense"), ("comfortable", "Roomy")]:
                                active = state.get("density") == key
                                b = ui.html(
                                    f'<button class="tweak-option{" active" if active else ""}">'
                                    f'{label}</button>'
                                )
                                b.on("click", lambda _e=None, k=key: _set_density(state, k, render_panel))

                    # Accent color
                    with ui.element("div").classes("tweak-row"):
                        ui.html('<div class="tweak-label">Accent color</div>')
                        with ui.element("div").classes("accent-swatches"):
                            for name, color in ACCENTS:
                                active = state.get("accent") == color
                                sw = ui.html(
                                    f'<div class="accent-swatch{" active" if active else ""}" '
                                    f'style="background:{color}" title="{name}"></div>'
                                )
                                sw.on("click", lambda _e=None, c=color: _set_accent(state, c, render_panel))

    fab.on("click", lambda _e=None: _toggle(state, render_panel))
    render_panel()


def _toggle(state, render):
    state["tweaks_open"] = not state.get("tweaks_open", False)
    render()


def _set_layout(state, k, render):
    state["layout"] = k
    _persist("layout", k)
    if state.get("_relayout"): state["_relayout"]()
    render()


def _set_density(state, k, render):
    state["density"] = k
    _persist("density", k)
    if state.get("_refresh"): state["_refresh"]()
    render()


def _set_accent(state, color, render):
    state["accent"] = color
    _persist("accent", color)
    apply_accent(color)
    render()


def _persist(key: str, value):
    try:
        app.storage.user[f"fleet_{key}"] = value
    except Exception:
        pass  # storage not available in some contexts


def read_prefs() -> dict:
    """Read persisted preferences; returns defaults if unset."""
    try:
        return {
            "layout":  app.storage.user.get("fleet_layout",  "split"),
            "density": app.storage.user.get("fleet_density", "compact"),
            "accent":  app.storage.user.get("fleet_accent",  "#2563eb"),
        }
    except Exception:
        return {"layout": "split", "density": "compact", "accent": "#2563eb"}