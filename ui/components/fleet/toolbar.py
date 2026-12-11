"""
ui/components/fleet/toolbar.py — Search, view switcher, filter chips.

Writes selections into `state` and calls state["_refresh"]() to rerender
the list and state["_relayout"]() to change the split/list/map layout.

Removed in 2026-05 cleanup:
  - Density switcher (Compact/Roomy added ~6px padding nobody noticed)
  - Export button (was dead UI with no handler)

The "More filters" button is intentionally left as a visible no-op
until that feature is built; clicking it does nothing.
"""

from nicegui import ui
from ui.fleet_styles import STATUS_META


def fleet_toolbar(state: dict, on_add):
    """
    Render the two-row toolbar.

    state keys used:
      q       — search query
      filter  — one of: all, at-well, transit, idle, pending, offline
      layout  — split | list | map
      counts  — dict of filter counts
    """
    with ui.element("div").classes("fleet-toolbar"):
        # ─── Top row ──────────────────────────────────────
        with ui.element("div").classes("fleet-toolbar-row top"):
            # Search
            with ui.element("div").classes("search-box"):
                ui.html('<span class="material-icons-outlined">search</span>')
                search_input = ui.input(
                    value=state.get("q", ""),
                    placeholder="Search vessels, IMO, operator…",
                )
                search_input.props("borderless dense input-style='font-size:13px'").style(
                    "flex:1; min-width:0;"
                )


                def on_search(e):
                    state["q"] = (e.args or "").strip().lower()
                    if state.get("_refresh"):
                        state["_refresh"]()

                search_input.on("update:model-value", on_search)

            # View switcher
            with ui.element("div").classes("view-switcher"):
                for key, icon, title in [
                    ("split", "splitscreen", "Split"),
                    ("list",  "view_list",   "List"),
                    ("map",   "map",         "Map"),
                ]:
                    btn = ui.html(
                        f'<button class="view-btn{" active" if state.get("layout") == key else ""}" '
                        f'title="{title}" data-k="{key}">'
                        f'<span class="material-icons-outlined">{icon}</span>'
                        f'</button>'
                    )
                    btn.on("click", lambda _e=None, k=key: _set_layout(state, k))

            # Add vessel
            add_btn = ui.html(
                '<button class="btn-fleet-primary">'
                '<span class="material-icons-outlined">add</span>Add vessel</button>'
            )
            add_btn.on("click", lambda _e=None: on_add())

        # ─── Chips row ────────────────────────────────────
        counts = state.get("counts", {})
        chips = [
            ("all",     "All",         counts.get("total", 0),    None),
            ("at-well", "At well",     counts.get("at_well", 0),  STATUS_META["at-well"]["dot"]),
            ("transit", "Transit",     counts.get("transit", 0),  STATUS_META["transit"]["dot"]),
            ("idle",    "Idle",        counts.get("idle", 0),     STATUS_META["idle"]["dot"]),
            ("pending", "Has pending", counts.get("pending", 0),  STATUS_META["idle"]["dot"]),
            ("offline", "Offline",     counts.get("offline", 0),  STATUS_META["offline"]["dot"]),
        ]
        with ui.element("div").classes("fleet-toolbar-row chips"):
            for key, label, count, dot in chips:
                is_active = state.get("filter", "all") == key
                dot_html = f'<span class="chip-dot" style="background:{dot}"></span>' if dot else ""
                chip = ui.html(
                    f'<button class="fleet-chip{" active" if is_active else ""}" data-k="{key}">'
                    f'{dot_html}'
                    f'<span>{label}</span>'
                    f'<span class="chip-count">{count}</span>'
                    f'</button>'
                )
                chip.on("click", lambda _e=None, k=key: _set_filter(state, k))

            ui.element("div").style("flex:1;")

            # "More filters" is a visible no-op placeholder until the
            # feature ships. Intentionally has no click handler.
            ui.html(
                '<button class="fleet-chip ghost">'
                '<span class="material-icons-outlined">tune</span>More filters</button>'
            )


def _set_layout(state, key):
    state["layout"] = key
    state["_persist"]("layout", key)
    if state.get("_relayout"):
        state["_relayout"]()


def _set_filter(state, key):
    state["filter"] = key
    if state.get("_refresh"):
        state["_refresh"]()