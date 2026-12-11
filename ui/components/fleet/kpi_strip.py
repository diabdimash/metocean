"""ui/components/fleet_kpi_strip.py — 7-card KPI strip for the fleet page."""

from nicegui import ui


def compute_kpis(vessels: list[dict]) -> dict:
    """Aggregate counts used by the KPI strip and filter chips."""
    k = {
        "total":     len(vessels),
        "live":      0,
        "at_well":   0,
        "transit":   0,
        "idle":      0,
        "stale":     0,
        "offline":   0,
        "pending":   0,   # vessels with >0 pending wells
        "confirmed": 0,   # sum of confirmed wells across vessels
    }
    for v in vessels:
        s = v.get("status", "offline")
        if v.get("live_monitoring"):
            k["live"] += 1
        if s == "at-well":  k["at_well"] += 1
        elif s == "transit": k["transit"] += 1
        elif s == "idle":    k["idle"]   += 1
        elif s == "stale":   k["stale"]  += 1
        elif s == "offline": k["offline"] += 1
        if v.get("pending_count"): k["pending"] += 1
        k["confirmed"] += v.get("confirmed_count", 0)
    return k


def fleet_kpi_strip(kpis: dict):
    """Render the 7-card KPI strip."""
    cards = [
        ("Tracked",         kpis["total"],     "var(--text)"),
        ("Monitored",       kpis["live"],      "var(--info)"),
        ("At well",         kpis["at_well"],   "var(--success)"),
        ("Transit",         kpis["transit"],   "var(--accent)"),
        ("Has pending",     kpis["pending"],   "var(--warning)"),
        ("Confirmed wells", kpis["confirmed"], "var(--success)"),
        ("Offline",         kpis["offline"],   "var(--danger)" if kpis["offline"] else "var(--border)"),
    ]
    with ui.element("div").classes("kpi-strip"):
        for label, value, color in cards:
            with ui.element("div").classes("kpi-card").style(
                f"border-top-color:{color};"
            ):
                ui.html(f'<div class="kpi-label">{label}</div>')
                ui.html(f'<div class="kpi-value" style="color:{color}">{value}</div>')