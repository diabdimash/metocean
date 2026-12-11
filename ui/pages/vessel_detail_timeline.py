"""
ui/pages/vessel_detail_timeline.py — Day-by-day timeline view for the
Timeline tab of the vessel detail page.

Extracted from pages/vessel_detail.py because this single function was
~250 lines. It renders one row per day in the focus range, with a
dwell-ratio activity bar and inline gap warnings.
"""

from nicegui import ui

from ui.tokens import WELL_PALETTE
from ui.components.shared.cards import empty_state

def render_timeline_list(state: dict):
    """The Timeline tab — chronological day-by-day view.

    Layout per row (4-column grid):
        [DATE]  [WELL BADGES]  [ACTIVITY BAR]  [PTS]

    Activity bar is colored by dwell ratio:
        dwell > 0.6 → green  (mostly stationary)
        dwell > 0.2 → blue   (some stationary)
        else        → gray   (moving)

    Missing days render with a hatched bar and '—' for points, and are
    not clickable. Gap warnings appear inline between rows whenever
    a run of missing days exceeds the gap threshold.
    """
    from collections import defaultdict
    from datetime import datetime as _dt, timedelta as _td

    positions = state.get("positions", [])
    all_wells = state.get("all_wells", [])
    speed_thresh = state.get("speed_threshold", 0.5)
    gap_threshold = max(2, int(state.get("gap_days", 5)))

    f_from = state.get("focus_from")
    f_to = state.get("focus_to")
    if not f_from or not f_to:
        empty_state("No focus range.", "schedule")
        return

    try:
        d0 = _dt.strptime(f_from, "%Y-%m-%d")
        d1 = _dt.strptime(f_to, "%Y-%m-%d")
    except Exception:
        empty_state("Invalid date range.", "error")
        return

    # Group positions by day
    by_day = defaultdict(list)
    for p in positions:
        key = (p.get("position_utc") or "")[:10]
        if key and f_from <= key <= f_to:
            by_day[key].append(p)

    # Well coverage per day
    # Numbering goes through the shared well_numbering helper so it's
    # stable and consistent with the ribbon and map. Two important
    # consequences:
    #   * The number painted into each day ("W3") is the well's STABLE
    #     number — it no longer shuffles when detection adds a pending
    #     extension candidate.
    #   * Matched extension candidates do NOT paint day coverage of
    #     their own. They're a proposed change to a confirmed well, not
    #     a well — they're surfaced separately as ext_days below.
    #
    # For ongoing wells (is_ongoing=1) the band extends to "today" — the
    # vessel is still on station, so every day from start through the
    # present belongs to it.
    from datetime import date as _date
    from ui.components.shared.well_numbering import number_wells
    today_str = _date.today().strftime("%Y-%m-%d")
    numbering = number_wells(all_wells, state.get("extensions", []))

    def _span(w):
        ws = w.get("confirmed_start") or w.get("detected_start")
        if not ws:
            return None, None
        if w.get("is_ongoing"):
            return ws, today_str
        we = w.get("confirmed_end") or w.get("detected_end") or ws
        return ws, we

    # Numbered wells paint day coverage, keyed by their stable number.
    well_days = defaultdict(list)
    for w in numbering.numbered_wells:
        ws, we = _span(w)
        if ws is None:
            continue
        num = w["_num"]
        try:
            sd = _dt.strptime(ws, "%Y-%m-%d")
            ed = _dt.strptime(we, "%Y-%m-%d")
            cur = sd
            while cur <= ed:
                well_days[cur.strftime("%Y-%m-%d")].append(num)
                cur += _td(days=1)
        except Exception:
            pass

    # Extension candidates: collect the days they'd cover, mapped to
    # their label ("W4E->"), so the timeline can show a faint "proposed
    # extension" marker without treating them as wells.
    ext_days = defaultdict(list)
    for w in numbering.extension_wells:
        ws, we = _span(w)
        if ws is None:
            continue
        label = w["_label"]
        try:
            sd = _dt.strptime(ws, "%Y-%m-%d")
            ed = _dt.strptime(we, "%Y-%m-%d")
            cur = sd
            while cur <= ed:
                ext_days[cur.strftime("%Y-%m-%d")].append(label)
                cur += _td(days=1)
        except Exception:
            pass

    # Build per-day records
    days = []
    cur = d0
    while cur <= d1:
        iso = cur.strftime("%Y-%m-%d")
        dp = by_day.get(iso, [])
        n = len(dp)
        stat_count = sum(
            1 for p in dp if (p.get("speed") or 0) <= speed_thresh
        )
        dwell = stat_count / n if n else 0
        days.append({
            "i":       len(days),
            "date":    iso,
            "dt":      cur,
            "points":  n,
            "dwell":   dwell,
            "missing": n == 0,
            "wells":   well_days.get(iso, []),
            "ext":     ext_days.get(iso, []),
            "month":   cur.strftime("%B %Y"),
        })
        cur += _td(days=1)

    if not days:
        empty_state("No days in range.", "schedule")
        return

    # Detect gaps — runs of missing days (not covered by any well) that
    # span at least gap_threshold days. Each gap is keyed by the index
    # of the last day BEFORE the gap (so it renders AFTER that row).
    gaps_after = {}
    run_start = None
    for i, d in enumerate(days):
        if d["missing"] and not d["wells"]:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                span = i - run_start
                if span >= gap_threshold:
                    # Gap belongs after the row preceding the run.
                    anchor = run_start - 1
                    if anchor >= 0:
                        gaps_after[anchor] = {
                            "span":     span,
                            "hours":    span * 24,
                            "severity": "error" if span >= 10 else "warn",
                        }
                run_start = None
    if run_start is not None:
        span = len(days) - run_start
        if span >= gap_threshold:
            anchor = run_start - 1
            if anchor >= 0:
                gaps_after[anchor] = {
                    "span":     span,
                    "hours":    span * 24,
                    "severity": "error" if span >= 10 else "warn",
                }

    # Summary
    total_pts = sum(d["points"] for d in days)
    active_days = sum(1 for d in days if d["wells"])
    missing_days = sum(1 for d in days if d["missing"])
    sel_day = state.get("selected_day")

    parts = []

    # Summary row
    parts.append(
        f'<div class="dt-summary">'
        f'{len(days)} days · {active_days} active · '
        f'{missing_days} gaps · {total_pts:,} pts'
        f'</div>'
    )

    # Column headers
    parts.append(
        '<div class="dt-header-grid">'
        '<div>DATE</div>'
        '<div>WELLS</div>'
        '<div>ACTIVITY</div>'
        '<div style="text-align:right;">PTS</div>'
        '</div>'
    )

    cur_month = None
    for d in days:
        # Month divider
        if d["month"] != cur_month:
            cur_month = d["month"]
            parts.append(f'<div class="dt-month">{cur_month}</div>')

        # Date: "Mon, 27" (cross-platform — no %-d quirks)
        date_disp = d["dt"].strftime("%a") + f", {d['dt'].day}"

        # Well badges — stable numbers from the well_numbering helper.
        wells_html = "".join(
            f'<span class="dt-well-badge" '
            f'style="background:{WELL_PALETTE[(wi - 1) % len(WELL_PALETTE)]};">'
            f'W{wi}</span>'
            for wi in d["wells"][:4]
        )

        # Extension-proposal badges — faint dashed outline, no fill, so
        # they read as "proposed" rather than "this is a well here".
        # Labels are the WnE-with-arrow strings from well_numbering —
        # controlled values (W + int + E + glyph), not user input, so
        # no escaping needed.
        ext_html = "".join(
            f'<span class="dt-well-badge ext" '
            f'style="background:transparent;color:#2563eb;'
            f'border:1px dashed #2563eb;">'
            f'{lbl}</span>'
            for lbl in d.get("ext", [])[:3]
        )
        wells_html = wells_html + ext_html

        # Activity bar
        # Width = dwell ratio (stationary / total), NOT point count.
        # AIS transmission rate depends on vessel speed — moving vessels
        # broadcast more frequently — so a day with more points doesn't
        # mean "more activity". The dwell ratio is consistent day-to-day:
        # 100% = holding position all day, 0% = in transit all day.
        has_data = not d["missing"] and d["points"] > 0
        if d["missing"]:
            bar_html = (
                '<div class="dt-bar missing" '
                'title="No AIS positions that day"></div>'
            )
        else:
            dwell_pct = d["dwell"] * 100
            bar_fill = max(4.0, dwell_pct)  # keep a visible stub for 0%
            if d["dwell"] > 0.6:
                dwell_color = "#059669"   # green — mostly stationary
                dwell_label = "mostly stationary"
            elif d["dwell"] > 0.2:
                dwell_color = "#2563eb"   # blue  — some stationary
                dwell_label = "partly stationary"
            else:
                dwell_color = "#9ca3af"   # gray  — in transit
                dwell_label = "in transit"
            n_pts = d["points"]
            n_stat = int(d["dwell"] * n_pts + 0.5)
            bar_title = (
                f'{n_stat} of {n_pts} positions at or below '
                f'{speed_thresh} kts ({dwell_pct:.0f}% dwell — {dwell_label})'
            )
            bar_html = (
                f'<div class="dt-bar" title="{bar_title}">'
                f'<div style="width:{bar_fill:.1f}%;'
                f'background:{dwell_color};"></div>'
                f'</div>'
            )

        pts_html = "—" if d["missing"] else str(d["points"])

        row_cls = "dt-row"
        if d["missing"]:
            row_cls += " missing"
        elif has_data:
            row_cls += " has-data"
        if d["date"] == sel_day:
            row_cls += " selected"

        parts.append(
            f'<div class="{row_cls}" data-date="{d["date"]}" '
            f'data-has-data="{"1" if has_data else "0"}">'
            f'<div class="dt-date">{date_disp}</div>'
            f'<div class="dt-well-badges">{wells_html}</div>'
            f'{bar_html}'
            f'<div class="dt-pts">{pts_html}</div>'
            f'</div>'
        )

        # Inline gap warning after this row
        gap = gaps_after.get(d["i"])
        if gap:
            if gap["severity"] == "warn":
                bg, fg, brd = "#fffbeb", "#b45309", "#fde68a"
            else:
                bg, fg, brd = "#fef2f2", "#b91c1c", "#fecaca"
            parts.append(
                f'<div class="dt-gap" '
                f'style="background:{bg};color:{fg};'
                f'border-color:{brd};">'
                f'<span class="material-icons-outlined">warning_amber</span>'
                f'Gap of {gap["hours"]}h between positions'
                f'</div>'
            )

    ui.html("".join(parts))
    ui.run_javascript('''
      (function() {
        const rows = document.querySelectorAll(".dt-row");
        rows.forEach(r => {
          if (r.dataset.wired === "1") return;
          r.dataset.wired = "1";
          r.addEventListener("click", () => {
            // Only activate days with data — matches reference behavior.
            if (r.dataset.hasData !== "1") return;
            emitEvent("vd3_day_click", { date: r.dataset.date });
          });
        });
      })();
    ''')