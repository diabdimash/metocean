"""
ui/components/dashboard
=======================
Components for the dashboard. Pure presentation -- no database
access. Each component receives shaped data from
services.dashboard_service and renders.

Submodules
----------
constants.py            -- design tokens, section labels, bin specs
styles.py               -- page CSS injected once per render
utility_bar.py          -- sticky title bar + refresh button
pending_actions.py      -- four-bin "Pending actions" section (01)
weather_exceedance.py   -- exceedance table (02)
system_health.py        -- system-status grid (03)
"""

from ui.components.dashboard.constants     import D, BIN_SPECS
from ui.components.dashboard.styles        import inject_dashboard_css
from ui.components.dashboard.utility_bar   import dashboard_utility_bar
from ui.components.dashboard.pending_actions import pending_actions_section
from ui.components.dashboard.weather_exceedance import weather_exceedance_section
from ui.components.dashboard.system_health import system_health_section

__all__ = [
    "D",
    "BIN_SPECS",
    "inject_dashboard_css",
    "dashboard_utility_bar",
    "pending_actions_section",
    "weather_exceedance_section",
    "system_health_section",
]