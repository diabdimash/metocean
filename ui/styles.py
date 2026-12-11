"""
ui/styles.py

Icons 24px. Collapsed box 44×44, margin 5px.
Center alignment at 27px: brand 12+15=27, nav 5+10+12=27.
"""

from nicegui import ui

C = {
    "sidebar":       "#1e2a3a",
    "bg":            "#f0f2f5",
    "surface":       "#ffffff",
    "surface_alt":   "#f8f9fa",
    "border":        "#e3e6ea",
    "border_strong": "#cdd1d6",
    "text":          "#1a1a2e",
    "text_2":        "#3d4555",
    "text_muted":    "#6b7280",
    "text_hint":     "#9ca3af",
    "primary":       "#2563eb",
    "primary_dk":    "#1d4ed8",
    "success":       "#059669",
    "success_bg":    "#ecfdf5",
    "warning":       "#d97706",
    "warning_bg":    "#fffbeb",
    "danger":        "#dc2626",
    "danger_bg":     "#fef2f2",
    "info":          "#0284c7",
    "info_bg":       "#f0f9ff",
}

NAV_MAIN = [
    ("Dashboard",  "/",        "dashboard"),
    ("Vessels",    "/vessels",  "directions_boat"),
    ("Wells",      "/wells",    "pin_drop"),
]

NAV_BOTTOM = [
    ("Settings",   "/settings", "tune"),
]

PANEL_H = "calc(100vh - 140px)"


def inject():
    ui.add_head_html(f"<style>{_CSS}</style>")


_CSS = """
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0; background: #f0f2f5;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
  -webkit-font-smoothing: antialiased;
}

.q-page-container { width: 100% !important; }
.q-page { width: 100% !important; }
.nicegui-content { padding: 0 !important; width: 100% !important; max-width: 100% !important; }
.nicegui-content > .nicegui-column { width: 100% !important; }

.q-drawer {
  z-index: 99 !important;
  transition: width 0.2s ease !important;
}
.q-header { box-shadow: none !important; }
.q-card { box-shadow: none !important; }
.q-tab { min-height: 36px; font-size: 12px; font-weight: 500; }
/* Standardize ALL dense fields (inputs + selects) to same height */
.q-field--dense .q-field__control {
  height: 34px !important;
  min-height: 34px !important;
}
.q-field--dense .q-field__marginal { height: 34px !important; }
.q-field--dense.q-field--outlined .q-field__control {
  padding: 0 12px;
}
/* Fix focus border to match field size */
.q-field--outlined .q-field__control:before,
.q-field--outlined .q-field__control:after {
  border-radius: 6px;
}
a { text-decoration: none; color: inherit; }

::-webkit-scrollbar { width: 5px; height: 5px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: #cdd1d6; border-radius: 3px; }

.mono { font-family: 'SF Mono', Consolas, 'Courier New', monospace; }
.tabnum { font-variant-numeric: tabular-nums; }

/* ── Nav item (expanded) ───────────────────────────────── */
.nav-item {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 1px 5px;
  padding: 10px 12px 10px 10px;
  border-radius: 6px;
  align-self: stretch;
  color: rgba(255,255,255,0.5);
  font-size: 13.5px;
  font-weight: 400;
  cursor: pointer;
  text-decoration: none !important;
  line-height: 1;
  overflow: hidden;
  white-space: nowrap;
  transition: background 0.15s ease, color 0.15s ease,
              padding 0.15s ease, border-radius 0.15s ease;
}
.nav-item:hover {
  background: rgba(255,255,255,0.06);
  color: rgba(255,255,255,0.9);
}
.nav-item .q-icon {
  font-size: 24px;
  flex-shrink: 0;
  opacity: 0.5;
  transition: opacity 0.15s;
  width: 24px;
}
.nav-item:hover .q-icon { opacity: 0.85; }
.nav-item.active {
  background: #1a3a5c;
  color: #fff;
  font-weight: 500;
}
.nav-item.active .q-icon { opacity: 1; }

/* ── Nav item (collapsed): 44×44 square ────────────────── */
.q-drawer--mini .nav-item {
  width: 44px;
  height: 44px;
  padding: 10px;
  border-radius: 8px;
  gap: 0;
  align-self: flex-start;
}

.sidebar-group { padding: 6px 0 !important; }

/* Brand collapsed: center the 30px mark in the 54px mini rail.
   Nav items below use 44×44 with align-self:flex-start and live
   inside the mini rail; they end up centered at x=27 (5px left
   margin + 22px to the icon center).
   For the brand mark to share that same center, the 30px mark
   needs (54 - 30) / 2 = 12px left padding. Right padding is
   only there to swallow any sub-pixel rounding, doesn't visually
   matter because the wordmark is hidden via .q-mini-drawer-hide
   in mini mode. */
.q-drawer--mini .sidebar-brand {
  padding: 14px 0 12px 12px !important;
  justify-content: flex-start;
}

/* Belt-and-suspenders: ensure .q-mini-drawer-hide elements
   inside .nav-item are unambiguously hidden in mini mode.
   Quasar's own rule for .q-mini-drawer-hide uses display:none
   without !important and lives in quasar.unimportant.css --
   if any other rule ever sets display on these elements, the
   email label / extra slots in the nav-item could leak into
   the 44x44 collapsed cell and look like a stray gray blob.
   Explicit !important here makes that impossible. */
.q-drawer--mini .nav-item .q-mini-drawer-hide {
  display: none !important;
}

/* User chip is rendered as a <div> with the same .nav-item class
   as Dashboard / Vessels / Wells, so it inherits hover, padding,
   radius, and mini-mode sizing from the existing .nav-item rules.
   The row has two click targets: clicking the avatar/name opens
   the profile modal, clicking the trailing logout icon navigates
   to /logout (with event.stopPropagation so it doesn't also
   trigger the profile-open). */
.nav-item-avatar {
  width: 24px;
  height: 24px;
  border-radius: 12px;
  flex-shrink: 0;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.2px;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: opacity 0.15s ease;
}

/* Expanded mode: trailing logout icon sits at the right edge of
   the user row. margin-left:auto pushes it past the email label.
   Subtle by default; brightens on row hover so it reads as a
   live affordance. */
.nav-item-user-trailing {
  margin-left: auto;
  display: flex;
  align-items: center;
  opacity: 0.4;
  transition: opacity 0.15s ease;
  color: rgba(255,255,255,0.7);
  text-decoration: none;
  flex-shrink: 0;
  /* Small padding lets the click target span slightly larger than
     the icon glyph, matching the implicit padding on other nav
     items' icons. */
  padding: 2px 4px;
  border-radius: 4px;
}
.nav-item-user-trailing:hover {
  opacity: 1;
  background: rgba(255,255,255,0.06);
}
.nav-item-user .nav-item-user-trailing .q-icon {
  font-size: 16px !important;
  width: 16px !important;
  /* Override the dim .nav-item .q-icon rule above; we want the
     logout icon at full opacity since this is a dedicated
     affordance, not part of the navigation column. */
  opacity: 1 !important;
}

/* ── Pin button ────────────────────────────────────────── */
.pin-btn-icon {
  transition: transform 0.25s ease, color 0.15s ease;
}
.pin-btn-icon.unpinned {
  transform: rotate(45deg);
}

/* ── Table ─────────────────────────────────────────────── */
.tbl-head {
  display: flex; align-items: center; width: 100%;
  padding: 7px 16px; gap: 0;
  background: #f8f9fa; border-bottom: 1px solid #e3e6ea;
}
.tbl-head span {
  font-size: 10px; font-weight: 600; letter-spacing: 0.5px;
  color: #9ca3af; text-transform: uppercase;
}

@keyframes pulse-dot { 0%,100%{opacity:1} 50%{opacity:0.3} }

/* ── Map well labels ───────────────────────────────────── */
.well-tooltip {
  background: #1e2a3a !important;
  color: #fff !important;
  border: none !important;
  border-radius: 4px !important;
  padding: 2px 8px !important;
  font-size: 12px !important;
  font-weight: 700 !important;
  box-shadow: 0 1px 4px rgba(0,0,0,0.2) !important;
}
.well-tooltip::before { border-right-color: #1e2a3a !important; }

/* ── Fleet map vessel labels ───────────────────────────── */
.fleet-label {
  background: #1e2a3a !important;
  color: #fff !important;
  border: none !important;
  border-radius: 4px !important;
  padding: 3px 10px !important;
  font-size: 11px !important;
  font-weight: 600 !important;
  box-shadow: 0 1px 4px rgba(0,0,0,0.25) !important;
  white-space: nowrap !important;
}
.fleet-label::before { border-right-color: #1e2a3a !important; }

/* ── Vessel row hover ──────────────────────────────────── */
.vessel-row:hover {
  border-color: #2563eb !important;
  box-shadow: 0 2px 8px rgba(37,99,235,0.12) !important;
}
"""