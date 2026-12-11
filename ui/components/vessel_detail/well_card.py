"""
ui/components/vd3_well_card.py — Well candidate card, v3 styling.

Renders per the reference CSS (`.well-card`, `.wc-header`, `.wc-stats`, etc).
Uses raw HTML buttons styled via `.wc-btn` — no Quasar widgets so layout
matches the mock pixel-for-pixel.

Delegates all business logic to repositories.well_repo (same as v1 card).
"""

import json
from datetime import datetime
from nicegui import ui

from ui.components.shared.well_card import parse_meta
from ui.tokens import WELL_PALETTE
from repositories.well_repo import (
    confirm_well, reject_well, update_details,
    apply_extension, apply_extension_start, apply_extension_reopen,
    ignore_extension,
    crop_weather, check_overlap, compute_duration,
)
from ui.middleware.auth import audit_action

def _fmt_date(iso: str | None) -> str:
    """Convert 'YYYY-MM-DD' (or ISO datetime prefix) to 'Jan 12, 2025'.
    Falls back to the original string if parsing fails."""
    if not iso:
        return "—"
    s = str(iso)[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%b %d, %Y")
    except Exception:
        return s


def well_card_v3(well: dict, idx: int, state: dict):
    """
    Render one well card in v3 style.

    idx should be the GLOBAL index (match the ribbon / map marker number).
    """
    meta = parse_meta(well.get("notes"))
    flags = meta.get("flags", [])
    n_pos = meta.get("position_count", 0)
    color = WELL_PALETTE[(idx - 1) % len(WELL_PALETTE)]
    status = well.get("status", "pending")
    selected = state.get("selected_well_id") == well.get("id")

    # Build all content then emit as one block — faster + cleaner
    classes = "well-card" + (" selected" if selected else "")
    # status badge colors
    badge_bg, badge_fg = _status_colors(status)

    start_iso = well.get("confirmed_start") or well["detected_start"]
    is_ongoing = bool(well.get("is_ongoing"))
    end_iso = (
        None if is_ongoing
        else (well.get("confirmed_end") or well.get("detected_end"))
    )
    start = _fmt_date(start_iso)
    # End rendering — three cases:
    #   * is_ongoing=True               → "Ongoing"
    #   * is_ongoing=False + end_iso    → the formatted date
    #   * is_ongoing=False + no end_iso → "—" (em dash placeholder)
    # The third case is data we shouldn't normally have (Save-time
    # validation refuses non-ongoing wells with no end date — see the
    # save handler), but we render defensively so legacy rows from
    # before that validation existed don't display as "Ongoing" and
    # mislead the user.
    if is_ongoing:
        end = "Ongoing"
    elif end_iso:
        end = _fmt_date(end_iso)
    else:
        end = "—"
    name = well.get("well_name")

    # Duration — for ongoing wells, compute_duration returns (today - start)
    # and we suffix with "+" to signal it's still growing.
    dur_days = compute_duration(well)
    if is_ongoing:
        duration_label = f"{dur_days}d+"
    else:
        duration_label = f"{dur_days}d"

    # ── Per-card notification bell — IGNORED ONLY ──
    # The bell exists to give the user access to proposals they've
    # previously ignored on this well. Active proposals are rendered
    # as inline panels in the footer (see _confirmed_footer_v3), so
    # the bell would be redundant for them. If a well has zero
    # ignored proposals, the bell isn't rendered.
    ignored_props = [
        p for p in state.get("proposals", [])
        if p.get("confirmed_id") == well.get("id")
        and p.get("status") == "ignored"
    ]
    bell_html = ""
    if ignored_props:
        # Grey badge — there's nothing "urgent" about ignored items.
        # The badge shows how many you can revisit.
        ignored_count = len(ignored_props)
        bell_id = f"wc-bell-{well['id']}"
        bell_html = (
            f'<button id="{bell_id}" class="wc-bell" '
            f'title="{ignored_count} ignored proposal(s) — click to revisit" '
            f'style="position:relative; background:transparent; '
            f'border:none; padding:4px; cursor:pointer; '
            f'display:flex; align-items:center; justify-content:center;'
            f'border-radius:4px; transition:background 0.15s;">'
            f'<span class="material-icons-outlined" '
            f'style="font-size:18px; color:#6b7280;">notifications</span>'
            f'<span style="position:absolute; top:-2px; right:-2px; '
            f'background:#9ca3af; color:white; font-size:9px; '
            f'font-weight:700; min-width:14px; height:14px; '
            f'border-radius:7px; padding:0 3px; display:flex; '
            f'align-items:center; justify-content:center; line-height:1; '
            f'box-shadow:0 0 0 1.5px white;">{ignored_count}</span>'
            f'</button>'
        )

    # Header
    if name:
        title_html = (
            f'<div class="wc-name">{_esc(name)}</div>'
            f'<div class="wc-dates">{start} → {end}</div>'
        )
    else:
        title_html = f'<div class="wc-dates">{start} → {end}</div>'

    # Conf bar color by status
    conf = well.get("confidence") or 0
    conf_color = {
        "confirmed": "var(--success)",
        "pending":   "var(--warning)",
        "rejected":  "var(--danger)",
    }.get(status, "var(--text-hint)")

    flag_html = ""
    if flags:
        chips = "".join(
            f'<span class="wc-flag" '
            f'style="background:{fl.get("bg", "#f3f4f6")};'
            f'color:{fl.get("colour", "#6b7280")};">'
            f'{_esc(fl["label"])}</span>'
            for fl in flags
        )
        flag_html = f'<div class="wc-flags">{chips}</div>'

    # Wrap everything in a left colored bar via border-left. The
    # position:relative is so the per-card bell popover (absolute
    # positioned) anchors inside the card, not the page.
    card = ui.element("div").classes(classes).style(
        f"border-left:3px solid {color}; position:relative;"
    )

    with card:
        # ── Header ────────────────────────────────
        ui.html(
            f'<div class="wc-header">'
            f'<span class="wc-idx" style="background:{color}">{idx}</span>'
            f'<div class="wc-title-wrap">{title_html}</div>'
            f'{bell_html}'
            f'<span class="wc-status-badge" '
            f'style="background:{badge_bg};color:{badge_fg}">'
            f'{status.capitalize()}</span>'
            f'</div>'
        )

        # ── Per-card bell popover (ignored proposals only) ──
        # Rendered only when there are ignored proposals for this
        # well; the bell button above is rendered under the same
        # condition. Active proposals are shown as inline panels in
        # _confirmed_footer_v3, not here.
        if ignored_props:
            _render_card_bell_popover(well, ignored_props)

        # ── Stats ────────────────────────────────
        # All three values share the same 14px/700 style. Location gets a
        # wider column (via grid 1fr 1fr 1.8fr in CSS) so 4-decimal coords
        # fit without resorting to a smaller font.
        ui.html(
            f'<div class="wc-stats">'
            f'<div class="wc-stat">'
            f'<span class="val">{duration_label}</span>'
            f'<span class="lab">Duration</span></div>'
            f'<div class="wc-stat">'
            f'<span class="val">{n_pos}</span>'
            f'<span class="lab">Positions</span></div>'
            f'<div class="wc-stat">'
            f'<span class="val">'
            f'{well["lat"]:.4f}, {well["lon"]:.4f}</span>'
            f'<span class="lab">Location</span></div>'
            f'</div>'
        )

        # ── Confidence ──────────────────────────
        # Percentage color matches the fill color for visual consistency
        ui.html(
            f'<div class="wc-conf-wrap"><div class="wc-conf">'
            f'<span class="wc-conf-label">Confidence</span>'
            f'<div class="bar"><div style="width:{conf*100:.0f}%;'
            f'background:{conf_color};"></div></div>'
            f'<span class="num" style="color:{conf_color}">'
            f'{conf*100:.0f}%</span>'
            f'</div></div>'
        )

        # ── Flags ────────────────────────────────
        if flag_html:
            ui.html(flag_html)

        # ── Edit details (expandable) ───────────
        if well.get("id"):
            _edit_details_v3(well, state)

        # ── Footer ───────────────────────────────
        if status == "pending":
            _pending_footer_v3(well, state)
        elif status == "confirmed":
            _confirmed_footer_v3(well, state)


# ─────────────────────────────────────────────────────────────────────
# Expanding "Edit details"
# ─────────────────────────────────────────────────────────────────────

def _edit_details_v3(well, state):
    """Use a native <details> element — matches reference CSS."""
    # Since NiceGUI's ui.expansion emits Quasar chrome, use raw HTML
    # and wire the Save click via emitEvent.
    wid = well["id"]
    name_val = well.get("well_name") or ""
    start_val = well.get("confirmed_start") or well["detected_start"] or ""
    end_val = well.get("confirmed_end") or well.get("detected_end") or ""
    lat_val = f'{well["lat"]:.6f}'
    lon_val = f'{well["lon"]:.6f}'
    is_ongoing = bool(well.get("is_ongoing"))
    # If the well is ongoing, end_val should be empty (no end date)
    if is_ongoing:
        end_val = ""

    # Unique input ids so our Save handler can read them back
    id_name  = f"wc-name-{wid}"
    id_start = f"wc-start-{wid}"
    id_end   = f"wc-end-{wid}"
    id_lat   = f"wc-lat-{wid}"
    id_lon   = f"wc-lon-{wid}"
    id_save  = f"wc-save-{wid}"
    id_ongoing = f"wc-ongoing-{wid}"

    ongoing_checked_attr = "checked" if is_ongoing else ""
    end_disabled_attr = "disabled" if is_ongoing else ""
    end_bg_style = "background:#f3f4f6;" if is_ongoing else ""

    ui.html(f"""
      <details class="wc-edit">
        <summary class="summary">
          Edit details
          <span class="material-icons-outlined" style="margin-left:auto;">
            expand_more
          </span>
        </summary>
        <div class="body">
          <label>Well name
            <input id="{id_name}" class="wc-field-input" type="text"
              value="{_esc(name_val)}" placeholder="e.g. 7-BR-86DB-RJS"
              style="width:100%;height:30px;padding:0 8px;
              border:1px solid var(--border);border-radius:4px;
              font-family:inherit;font-size:12px;margin-top:3px;"/>
          </label>
          <div style="display:flex;gap:8px;">
            <label style="flex:1;">Start date
              <input id="{id_start}" class="wc-field-input" type="date"
                value="{_esc(start_val)}"
                style="width:100%;height:30px;padding:0 8px;
                border:1px solid var(--border);border-radius:4px;
                font-family:inherit;font-size:12px;margin-top:3px;"/>
            </label>
            <label style="flex:1;">End date
              <input id="{id_end}" class="wc-field-input" type="date"
                value="{_esc(end_val)}" {end_disabled_attr}
                style="width:100%;height:30px;padding:0 8px;
                border:1px solid var(--border);border-radius:4px;
                font-family:inherit;font-size:12px;margin-top:3px;{end_bg_style}"/>
            </label>
          </div>
          <label style="display:flex;align-items:center;gap:6px;
                       font-size:12px;color:var(--text-muted);margin-top:4px;">
            <input id="{id_ongoing}" type="checkbox" {ongoing_checked_attr}
              style="margin:0;cursor:pointer;"/>
            Ongoing — vessel still on location
          </label>
          <div style="display:flex;gap:8px;">
            <label style="flex:1;">Latitude
              <input id="{id_lat}" class="wc-field-input" type="text"
                value="{_esc(lat_val)}"
                style="width:100%;height:30px;padding:0 8px;
                border:1px solid var(--border);border-radius:4px;
                font-family:inherit;font-size:12px;margin-top:3px;"/>
            </label>
            <label style="flex:1;">Longitude
              <input id="{id_lon}" class="wc-field-input" type="text"
                value="{_esc(lon_val)}"
                style="width:100%;height:30px;padding:0 8px;
                border:1px solid var(--border);border-radius:4px;
                font-family:inherit;font-size:12px;margin-top:3px;"/>
            </label>
          </div>
          <div style="display:flex;justify-content:flex-end;">
            <button id="{id_save}" class="wc-btn primary">Save changes</button>
          </div>
        </div>
      </details>
    """)

    # Wire:
    #  - Ongoing checkbox toggles the disabled state of the end-date input
    #    AND clears its value when checked (so saving doesn't carry a
    #    stale end date that the backend will then ignore — visual clarity).
    #  - Save button emits an event carrying the current input values
    #    plus the ongoing flag.
    ui.run_javascript(f"""
      (function() {{
        const cb  = document.getElementById("{id_ongoing}");
        const end = document.getElementById("{id_end}");
        const btn = document.getElementById("{id_save}");
        if (cb && cb.dataset.wired !== "1") {{
          cb.dataset.wired = "1";
          cb.addEventListener("change", () => {{
            if (cb.checked) {{
              end.disabled = true;
              end.value = "";
              end.style.background = "#f3f4f6";
            }} else {{
              end.disabled = false;
              end.style.background = "";
            }}
          }});
        }}
        if (!btn || btn.dataset.wired === "1") return;
        btn.dataset.wired = "1";
        btn.addEventListener("click", () => {{
          emitEvent("vd3_well_save", {{
            id:      {wid},
            name:    document.getElementById("{id_name}").value,
            start:   document.getElementById("{id_start}").value,
            end:     document.getElementById("{id_end}").value,
            lat:     document.getElementById("{id_lat}").value,
            lon:     document.getElementById("{id_lon}").value,
            ongoing: document.getElementById("{id_ongoing}").checked
          }});
        }});
      }})();
    """)


# ─────────────────────────────────────────────────────────────────────
# Footers
# ─────────────────────────────────────────────────────────────────────

def _pending_footer_v3(well, state):
    wid = well["id"]
    id_focus = f"wc-focus-{wid}"
    id_conf  = f"wc-confirm-{wid}"
    id_rej   = f"wc-reject-{wid}"
    ui.html(f"""
      <div class="wc-footer">
        <button id="{id_focus}" class="wc-btn outline-muted">
          <span class="material-icons-outlined"
                style="font-size:13px;vertical-align:-2px;">my_location</span>
          Focus
        </button>
        <button id="{id_rej}" class="wc-btn outline-danger">Reject</button>
        <button id="{id_conf}" class="wc-btn outline-success">Confirm</button>
      </div>
    """)
    ui.run_javascript(f"""
      (function() {{
        const f = document.getElementById("{id_focus}");
        const c = document.getElementById("{id_conf}");
        const r = document.getElementById("{id_rej}");
        if (f && f.dataset.wired !== "1") {{
          f.dataset.wired = "1";
          f.addEventListener("click",
            () => emitEvent("vd3_well_focus", {{ id: {wid} }}));
        }}
        if (c && c.dataset.wired !== "1") {{
          c.dataset.wired = "1";
          c.addEventListener("click",
            () => emitEvent("vd3_well_confirm", {{ id: {wid} }}));
        }}
        if (r && r.dataset.wired !== "1") {{
          r.dataset.wired = "1";
          r.addEventListener("click",
            () => emitEvent("vd3_well_reject", {{ id: {wid} }}));
        }}
      }})();
    """)


def _render_card_bell_popover(well: dict, ignored_props: list[dict]):
    """Render the per-card bell popover — ignored proposals only.

    Hidden by default. JS toggles `display` between 'none' and 'block'
    when the bell is clicked. The popover lists this well's IGNORED
    proposals, with a single Un-ignore button per row.

    Active proposals are rendered as inline panels in the card footer
    (see _render_extension_panel + _confirmed_footer_v3), so they
    don't appear here.

    Action buttons emit:
      vd3_well_unignore_ext → on_unignore_ext → proposal_repo.unignore

    Closing on outside click is handled by a single document-level
    listener installed once per page (the if window.__wc_bell_outside_-
    close_installed guard below).
    """
    wid = well["id"]
    pop_id = f"wc-bell-pop-{wid}"
    bell_id = f"wc-bell-{wid}"

    # Sort by direction for deterministic ordering across refreshes.
    _dir_order = {"forward": 0, "backward": 1, "reopen": 2}
    sorted_props = sorted(
        ignored_props,
        key=lambda p: _dir_order.get(p.get("direction"), 9),
    )

    rows_html = []
    for p in sorted_props:
        direction = p.get("direction", "forward")
        extra = p.get("extra_days") or 0
        positions = p.get("extra_positions", 0)
        if direction == "forward":
            head = "Extension forward"
            detail = (
                f"{p.get('confirmed_end')} → {p.get('new_end')} "
                f"(+{extra}d, {positions} positions)"
            )
        elif direction == "backward":
            head = "Earlier start"
            detail = (
                f"{p.get('new_start')} ← {p.get('confirmed_start')} "
                f"(-{extra}d, {positions} positions)"
            )
        else:  # reopen
            head = "Reopen as ongoing"
            detail = (
                f"Vessel still on location — last seen "
                f"{p.get('new_end')} (+{extra}d past previous close)"
            )

        pid = p.get("proposal_id")
        bid_uniq = f"pop-unig-{pid}-{direction}"

        rows_html.append(
            f'<div class="wc-bell-row" '
            f'style="padding:8px 10px; border-bottom:1px solid #f3f4f6; '
            f'background:#fafafa;">'
            f'<div style="font-size:11px; font-weight:600; '
            f'color:#111827;">{head} '
            f'<span style="font-size:10px; color:#9ca3af; '
            f'font-style:italic;">(ignored)</span></div>'
            f'<div style="font-size:11px; color:#6b7280; '
            f'margin-top:2px; line-height:1.35;">{_esc(detail)}</div>'
            f'<div style="display:flex; gap:6px; margin-top:6px;">'
            f'<button id="{bid_uniq}" class="wc-btn outline-muted" '
            f'data-pid="{pid}">Un-ignore</button>'
            f'</div>'
            f'</div>'
        )

    header_html = (
        f'<div style="padding:8px 10px; background:#f9fafb; '
        f'border-bottom:1px solid #e5e7eb; font-size:11px; '
        f'font-weight:600; color:#6b7280; text-transform:uppercase; '
        f'letter-spacing:0.4px;">'
        f'Ignored proposals</div>'
    )

    ui.html(
        f'<div id="{pop_id}" class="wc-bell-pop" '
        f'style="display:none; position:absolute; right:8px; top:48px; '
        f'z-index:50; width:320px; max-height:360px; overflow-y:auto; '
        f'background:white; border-radius:6px; '
        f'box-shadow:0 6px 18px rgba(0,0,0,0.14), '
        f'0 2px 4px rgba(0,0,0,0.06); '
        f'border:1px solid #e5e7eb;">'
        f'{header_html}'
        f'{"".join(rows_html)}'
        f'</div>'
    )

    # JS — toggle the popover on bell click, close on outside click,
    # wire un-ignore buttons.
    ui.run_javascript(f"""
      (function() {{
        const bell = document.getElementById("{bell_id}");
        const pop = document.getElementById("{pop_id}");
        if (!bell || !pop) return;

        if (bell.dataset.wired !== "1") {{
          bell.dataset.wired = "1";
          bell.addEventListener("click", (ev) => {{
            ev.stopPropagation();
            // Close any other open popovers
            document.querySelectorAll(".wc-bell-pop").forEach(p => {{
              if (p !== pop) p.style.display = "none";
            }});
            pop.style.display = (pop.style.display === "none") ? "block" : "none";
          }});
          bell.addEventListener("mouseenter",
            () => bell.style.background = "#f3f4f6");
          bell.addEventListener("mouseleave",
            () => bell.style.background = "transparent");
        }}

        // Close on outside click (one-time install per page)
        if (!window.__wc_bell_outside_close_installed) {{
          window.__wc_bell_outside_close_installed = true;
          document.addEventListener("click", (ev) => {{
            document.querySelectorAll(".wc-bell-pop").forEach(p => {{
              if (p.style.display === "none") return;
              if (p.contains(ev.target)) return;
              const card = p.closest(".well-card");
              if (card && card.querySelector(".wc-bell")
                  && card.querySelector(".wc-bell").contains(ev.target)) return;
              p.style.display = "none";
            }});
          }});
        }}

        // Wire un-ignore buttons inside this popover
        pop.querySelectorAll("button[data-pid]").forEach(btn => {{
          if (btn.dataset.wired === "1") return;
          btn.dataset.wired = "1";
          btn.addEventListener("click", (ev) => {{
            ev.stopPropagation();
            const pid = parseInt(btn.dataset.pid, 10);
            emitEvent("vd3_well_unignore_ext", {{ proposal_id: pid }});
          }});
        }});
      }})();
    """)


def _confirmed_footer_v3(well, state):
    """Render the Focus + Edit button row, then the inline extension
    panels for any ACTIVE proposals on this well.

    Two surfaces for a well's proposals (per the option-A design):
      * Active proposals → inline panels here (Accept | Ignore).
      * Ignored proposals → the per-card bell popover in the header.

    A user always sees pending work inline (it's the actionable case).
    Ignored proposals are tucked away in the bell so they don't clutter
    the card, but they're still revisitable.
    """
    wid = well["id"]
    id_focus = f"wc-focus-{wid}"
    id_edit  = f"wc-editbtn-{wid}"

    # Footer row — chip on the LEFT, Focus + Edit buttons on the RIGHT.
    # We use a NiceGUI row so the activity chip (a NiceGUI element)
    # can sit alongside the raw-HTML buttons without a teleport.
    # The .wc-footer class is preserved on the buttons block so the
    # existing CSS still styles them.
    with ui.row().classes("wc-footer-row").style(
        "display:flex; align-items:center; "
        "justify-content:space-between; gap:8px; "
        "padding:10px 12px; "
        "border-top:1px solid var(--border);"
    ):
        # Left: activity chip (well-card filter — decisions only).
        # Renders nothing if there's no relevant history.
        from ui.components.shared.activity_chip import (
            activity_chip_for_well, WELL_CARD_ACTIONS,
        )
        with ui.element("span").style(
            "display:inline-flex; align-items:center; min-height:26px;"
        ):
            activity_chip_for_well(
                wid, chip_size="sm", actions=WELL_CARD_ACTIONS,
            )

        # Right: Focus + Edit buttons (raw HTML so we keep the
        # existing .wc-btn styling exactly).
        ui.html(f"""
          <div style="display:flex; gap:6px;">
            <button id="{id_focus}" class="wc-btn outline-muted">
              <span class="material-icons-outlined"
                    style="font-size:13px;vertical-align:-2px;">my_location</span>
              Focus
            </button>
            <button id="{id_edit}" class="wc-btn outline-muted">
              <span class="material-icons-outlined"
                    style="font-size:13px;vertical-align:-2px;">edit</span>
              Edit
            </button>
          </div>
        """)

    ui.run_javascript(f"""
      (function() {{
        const f = document.getElementById("{id_focus}");
        const e = document.getElementById("{id_edit}");
        if (f && f.dataset.wired !== "1") {{
          f.dataset.wired = "1";
          f.addEventListener("click",
            () => emitEvent("vd3_well_focus", {{ id: {wid} }}));
        }}
        if (e && e.dataset.wired !== "1") {{
          e.dataset.wired = "1";
          e.addEventListener("click", () => {{
            // Toggle the <details class="wc-edit"> inside the same card
            const card = e.closest(".well-card");
            const det = card ? card.querySelector("details.wc-edit") : null;
            if (det) {{ det.open = !det.open; det.scrollIntoView({{block:"nearest"}}); }}
          }});
        }}
      }})();
    """)

    # ── Inline panels for ACTIVE proposals only ──
    # Ignored ones live in the bell popover; rendering them here too
    # would defeat the point of "ignored = tucked away".
    active_props = [
        p for p in state.get("proposals", [])
        if p.get("confirmed_id") == wid
        and p.get("status", "active") == "active"
    ]
    if active_props:
        # Sort: forward, backward, reopen — deterministic ordering so
        # the panels don't visually shuffle between refreshes.
        _dir_order = {"forward": 0, "backward": 1, "reopen": 2}
        for ext in sorted(
            active_props,
            key=lambda e: _dir_order.get(e.get("direction"), 9),
        ):
            _render_extension_panel(ext)


# _render_extension_panel was removed — proposals now live in the
# per-card bell popover (see _render_card_bell_popover above).


def _render_extension_panel(ext: dict):
    """Render one inline extension-proposal panel for an ACTIVE
    proposal. Sits below the Focus / Edit footer in the well card.

    Used for ACTIVE proposals only. Ignored ones live in the per-card
    bell popover instead — see _render_card_bell_popover().

    DOM ids and the event payload are keyed on proposal_id (stable
    across detection runs, never collides). The event handler
    on_extend in register_vd3_well_handlers() looks the proposal back
    up in the table and re-runs the precondition before applying.
    """
    proposal_id = ext.get("proposal_id")
    direction = ext.get("direction", "forward")
    id_ext = f"wc-ext-{proposal_id}-{direction}"
    id_ign = f"wc-ign-{proposal_id}-{direction}"

    extra = ext.get("extra_days") or 0
    positions = ext.get("extra_positions", 0)

    # Direction-specific copy + button label.
    if direction == "backward":
        head_label = "Earlier start available"
        detail = (
            f"{extra} earlier days detected "
            f"({ext.get('new_start')} ← {ext.get('confirmed_start')}) "
            f"· {positions} positions"
        )
        button_label = f"Roll start back to {ext.get('new_start')}"
    elif direction == "reopen":
        head_label = "Well still active"
        detail = (
            f"Vessel still on location — "
            f"{extra} new day(s) past previous close date "
            f"({ext.get('confirmed_end')}, last seen {ext.get('new_end')}) "
            f"· {positions} positions"
        )
        button_label = "Reopen as ongoing"
    else:
        head_label = "Extension available"
        detail = (
            f"{extra} new days detected "
            f"({ext.get('confirmed_end')} → {ext.get('new_end')}) "
            f"· {positions} positions"
        )
        button_label = f"Extend to {ext.get('new_end')}"

    ui.html(f"""
      <div class="wc-footer extension">
        <div class="ext-head">
          <span class="material-icons-outlined">add_circle_outline</span>
          <span class="ext-title">{head_label}</span>
        </div>
        <div class="ext-detail">{detail}</div>
        <div class="ext-actions">
          <button id="{id_ext}" class="wc-btn primary">
            {button_label}
          </button>
          <button id="{id_ign}" class="wc-btn outline-muted">Ignore</button>
        </div>
      </div>
    """)
    cid = ext["confirmed_id"]
    ui.run_javascript(f"""
      (function() {{
        const e = document.getElementById("{id_ext}");
        const i = document.getElementById("{id_ign}");
        if (e && e.dataset.wired !== "1") {{
          e.dataset.wired = "1";
          e.addEventListener("click", () =>
            emitEvent("vd3_well_extend", {{
              proposal_id: {proposal_id},
              confirmed_id: {cid},
              direction: "{direction}",
              extra: {extra}
            }}));
        }}
        if (i && i.dataset.wired !== "1") {{
          i.dataset.wired = "1";
          i.addEventListener("click", () =>
            emitEvent("vd3_well_ignore_ext", {{ proposal_id: {proposal_id} }}));
        }}
      }})();
    """)


# ─────────────────────────────────────────────────────────────────────
# Event handler registration — call register_vd3_well_handlers(state, reload)
# once per page, AFTER @ui.refreshable for the well list exists.
# ─────────────────────────────────────────────────────────────────────

def register_vd3_well_handlers(state, reload_cb, focus_well_cb=None):
    def on_save(e):
        args = e.args or {}
        try:
            wid = int(args["id"])
            lat = float(args["lat"])
            lon = float(args["lon"])
        except (KeyError, TypeError, ValueError):
            ui.notify("Invalid coordinates.", type="negative")
            return

        name = (args.get("name") or "").strip() or None
        new_start = (args.get("start") or "").strip() or None
        new_end = (args.get("end") or "").strip() or None
        ongoing = bool(args.get("ongoing"))

        # ── Validation: a non-ongoing well must have an end date ──
        # If the user unticks "Ongoing" without typing an end date,
        # the saved state would be ambiguous: is_ongoing=0 with
        # confirmed_end=NULL means the well is closed but its end is
        # unknown. The UI can't tell that apart from "still ongoing
        # but the flag got out of sync." Refuse the save here and ask
        # them to commit to one or the other.
        if not ongoing and not new_end:
            ui.notify(
                "End date is required when 'Ongoing' is unchecked. "
                "Tick 'Ongoing' if the vessel is still on location, "
                "or enter an end date.",
                type="warning",
                close_button=True,
                timeout=8000,
            )
            # Re-focus the end-date input on the offending card so
            # the fix is one click away.
            ui.run_javascript(f"""
                (function() {{
                    const el = document.getElementById("wc-end-{wid}");
                    if (el) {{
                        el.disabled = false;
                        el.style.background = "";
                        el.focus();
                    }}
                }})();
            """)
            return

        # If ongoing is set, force end to None — the JS already clears
        # the input, but be defensive in case it didn't.
        if ongoing:
            new_end = None

        # Find well for overlap/weather-crop decisions
        well = next(
            (w for w in state.get("all_wells", []) if w.get("id") == wid),
            None,
        )
        old_start = (
            (well or {}).get("confirmed_start")
            or (well or {}).get("detected_start") or ""
        )
        old_end = (
            (well or {}).get("confirmed_end")
            or (well or {}).get("detected_end") or ""
        )

        update_details(wid, name, new_start, new_end, lat, lon, ongoing=ongoing)
        audit_action(
            "well_edit",
            target_type="well",
            target_id=wid,
            details={
                "name":      name,
                "old_start": old_start or None,
                "new_start": new_start,
                "old_end":   old_end or None,
                "new_end":   new_end,
                "lat":       lat,
                "lon":       lon,
                "ongoing":   ongoing,
            },
        )
        ui.notify("Saved.", type="positive")

        if well and well.get("status") == "confirmed" and new_start and new_end:
            # Range-shrink detection — drop weather rows outside the new
            # range so we don't keep orphans around.
            #
            # Four transitions to handle:
            #   * closed → closed: compare old/new bounds, crop on shrink
            #   * closed → ongoing: range becomes [start, ∞), can only
            #     extend the right side; left side may shrink if start
            #     moves forward. Crop using new_start as lower bound
            #     and a sentinel far-future as upper.
            #   * ongoing → closed: the broken case before this fix.
            #     The "old end" was effectively today (or whatever the
            #     latest fetched date was); the new end might cut it off.
            #     Crop using new_start and new_end.
            #   * ongoing → ongoing: range only extends left or right;
            #     no shrink possible unless start moved forward.
            #
            # In all "possible shrink" cases we just call crop_weather
            # with the new bounds — it's a DELETE WHERE OUTSIDE so it's
            # safe even when nothing is outside.
            was_ongoing = bool(well.get("is_ongoing"))

            if was_ongoing and not ongoing:
                # ongoing → closed: always crop, the old upper bound
                # was effectively unbounded.
                dropped = crop_weather(wid, new_start, new_end)
                if dropped:
                    ui.notify(
                        f"Removed {dropped} weather record(s) "
                        "outside the new date range "
                        "(well was ongoing, now closed earlier).",
                        type="warning", close_button=True, timeout=8000,
                    )
            elif old_start and old_end:
                # closed → closed
                if new_start > old_start or new_end < old_end:
                    dropped = crop_weather(wid, new_start, new_end)
                    if dropped:
                        ui.notify(
                            f"Removed {dropped} weather record(s) "
                            "outside new date range.",
                            type="warning",
                        )
                if new_start < old_start or new_end > old_end:
                    ui.notify(
                        "Dates extended — fetch weather data for the "
                        "new days.",
                        type="info", close_button=True, timeout=8000,
                    )
            elif old_start and not old_end:
                # closed (no end stored, edge case) → closed: crop if
                # there's any chance of orphans
                dropped = crop_weather(wid, new_start, new_end)
                if dropped:
                    ui.notify(
                        f"Removed {dropped} weather record(s) "
                        "outside new date range.",
                        type="warning",
                    )

            vid = state.get("vessel_id") or well.get("vessel_id")
            if vid:
                for ov in check_overlap(vid, wid, new_start, new_end):
                    ov_name = ov.get("well_name") or f"#{ov['id']}"
                    ui.notify(
                        f"⚠ Overlaps with {ov_name} "
                        f"({ov['start_date']} → {ov['end_date']})",
                        type="warning", close_button=True, timeout=10000,
                    )

        # Closed → ongoing: weather rows BEFORE the new start could be
        # orphaned if start moved forward. Upper bound is unbounded so
        # nothing to crop on the right.
        if well and ongoing and new_start and old_start and new_start > old_start:
            # Use a sentinel far future as the upper bound — crop_weather
            # only deletes rows OUTSIDE [start, end], so a large end
            # leaves the right side untouched.
            dropped = crop_weather(wid, new_start, "9999-12-31")
            if dropped:
                ui.notify(
                    f"Removed {dropped} weather record(s) "
                    "from before the new start date.",
                    type="warning",
                )

        reload_cb()

    def on_confirm(e):
        wid = int((e.args or {}).get("id"))
        # If detection marked this candidate as ongoing, confirm it as
        # ongoing. The user can change this later via Edit + uncheck.
        well = next(
            (w for w in state.get("all_wells", []) if w.get("id") == wid),
            None,
        )
        is_ongoing = bool((well or {}).get("is_ongoing"))
        confirm_well(wid, ongoing=is_ongoing)
        audit_action(
            "well_confirm",
            target_type="well",
            target_id=wid,
            details={"ongoing": is_ongoing},
        )
        if is_ongoing:
            ui.notify("Well confirmed as ongoing.", type="positive")
        else:
            ui.notify("Well confirmed.", type="positive")
        reload_cb()

    def on_reject(e):
        wid = int((e.args or {}).get("id"))
        reject_well(wid)
        audit_action(
            "well_reject",
            target_type="well",
            target_id=wid,
        )
        ui.notify("Rejected.", type="warning")
        reload_cb()

    def on_extend(e):
        """Accept a proposal.

        The flow is:
          1. Look up the proposal by id.
          2. Run the precondition (well state still compatible).
          3. If ok, apply the well update (apply_extension /
             apply_extension_start / apply_extension_reopen).
          4. Mark the proposal 'accepted'.
          5. Reload — the proposals table sweep on next sync will
             have the accepted row as history, not as work.

        If the precondition fails, surface the reason and refuse.
        The user reruns detection; next sync re-evaluates.
        """
        from repositories.proposal_repo import (
            find_one as _find_proposal,
            check_precondition as _check_precondition,
            mark_accepted as _mark_accepted,
        )
        a = e.args or {}
        pid_prop = a.get("proposal_id")
        if pid_prop is None:
            # Legacy event missing proposal_id — refuse rather than
            # guess. Should never happen post-3b; a safety net.
            ui.notify(
                "Extension event missing proposal id; please reload.",
                type="warning",
            )
            return
        try:
            pid_prop = int(pid_prop)
        except (TypeError, ValueError):
            ui.notify("Invalid proposal id.", type="warning")
            return

        prop = _find_proposal(pid_prop)
        if prop is None:
            ui.notify(
                "This proposal no longer exists — reload to refresh.",
                type="warning",
            )
            reload_cb()
            return

        ok, reason = _check_precondition(pid_prop)
        if not ok:
            ui.notify(
                f"Cannot accept: {reason} Please rerun detection.",
                type="warning",
            )
            reload_cb()
            return

        # Precondition passed. Apply using the proposal's payload —
        # NOT from the event payload. The proposal is the source of
        # truth; the event is just a 'click on this row' message.
        cid = prop["confirmed_well_id"]
        direction = prop["direction"]
        payload = prop["payload"] or {}
        extra = prop.get("extra_days") or a.get("extra") or 0

        if direction == "backward":
            new_start = payload.get("new_start")
            apply_extension_start(cid, None, new_start)
            _mark_accepted(pid_prop)
            audit_action(
                "well_extend_start", target_type="well", target_id=cid,
                details={"proposal_id": pid_prop, "new_start": new_start,
                         "extra_days": extra},
            )
            ui.notify(
                f"Start rolled back to {new_start} (-{extra}d).",
                type="positive",
            )
        elif direction == "reopen":
            apply_extension_reopen(cid, None)
            _mark_accepted(pid_prop)
            last_seen = payload.get("last_seen_day")
            audit_action(
                "well_reopen", target_type="well", target_id=cid,
                details={"proposal_id": pid_prop,
                         "last_seen_day": last_seen, "extra_days": extra},
            )
            ui.notify(
                f"Well reopened as ongoing "
                f"(last seen {last_seen}, +{extra}d past previous close).",
                type="positive",
            )
        else:
            # forward
            new_end = payload.get("new_end")
            apply_extension(cid, None, new_end)
            _mark_accepted(pid_prop)
            audit_action(
                "well_extend", target_type="well", target_id=cid,
                details={"proposal_id": pid_prop, "new_end": new_end,
                         "extra_days": extra},
            )
            ui.notify(
                f"Extended to {new_end} (+{extra}d).",
                type="positive",
            )
        reload_cb()

    def _proposal_audit_details(prop: dict | None) -> dict:
        """Build the audit `details` dict for ignore/unignore actions
        from a proposal record. Captures direction + the proposal's
        target date (forward → new_end, backward → new_start, reopen
        → last_seen_day) plus extra_days. Returns an empty dict if
        the proposal can't be looked up (defensive — audit still
        records, just without enrichment).
        """
        if not prop:
            return {}
        d = {"direction": prop.get("direction")}
        extra = prop.get("extra_days")
        if extra is not None:
            d["extra_days"] = extra
        payload = prop.get("payload") or {}
        direction = prop.get("direction")
        if direction == "forward":
            ne = payload.get("new_end")
            if ne:
                d["new_end"] = ne
        elif direction == "backward":
            ns = payload.get("new_start")
            if ns:
                d["new_start"] = ns
        elif direction == "reopen":
            ls = payload.get("last_seen_day")
            if ls:
                d["last_seen_day"] = ls
        return d

    def on_ignore_ext(e):
        """Ignore a proposal — moves it to status='ignored', persists
        across detection runs. The proposal stays in the table and is
        visible in the notification panel."""
        from repositories.proposal_repo import (
            ignore as _ignore_proposal, find_one as _find_proposal,
        )
        a = e.args or {}
        pid_prop = a.get("proposal_id")
        if pid_prop is None:
            ui.notify(
                "Ignore event missing proposal id; please reload.",
                type="warning",
            )
            return
        try:
            pid_prop = int(pid_prop)
        except (TypeError, ValueError):
            ui.notify("Invalid proposal id.", type="warning")
            return
        # Look up BEFORE mutating so the captured details reflect the
        # proposal as it stood at the moment of the action. Safe
        # against ignore() removing the row later (it doesn't, but
        # this is the order that would survive that refactor).
        prop = _find_proposal(pid_prop)
        changed = _ignore_proposal(pid_prop)
        audit_action(
            "well_extension_ignore", target_type="proposal",
            target_id=pid_prop,
            details=_proposal_audit_details(prop),
        )
        if changed:
            ui.notify("Extension ignored.", type="info")
        else:
            ui.notify(
                "Proposal was not active — nothing to ignore.",
                type="info",
            )
        reload_cb()

    def on_unignore_ext(e):
        """Un-ignore a proposal — moves it back from 'ignored' to
        'active'. Fired from the per-card bell popover."""
        from repositories.proposal_repo import (
            unignore as _unignore_proposal, find_one as _find_proposal,
        )
        a = e.args or {}
        pid_prop = a.get("proposal_id")
        if pid_prop is None:
            ui.notify(
                "Un-ignore event missing proposal id; please reload.",
                type="warning",
            )
            return
        try:
            pid_prop = int(pid_prop)
        except (TypeError, ValueError):
            ui.notify("Invalid proposal id.", type="warning")
            return
        prop = _find_proposal(pid_prop)
        changed = _unignore_proposal(pid_prop)
        audit_action(
            "well_extension_unignore", target_type="proposal",
            target_id=pid_prop,
            details=_proposal_audit_details(prop),
        )
        if changed:
            ui.notify("Restored to active.", type="info")
        else:
            ui.notify(
                "Proposal was not ignored — nothing to restore.",
                type="info",
            )
        reload_cb()

    def on_focus(e):
        if not focus_well_cb:
            return
        try:
            wid = int((e.args or {}).get("id"))
        except (TypeError, ValueError):
            return
        focus_well_cb(wid)

    ui.on("vd3_well_save",         on_save)
    ui.on("vd3_well_confirm",      on_confirm)
    ui.on("vd3_well_reject",       on_reject)
    ui.on("vd3_well_extend",       on_extend)
    ui.on("vd3_well_ignore_ext",   on_ignore_ext)
    ui.on("vd3_well_unignore_ext", on_unignore_ext)
    ui.on("vd3_well_focus",        on_focus)


# ─────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────

def _status_colors(status: str) -> tuple[str, str]:
    return {
        "confirmed": ("#ecfdf5", "#047857"),
        "pending":   ("#fffbeb", "#b45309"),
        "rejected":  ("#fef2f2", "#b91c1c"),
    }.get(status, ("#f3f4f6", "#6b7280"))


def _esc(s) -> str:
    if s is None: return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))