"""
ui/components/vd3_ribbon.py — 30/60/90-day or full-range activity ribbon.

Layout: axis → activity-bars track → wells track (separate strip below,
so the W-bands never cover the activity data).

Header controls:
  • Title with dynamic range label
  • Prev / next day arrow buttons (move cursor ±1 day)
  • Range switcher: All / 90d / 60d / 30d
  • Live cursor info (selected day + point count + well membership)

Gap markers render with an orange diagonal hatch so they're clearly
distinguishable from out-of-focus bars.

Interactive parts (click + drag + arrows) are wired via a tiny inline
JS script that emits NiceGUI custom events:
    vd3_day_click       { date, idx }
    vd3_focus_change    { from_date, to_date }
    vd3_band_click      { well_id }
    vd3_range_change    { range }    <- "all" | "30d" | "60d" | "90d"
"""

from collections import defaultdict
from datetime import datetime, timedelta
from nicegui import ui

from ui.tokens import WELL_PALETTE


# ─────────────────────────────────────────────────────────────────────
# Data extraction
# ─────────────────────────────────────────────────────────────────────

def build_ribbon_data(state: dict) -> dict:
    """Build per-day / per-well / per-gap structures for the ribbon.

    Respects state['ribbon_range'] (all / 30d / 60d / 90d) by trimming
    the start date of the visible window.

    Well numbering goes through ui.components.shared.well_numbering so
    it's consistent with the timeline and map, and stable — adding a
    pending extension candidate never reshuffles existing well numbers.
    Matched extension candidates are NOT rendered as their own bands;
    they come back as `extension_overlays` to be drawn faintly on top
    of their target well's band.
    """
    positions = state.get("positions", [])
    all_wells = state.get("all_wells", state.get("wells", []))
    extensions = state.get("extensions", [])
    speed_thresh = state.get("speed_threshold", 0.5)

    range_from = state.get("range_from") or state.get("focus_from")
    range_to   = state.get("range_to")   or state.get("focus_to")
    if not range_from or not range_to:
        return {"days": [], "wells": [], "gaps": [], "extension_overlays": []}

    # Apply range switcher: trim start date
    rng = state.get("ribbon_range", "all")
    if rng in ("30d", "60d", "90d"):
        n_days = {"30d": 30, "60d": 60, "90d": 90}[rng]
        try:
            end_dt = datetime.strptime(range_to, "%Y-%m-%d")
            new_start = end_dt - timedelta(days=n_days - 1)
            new_start_iso = new_start.strftime("%Y-%m-%d")
            if new_start_iso > range_from:
                range_from = new_start_iso
        except Exception:
            pass

    try:
        d0 = datetime.strptime(range_from, "%Y-%m-%d")
        d1 = datetime.strptime(range_to, "%Y-%m-%d")
    except Exception:
        return {"days": [], "wells": [], "gaps": [], "extension_overlays": []}

    # Group positions by day
    by_day = defaultdict(list)
    for p in positions:
        day_key = (p.get("position_utc") or "")[:10]
        if d0.strftime("%Y-%m-%d") <= day_key <= d1.strftime("%Y-%m-%d"):
            by_day[day_key].append(p)

    # Well coverage
    # Numbering + extension classification is centralised in the
    # well_numbering helper. numbered_wells get their own band; matched
    # extension candidates become overlays on their target's band.
    from ui.components.shared.well_numbering import number_wells
    numbering = number_wells(all_wells, extensions)

    well_entries = []
    well_days = defaultdict(list)
    today_str = datetime.utcnow().strftime("%Y-%m-%d")

    def _span(w):
        """(start, end) for a well, ongoing wells extend to today."""
        ws = w.get("confirmed_start") or w.get("detected_start")
        if not ws:
            return None, None
        if bool(w.get("is_ongoing")):
            return ws, today_str
        we = w.get("confirmed_end") or w.get("detected_end") or ws
        return ws, we

    # ── Numbered wells: each gets its own band ──
    for w in numbering.numbered_wells:
        ws, we = _span(w)
        if ws is None:
            continue
        num = w["_num"]
        is_ongoing = bool(w.get("is_ongoing"))
        color = WELL_PALETTE[(num - 1) % len(WELL_PALETTE)]
        if is_ongoing:
            try:
                start_dt = datetime.strptime(ws, "%Y-%m-%d")
                duration_days = max(1, (datetime.utcnow() - start_dt).days)
            except Exception:
                duration_days = w.get("duration_days") or 0
        else:
            duration_days = w.get("duration_days") or 0
        well_entries.append({
            "id":             w.get("id"),
            "idx":            num,
            "label":          w["_label"],
            "name":           w.get("well_name") or f"Well {num}",
            "start_date":     ws,
            "end_date":       we,
            "duration_days":  duration_days,
            "status":         w.get("status", "pending"),
            "is_ongoing":     is_ongoing,
            "is_extension":   False,
            "lat":            w.get("lat"),
            "lon":            w.get("lon"),
            "confidence":     w.get("confidence") or 0,
            "color":          color,
        })
        try:
            sd = datetime.strptime(ws, "%Y-%m-%d")
            ed = datetime.strptime(we, "%Y-%m-%d")
            cur = sd
            while cur <= ed:
                well_days[cur.strftime("%Y-%m-%d")].append(num)
                cur += timedelta(days=1)
        except Exception:
            pass

    # ── Extension candidates: overlays on their target's band ──
    # They do NOT get their own band or their own well_days coverage —
    # they're a proposed change to an existing well, drawn faintly on
    # top of it. The renderer uses target_id to find the band to
    # overlay; we precompute the overlay's own date span here.
    extension_overlays = []
    for w in numbering.extension_wells:
        ws, we = _span(w)
        if ws is None:
            continue
        extension_overlays.append({
            "id":          w.get("id"),
            "label":       w["_label"],
            "target_id":   w["_target_id"],
            "direction":   w["_direction"],
            "start_date":  ws,
            "end_date":    we,
            "lat":         w.get("lat"),
            "lon":         w.get("lon"),
            "status":      w.get("status", "pending"),
        })

    f_from = state.get("focus_from", range_from)
    f_to   = state.get("focus_to",   range_to)

    days = []
    cur = d0
    while cur <= d1:
        s = cur.strftime("%Y-%m-%d")
        dp = by_day.get(s, [])
        n = len(dp)
        stat = sum(1 for p in dp if (p.get("speed") or 0) <= speed_thresh)
        dwell = stat / n if n else 0
        days.append({
            "date":     s,
            "points":   n,
            "dwell":    dwell,
            "wells":    well_days.get(s, []),
            "missing":  n == 0,
            "in_focus": f_from <= s <= f_to,
        })
        cur += timedelta(days=1)

    # Gaps — only runs >= max(2, gap_days) long, NOT covered by any well
    gap_threshold = max(2, int(state.get("gap_days", 2)))
    gaps = []
    run_start = None
    for i, d in enumerate(days):
        if d["missing"] and not d["wells"]:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                span = i - run_start
                if span >= gap_threshold:
                    gaps.append({
                        "after_idx": run_start - 1,
                        "span": span,
                        "hours": span * 24,
                        "start_idx": run_start,
                    })
                run_start = None
    if run_start is not None:
        span = len(days) - run_start
        if span >= gap_threshold:
            gaps.append({
                "after_idx": run_start - 1,
                "span": span,
                "hours": span * 24,
                "start_idx": run_start,
            })

    return {
        "days": days,
        "wells": well_entries,
        "gaps": gaps,
        "extension_overlays": extension_overlays,
    }


# ─────────────────────────────────────────────────────────────────────
# Renderer
# ─────────────────────────────────────────────────────────────────────

def vd3_ribbon(state: dict, ribbon_data: dict):
    """Render the ribbon. Call inside a @ui.refreshable container."""
    days = ribbon_data.get("days", [])
    wells = ribbon_data.get("wells", [])
    gaps = ribbon_data.get("gaps", [])
    extension_overlays = ribbon_data.get("extension_overlays", [])
    current_range = state.get("ribbon_range", "all")

    if not days:
        ui.html("""
          <div class="vd3-ribbon">
            <div class="vd3-ribbon-head">
              <span class="vd3-ribbon-title">Activity</span>
            </div>
            <div style="padding:20px;text-align:center;font-size:11px;
                        color:var(--text-hint);">
              No data in range yet. Use Fetch to pull AIS.
            </div>
          </div>
        """)
        return

    n = len(days)

    # Cursor position — clamp to visible window
    sel_date = state.get("selected_day")
    sel_idx = next(
        (i for i, d in enumerate(days) if d["date"] == sel_date),
        n // 2,
    )
    sel = days[sel_idx]

    # Focus window — clamp to visible window
    f_from = state.get("focus_from", days[0]["date"])
    f_to   = state.get("focus_to",   days[-1]["date"])
    f_start_idx = next(
        (i for i, d in enumerate(days) if d["date"] >= f_from), 0,
    )
    f_end_idx = next(
        (i for i, d in enumerate(days) if d["date"] > f_to), n,
    ) - 1
    f_end_idx = max(f_start_idx, min(n - 1, f_end_idx))

    # Percent geometry
    f_left_pct  = (f_start_idx / n) * 100
    f_right_pct = ((f_end_idx + 1) / n) * 100
    cursor_pct  = ((sel_idx + 0.5) / n) * 100

    # Scale bar heights by P90 so extreme days don't crush the rest
    non_zero = sorted(d["points"] for d in days if d["points"] > 0)
    if non_zero:
        p90_idx = min(int(len(non_zero) * 0.90), len(non_zero) - 1)
        max_pts = max(1, non_zero[p90_idx])
    else:
        max_pts = 1

    # ──  Activity bars  ──────────────────────────
    # Every day gets a cell. Missing days render as an orange-tinted
    # background cell so they're ALWAYS visible, regardless of whether
    # they're part of a multi-day gap run or not. The longer multi-day
    # gap hatches then overlay on top to mark runs that exceed the
    # gap_days threshold.
    bar_parts = []
    for i, d in enumerate(days):
        left = (i / n) * 100
        width = 100 / n
        if d["missing"]:
            bar_parts.append(
                f'<div class="vd3-ribbon-day missing" '
                f'data-idx="{i}" data-date="{d["date"]}" '
                f'style="left:{left:.3f}%;width:{width:.3f}%;"></div>'
            )
            continue
        h = max(12, min(100, (d["points"] / max_pts) * 85))
        if d["wells"]:
            color = WELL_PALETTE[(d["wells"][0] - 1) % len(WELL_PALETTE)]
            base_op = 0.95 if d["in_focus"] else 0.5
        else:
            color = "#94a3b8"
            base_op = 0.75 if d["in_focus"] else 0.3
        opacity = base_op * (0.55 + d["dwell"] * 0.45)
        bar_parts.append(
            f'<div class="vd3-ribbon-day" '
            f'data-idx="{i}" data-date="{d["date"]}" '
            f'style="left:{left:.3f}%;width:{width:.3f}%;">'
            f'<div class="act" style="height:{h:.2f}%;'
            f'background:{color};opacity:{opacity:.3f};"></div>'
            f'</div>'
        )

    # Gap overlays — orange hatched, on top of the missing-day cells
    for g in gaps:
        left = (g["start_idx"] / n) * 100
        span_pct = (g["span"] / n) * 100
        bar_parts.append(
            f'<div class="vd3-ribbon-gap" '
            f'style="left:{left:.3f}%;width:{span_pct:.3f}%;" '
            f'title="Gap of {g["hours"]}h"></div>'
        )

    activity_html = "".join(bar_parts)

    # ──  Well bands (separate track below)  ──────
    active_well_id = state.get("selected_well_id")
    band_parts = []
    for w in wells:
        s_idx = next(
            (i for i, d in enumerate(days) if d["date"] >= w["start_date"]),
            -1,
        )
        e_idx = next(
            (i for i, d in enumerate(days) if d["date"] > w["end_date"]),
            n,
        ) - 1
        if s_idx < 0 or e_idx < 0 or s_idx >= n:
            continue
        s_idx = max(s_idx, 0)
        e_idx = min(e_idx, n - 1)
        if e_idx < s_idx:
            continue
        left_pct = (s_idx / n) * 100
        width_pct = max(1.0, ((e_idx - s_idx + 1) / n) * 100)

        # Build CSS class — ongoing wells get a dashed right edge style
        # and a marker so JS can identify them. The visual treatment is
        # applied via inline border-right styling (CSS classes are
        # injected separately so the ribbon can be standalone).
        classes = ["vd3-ribbon-band"]
        if w["id"] == active_well_id:
            classes.append("active")
        is_ongoing = w.get("is_ongoing")
        if is_ongoing:
            classes.append("ongoing")
        cls_str = " ".join(classes)

        # Inline-style ongoing visual treatment: solid band on the
        # left, fading dashed pattern on the right edge to communicate
        # "extends to now, end unknown."
        if is_ongoing:
            extra_style = (
                # Fade-out gradient on the right ~20% so the band shows
                # the band-colour solidly on the left and tapers to
                # transparent on the right edge.
                f"background:linear-gradient(to right, "
                f"{w['color']} 0%, {w['color']} 75%, "
                f"{w['color']}66 92%, {w['color']}00 100%);"
            )
            duration_label = f"{w['duration_days']}d so far (ongoing)"
        else:
            extra_style = f"background:{w['color']};"
            duration_label = f"{w['duration_days']}d"

        label_html = (
            f'<span class="vd3-ribbon-band-label">{_esc(w.get("label") or ("W" + str(w["idx"])))}</span>'
            if width_pct > 7 else ""
        )
        band_parts.append(
            f'<div class="{cls_str}" '
            f'data-well-id="{w["id"]}" '
            f'data-ongoing="{"1" if is_ongoing else "0"}" '
            f'style="left:{left_pct:.3f}%;width:{width_pct:.3f}%;'
            f'{extra_style}" '
            f'title="{_esc(w["name"])} · {duration_label}">'
            f'{label_html}</div>'
        )

    # ──  Extension overlays  ──────────────────────
    # A matched extension candidate (forward / backward / reopen) is a
    # proposed change to a confirmed well, not a well of its own. Draw
    # it as a faint dashed overlay spanning the same band track, so the
    # user can see "there's a proposed extension reaching to here" right
    # on top of the well it affects — without it being a separate
    # numbered band.
    for ov in extension_overlays:
        s_idx = next(
            (i for i, d in enumerate(days) if d["date"] >= ov["start_date"]),
            -1,
        )
        e_idx = next(
            (i for i, d in enumerate(days) if d["date"] > ov["end_date"]),
            n,
        ) - 1
        if s_idx < 0 or e_idx < 0 or s_idx >= n:
            continue
        s_idx = max(s_idx, 0)
        e_idx = min(e_idx, n - 1)
        if e_idx < s_idx:
            continue
        left_pct = (s_idx / n) * 100
        width_pct = max(1.0, ((e_idx - s_idx + 1) / n) * 100)

        ov_label = (
            f'<span class="vd3-ribbon-band-label ext">{_esc(ov["label"])}</span>'
            if width_pct > 6 else ""
        )
        # Dashed translucent overlay — no fill, just an outline + light
        # tint, so the underlying well band still reads through.
        band_parts.append(
            f'<div class="vd3-ribbon-band extension-overlay" '
            f'data-well-id="{ov["id"]}" '
            f'data-target-id="{ov["target_id"]}" '
            f'data-direction="{ov["direction"]}" '
            f'style="left:{left_pct:.3f}%;width:{width_pct:.3f}%;'
            f'background:repeating-linear-gradient(45deg,'
            f'rgba(37,99,235,0.18) 0 6px,transparent 6px 12px);'
            f'border:1.5px dashed rgba(37,99,235,0.7);'
            f'box-sizing:border-box;" '
            f'title="Proposed {ov["direction"]} extension ({_esc(ov["label"])})">'
            f'{ov_label}</div>'
        )

    bands_html = "".join(band_parts)

    # ──  Header info & controls  ──────────────────
    wells_on = f" · at W{', W'.join(str(i) for i in sel['wells'])}" if sel.get("wells") else ""
    missing_s = ' · <span style="color:#d97706;">gap</span>' if sel["missing"] else ""
    head_info = (
        f'<b>{_fmt_day(sel["date"])}</b> · {sel["points"]} pts'
        f'{wells_on}{missing_s}'
    )

    # Range switcher options
    def range_btn(key: str, label: str) -> str:
        active = " active" if key == current_range else ""
        return (
            f'<button class="vd3-ribbon-range-btn{active}" '
            f'data-range="{key}">{label}</button>'
        )

    # Dynamic title depending on what's visible
    n_days_visible = n
    if current_range == "all" and n_days_visible > 100:
        title_lbl = f"~{n_days_visible // 30}-month activity"
    else:
        title_lbl = f"{n_days_visible}-day activity"

    axis_first = _fmt_day(days[0]["date"])
    axis_mid   = _fmt_day(days[len(days) // 2]["date"])
    axis_last  = _fmt_day(days[-1]["date"])

    nonce = state.get("_ribbon_nonce", "main")
    track_id = f"vd3-rib-track-{nonce}"
    wells_id = f"vd3-rib-wells-{nonce}"
    prev_id  = f"vd3-rib-prev-{nonce}"
    next_id  = f"vd3-rib-next-{nonce}"
    ctrl_id  = f"vd3-rib-ctrl-{nonce}"

    # Full markup
    ui.html(f"""
      <div class="vd3-ribbon">
        <div class="vd3-ribbon-head">
          <span class="vd3-ribbon-title">{title_lbl}</span>
          <span class="vd3-ribbon-cursor">{head_info}</span>
          <div class="vd3-ribbon-nav">
            <button id="{prev_id}" class="vd3-ribbon-nav-btn" title="Previous day">
              <span class="material-icons-outlined">chevron_left</span>
            </button>
            <button id="{next_id}" class="vd3-ribbon-nav-btn" title="Next day">
              <span class="material-icons-outlined">chevron_right</span>
            </button>
          </div>
          <div class="vd3-ribbon-range" id="{ctrl_id}">
            {range_btn("30d", "30d")}
            {range_btn("60d", "60d")}
            {range_btn("90d", "90d")}
            {range_btn("all", "All")}
          </div>
        </div>

        <div class="vd3-ribbon-track-wrap">
          <div class="vd3-ribbon-axis">
            <span>{axis_first}</span>
            <span>{axis_mid}</span>
            <span>{axis_last}</span>
          </div>

          <!-- Activity bars track -->
          <div class="vd3-ribbon-track" id="{track_id}"
               data-cursor-idx="{sel_idx}">
            {activity_html}
          </div>

          <!-- Wells track (separate strip below) -->
          <div class="vd3-ribbon-wells-track" id="{wells_id}">
            {bands_html}
          </div>

          <!-- Brush + handles + cursor overlay the full track-wrap -->
          <div class="vd3-ribbon-focus"
               style="left:{f_left_pct:.3f}%;
                      width:{(f_right_pct - f_left_pct):.3f}%;"></div>
          <div class="vd3-ribbon-focus-handle" data-handle="start"
               style="left:calc({f_left_pct:.3f}% - 3px);"
               title="Drag focus start"></div>
          <div class="vd3-ribbon-focus-handle" data-handle="end"
               style="left:calc({f_right_pct:.3f}% - 3px);"
               title="Drag focus end"></div>
          <div class="vd3-ribbon-cursor-line"
               style="left:calc({cursor_pct:.3f}% - 1px);"></div>
        </div>

        <div class="vd3-ribbon-legend">
          <span class="item"><span class="swatch"
            style="background:var(--primary);"></span>In focus</span>
          <span class="item"><span class="swatch"
            style="background:#94a3b8;opacity:0.4;"></span>Out of focus</span>
          <span class="item"><span class="swatch"
            style="background:repeating-linear-gradient(45deg,
              rgba(217,119,6,0.22) 0, rgba(217,119,6,0.22) 2px,
              rgba(217,119,6,0.45) 2px, rgba(217,119,6,0.45) 4px);"></span>
            Gap</span>
          <span class="item"><span class="cursor-mark"></span>Selected day</span>
        </div>
      </div>
    """)

    # Wire interactions
    dates_json = "[" + ",".join(f'"{d["date"]}"' for d in days) + "]"
    focus_start_idx = f_start_idx
    focus_end_idx   = f_end_idx
    ui.run_javascript(f"""
      (function() {{
        const track = document.getElementById("{track_id}");
        const wellsTrack = document.getElementById("{wells_id}");
        const prevBtn = document.getElementById("{prev_id}");
        const nextBtn = document.getElementById("{next_id}");
        const ctrl = document.getElementById("{ctrl_id}");
        if (!track) return;
        // Re-wire on every render (ribbon is refreshable) — the old
        // listeners die with the old DOM, but if for any reason an
        // element persists, a wired flag prevents double-binding.
        if (track.dataset.wired === "1") return;
        track.dataset.wired = "1";

        const DATES = {dates_json};
        const N = DATES.length;
        const trackWrap = track.parentElement;

        // Locate the overlay elements we move during drag
        const cursorLine = trackWrap.querySelector('.vd3-ribbon-cursor-line');
        const focusOverlay = trackWrap.querySelector('.vd3-ribbon-focus');
        const handleStart = trackWrap.querySelector(
          '.vd3-ribbon-focus-handle[data-handle="start"]');
        const handleEnd = trackWrap.querySelector(
          '.vd3-ribbon-focus-handle[data-handle="end"]');

        function setCursorDOM(idx) {{
          const pct = ((idx + 0.5) / N) * 100;
          if (cursorLine)
            cursorLine.style.left = 'calc(' + pct.toFixed(3) + '% - 1px)';
          track.dataset.cursorIdx = idx;
        }}

        function setBrushDOM(fromIdx, toIdx) {{
          const leftPct = (fromIdx / N) * 100;
          const rightPct = ((toIdx + 1) / N) * 100;
          if (focusOverlay) {{
            focusOverlay.style.left = leftPct.toFixed(3) + '%';
            focusOverlay.style.width = (rightPct - leftPct).toFixed(3) + '%';
          }}
          if (handleStart)
            handleStart.style.left = 'calc(' + leftPct.toFixed(3) + '% - 3px)';
          if (handleEnd)
            handleEnd.style.left = 'calc(' + rightPct.toFixed(3) + '% - 3px)';
        }}

        function dateAtX(x, rect) {{
          const i = Math.max(0, Math.min(N - 1,
            Math.floor((x / rect.width) * N)));
          return {{ idx: i, date: DATES[i] }};
        }}

        // Arrow BUTTONS
        function moveCursor(delta) {{
          const idx = parseInt(track.dataset.cursorIdx, 10);
          const next = Math.max(0, Math.min(N - 1, idx + delta));
          if (next !== idx) {{
            setCursorDOM(next);  // immediate visual
            emitEvent("vd3_day_click", {{ date: DATES[next], idx: next }});
          }}
        }}
        if (prevBtn) prevBtn.addEventListener("click", () => moveCursor(-1));
        if (nextBtn) nextBtn.addEventListener("click", () => moveCursor(1));

        // Keyboard ARROW KEYS — attach ONCE to document so new ribbon
        // renders don't re-bind. When the ribbon re-renders, we look
        // up the current track by querySelector each keypress so we
        // always hit the latest DOM.
        if (!window.__vd3RibbonKeyListener) {{
          window.__vd3RibbonKeyListener = true;
          document.addEventListener('keydown', (e) => {{
            if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
            // Don't hijack arrows if user is typing in a field
            const ae = document.activeElement;
            if (ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA'
                || ae.tagName === 'SELECT' || ae.isContentEditable)) {{
              return;
            }}
            const liveTrack = document.querySelector(
              '.vd3-ribbon-track[data-cursor-idx]');
            if (!liveTrack) return;
            e.preventDefault();
            const line = liveTrack.parentElement.querySelector(
              '.vd3-ribbon-cursor-line');
            const _N = parseInt(liveTrack.dataset.n || '0', 10) || 0;
            const idx = parseInt(liveTrack.dataset.cursorIdx, 10);
            const delta = e.key === 'ArrowLeft' ? -1 : 1;
            const next = Math.max(0, Math.min(_N - 1, idx + delta));
            if (next !== idx) {{
              // Update cursor line in place before emitting
              if (line && _N > 0) {{
                const pct = ((next + 0.5) / _N) * 100;
                line.style.left = 'calc(' + pct.toFixed(3) + '% - 1px)';
              }}
              liveTrack.dataset.cursorIdx = next;
              const dates = JSON.parse(liveTrack.dataset.dates || '[]');
              if (dates[next]) {{
                emitEvent("vd3_day_click",
                  {{ date: dates[next], idx: next }});
              }}
            }}
          }});
        }}
        // Stamp the track with its N + DATES so the document-level
        // keydown handler can recover them regardless of closure scope.
        track.dataset.n = String(N);
        track.dataset.dates = JSON.stringify(DATES);

        // Range switcher buttons
        if (ctrl) {{
          ctrl.querySelectorAll(".vd3-ribbon-range-btn").forEach(btn => {{
            btn.addEventListener("click", (e) => {{
              e.stopPropagation();
              emitEvent("vd3_range_change",
                {{ range: btn.dataset.range }});
            }});
          }});
        }}

        // Well band clicks (bands live in the wells track now)
        if (wellsTrack) {{
          wellsTrack.querySelectorAll(".vd3-ribbon-band").forEach(el => {{
            el.addEventListener("click", (e) => {{
              e.stopPropagation();
              emitEvent("vd3_band_click",
                {{ well_id: el.dataset.wellId }});
            }});
          }});
        }}

        // ── Track click + drag (cursor / focus brush) ─────
        // During drag, we update DOM directly — NO Python round-trips
        // per mousemove. Python gets notified only on mouseup, with the
        // final position. Otherwise each tiny mousemove would trigger a
        // full ribbon refresh, which feels broken.
        let drag = null;
        let brushFromIdx = {focus_start_idx};
        let brushToIdx   = {focus_end_idx};

        trackWrap.addEventListener('mousedown', (e) => {{
          if (e.target.closest('.vd3-ribbon-band')) return;
          const handle = e.target.closest('.vd3-ribbon-focus-handle');
          const rect = track.getBoundingClientRect();

          if (handle) {{
            drag = {{
              kind: 'brush',
              which: handle.dataset.handle,
              didMove: false,
            }};
          }} else {{
            const onTrack = e.target.closest(
              '.vd3-ribbon-track, .vd3-ribbon-wells-track');
            if (!onTrack) return;
            const x = e.clientX - rect.left;
            const {{ idx }} = dateAtX(x, rect);
            setCursorDOM(idx);
            drag = {{ kind: 'cursor', finalIdx: idx }};
          }}

          function onMove(ev) {{
            if (!drag) return;
            const x = ev.clientX - rect.left;
            const {{ idx }} = dateAtX(x, rect);
            if (drag.kind === 'cursor') {{
              if (idx !== drag.finalIdx) {{
                setCursorDOM(idx);
                drag.finalIdx = idx;
              }}
            }} else if (drag.kind === 'brush') {{
              if (drag.which === 'start') {{
                if (idx <= brushToIdx && idx !== brushFromIdx) {{
                  brushFromIdx = idx;
                  setBrushDOM(brushFromIdx, brushToIdx);
                  drag.didMove = true;
                }}
              }} else {{
                if (idx >= brushFromIdx && idx !== brushToIdx) {{
                  brushToIdx = idx;
                  setBrushDOM(brushFromIdx, brushToIdx);
                  drag.didMove = true;
                }}
              }}
            }}
          }}
          function onUp() {{
            document.removeEventListener('mousemove', onMove);
            document.removeEventListener('mouseup', onUp);
            if (drag) {{
              if (drag.kind === 'cursor') {{
                // Single emit with the final cursor position. Works for
                // both click and click-drag.
                emitEvent("vd3_day_click", {{
                  date: DATES[drag.finalIdx],
                  idx: drag.finalIdx,
                }});
              }} else if (drag.kind === 'brush' && drag.didMove) {{
                emitEvent("vd3_focus_change", {{
                  from_date: DATES[brushFromIdx],
                  to_date:   DATES[brushToIdx],
                }});
              }}
            }}
            drag = null;
          }}
          document.addEventListener('mousemove', onMove);
          document.addEventListener('mouseup', onUp);
        }});
      }})();
    """)


def _fmt_day(iso: str) -> str:
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d")
    except Exception:
        return iso or "—"


def _esc(s) -> str:
    if s is None: return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))