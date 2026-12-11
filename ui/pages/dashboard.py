"""
ui/pages/dashboard.py
=====================
Dashboard route ('/').

Architecture
------------
The dashboard's data flows:

    repositories/dashboard_repo.py    ← all DB queries
        ↓
    services/dashboard_service.py     ← assembly + derived values
        ↓
    ui/components/dashboard/*.py       ← pure presentation
        ↓
    ui/pages/dashboard.py              ← this file, the page route

The DB IS NEVER queried for the dashboard view. Every page render
calls load_dashboard_data() fresh. The dashboard is a read view --
it's calculated on demand, not stored.

Layout
------
The page uses page_layout(compact=True) which gives a 60px side
gutter. Content is wrapped in a div with .dash-root which sets
width:100% explicitly -- without this, NiceGUI's column children
collapse to content-width and the dashboard looks squished to one
side on wide displays.

Refresh strategy
----------------
Two ways data refreshes, both user-driven:
  - AUTO on visit: every navigation to '/' re-runs the page handler,
    which re-runs load_dashboard_data(). So data is always fresh on
    arrival.
  - MANUAL via button: the bar's refresh button re-loads + re-renders
    without leaving the page. Used after triggering an action in
    another tab (e.g. resolving a conflict on /wells).
"""

from nicegui import ui

from ui.layout import page_layout
from services.dashboard_service import load_dashboard_data
from ui.components.dashboard import (
    inject_dashboard_css,
    dashboard_utility_bar,
    pending_actions_section,
    weather_exceedance_section,
    system_health_section,
)


def register(app):
    @ui.page("/")
    async def dashboard():
        # show_header=False + compact=True keeps the chrome consistent
        # with /wells, /vessels and /vessels/{id} -- all four pages
        # share the slim sticky-bar look.
        with page_layout(
            "Dashboard", active_nav="/",
            show_header=False, compact=True,
        ):
            inject_dashboard_css()

            # Mutable state. dict keyed by 'data' so the refresh
            # callback can rebind without losing the closure.
            state: dict = {"data": load_dashboard_data()}

            # The bar lives OUTSIDE the @refreshable so its
            # negative-margin bleed (which extends to the page
            # edges) doesn't get re-wrapped on every refresh.
            # Inside the refreshable, only the timestamp + sections.
            dashboard_utility_bar(on_refresh=lambda: do_refresh())

            # Width:100% wrapper. Without this, NiceGUI's flex
            # column children collapse to content-width and the
            # dashboard renders cramped on wide screens.
            with ui.element("div").classes("dash-root"):

                @ui.refreshable
                def content():
                    data = state["data"]
                    pending_actions_section(data)
                    weather_exceedance_section(data)
                    system_health_section(data)

                    # The "Updated at" timestamp re-renders on
                    # refresh so users can see when they last
                    # pulled fresh data.
                    from ui.styles import C
                    ui.html(
                        f'<div style="text-align:right; font-size:11px; '
                        f'color:{C["text_hint"]}; padding-top:8px;">'
                        f'Updated {data.loaded_at_utc}</div>'
                    )

                def do_refresh():
                    """Re-load + re-render. Cheap (no spinner needed)."""
                    state["data"] = load_dashboard_data()
                    content.refresh()

                content()