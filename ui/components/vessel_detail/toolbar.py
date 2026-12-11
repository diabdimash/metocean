"""
ui/components/vd3_toolbar.py — Two-row Focus / Fetch toolbar.

Uses raw HTML inputs/buttons (via ui.html()) for pixel-accurate match
to the reference CSS. Event wiring happens via emitEvent in a small
inline JS block, Python listens via ui.on(...).

Emitted events (consumed by the page):
  vd3_apply_focus  {from, to}
  vd3_reset_focus  {}
  vd3_fetch        {from, to}
  vd3_rerun        {}
  vd3_params       {speed, radius, min_days, gap_days}
  vd3_param_reset  {param}    — fired by the ↺ icon to clear ONE
                                per-vessel override (revert to the
                                global default). The Python handler
                                writes NULL to the DB column and
                                pushes the global value back to the
                                input.

Per-vessel parameter overrides
------------------------------
Each numeric param input has a small "customised" indicator (a dot
on the label) and a reset icon (↺) that only appear when the current
input value differs from the global default.

The defaults are passed in via state["param_defaults"] and live on
the wrapper as data-default attributes — that's enough information
for JS to compute "is this overridden?" on every change without a
round-trip to the server.

A reset click emits vd3_param_reset; the Python handler clears the
DB override and pushes the global value back via JS (see
_push_toolbar_param_update in vessel_detail.py).
"""

from datetime import datetime
from nicegui import ui


def vd3_toolbar(state: dict):
    """
    Render the 2-row toolbar. The page is responsible for registering
    handlers via ui.on(...) for each event name listed above.
    """
    days = _days_between(state["focus_from"], state["focus_to"])
    focus_from = state["focus_from"]
    focus_to   = state["focus_to"]
    range_from = state["range_from"]
    range_to   = state["range_to"]
    speed      = state["speed_threshold"]
    radius     = state["radius_nm"]
    min_days   = state["min_days"]
    gap_days   = state["gap_days"]
    # Global defaults — read from state. Always present after
    # _init_detection_params runs at page load.
    defaults = state.get("param_defaults") or {
        "speed_threshold": 0.5, "radius_nm": 0.3,
        "min_days":        7,   "gap_days":  5,
    }
    d_speed   = defaults["speed_threshold"]
    d_radius  = defaults["radius_nm"]
    d_min     = defaults["min_days"]
    d_gap     = defaults["gap_days"]

    ui.html(f"""
      <div class="vt3-card">
        <!-- Row 1 — Focus -->
        <div class="vt3-row focus">
          <div class="vt3-intent">
            <span class="material-icons-outlined">center_focus_strong</span>
            <div class="stacked">
              <span class="lab">FOCUS ON</span>
              <span class="sub">what you're reviewing</span>
            </div>
          </div>

          <div class="vt3-datefield">
            <input id="vt3-focus-from" type="date" class="date-input wide"
                   value="{focus_from}"/>
            <span class="vt3-caret">→</span>
            <input id="vt3-focus-to" type="date" class="date-input wide"
                   value="{focus_to}"/>
          </div>

          <button id="vt3-apply" class="vt3-btn-primary">
            <span class="material-icons-outlined">check</span>Apply
          </button>

          <button id="vt3-reset" class="vt3-quick-all">
            Use full fetched range
          </button>

          <!--
            Export wells (xlsx) — on the FOCUS row because the
            export honours the same focus window shown on screen.
            Secondary chrome keeps the navy "Apply" the obvious
            primary; this is a sibling utility, not the CTA.
          -->
          <button id="vt3-export" class="vt3-btn-secondary"
                  title="Download in-focus wells as Excel">
            <span class="material-icons-outlined">download</span>Export
          </button>

          <div id="vt3-focus-feedback" class="vt3-feedback">
            Focused on <b>{days} days</b> ·
            <b>{_short(focus_from)}</b> → <b>{_short(focus_to)}</b>
          </div>
        </div>

        <!-- Row 2 — Fetch + params -->
        <div class="vt3-row fetch">
          <div class="vt3-intent">
            <span class="material-icons-outlined">cloud_download</span>
            <div class="stacked">
              <span class="lab">FETCH AIS</span>
              <span class="sub">raw data source</span>
            </div>
          </div>

          <div class="vt3-datefield">
            <input id="vt3-fetch-from" type="date" class="date-input wide"
                   value="{range_from}"/>
            <span class="vt3-caret">→</span>
            <input id="vt3-fetch-to" type="date" class="date-input wide"
                   value="{range_to}"/>
          </div>

          <button id="vt3-fetch" class="vt3-btn-secondary">
            <span class="material-icons-outlined">refresh</span>Fetch
          </button>

          <div id="vt3-fetch-feedback" class="vt3-feedback"
               style="margin-left:0;"></div>

          <div class="vt3-divider-v"></div>

          <!--
            Each param wrapper has data-param and data-default. JS
            uses these to compute the customised-state and to
            decide what value to send when the reset icon is clicked.
            The dot (•) lives inside the <label> and the ↺ icon
            sits next to the .combo (NOT inside it -- when it was
            inside, toggling its visibility changed the input's
            flex width and made typed digits shift out of view).
            Both use `visibility: hidden` by default so their slot
            stays reserved even when not customised.
          -->
          <div class="num-inline" data-param="speed_threshold"
                                   data-default="{d_speed}">
            <label>
              <span class="vt3-param-dot">•</span>
              Speed
            </label>
            <div class="combo">
              <input id="vt3-speed" type="number" step="0.1" min="0" max="5"
                     value="{speed}"/>
              <span class="sfx">kts</span>
            </div>
            <button type="button" class="vt3-param-reset"
                    data-reset-for="speed_threshold"
                    title="Reset to default ({d_speed})">↺</button>
          </div>
          <div class="num-inline" data-param="radius_nm"
                                   data-default="{d_radius}">
            <label>
              <span class="vt3-param-dot">•</span>
              Radius
            </label>
            <div class="combo">
              <input id="vt3-radius" type="number" step="0.05"
                     min="0.05" max="2" value="{radius}"/>
              <span class="sfx">NM</span>
            </div>
            <button type="button" class="vt3-param-reset"
                    data-reset-for="radius_nm"
                    title="Reset to default ({d_radius})">↺</button>
          </div>
          <div class="num-inline narrow" data-param="min_days"
                                   data-default="{d_min}">
            <label>
              <span class="vt3-param-dot">•</span>
              Min
            </label>
            <div class="combo">
              <input id="vt3-min" type="number" step="1" min="1" max="60"
                     value="{min_days}"/>
              <span class="sfx">d</span>
            </div>
            <button type="button" class="vt3-param-reset"
                    data-reset-for="min_days"
                    title="Reset to default ({d_min})">↺</button>
          </div>
          <div class="num-inline narrow" data-param="gap_days"
                                   data-default="{d_gap}">
            <label>
              <span class="vt3-param-dot">•</span>
              Gap
            </label>
            <div class="combo">
              <input id="vt3-gap" type="number" step="1" min="1" max="30"
                     value="{gap_days}"/>
              <span class="sfx">d</span>
            </div>
            <button type="button" class="vt3-param-reset"
                    data-reset-for="gap_days"
                    title="Reset to default ({d_gap})">↺</button>
          </div>

          <button id="vt3-rerun" class="vt3-btn-primary"
                  style="margin-left:auto;">
            <span class="material-icons-outlined">auto_fix_high</span>
            Rerun detection
          </button>
        </div>
      </div>
      <style>
        /* Customised-indicator + reset-icon styling.

           Both elements use visibility:hidden by default rather
           than display:none, so their layout slot is reserved at
           all times. wireParamIndicators() flips them to
           visibility:visible when the current value differs from
           the default. Without reserved space the surrounding
           layout shifts every keystroke that crosses the default
           boundary, which is what made typed values appear to
           "scroll out of view" while editing.

           Subtle blue (#2563eb) matches the popover "more"-link
           colour. */
        .num-inline .vt3-param-dot {{
          visibility: hidden;
          color: #2563eb;
          font-size: 14px;
          line-height: 1;
          width: 8px;             /* reserves the slot inside <label> */
          display: inline-block;
          vertical-align: -1px;
        }}
        .num-inline .vt3-param-reset {{
          visibility: hidden;
          margin-left: 4px;
          padding: 0;
          width: 16px;            /* reserves the slot next to .combo */
          height: 18px;
          line-height: 18px;
          background: none;
          border: none;
          color: #2563eb;
          cursor: pointer;
          font-size: 13px;
          text-align: center;
        }}
        .num-inline .vt3-param-reset:hover {{
          color: #1d4ed8;
          text-decoration: underline;
        }}
      </style>
    """).classes("w-full")

    # Wire all events. Guard with a wired flag so a refresh doesn't double-bind.
    ui.run_javascript("""
      (function() {
        const root = document.querySelector(".vt3-card");
        if (!root || root.dataset.wired === "1") return;
        root.dataset.wired = "1";

        const $ = (id) => document.getElementById(id);

        $("vt3-apply").addEventListener("click", () =>
          emitEvent("vd3_apply_focus", {
            from: $("vt3-focus-from").value,
            to:   $("vt3-focus-to").value,
          }));

        $("vt3-reset").addEventListener("click", () =>
          emitEvent("vd3_reset_focus", {}));

        // Export wells as Excel. No payload — the Python handler
        // reads the focus dates + well list from state (the single
        // source of truth), so a stale DOM value can't disagree
        // with what the user is actually looking at.
        $("vt3-export").addEventListener("click", () =>
          emitEvent("vd3_export_wells", {}));

        $("vt3-fetch").addEventListener("click", () =>
          emitEvent("vd3_fetch", {
            from: $("vt3-fetch-from").value,
            to:   $("vt3-fetch-to").value,
          }));

        $("vt3-rerun").addEventListener("click", () =>
          emitEvent("vd3_rerun", {}));

        // Params — emit on change
        const params = ["vt3-speed","vt3-radius","vt3-min","vt3-gap"];
        const emitParams = () => emitEvent("vd3_params", {
          speed:    parseFloat($("vt3-speed").value),
          radius:   parseFloat($("vt3-radius").value),
          min_days: parseInt($("vt3-min").value, 10),
          gap_days: parseInt($("vt3-gap").value, 10),
        });

        // ── Customised-indicator + reset wiring ─────────────────
        // For each param wrapper (.num-inline[data-param]), compare
        // current input value to data-default. Show the dot + reset
        // icon when they differ, hide both when they match.
        //
        // We toggle `visibility` (not `display`) so the slot stays
        // reserved at all times. Toggling display caused the combo
        // and the input inside it to shift on every keystroke that
        // crossed the default boundary, which made the typed value
        // appear to scroll out of view.
        function wireParamIndicators() {
          root.querySelectorAll(".num-inline[data-param]").forEach(w => {
            const def = parseFloat(w.dataset.default);
            const input = w.querySelector("input[type=number]");
            const dot = w.querySelector(".vt3-param-dot");
            const reset = w.querySelector(".vt3-param-reset");
            if (!input || !dot || !reset) return;
            const cur = parseFloat(input.value);
            // NaN-tolerant compare — both NaN means user cleared
            // the input, treat as "not overridden" (won't audit).
            const overridden =
              !Number.isNaN(def) && !Number.isNaN(cur)
              && Math.abs(cur - def) > 1e-9;
            dot.style.visibility   = overridden ? "visible" : "hidden";
            reset.style.visibility = overridden ? "visible" : "hidden";
          });
        }

        // Expose so the page can re-call after a server-side update
        // (e.g. after a reset, the input value changes and we need
        // the indicators to reflect the new state).
        window.__vd3_refresh_param_indicators = wireParamIndicators;

        params.forEach(id => {
          const el = $(id);
          el.addEventListener("change", () => {
            emitParams();
            wireParamIndicators();
          });
          // Also update indicators on every input event so the dot
          // appears as the user types, not just on commit.
          el.addEventListener("input", wireParamIndicators);
        });

        // Reset-icon click → emit vd3_param_reset with the param
        // key. The Python handler clears the DB override and
        // pushes the global default back via _push_toolbar_param_update.
        root.querySelectorAll(".vt3-param-reset").forEach(btn => {
          btn.addEventListener("click", (ev) => {
            ev.preventDefault();
            const param = btn.dataset.resetFor;
            if (!param) return;
            emitEvent("vd3_param_reset", { param: param });
          });
        });

        // Initial pass — show indicators for any vessel that already
        // had per-vessel overrides at page-load time.
        wireParamIndicators();
      })();
    """)


def update_focus_feedback(state: dict):
    """Refresh the inline feedback text after focus dates change."""
    days = _days_between(state["focus_from"], state["focus_to"])
    html = (
        f"Focused on <b>{days} days</b> · "
        f"<b>{_short(state['focus_from'])}</b> → "
        f"<b>{_short(state['focus_to'])}</b>"
    )
    # Update in-place via JS — avoids re-rendering the whole toolbar
    # and losing the user's cursor / partial input.
    ui.run_javascript(f"""
      (function() {{
        const el = document.getElementById("vt3-focus-feedback");
        if (el) el.innerHTML = {_js_str(html)};
        const ff = document.getElementById("vt3-focus-from");
        const ft = document.getElementById("vt3-focus-to");
        if (ff) ff.value = {_js_str(state['focus_from'])};
        if (ft) ft.value = {_js_str(state['focus_to'])};
      }})();
    """)


def set_fetch_feedback(state: dict, text: str, color: str = "var(--text-muted)"):
    ui.run_javascript(f"""
      (function() {{
        const el = document.getElementById("vt3-fetch-feedback");
        if (!el) return;
        el.textContent = {_js_str(text)};
        el.style.color = {_js_str(color)};
      }})();
    """)


def sync_fetch_inputs(state: dict):
    """Push range_from / range_to back into the Fetch inputs after a fetch
    expanded the available range."""
    ui.run_javascript(f"""
      (function() {{
        const ff = document.getElementById("vt3-fetch-from");
        const ft = document.getElementById("vt3-fetch-to");
        if (ff) ff.value = {_js_str(state['range_from'])};
        if (ft) ft.value = {_js_str(state['range_to'])};
      }})();
    """)


def _short(iso: str) -> str:
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d")
    except Exception:
        return iso or "—"


def _days_between(a: str, b: str) -> int:
    try:
        da = datetime.strptime(a, "%Y-%m-%d")
        db = datetime.strptime(b, "%Y-%m-%d")
        return max(0, (db - da).days)
    except Exception:
        return 0


def _js_str(s: str) -> str:
    """JSON-encode a Python string for safe embedding in a JS snippet."""
    import json
    return json.dumps(s or "")