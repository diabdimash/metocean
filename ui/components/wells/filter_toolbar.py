"""
ui/components/wells/filter_toolbar.py — The sticky filter toolbar
at the top of /wells.

Three controls: search box, state pills, vessel dropdown. The
state pill bar is wrapped in its own ui.refreshable so clicking
a pill repaints just the bar (preserving focus in the search
input next to it) — the parent on_change still re-runs the
results list separately.

Mutates the caller's filter_state dict in place; calls
on_change() after every input.
"""

from nicegui import ui
from ui.styles import C
from ui.components.wells.constants import STATE_FILTER_OPTIONS


def render_filter_toolbar(
    by_vessel: dict[str, list[dict]],
    filter_state: dict,
    on_change,
) -> None:
    """Render the search / state / vessel filter cluster.

    Toolbar content sits inline next to the title; the sticky bar
    provides the outer padding and white background. We just lay
    out the controls here.
    """
    with ui.row().classes("items-center").style(
        "gap:10px; flex-wrap:nowrap; flex-shrink:0;"
    ):
        # ── Search input ──
        # Gray-tinted bar with inline search icon + clear button.
        # Matches the designer's UtilityBarA style (background-as-
        # container rather than a heavy outlined input).
        # debounce=200 prevents re-render on every keystroke.
        def _on_search(e):
            filter_state["search"] = e.value or ""
            on_change()

        with ui.element("div").style(
            f"display:inline-flex; align-items:center; gap:6px; "
            f"background:{C['surface_alt']}; "
            f"border:1px solid {C['border']}; border-radius:5px; "
            f"padding:0 10px; height:30px; "
            f"min-width:220px; width:280px;"
        ):
            ui.icon("search").style(
                f"font-size:16px; color:{C['text_hint']};"
            )
            # ui.input rendered inside a styled wrapper so the input
            # itself has no border. Quasar's `borderless` prop strips
            # its native styling.
            ui.input(
                placeholder="Search wells or vessels…",
                on_change=_on_search,
                value=filter_state.get("search", ""),
            ).props(
                "borderless dense debounce=200"
            ).style(
                f"flex:1; font-size:12px; color:{C['text']}; "
                "padding:0; min-height:0;"
            )

        # ── State filter — segmented pill toggle ──
        # The pill bar reads filter_state["state"] at render time
        # to decide which option looks "active". Wrap it in its own
        # refreshable so we can re-render JUST the pill bar when
        # the selection changes — without touching the search input
        # next to it (which would lose focus mid-typing). The
        # separate `on_change()` callback still refreshes the
        # results list below.
        @ui.refreshable
        def state_pill_bar():
            with ui.element("div").style(
                f"display:inline-flex; height:30px; "
                f"background:{C['surface_alt']}; "
                f"border:1px solid {C['border']}; "
                "border-radius:5px; padding:2px; gap:2px; "
                "flex-shrink:0;"
            ):
                for code, label in STATE_FILTER_OPTIONS:
                    is_active = (
                        filter_state.get("state", "all") == code
                    )
                    if is_active:
                        pill_bg = "#ffffff"
                        pill_color = C["text"]
                        pill_shadow = (
                            "box-shadow:0 1px 2px rgba(0,0,0,0.08);"
                        )
                    else:
                        pill_bg = "transparent"
                        pill_color = C["text_muted"]
                        pill_shadow = ""
                    pill = ui.element("span").style(
                        f"display:inline-flex; align-items:center; "
                        f"padding:0 10px; font-size:11px; "
                        f"font-weight:600; "
                        f"background:{pill_bg}; color:{pill_color}; "
                        f"border-radius:3px; cursor:pointer; "
                        f"user-select:none; white-space:nowrap; "
                        f"{pill_shadow}"
                    )
                    with pill:
                        ui.label(label)
                    pill.on(
                        "click",
                        lambda _, c=code: _on_state_pill(c),
                    )

        def _on_state_pill(code: str):
            filter_state["state"] = code
            state_pill_bar.refresh()   # repaint the pill bar so
                                       # the white highlight moves
            on_change()                # refresh the results list

        state_pill_bar()

        # ── Vessel filter dropdown ──
        # ui.select wrapped in a styled div for the pill aesthetic.
        # `borderless` strips Quasar's frame but leaves internal
        # vertical-alignment rules that push the displayed value
        # downward inside our fixed-height (30px) wrapper. We inject
        # scoped CSS once (idempotent — same .head() call ignores
        # duplicates) to neutralize those rules: zero min-height +
        # zero padding on q-field__native so the value sits centered.
        #
        # The `.wells-pill-select` class on the wrapper scopes these
        # overrides — they don't leak to other ui.select instances
        # elsewhere in the app.
        #
        # inject_once: same CSS is needed by _range_toolbar (one per
        # vessel section). Without dedup we'd ship the same <style>
        # block once per vessel render.
        from ui.components.wells.inject_once import inject_once
        inject_once("wells-pill-select", """
            <style>
              .wells-pill-select .q-field__control,
              .wells-pill-select .q-field__native,
              .wells-pill-select .q-field__inner {
                min-height: 0 !important;
                padding: 0 !important;
                line-height: 1.2 !important;
              }
              .wells-pill-select .q-field__marginal {
                height: auto !important;
              }
              .wells-pill-select .q-field--dense .q-field__bottom {
                display: none !important;
              }
              /* Active (navy bg) state: force inner text white. */
              .wells-pill-select-active .q-field__native,
              .wells-pill-select-active .q-field__native > * {
                color: #ffffff !important;
              }
              .wells-pill-select-active .q-icon {
                color: #ffffff !important;
              }
            </style>
        """)

        vessel_options = {"all": "All vessels"}
        for name in by_vessel.keys():
            vessel_options[name] = f"{name} ({len(by_vessel[name])})"

        def _on_vessel(e):
            filter_state["vessel"] = e.value or "all"
            on_change()

        with ui.element("div").classes("wells-pill-select").style(
            f"display:inline-flex; align-items:center; "
            f"background:#ffffff; "
            f"border:1px solid {C['border']}; border-radius:5px; "
            f"padding:0 10px; height:30px; "
            f"min-width:130px; max-width:200px; flex-shrink:0;"
        ):
            ui.select(
                options=vessel_options,
                value=filter_state.get("vessel", "all"),
                on_change=_on_vessel,
            ).props(
                "borderless dense options-dense hide-bottom-space"
            ).style(
                f"flex:1; font-size:12px; color:{C['text']};"
            )