"""
ui/components/dashboard/styles.py
=================================
Dashboard CSS. Injected once per page render via inject_dashboard_css().

Layout choices
--------------
* Max-width: the dashboard tops out at 1680px and centers itself. On
  ultra-wide displays (2560+) the cards would otherwise stretch to
  ~580px each which looks unbalanced. 1680 is wide enough to show
  all four bins comfortably (~395px each) while keeping comfortable
  side margins on big monitors.
* The exceedance table's grid template comes from the section file
  via the `--exceed-cols` CSS variable, so column count can change
  with metric count without the CSS having to know.

Responsive
----------
  >= 1280px: 4-bin grid, full exceedance, 4-col system grid
   768-1279: bins 2x2, system grid 2-wide; exceedance keeps columns
  <    768:  everything stacks 1-wide
"""

from nicegui import ui
from ui.styles import C


_CSS = f"""
/* ─── Outer container ──────────────────────────────────────────────
   Three things at once:
   - width:100% so flex children don't collapse to content-width
     (NiceGUI's default behavior inside a ui.column)
   - max-width caps the dashboard on wide displays — without this,
     cards stretch to ~580px each at 2560x1271 which looks empty.
   - margin:0 auto centers within the page_layout gutter so we get
     balanced left/right margins instead of all space on the right. */

.dash-root {{
  /* Width caps per tier. Smaller screens use 100% of the page_layout
     gutter; bigger screens center the dashboard with progressively
     more breathing room on either side.

     Tiers (each overrides the previous):
       < 1280px    no cap     -- let the page_layout gutter handle it
       1280-1599   1240px     -- laptops; small comfort margin
       1600-1919   1480px     -- standard desktop monitors
       1920-2559   1620px     -- full HD wide
       >= 2560     1760px     -- 4K / ultrawide; biggest cap

     Adjust any number below to taste. */
  width: 100%;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 32px;
  padding-bottom: 48px;
}}
@media (min-width: 1280px) {{ .dash-root {{ max-width: 1140px; }} }}
@media (min-width: 1600px) {{ .dash-root {{ max-width: 1380px; }} }}
@media (min-width: 1920px) {{ .dash-root {{ max-width: 1420px; }} }}
@media (min-width: 2560px) {{ .dash-root {{ max-width: 1680px; }} }}

/* ─── Section wrapper ──────────────────────────────────────────────
   Each of the three sections (pending actions, exceedance, system
   health) wraps its header + body in <section.dash-section>. This
   collapses the section into ONE child of .dash-root, so the
   `gap: 32` on .dash-root only fires between sections — not between
   the section header and its own body. Without this wrapper, the
   visual "gap below the section title" doubled up to ~60px. */
.dash-section {{
  display: flex;
  flex-direction: column;
  gap: 18px;          /* breathing room between subtitle and body */
}}

/* ─── Section header ─────────────────────────────────────────────
   Margin-bottom 0 because .dash-section's gap handles spacing now. */
.dash-section-header {{
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.dash-section-header .dsh-row {{
  display: flex; align-items: baseline; gap: 12px;
}}
.dsh-num {{
  font-size: 15px; font-weight: 700;
  color: {C['text_hint']};
  letter-spacing: 1.2px;
  font-variant-numeric: tabular-nums;
  min-width: 18px;
}}
.dsh-title {{
  /* Override <h2> default top/bottom margins. NiceGUI's ui.html()
     wraps content in its own <div>, but the inner <h2> still
     carries the browser's default ~0.83em top and bottom margins.
     Force 0 on all sides; .dash-section-header's gap handles
     spacing now. line-height: 1 collapses the h2's visual box to
     the glyph height so the hint doesn't drift far below it. */
  margin: 0 !important;
  line-height: 1.1;
  font-size: 17px; font-weight: 700; color: {C['text']};
  letter-spacing: -0.3px;
}}
.dsh-spacer {{ flex: 1; }}
.dsh-hint {{
  /* <p> has ~1em top + 1em bottom default browser margins, which is
     the source of the giant gap to the cards below. !important
     defeats both the default and any stray Quasar/Tailwind reset. */
  margin: 0 !important;
  padding-left: 24px;
  font-size: 12px;
  color: {C['text_muted']};
  line-height: 1.3;
  /* One-liner: remove the 720px cap so the hint stays on one row
     on normal/wide screens. max-width removed + nowrap + ellipsis
     means the text only collapses to two lines when the viewport
     is genuinely too narrow (media query below). */
  max-width: none;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
/* On narrow viewports (laptops < 1100px), let the hint wrap rather
   than truncate -- otherwise users miss the instruction. */
@media (max-width: 1099px) {{
  .dsh-hint {{
    white-space: normal;
    overflow: visible;
  }}
}}

/* ─── Pending-actions bin grid ──────────────────────── */
.dash-bin-grid {{
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  width: 100%;
}}
.dash-bin {{
  background: #fff;
  border: 1px solid {C['border']};
  border-radius: 8px;
  padding: 16px 18px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 220px;
}}
.dash-bin-head {{
  display: flex;
  align-items: center;
  gap: 9px;
}}
.dash-bin-step {{
  width: 24px; height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 700;
  flex-shrink: 0;
  color: #fff;
}}
.dash-bin-step.is-empty {{
  background: {C['surface_alt']};
  color: {C['text_hint']};
}}
.dash-bin-title {{
  font-size: 11px;
  font-weight: 700;
  color: {C['text_2']};
  letter-spacing: 0.5px;
  text-transform: uppercase;
}}
.dash-bin-count {{
  display: flex;
  align-items: baseline;
  gap: 8px;
}}
.dash-bin-count .num {{
  font-size: 40px; font-weight: 700;
  color: {C['text']};
  letter-spacing: -1.2px;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}}
.dash-bin-count .num.is-empty {{
  color: {C['text_hint']};
}}
.dash-bin-count .unit {{
  font-size: 11px; color: {C['text_muted']};
}}
.dash-bin-items {{
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 10px;
  border-top: 1px solid {C['border']};
}}
.dash-bin-item {{
  display: flex; flex-direction: column; gap: 1px; min-width: 0;
}}
.dash-bin-item .primary {{
  font-size: 12px;
  font-weight: 600;
  color: {C['text']};
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.dash-bin-item .secondary {{
  font-size: 11px;
  color: {C['text_muted']};
  font-variant-numeric: tabular-nums;
}}
.dash-bin-more {{
  font-size: 11px;
  color: {C['text_hint']};
  font-variant-numeric: tabular-nums;
  padding-top: 2px;
}}
.dash-bin-empty {{
  font-size: 12px;
  color: {C['text_hint']};
  font-style: italic;
  display: flex;
  align-items: center;
  gap: 6px;
  padding-top: 4px;
}}
.dash-bin-empty .material-icons-outlined {{
  font-size: 16px;
  color: {C['success']};
}}
.dash-bin-cta {{
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
  text-decoration: none;
  margin-top: 2px;
}}
.dash-bin-cta .material-icons-outlined {{
  font-size: 14px;
}}
.dash-bin-cta:hover {{ text-decoration: underline; }}

/* ─── Exceedance table ──────────────────────────────── */
.dash-ex-card {{
  background: #fff;
  border: 1px solid {C['border']};
  border-radius: 8px;
  overflow: hidden;
  width: 100%;
}}
.dash-ex-header,
.dash-ex-row {{
  display: grid;
  grid-template-columns: var(--exceed-cols);
  align-items: center;
  padding: 11px 20px;
}}
.dash-ex-header {{
  background: {C['surface_alt']};
  border-bottom: 1px solid {C['border']};
  align-items: baseline;
  font-size: 10px;
  font-weight: 700;
  color: {C['text_muted']};
  letter-spacing: 0.6px;
  text-transform: uppercase;
}}
.dash-ex-header .right {{ text-align: right; }}
.dash-ex-header .colhead {{
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-left: 20px;
}}
.dash-ex-header .colhead .thresholds {{
  font-size: 9px;
  color: {C['text_hint']};
  letter-spacing: 0.3px;
  text-transform: none;
  font-weight: 500;
}}
.dash-ex-row {{
  padding: 14px 20px;
  border-bottom: 1px solid {C['border']};
}}
.dash-ex-row:last-child {{ border-bottom: none; }}
.dash-ex-vessel {{
  display: flex; flex-direction: column; gap: 2px; min-width: 0;
}}
.dash-ex-vessel .name {{
  font-size: 13px; font-weight: 600; color: {C['text']};
}}
.dash-ex-vessel .meta {{
  font-size: 11px;
  color: {C['text_muted']};
  font-variant-numeric: tabular-nums;
}}
.dash-ex-opdays {{
  font-size: 16px; font-weight: 700; color: {C['text']};
  text-align: right;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.3px;
  padding-right: 16px;
}}
.dash-ex-cell {{
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}}
.dash-ex-bar {{
  position: relative; height: 8px;
  background: {C['surface_alt']};
  border-radius: 2px;
  overflow: hidden;
  display: flex;
}}
.dash-ex-bar .fill-watch  {{ background: {C['warning']}; }}
.dash-ex-bar .fill-severe {{ background: {C['danger']}; }}
.dash-ex-numbers {{
  display: flex; align-items: baseline; gap: 12px;
  font-variant-numeric: tabular-nums;
}}
.dash-ex-numbers .num-warn,
.dash-ex-numbers .num-severe {{
  font-size: 11px; color: {C['text_muted']};
}}
.dash-ex-numbers .v {{ font-weight: 700; }}
.dash-ex-numbers .num-warn   .v.on {{ color: {C['warning']}; }}
.dash-ex-numbers .num-severe .v.on {{ color: {C['danger']}; }}
.dash-ex-numbers .v.off            {{ color: {C['text_hint']}; }}
.dash-ex-numbers .lbl              {{ margin-left: 3px; font-size: 10px; }}
.dash-ex-numbers .grow             {{ flex: 1; }}
.dash-ex-numbers .total {{
  font-size: 11px; font-weight: 600;
}}
.dash-ex-numbers .total.has  {{ color: {C['text']}; }}
.dash-ex-numbers .total.none {{ color: {C['text_hint']}; }}

.dash-ex-empty {{
  padding: 28px 22px;
  text-align: center;
  font-size: 13px;
  color: {C['text_muted']};
}}

/* ─── System health grid ───────────────────────────────────────────
   Status dot color logic (kept in sync with services/dashboard_service.py):
     ok    → success green, STATIC (no pulse) — last activity <6h
     warn  → warning amber, PULSING            — last activity 6h-24h
     down  → danger  red,   PULSING            — last activity >24h, or job failed
   The pulse on warn+down draws the eye; ok cells fade into the rest. */
.dash-sys-grid {{
  background: #fff;
  border: 1px solid {C['border']};
  border-radius: 8px;
  overflow: hidden;
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  width: 100%;
}}
.dash-sys-cell {{
  padding: 14px 16px;
  display: flex;
  gap: 11px;
  border-right: 1px solid {C['border']};
  border-bottom: 1px solid {C['border']};
}}
.dash-sys-cell.no-right  {{ border-right: none; }}
.dash-sys-cell.no-bottom {{ border-bottom: none; }}
.dash-sys-dot {{
  /* <span> is inline by default; width/height are ignored on inline
     elements. inline-block makes the dot render at the requested
     dimensions. (Or block would also work since the dot's parent is
     a flex container, but inline-block is the safer minimum fix.) */
  display: inline-block;
  width: 10px; height: 10px;
  border-radius: 5px;
  margin-top: 6px;
  flex-shrink: 0;
  /* Subtle ring around every dot so OK cells look intentional, not absent. */
  box-shadow: 0 0 0 2px rgba(0,0,0,0.02);
}}
.dash-sys-dot.warn,
.dash-sys-dot.down {{ animation: dash-pulse 1.4s ease-in-out infinite; }}
@keyframes dash-pulse {{
  0%, 100% {{ opacity: 1; transform: scale(1); }}
  50%      {{ opacity: 0.45; transform: scale(0.85); }}
}}
.dash-sys-body {{ flex: 1; min-width: 0; }}
.dash-sys-label {{
  font-size: 13px;
  font-weight: 600;
  color: {C['text']};
}}
.dash-sys-state {{
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.4px;
  text-transform: uppercase;
  margin-top: 2px;
}}
.dash-sys-detail {{
  font-size: 11px;
  color: {C['text_muted']};
  margin-top: 3px;
  line-height: 1.4;
}}

/* ─── Responsive ─────────────────────────────────────────────── */
@media (max-width: 1279px) {{
  .dash-bin-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
  .dash-sys-grid {{ grid-template-columns: repeat(2, 1fr); }}
}}
@media (max-width: 767px) {{
  .dash-bin-grid {{ grid-template-columns: 1fr; }}
  .dash-sys-grid {{ grid-template-columns: 1fr; }}
  .dash-ex-header,
  .dash-ex-row {{
    grid-template-columns: 1fr;
    gap: 8px;
  }}
}}
"""


def inject_dashboard_css():
    """Inject the dashboard stylesheet + Material Icons CDN link."""
    ui.add_head_html(
        '<link rel="stylesheet" '
        'href="https://fonts.googleapis.com/icon?family=Material+Icons+Outlined"/>'
    )
    ui.add_head_html(f"<style>{_CSS}</style>")