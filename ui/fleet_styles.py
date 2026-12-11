"""
ui/fleet_styles.py

All CSS classes used by the fleet (Vessels) page.
Ported from the React prototype's styles.css.
Call inject_fleet_css() once per page load.
"""

from nicegui import ui


def inject_fleet_css():
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="https://fonts.googleapis.com/icon?family=Material+Icons+Outlined"/>'
    )
    ui.add_head_html(f"<style>{_FLEET_CSS}</style>")


def inject_screen_size_debug():
    """Inject a tiny screen-size indicator at the bottom-right of the page.

    Renders a pill showing window.innerWidth x innerHeight (CSS pixels)
    plus the effective devicePixelRatio. Updates on every resize event.

    The previous version used ui.add_head_html('<script>...</script>')
    which executed BEFORE the body existed; document.body was null and
    appendChild silently failed. This version uses ui.run_javascript()
    which fires AFTER the page is fully hydrated.

    Append `?nodebug` to the URL to hide the pill without removing the
    call from code.
    """
    ui.add_head_html(
        """
        <style>
          #mo-screen-size-pill {
            position: fixed;
            right: 10px; bottom: 10px;
            z-index: 9999;
            background: rgba(20, 20, 20, 0.85);
            color: #fff;
            font: 11px/1 'SF Mono', ui-monospace, Consolas, monospace;
            padding: 6px 10px;
            border-radius: 999px;
            pointer-events: none;
            user-select: none;
            letter-spacing: 0.3px;
          }
          #mo-screen-size-pill .tier { color: #fbbf24; margin-left: 6px; }
        </style>
        """
    )
    ui.run_javascript(
        """
        (function() {
          if (window.location.search.includes('nodebug')) return;
          if (document.getElementById('mo-screen-size-pill')) return;
          const pill = document.createElement('div');
          pill.id = 'mo-screen-size-pill';
          document.body.appendChild(pill);
          function tierName(w) {
            if (w >= 2200) return 'wide';
            if (w >= 1800) return 'med';
            if (w >= 1280) return 'compact';
            return 'tight';
          }
          function update() {
            const w = window.innerWidth;
            const h = window.innerHeight;
            const dpr = window.devicePixelRatio || 1;
            pill.innerHTML = w + ' x ' + h + ' @ ' + dpr.toFixed(1) +
                              '<span class="tier">' + tierName(w) + '</span>';
          }
          update();
          window.addEventListener('resize', update);
        })();
        """
    )


# Status metadata mirrors prototype's STATUS_META
STATUS_META = {
    "at-well": {"label": "At well", "dot": "#059669", "bg": "#ecfdf5", "fg": "#047857"},
    "transit": {"label": "Transit", "dot": "#2563eb", "bg": "#eff6ff", "fg": "#1d4ed8"},
    "idle":    {"label": "Idle",    "dot": "#d97706", "bg": "#fffbeb", "fg": "#b45309"},
    "stale":   {"label": "Stale",   "dot": "#9ca3af", "bg": "#f3f4f6", "fg": "#6b7280"},
    "offline": {"label": "Offline", "dot": "#dc2626", "bg": "#fef2f2", "fg": "#b91c1c"},
}


_FLEET_CSS = """
/* NiceGUI wraps each ui.html() button in an nicegui-element <div>.
   Inside tight pill containers (switchers, tweak options) the wrapper
   breaks layout. display:contents neutralizes it so the real button
   becomes the direct flex item. Do NOT apply this to containers where
   the wrappers themselves carry styles (kpi cards, drawer stats, etc.). */
.view-switcher > *,
.density-switcher > *,
.tweak-options > *,
.accent-swatches > *,
.vr-split-btn > * { display: contents; }

/* CSS variables — accent is overridden at runtime via JS */
:root {
  --accent: #2563eb;
  --success: #059669;
  --success-bg: #ecfdf5;
  --warning: #d97706;
  --warning-bg: #fffbeb;
  --danger:  #dc2626;
  --danger-bg: #fef2f2;
  --info: #0284c7;
  --info-bg: #f0f9ff;
  --text: #1a1a2e;
  --text-2: #3d4555;
  --text-muted: #6b7280;
  --text-hint: #9ca3af;
  --border: #e3e6ea;
  --border-strong: #cdd1d6;
  --surface: #ffffff;
  --surface-alt: #f8f9fa;
  --sidebar: #1e2a3a;
}

/* ─── KPI strip ────────────────────────────────────── */
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 8px;
  width: 100%;
}
.kpi-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-top: 2px solid var(--border);
  border-radius: 5px;
  padding: 10px 14px;
}
.kpi-label {
  font-size: 10px; font-weight: 600; letter-spacing: 0.6px;
  color: var(--text-hint); text-transform: uppercase;
  margin-bottom: 4px;
}
.kpi-value { font-size: 22px; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums; }

/* ─── Toolbar ──────────────────────────────────────── */
.fleet-toolbar {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  width: 100%;
}
.fleet-toolbar-row {
  display: flex; align-items: center; gap: 10px;
  padding: 10px 14px;
}
.fleet-toolbar-row.top { border-bottom: 1px solid var(--border); }
.fleet-toolbar-row.chips { padding: 8px 14px; flex-wrap: wrap; }

.search-box {
  flex: 1;
  display: flex; align-items: center;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0 10px;
  height: 34px;
  gap: 6px;
  max-width: 420px;
  transition: border-color 0.12s;
}
.search-box:focus-within {
  border-color: var(--accent);
  background: var(--surface);
}
.search-box .material-icons-outlined { font-size: 16px; color: var(--text-hint); }
.search-box input {
  flex: 1; border: none; outline: none; background: transparent;
  font-size: 13px; color: var(--text); font-family: inherit;
}
/* Neutralize Quasar's q-input chrome when embedded in .search-box */
.search-box .q-field__control,
.search-box .q-field__native,
.search-box .q-field__inner { padding: 0 !important; min-height: auto !important; }
.search-box .q-field--borderless .q-field__control::before,
.search-box .q-field--borderless .q-field__control::after { display: none !important; }
.search-box .q-field { flex: 1; min-width: 0; }

.view-switcher, .density-switcher {
  display: flex;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 2px;
  height: 34px;
}
.view-btn, .density-btn {
  background: transparent; border: none; cursor: pointer;
  padding: 0 10px;
  display: flex; align-items: center; justify-content: center;
  gap: 4px;
  color: var(--text-muted);
  font-size: 12px; font-weight: 500;
  border-radius: 4px;
  transition: background 0.12s, color 0.12s;
}
.view-btn .material-icons-outlined { font-size: 18px; }
.view-btn.active, .density-btn.active {
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 1px 3px rgba(0,0,0,0.06);
}

.btn-fleet-primary {
  background: var(--sidebar);
  color: #fff;
  border: none;
  border-radius: 6px;
  height: 34px;
  padding: 0 14px;
  font-size: 12px; font-weight: 500;
  cursor: pointer;
  display: flex; align-items: center; gap: 6px;
}
.btn-fleet-primary:hover { background: #24334a; }
.btn-fleet-primary .material-icons-outlined { font-size: 16px; }

.fleet-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 5px 10px;
  font-size: 12px;
  color: var(--text-2);
  cursor: pointer;
  font-weight: 500;
  transition: all 0.12s;
}
.fleet-chip:hover {
  border-color: var(--border-strong);
  background: var(--surface);
}
.fleet-chip.active {
  background: var(--sidebar);
  color: #fff;
  border-color: var(--sidebar);
}
.fleet-chip.active .chip-count { background: rgba(255,255,255,0.15); color: #fff; }
.chip-dot { width: 6px; height: 6px; border-radius: 50%; }
.chip-count {
  background: var(--border);
  color: var(--text-muted);
  border-radius: 999px;
  padding: 1px 6px;
  font-size: 10px;
  min-width: 18px;
  text-align: center;
  font-weight: 600;
}
.fleet-chip.ghost {
  background: transparent;
  color: var(--text-muted);
  border: 1px dashed var(--border-strong);
}

/* ─── Content layout ───────────────────────────────── */
.fleet-content {
  display: grid;
  gap: 12px;
  align-items: flex-start;
  width: 100%;
  /* Animated layout switching. Both panes stay mounted; switching
     just changes the [data-layout] attribute which retargets the
     grid-template-columns rule. */
  transition: grid-template-columns 280ms cubic-bezier(0.4, 0, 0.2, 1);
}
/* DOM order is map-then-list (so state["_fleet_map_fly_to"] is set
   before any row click can fire). Visual order is restored via CSS
   `order`. */
.fleet-list-pane { min-width: 0; }
.fleet-map-pane  { min-width: 0; position: sticky; top: 20px; }

.fleet-content[data-layout="split"] {
  /* List pane sizes to its own widest content; map absorbs all
     remaining row width. As columns drop out of the list (e.g.
     Positions hidden below 1800px), the list shrinks and the map
     expands automatically. No more "vessel list has big gaps
     because it's pretending to fill the row." */
  grid-template-columns: auto minmax(0, 1fr);
}
.fleet-content[data-layout="split"] .fleet-list-pane { order: 0; }
.fleet-content[data-layout="split"] .fleet-map-pane  { order: 1; }

.fleet-content[data-layout="list"] {
  /* Map collapses to 0 width; list takes the row. */
  grid-template-columns: minmax(0, 1fr) 0;
}
.fleet-content[data-layout="list"] .fleet-list-pane { order: 0; }
.fleet-content[data-layout="list"] .fleet-map-pane  { order: 1; }

.fleet-content[data-layout="map"] {
  grid-template-columns: minmax(0, 0.35fr) minmax(0, 1fr);
}
.fleet-content[data-layout="map"] .fleet-list-pane { order: 0; }
.fleet-content[data-layout="map"] .fleet-map-pane  { order: 1; }

/* Map pane fade-out in list mode. The 0-width column would clip the
   map anyway, but the fade keeps the disappearance feeling intentional
   rather than abrupt. */
.fleet-content .fleet-map-pane {
  transition: opacity 200ms ease-out,
              visibility 0s linear 280ms;
  visibility: visible;
  opacity: 1;
}
.fleet-content[data-layout="list"] .fleet-map-pane {
  opacity: 0;
  visibility: hidden;
  transition: opacity 200ms ease-out,
              visibility 0s linear 0s;
  overflow: hidden;
}

/* ─── Vessel list ──────────────────────────────────── */
/* The list itself owns the grid-template-columns. Every row
   (header + data rows) is a subgrid that inherits these tracks,
   which is how the browser knows to align columns across all
   rows automatically (industry-standard data-table pattern).
   Column widths come from the WIDEST content across all rows
   in each column -- header label OR data value -- whichever is
   wider. So if "Confirmed" header is 72px and the data digit
   "4" is 8px, the column is 72px and everything stays aligned. */
.vessel-list {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  width: 100%;
  display: grid;
  /* Every column is `auto` -- sized to its widest content (header
     or data, whichever is wider; subgrid sees both). The whole
     list pane is sized by the parent split layout as `auto` too,
     so the LIST naturally hugs its content width and the MAP
     absorbs whatever row width is left over. No more "internal
     gaps inside the list because it's pretending to fill space
     it doesn't need." */
  grid-template-columns:
    auto                       /* marker */
    auto                       /* name+meta */
    auto                       /* status */
    auto                       /* activity */
    auto                       /* confirmed */
    auto                       /* pending */
    auto                       /* coords (hidden < 1800px) */
    auto                       /* positions (hidden < 1800px) */
    auto                       /* monitoring */
    auto;                      /* actions */
  column-gap: 30px;
  row-gap: 0;
}
.vessel-row-v2 {
  /* Each row is a subgrid spanning ALL columns of the parent
     .vessel-list. Column widths come from the parent grid;
     spacing comes from the parent's justify-content: space-evenly.
     column-gap is inherited from parent (0) so the row doesn't
     stack additional gaps on top of the evenly-distributed slack. */
  display: grid;
  grid-template-columns: subgrid;
  grid-column: 1 / -1;
  align-items: center;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  cursor: pointer;
  transition: background 0.1s;
  position: relative;
  width: 100%;
}
.vessel-row-v2:last-child { border-bottom: none; }
.vessel-row-v2:hover { background: var(--surface-alt); }
.vessel-row-v2.selected { background: #eff6ff; }
.vessel-row-v2.selected::before {
  content: "";
  position: absolute; left: 0; top: 0; bottom: 0;
  width: 3px;
  background: var(--accent);
}
.vessel-row-v2.roomy { padding: 16px 14px; }

.vessel-row-v2.header {
  background: var(--surface-alt);
  cursor: default;
  padding: 8px 14px;
}
.vessel-row-v2.header:hover { background: var(--surface-alt); }
.vessel-row-v2.header > div {
  font-size: 10px; font-weight: 600; letter-spacing: 0.5px;
  color: var(--text-hint); text-transform: uppercase;
}

.vr-marker {
  width: 36px; height: 36px;
  border-radius: 8px;
  background: var(--sidebar);
  display: flex; align-items: center; justify-content: center;
  color: #fff;
}
.vr-marker .material-icons-outlined { font-size: 18px; opacity: 0.85; }

.vr-name-col { min-width: 0; overflow: hidden; }
.vr-name-top { display: flex; align-items: center; gap: 6px; }
.vr-name {
  font-size: 13px; font-weight: 600; color: var(--text);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.vr-flag {
  font-size: 9px; color: var(--text-muted);
  background: var(--surface-alt);
  border: 1px solid var(--border);
  padding: 1px 5px;
  border-radius: 3px;
  letter-spacing: 0.3px;
  font-weight: 600;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vr-meta {
  font-size: 10.5px;
  color: var(--text-hint);
  margin-top: 3px;
  display: flex; gap: 5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vr-meta .sep { color: var(--border-strong); }

.vr-status-col { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.status-pill {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 8px;
  border-radius: 3px;
  font-size: 11px;
  font-weight: 600;
  width: fit-content;
}
.status-dot { width: 6px; height: 6px; border-radius: 50%; }

.vr-well-line {
  font-size: 10.5px;
  color: var(--text-2);
  display: flex; align-items: center; gap: 3px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vr-well-line.muted { color: var(--text-hint); }
.vr-well-line .material-icons-outlined { font-size: 12px; color: var(--text-hint); }

.vr-spark-col { display: flex; flex-direction: column; gap: 3px; }
.vr-spark-caption {
  font-size: 9px;
  color: var(--text-hint);
  letter-spacing: 0.3px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}

.vr-metric { text-align: center; }
.vr-metric-value {
  font-size: 16px; font-weight: 700; line-height: 1.1;
  font-variant-numeric: tabular-nums;
}
.vr-metric-label {
  font-size: 9px;
  color: var(--text-hint);
  margin-top: 2px;
  letter-spacing: 0.3px;
  text-transform: uppercase;
}

.vr-pos-col { font-size: 11px; min-width: 0; }
.vr-pos-coords {
  font-size: 10.5px;
  color: var(--accent);
  display: flex; align-items: center; gap: 3px;
  white-space: nowrap;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.vr-pos-region {
  font-size: 10px;
  color: var(--text-muted);
  margin-top: 2px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vr-pos-time {
  font-size: 9.5px;
  color: var(--text-hint);
  margin-top: 1px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}

.vr-live-col { display: flex; justify-content: center; }

/* iOS-style switch */
.ios-switch {
  position: relative;
  display: inline-block;
  width: 32px; height: 18px;
  cursor: pointer;
  flex-shrink: 0;
}
.ios-switch input { opacity: 0; width: 0; height: 0; }
.ios-track {
  position: absolute; inset: 0;
  background: var(--border-strong);
  border-radius: 999px;
  transition: background 0.15s;
}
.ios-thumb {
  position: absolute;
  top: 2px; left: 2px;
  width: 14px; height: 14px;
  background: #fff;
  border-radius: 50%;
  box-shadow: 0 1px 2px rgba(0,0,0,0.15);
  transition: transform 0.15s;
}
.ios-switch input:checked + .ios-track { background: var(--success); }
.ios-switch input:checked + .ios-track .ios-thumb { transform: translateX(14px); }

.vr-actions-col {
  display: flex; gap: 4px; justify-content: flex-end;
}
.btn-row-primary {
  background: var(--sidebar);
  color: #fff;
  border: none;
  border-radius: 5px;
  padding: 0 10px;
  height: 28px;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  display: flex; align-items: center; gap: 3px;
}
.btn-row-primary:hover { background: #24334a; }
.btn-row-primary .material-icons-outlined { font-size: 13px; }
.btn-row-icon {
  background: transparent;
  border: none;
  width: 28px; height: 28px;
  border-radius: 5px;
  color: var(--text-hint);
  cursor: pointer;
  display: flex; align-items: center; justify-content: center;
}
.btn-row-icon:hover { background: var(--surface-alt); color: var(--text-2); }
.btn-row-icon .material-icons-outlined { font-size: 16px; }

.fleet-list-empty {
  padding: 60px 20px;
  text-align: center;
  color: var(--text-muted);
}
.fleet-list-empty .material-icons-outlined {
  font-size: 36px;
  color: var(--border-strong);
  display: block;
  margin: 0 auto 8px;
}

/* ─── Map ──────────────────────────────────────────── */
.fleet-map-wrap {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  width: 100%;
}
.fleet-map-toolbar {
  display: flex; align-items: center; gap: 8px;
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
}
.fleet-map-title {
  display: flex; align-items: center; gap: 6px;
  font-size: 12px; font-weight: 600; color: var(--text);
}
.fleet-map-title .material-icons-outlined {
  font-size: 16px; color: var(--accent);
}
.fleet-map-meta {
  font-size: 10.5px; color: var(--text-hint);
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.fleet-map-canvas-wrap {
  position: relative;
  height: calc(100vh - 340px);
  min-height: 420px;
}

.fleet-map-canvas-wrap .leaflet-tile-pane {
  filter: grayscale(1) brightness(1.06) contrast(0.92);
}

.fleet-map-canvas-wrap.compact {
  /* Viewport-aware height -- 340px budget = top padding (~40) +
     KPI strip (~60) + toolbar (~140) + buffer (~100). Adjust if
     the chrome above the map changes. min-height is a fallback for
     narrow viewports where calc() yields a small value. */
  height: calc(100vh - 340px);
  min-height: 420px;
}

.fleet-map-legend {
  position: absolute;
  bottom: 12px; left: 12px;
  background: rgba(255,255,255,0.94);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 8px 10px;
  font-size: 10.5px;
  color: var(--text-2);
  box-shadow: 0 2px 6px rgba(0,0,0,0.04);
  z-index: 500;
  pointer-events: none;
}
.fleet-map-legend-title {
  font-size: 9px;
  letter-spacing: 0.6px;
  color: var(--text-hint);
  margin-bottom: 5px;
  font-weight: 600;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.fleet-map-legend-row {
  display: flex; align-items: center; gap: 6px;
  margin-top: 2px;
  font-size: 10.5px;
}
.fleet-map-legend-dot {
  width: 7px; height: 7px; border-radius: 50%;
}

/* Fleet marker labels — keep only a subtle badge */
.fleet-marker-label {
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
.fleet-marker-label::before { border-right-color: #1e2a3a !important; }

/* ─── Detail drawer ────────────────────────────────── */
.vessel-drawer-scrim {
  position: fixed; inset: 0;
  background: rgba(26, 26, 46, 0.35);
  z-index: 1200;
  animation: fleet-fade-in 0.18s ease;
}
.vessel-drawer {
  position: fixed;
  top: 0; right: 0;
  width: 520px;
  max-width: 94vw;
  height: 100vh;
  background: var(--surface);
  border-left: 1px solid var(--border);
  z-index: 1201;
  display: flex;
  flex-direction: column;
  box-shadow: -8px 0 32px rgba(15, 23, 42, 0.15);
  animation: fleet-slide-in 0.22s cubic-bezier(0.22, 0.61, 0.36, 1);
  overflow-y: auto;
}
@keyframes fleet-slide-in { from { transform: translateX(100%); } to { transform: none; } }
@keyframes fleet-fade-in  { from { opacity: 0; } to { opacity: 1; } }

.vd-header {
  display: flex; align-items: flex-start;
  padding: 18px 22px 14px;
  border-bottom: 1px solid var(--border);
  gap: 10px;
}
.vd-title-block { flex: 1; min-width: 0; }
.vd-eyebrow {
  font-size: 9.5px;
  letter-spacing: 1.4px;
  color: var(--text-hint);
  font-weight: 600;
  margin-bottom: 4px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vd-title {
  font-size: 20px; font-weight: 700;
  letter-spacing: -0.3px; line-height: 1.15;
}
.vd-sub {
  font-size: 11px; color: var(--text-muted); margin-top: 4px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vd-close {
  background: transparent;
  border: 1px solid var(--border);
  border-radius: 6px;
  width: 32px; height: 32px;
  cursor: pointer;
  color: var(--text-muted);
  display: flex; align-items: center; justify-content: center;
}
.vd-close:hover { background: var(--surface-alt); }

.vd-statusbar {
  display: flex; align-items: center; gap: 10px;
  padding: 12px 22px;
  background: var(--surface-alt);
  border-bottom: 1px solid var(--border);
}
.vd-well {
  font-size: 11px;
  display: flex; align-items: center; gap: 4px;
  color: var(--text-2);
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vd-well .material-icons-outlined { font-size: 13px; color: var(--accent); }
.vd-live-label {
  font-size: 9.5px; letter-spacing: 0.8px;
  color: var(--text-hint); font-weight: 600;
}

.vd-stats {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 0;
  border-bottom: 1px solid var(--border);
}
.vd-stat {
  padding: 14px 18px;
  border-right: 1px solid var(--border);
}
.vd-stat:last-child { border-right: none; }
.vd-stat-label {
  font-size: 9.5px;
  letter-spacing: 0.5px;
  color: var(--text-hint);
  text-transform: uppercase;
  margin-bottom: 4px;
  font-weight: 600;
}
.vd-stat-value {
  font-size: 22px; font-weight: 700;
  line-height: 1; color: var(--text);
  font-variant-numeric: tabular-nums;
}

.vd-section {
  padding: 16px 22px;
  border-bottom: 1px solid var(--border);
}
.vd-section-head {
  display: flex; align-items: center; justify-content: space-between;
  margin-bottom: 10px;
}
.vd-section-title {
  font-size: 11px; font-weight: 700;
  letter-spacing: 0.6px; text-transform: uppercase;
  color: var(--text-2);
}

.vd-spark-wrap {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 10px 12px;
}
.vd-empty {
  padding: 18px;
  text-align: center;
  font-size: 11px;
  color: var(--text-hint);
  background: var(--surface-alt);
  border-radius: 5px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}

.vd-wells-list { display: flex; flex-direction: column; gap: 6px; }
.vd-well-item {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 5px;
  position: relative;
  overflow: hidden;
}
.vd-well-bar { position: absolute; left: 0; top: 0; bottom: 0; width: 3px; }
.vd-well-main { flex: 1; min-width: 0; margin-left: 4px; }
.vd-well-name { font-size: 12px; font-weight: 600; color: var(--text); }
.vd-well-meta {
  font-size: 10px; color: var(--text-muted); margin-top: 2px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
}
.vd-well-badge {
  font-size: 10px; font-weight: 600;
  padding: 2px 8px;
  border-radius: 3px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
}
.vd-well-badge.confirmed { background: var(--success-bg); color: var(--success); }
.vd-well-badge.pending   { background: var(--warning-bg); color: var(--warning); }
.vd-well-badge.rejected  { background: var(--danger-bg);  color: var(--danger); }

.vd-coords {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 10px 14px;
  font-size: 11px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}
.vd-coords > div {
  display: flex; justify-content: space-between;
  padding: 3px 0;
}
.vd-coords > div span:first-child {
  color: var(--text-hint);
  text-transform: uppercase;
  letter-spacing: 0.4px;
  font-size: 10px;
}
.vd-coords > div span:last-child {
  color: var(--text); font-weight: 500;
}

.vd-footer {
  margin-top: auto;
  padding: 14px 22px;
  border-top: 1px solid var(--border);
  display: flex;
  gap: 8px;
  align-items: center;
  background: var(--surface-alt);
  position: sticky;
  bottom: 0;
}
.btn-ghost-fleet {
  background: transparent;
  border: 1px solid var(--border);
  border-radius: 6px;
  height: 32px;
  padding: 0 12px;
  font-size: 12px; font-weight: 500;
  color: var(--text-2);
  cursor: pointer;
  display: flex; align-items: center; gap: 6px;
}
.btn-ghost-fleet:hover { background: var(--surface); }
.btn-ghost-fleet .material-icons-outlined { font-size: 15px; }

/* ─── Tweaks panel ─────────────────────────────────── */
.tweaks-panel {
  position: fixed;
  right: 18px; bottom: 18px;
  width: 280px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 30px rgba(15, 23, 42, 0.14);
  z-index: 1150;
  overflow: hidden;
  font-size: 12px;
}
.tweaks-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 14px;
  background: var(--sidebar);
  color: #fff;
  font-size: 11px; font-weight: 700;
  letter-spacing: 0.8px;
  text-transform: uppercase;
}
.tweaks-close {
  background: transparent; border: none; cursor: pointer;
  color: rgba(255,255,255,0.6);
  display: flex;
}
.tweaks-body { padding: 12px 14px; display: flex; flex-direction: column; gap: 12px; }
.tweak-row { display: flex; flex-direction: column; gap: 6px; }
.tweak-label {
  font-size: 10px;
  letter-spacing: 0.4px;
  color: var(--text-hint);
  text-transform: uppercase;
  font-weight: 600;
}
.tweak-options {
  display: flex; gap: 4px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 2px;
}
.tweak-option {
  flex: 1;
  background: transparent; border: none; cursor: pointer;
  padding: 6px 8px;
  font-size: 11px;
  color: var(--text-muted);
  border-radius: 3px;
  font-weight: 500;
}
.tweak-option.active {
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 1px 2px rgba(0,0,0,0.08);
}
.accent-swatches { display: flex; gap: 6px; }
.accent-swatch {
  width: 26px; height: 26px;
  border-radius: 6px;
  border: 2px solid transparent;
  cursor: pointer;
}
.accent-swatch.active { border-color: var(--text); }

.tweaks-fab {
  position: fixed;
  right: 18px; bottom: 18px;
  width: 44px; height: 44px;
  border-radius: 50%;
  background: var(--sidebar);
  color: #fff;
  border: none;
  cursor: pointer;
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.25);
  display: flex; align-items: center; justify-content: center;
  z-index: 1100;
}
.tweaks-fab:hover { background: #24334a; }
.tweaks-fab .material-icons-outlined { font-size: 20px; }

/* ─── 2026-05 v3 additions ───────────────────────────── */

/* Responsive: hide Coords + Positions columns below 1800px and
   restate the row template without them. Header cells and row cells
   both carry the .vr-coords-col / .vr-positions-col classes so they
   hide together. */
/* ─── Responsive tiers (4 total) ───────────────────────────
   ≥ 2200px  : 10 cols (full)            -- 2560x1440 etc.
   1500-2199 : 9 cols, drop positions    -- 1920x1080
   1024-1499 : 8 cols, drop positions+coords -- small laptops
   <  1024px : 7 cols, also drop activity sparkline

   Rules: each tier restates the .vessel-list grid-template-columns
   without the hidden tracks, and toggles display:none on the
   corresponding row/header cells via the .vr-*-col classes.
   Subgrid means we DON'T need to restate the row template; rows
   pick up the parent's new column count automatically.

   Always visible at every tier:
     marker · name · status · confirmed · pending · monitoring · actions
*/

/* Tier 2: 1500-2199px -- drop POSITIONS only (keep COORDS).
   Note the explicit `.vessel-row-v2 > ...` selector below: a
   later rule `.vessel-row-v2 > * { display: flex }` has higher
   specificity than a bare `.vr-positions-col`, so without
   matching its specificity our `display: none` would lose. */
@media (max-width: 2199px) {
  .vessel-row-v2 > .vr-positions-col { display: none; }
  .vessel-list {
    grid-template-columns:
      auto                       /* marker */
      auto                       /* name+meta */
      auto                       /* status */
      auto                       /* activity */
      auto                       /* confirmed */
      auto                       /* pending */
      auto                       /* coords */
      auto                       /* monitoring */
      auto;                      /* actions */
    column-gap: 20px;
  }
}

/* Tier 3: 1280-1799px (compact) -- drop COORDS, ACTIVITY
   sparkline, MMSI from vessel meta, and collapse the action
   button to "Open" + eye icon (no "page" suffix). Map height
   bumps up because horizontal real estate is the constraint
   at this size and the user reads vertically anyway. */
@media (max-width: 1799px) {
  .vessel-row-v2 > .vr-coords-col { display: none; }
  .vessel-row-v2 > .vr-spark-col  { display: none; }
  /* MMSI piece in the vessel name meta. The CSS hides the entire
     span including its leading "· " separator. */
  .vr-meta-mmsi { display: none; }
  .vessel-list {
    grid-template-columns:
      auto                       /* marker */
      auto                       /* name+meta */
      auto                       /* status */
      auto                       /* confirmed */
      auto                       /* pending */
      auto                       /* monitoring */
      auto;                      /* actions */
    column-gap: 16px;
  }
  /* Taller map -- compensates for less horizontal space. */
  .fleet-map-canvas-wrap.compact {
    height: calc(100vh - 200px);
    min-height: 320px;
  }
}

/* Tier 4 removed in v14 -- all narrow-screen behaviours
   (sparkline drop, MMSI drop, button text collapse) moved up to
   Tier 3 which now fires at <1800px. If you need additional
   adjustments for very narrow widths (e.g. <900px) you can add
   them back here. */

/* ─── Header subtitle (for "Activity 30d") ────────────── */
.vessel-row-v2.header .hdr-sub {
  font-weight: 400;
  font-size: 10px;
  color: var(--text-hint);
  margin-left: 4px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
}

/* ─── Positions cell (when shown) ─────────────────────── */
.vr-positions-cell {
  text-align: center;
}
.vr-pos-count-value {
  font-size: 14px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--text);
  line-height: 1;
}
.vr-pos-count-label {
  font-size: 10px;
  color: var(--text-hint);
  text-transform: uppercase;
  letter-spacing: 0.4px;
  margin-top: 2px;
}

/* ─── Well-name link in status sub-line ───────────────── */
.vr-well-link {
  color: var(--text);
  text-decoration: none;
  border-bottom: 1px dashed var(--border-strong);
  transition: color 0.12s, border-color 0.12s;
  cursor: pointer;
}
.vr-well-link:hover {
  color: var(--accent);
  border-bottom-color: var(--accent);
}

/* ─── Split button v5 -- unified filled design ────────
   One painted shape with two interactive halves. The fill
   color is what makes this read as ONE button: the divider
   is a hairline in a lighter shade of the fill (not a
   border between two boxes), inset 5px top/bottom so it
   feels internal. Each half lifts on hover, container
   shadow deepens. Matches .btn-row-primary so primary
   actions across the page share one language.

   Still <a> elements, not <button>, to dodge Quasar's
   global button styles. */
.vr-actions-col {
  display: flex;
  align-items: center;
  justify-content: flex-end;
}
.vr-split-btn {
  display: inline-flex;
  align-items: stretch;
  height: 26px;
  background: var(--sidebar);
  border-radius: 5px;
  overflow: hidden;
  line-height: 1;
  font-size: 11.5px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
  transition: box-shadow 120ms ease;
}
.vr-split-btn:hover {
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.18);
}
.vr-split-btn a {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  color: #fff;
  background: transparent;
  cursor: pointer;
  border: 0;
  outline: 0;
  user-select: none;
  font: inherit;
  letter-spacing: 0;
  text-transform: none;
  transition: background 120ms ease;
}
.vr-split-btn a:hover {
  background: rgba(255, 255, 255, 0.10);
  text-decoration: none;
}
.vr-split-btn a:active {
  background: rgba(0, 0, 0, 0.18);
}
.vr-split-btn a:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
.vr-split-btn .vr-split-main {
  padding: 0 12px;
  font-weight: 500;
  gap: 4px;
  white-space: nowrap;
}
.vr-split-btn .vr-split-main .material-icons-outlined {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
}
/* Hairline in a lighter shade of the fill, inset top/bottom.
   This is the move that makes the button read as one shape
   instead of two boxes touching. Margin-not-padding so the
   parent keeps overflow:hidden and the rounded corners stay
   clean. */
.vr-split-btn .vr-split-divider {
  width: 1px;
  background: rgba(255, 255, 255, 0.18);
  flex: 0 0 auto;
  margin: 5px 0;
}
.vr-split-btn .vr-split-side {
  padding: 0 8px;
}
.vr-split-btn .vr-split-side .material-icons-outlined {
  font-size: 15px;
  color: rgba(255, 255, 255, 0.85);
  transition: color 120ms ease;
}
.vr-split-btn .vr-split-side:hover .material-icons-outlined {
  color: #fff;
}

/* Compact tier: tighter horizontal padding. Vertical size
   stays put since rows already use it as a baseline. */
@media (max-width: 1799px) {
  .vr-split-btn { height: 26px; font-size: 11px; }
  .vr-split-btn .vr-split-main { padding: 0 10px; }
  .vr-split-btn .vr-split-side { padding: 0 7px; }
}

/* ─── Drawer top stat tiles (CENTERED label + value) ─────
   Both the label and the value are horizontally centered
   inside each tile. */
.vd-stats-grid .vd-stat,
.vd-stat {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
}
.vd-stat-label {
  text-align: center;
}
.vd-stat-value {
  text-align: center;
}

/* ─── Drawer Position card ────────────────────────────────
   Two-line card: bigger monospace coords on top, a row of small
   "chips" below for Speed / Heading / Last fix. */
.vd-pos-card {
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.vd-pos-card--empty {
  flex-direction: row;
  align-items: center;
  gap: 8px;
  color: var(--text-hint);
  font-size: 12px;
}
.vd-pos-card--empty .material-icons-outlined {
  font-size: 18px;
  color: var(--text-hint);
}
.vd-pos-card-coords {
  display: flex;
  align-items: center;
  gap: 6px;
  font-family: 'SF Mono', ui-monospace, Consolas, monospace;
  font-size: 15px;
  font-weight: 600;
  color: var(--text);
}
.vd-pos-card-coords .material-icons-outlined {
  font-size: 16px;
  color: var(--accent);
}
.vd-pos-card-coords .vd-pos-sep {
  color: var(--text-hint);
  margin: 0 2px;
}
.vd-pos-card-chips {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
}
.vd-pos-chip {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.vd-pos-chip-label {
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.5px;
  text-transform: uppercase;
  color: var(--text-hint);
}
.vd-pos-chip-value {
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
  font-variant-numeric: tabular-nums;
}
.vd-pos-chip-value em {
  font-style: normal;
  font-weight: 400;
  color: var(--text-muted);
  margin-left: 1px;
}


/* ─── Cell content alignment (subgrid columns) ────────────
   Cells inside a row use flex column to stack their inner
   stuff (label above value, etc.). align-items: center keeps
   them horizontally centered inside their auto-sized column.
   This is what makes header label and row data appear on the
   same horizontal axis -- both center inside the SAME track
   width. Left-aligned overrides for name / status / coords
   (those contain stacked text that reads better flush-left). */
.vessel-row-v2 > * {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  min-width: 0;
}
.vessel-row-v2 > .vr-name-col,
.vessel-row-v2.header > div:nth-child(2) {
  align-items: flex-start;
  text-align: left;
}
.vessel-row-v2 > .vr-status-col,
.vessel-row-v2.header > div:nth-child(3) {
  align-items: flex-start;
  text-align: left;
}
.vessel-row-v2 > .vr-coords-col,
.vessel-row-v2.header > div.vr-coords-col {
  align-items: flex-start;
  text-align: left;
}
.vessel-row-v2 > .vr-actions-col {
  align-items: flex-end;
}

"""