"""
ui/components/shared/activity_chip.py
======================================
"Who did the last thing here?" — a tiny chip that surfaces audit
attribution at a glance, and expands to a paginated history popover
on click.

DESIGN
======

Default state: a single user_chip showing the most recent actor on
this target. Hover tooltip shows their display name + the last
action + relative time. No other UI noise.

On click: a small popover opens below the chip, showing the last 5
audit rows for this target as [chip] <Name> <action> · <time ago>.
Pagination via "Show next 5" loads the next page.

Outside-click closes the popover.

If there are zero audit entries for the target, NO chip is rendered.
The caller passes a target identifier; the component decides whether
to render anything.

SURFACE-SPECIFIC FILTERS
========================

Each surface decides which audit actions are contextually relevant.
The chip is the same component; the filter list narrows the rows.
Presets are exposed as module-level constants so call sites stay
short and the filters live in one place.

  WELL_CARD_ACTIONS    well decisions: edit/confirm/reject/extend/
                       reopen/ignore/unignore
  WELLS_PAGE_ACTIONS   Merit operations on this well
  WELL_DETAIL_ACTIONS  weather fetch only
  VESSEL_HEADER_ACTIONS  vessel-scoped: detection/AIS/monitoring/add

USAGE
=====

  # Per-well chip on the vessel detail card (well-decision filter)
  activity_chip_for_well(well_id, actions=WELL_CARD_ACTIONS)

  # Per-well chip on /wells (Merit operations filter)
  activity_chip_for_well(well_id, actions=WELLS_PAGE_ACTIONS)

  # Per-vessel chip in the vessel header
  activity_chip_for_vessel(vessel_id, actions=VESSEL_HEADER_ACTIONS)

  # Pre-fetched (for list pages — call find_for_wells once, then pass
  # the rows in to avoid N queries)
  activity_chip_prefetched(rows, fetch_more=callable)
"""

from __future__ import annotations

from typing import Callable, Iterable

from nicegui import ui

from ui.components.shared.user_chip import (
    user_chip, display_name_for, colour_for, initials_for,
)
from ui.components.shared.audit_format import (
    action_label, format_relative_time, format_absolute_time,
    format_action_details,
)


def _esc_html(s: str) -> str:
    """Minimal HTML escape for inline text in ui.html() blocks.
    Audit details come from JSON payloads our own code writes, but a
    user-edited well name could carry a '<' or '&' and break the
    rendered markup. Cheap defensive measure.
    """
    if s is None:
        return ""
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ── Per-surface action filter presets ──────────────────────────────
# Defined as constants so the lists live in one place. Call sites
# import these names rather than rebuilding the list locally.

WELL_CARD_ACTIONS: list[str] = [
    "well_edit", "well_confirm", "well_reject",
    "well_extend", "well_extend_start", "well_reopen",
    "well_extension_ignore", "well_extension_unignore",
]

WELLS_PAGE_ACTIONS: list[str] = [
    "merit_push_operation_create",
    "merit_push_operation_update",
    "merit_push_daily_reports",
    "merit_accept_merit_dates",
    "merit_sync_refresh",
    "stormglass_fetch_manual",
]

WELL_DETAIL_ACTIONS: list[str] = [
    "stormglass_fetch_manual",
]

VESSEL_HEADER_ACTIONS: list[str] = [
    "detection_rerun",
    "vessel_fetch_positions",
    "vessel_toggle_monitoring",
    "vessel_add",
    "vessel_parameter_change",
]


# Per-page counter so each popover gets a unique DOM id.
_CHIP_COUNTER = {"n": 0}


def _next_chip_uid() -> int:
    _CHIP_COUNTER["n"] += 1
    return _CHIP_COUNTER["n"]


# ── The component ──────────────────────────────────────────────────

def _render_popover_content(
    elem_id: str,
    rows: list[dict],
    total: int,
    page_size: int,
    page: int,
    on_page_change: Callable[[int], None] | None,
) -> None:
    """Render the popover body. Called on open AND on pagination
    click. Lives inside `with ui.element(...id=elem_id)` so it
    appends to the popover, not to the page.

    Args:
        rows: the audit rows to render (this page only).
        total: total count for pagination math.
        page_size: rows per page.
        page: current 0-based page.
        on_page_change: invoked with a new page index when the user
            clicks "Show next 5" or "Show previous". If None, no
            pagination controls are rendered.
    """
    # Header
    with ui.row().classes("w-full items-center justify-between").style(
        "padding:8px 10px; border-bottom:1px solid #e5e7eb;"
    ):
        ui.label("Recent activity").style(
            "font-size:11px; font-weight:600; color:#374151; "
            "text-transform:uppercase; letter-spacing:0.4px;"
        )

    # Rows
    if not rows:
        with ui.column().classes("w-full items-center").style(
            "padding:20px 10px;"
        ):
            ui.label("No activity yet.").style(
                "font-size:11px; color:#9ca3af;"
            )
        return

    for r in rows:
        email = r.get("user_email") or ""
        action = r.get("action") or ""
        ts = r.get("timestamp_utc") or ""
        details = r.get("details") or {}
        details_summary = format_action_details(action, details)
        with ui.row().style(
            "align-items:flex-start; gap:8px; padding:8px 10px; "
            "border-bottom:1px solid #f3f4f6;"
        ):
            user_chip(email, size="xs", tooltip=False)
            with ui.column().style(
                "gap:1px; flex:1; min-width:0; max-width:100%;"
            ):
                # Top line: name + action
                with ui.row().style(
                    "gap:4px; align-items:baseline; flex-wrap:wrap;"
                ):
                    ui.label(display_name_for(email)).style(
                        "font-size:11px; font-weight:600; color:#111827;"
                    )
                    ui.label(action_label(action)).style(
                        "font-size:11px; color:#374151;"
                    )

                # Smart-details summary line — rendered only when the
                # action's formatter returned a non-empty string. The
                # text is clamped to one line by default; a "more"
                # toggle reveals the full text when truncated.
                #
                # Truncation detection happens in JS via
                # scrollWidth > clientWidth — so when the summary
                # already fits, no "more" link appears. CSS class
                # 'expanded' on the wrapper removes the clamp.
                if details_summary:
                    sum_id = f"actsum-{r.get('id') or 0}"
                    ui.html(f"""
                        <div id="{sum_id}" class="actchip-summary"
                             data-summary
                             style="font-size:10px; color:#6b7280;
                                    line-height:1.35;
                                    max-width:100%; min-width:0;
                                    overflow:hidden;
                                    text-overflow:ellipsis;
                                    white-space:nowrap;">
                          {_esc_html(details_summary)}
                        </div>
                        <button type="button" class="actchip-more"
                                data-more-for="{sum_id}"
                                style="display:none; padding:0;
                                       background:none; border:none;
                                       color:#2563eb; cursor:pointer;
                                       font-size:10px; font-weight:500;
                                       margin-top:1px; align-self:flex-start;
                                       line-height:1.2;">
                          more
                        </button>
                    """)

                # Bottom line: relative time, with absolute on hover
                time_label = ui.label(format_relative_time(ts)).style(
                    "font-size:10px; color:#9ca3af; line-height:1.2;"
                )
                with time_label:
                    ui.tooltip(format_absolute_time(ts)).style(
                        "background:#1e2a3a; color:#fff; font-size:10px;"
                    )

    # Pagination — show a footer only when there's more than one page
    # to navigate.
    if on_page_change is None or page_size <= 0:
        return
    total_pages = max(1, (total + page_size - 1) // page_size)
    if total_pages <= 1:
        return

    with ui.row().classes("w-full items-center justify-between").style(
        "padding:8px 10px; border-top:1px solid #e5e7eb;"
    ):
        # Page indicator
        first = page * page_size + 1
        last = min((page + 1) * page_size, total)
        ui.label(f"{first}–{last} of {total}").style(
            "font-size:10px; color:#6b7280;"
        )
        # Prev / Next buttons
        with ui.row().style("gap:4px;"):
            prev_disabled = page <= 0
            next_disabled = page + 1 >= total_pages
            prev_btn = ui.button(
                "← Prev",
                on_click=lambda: on_page_change(page - 1),
            ).props(
                "flat dense size=sm" + (" disable" if prev_disabled else "")
            ).style(
                "font-size:10px; "
                + (f"color:#d1d5db;" if prev_disabled else "color:#2563eb;")
            )
            next_btn = ui.button(
                "Next →",
                on_click=lambda: on_page_change(page + 1),
            ).props(
                "flat dense size=sm" + (" disable" if next_disabled else "")
            ).style(
                "font-size:10px; "
                + (f"color:#d1d5db;" if next_disabled else "color:#2563eb;")
            )


def _render_chip_with_popover(
    last_row: dict,
    fetch_page: Callable[[int, int], dict],
    page_size: int = 5,
    chip_size: str = "sm",
) -> None:
    """Core rendering: a clickable chip with a paginated popover.

    Args:
        last_row: the single most-recent audit row, used to render
            the chip's tooltip and pick its colour.
        fetch_page: callable(page_index, page_size) -> {"rows": [...],
            "total": int}. Called on open and on pagination clicks.
        page_size: rows per page (default 5).
        chip_size: size variant for the chip itself.
    """
    uid = _next_chip_uid()
    chip_id = f"actchip-{uid}"
    pop_id = f"actpop-{uid}"

    email = last_row.get("user_email") or ""
    action = last_row.get("action") or ""
    ts = last_row.get("timestamp_utc") or ""

    # Tooltip copy — name, action, when.
    tooltip_text = (
        f"{display_name_for(email)}\n"
        f"{action_label(action)} · {format_relative_time(ts)}"
    )

    # Wrap chip + popover in an inline-block so they position together.
    with ui.element("span").style(
        "position:relative; display:inline-block; "
        "vertical-align:middle;"
    ):
        # The clickable chip. We can't directly attach an on_click to
        # user_chip (which renders raw DOM), so we wrap it in a span
        # with id=chip_id and wire the JS handler.
        with ui.element("span").props(f'id="{chip_id}"').style(
            "display:inline-block; cursor:pointer; "
            "border-radius:50%; padding:2px; margin:-2px; "
            "transition:background 0.15s;"
        ):
            user_chip(email, size=chip_size, tooltip=False)
            # Custom tooltip on the wrapper (shows the action context)
            with ui.tooltip(tooltip_text).style(
                "background:#1e2a3a; color:#fff; "
                "font-size:11px; white-space:pre-line;"
            ):
                pass

        # Popover — hidden by default. Toggles via JS click on the chip.
        # We render an initial "loading…" body; the first open fetches
        # the actual page.
        #
        # POSITIONING: we use position:fixed (not absolute) so that
        # ancestor overflow:hidden (which the .well-card has, to clip
        # to its rounded corners) doesn't clip the popover. Fixed
        # positioning is relative to the viewport, escaping all
        # ancestor stacking/clipping. Coordinates are computed in JS
        # on every open from the chip's getBoundingClientRect.
        popover = ui.element("div").props(f'id="{pop_id}"').style(
            "display:none; position:fixed; top:0; left:0; z-index:1000; "
            "width:280px; max-height:420px; overflow-y:auto; "
            "background:white; border-radius:6px; "
            "box-shadow:0 6px 18px rgba(0,0,0,0.14), "
            "0 2px 4px rgba(0,0,0,0.06); "
            "border:1px solid #e5e7eb;"
        )

        # Page state for this chip — closure dict so the lambdas can
        # mutate it.
        page_state = {"page": 0, "loaded": False}

        def reload_popover():
            """Re-render the popover body for the current page.

            Truncation detection for the per-row "more" toggle is NOT
            dispatched from here — that would call ui.run_javascript
            against this slot, but the popover element gets moved to
            <body> on first click (see the JS below) which can
            disconnect this slot from its DOM, causing NiceGUI to
            raise "parent has been deleted" on the next refresh.
            Instead, a MutationObserver installed once per chip
            (in the same JS block that wires the click) watches the
            popover for child changes and runs the overflow check
            automatically — no per-render dispatch needed.
            """
            popover.clear()
            result = fetch_page(page_state["page"], page_size)
            with popover:
                _render_popover_content(
                    elem_id=pop_id,
                    rows=result.get("rows", []),
                    total=result.get("total", 0),
                    page_size=page_size,
                    page=page_state["page"],
                    on_page_change=on_page_change,
                )

        def on_page_change(new_page: int):
            page_state["page"] = max(0, int(new_page))
            reload_popover()

        # Toggle handler — emits an event from JS, Python handles it.
        # Each chip has its own event channel keyed by uid so they
        # don't cross-fire.
        event_name = f"actchip_toggle_{uid}"

        def on_toggle(e):
            if not page_state["loaded"]:
                page_state["loaded"] = True
                reload_popover()
            # JS handles the actual visibility toggle.

        ui.on(event_name, on_toggle)

        # JS: wire the chip click + outside-click handler (installed
        # once per page).
        ui.run_javascript(f"""
          (function() {{
            const chip = document.getElementById("{chip_id}");
            const pop = document.getElementById("{pop_id}");
            if (!chip || !pop) return;

            // Move the popover to <body> so it isn't clipped by any
            // ancestor's overflow:hidden. position:fixed escapes
            // *positioning* ancestors but ancestor clipping still
            // applies to descendants — moving to body sidesteps that.
            // Idempotent: a no-op after the first call.
            if (pop.parentNode !== document.body) {{
              document.body.appendChild(pop);
            }}

            // Position the popover relative to the chip's viewport
            // rect. Anchored to the chip's bottom-right corner by
            // default; flips up / left if there's not enough room.
            function positionPop() {{
              const POP_W = 280;
              const POP_H_MAX = 420;
              const GAP = 6;
              const rect = chip.getBoundingClientRect();
              const vw = window.innerWidth;
              const vh = window.innerHeight;
              // Horizontal: align popover's RIGHT edge to the chip's
              // RIGHT edge. If that would push the popover off the
              // left side of the viewport, anchor to chip's left
              // instead.
              let left = rect.right - POP_W;
              if (left < 8) left = Math.min(rect.left, vw - POP_W - 8);
              if (left < 8) left = 8;
              // Vertical: place BELOW the chip. If there isn't room,
              // place ABOVE.
              let top = rect.bottom + GAP;
              const room_below = vh - top;
              const room_above = rect.top - GAP;
              if (room_below < 180 && room_above > room_below) {{
                top = Math.max(8, rect.top - GAP - POP_H_MAX);
                // Don't let it overlap the chip if room_above is
                // tighter than POP_H_MAX:
                if (top + POP_H_MAX > rect.top - GAP) {{
                  top = rect.top - GAP - Math.min(
                    POP_H_MAX, rect.top - GAP - 8
                  );
                }}
              }}
              pop.style.left = left + "px";
              pop.style.top  = top + "px";
            }}

            if (chip.dataset.wired !== "1") {{
              chip.dataset.wired = "1";
              chip.addEventListener("click", (ev) => {{
                ev.stopPropagation();
                // Close all other open activity-chip popovers
                document.querySelectorAll('[id^="actpop-"]').forEach(p => {{
                  if (p !== pop) p.style.display = "none";
                }});
                const opening = pop.style.display === "none" || pop.style.display === "";
                if (opening) {{
                  positionPop();
                  pop.style.display = "block";
                  emitEvent("{event_name}", {{}});
                }} else {{
                  pop.style.display = "none";
                }}
              }});
              chip.addEventListener("mouseenter",
                () => chip.style.background = "rgba(0,0,0,0.04)");
              chip.addEventListener("mouseleave",
                () => chip.style.background = "transparent");

              // Per-popover MutationObserver — runs the summary
              // truncation check whenever the popover's children
              // change (initial open, pagination, anything else).
              // This replaces a per-render ui.run_javascript call
              // that broke when the popover was moved out of its
              // original NiceGUI slot (clipping-fix from earlier).
              const wireSummaryToggles = () => {{
                pop.querySelectorAll("[data-summary]").forEach(el => {{
                  const btn = pop.querySelector(
                    `[data-more-for="${{el.id}}"]`
                  );
                  if (!btn) return;
                  // scrollWidth > clientWidth ⇔ ellipsis is in effect.
                  if (el.scrollWidth > el.clientWidth + 1) {{
                    btn.style.display = "inline";
                    if (btn.dataset.wired !== "1") {{
                      btn.dataset.wired = "1";
                      btn.addEventListener("click", (ev) => {{
                        ev.stopPropagation();
                        const expanded = el.classList.toggle("expanded");
                        if (expanded) {{
                          el.style.whiteSpace = "normal";
                          el.style.overflow = "visible";
                          el.style.textOverflow = "clip";
                          btn.textContent = "less";
                        }} else {{
                          el.style.whiteSpace = "nowrap";
                          el.style.overflow = "hidden";
                          el.style.textOverflow = "ellipsis";
                          btn.textContent = "more";
                        }}
                      }});
                    }}
                  }} else {{
                    btn.style.display = "none";
                  }}
                }});
              }};
              // Watch for any child changes (initial render, page
              // changes). Subtree:true picks up rows added via the
              // re-render flow even when wrapped in NiceGUI tags.
              const mo = new MutationObserver(() => {{
                // Defer one frame so layout has settled (scrollWidth
                // / clientWidth are zero before the browser paints).
                requestAnimationFrame(wireSummaryToggles);
              }});
              mo.observe(pop, {{ childList: true, subtree: true }});
              // Also run once now in case content is already there.
              requestAnimationFrame(wireSummaryToggles);
            }}

            // One-time outside-click + scroll handlers, installed at
            // document level. Outside-click closes any open popover;
            // scroll repositions any open popover so it tracks the
            // chip (since position:fixed doesn't naturally follow
            // its anchor on scroll).
            if (!window.__actchip_outside_close_installed) {{
              window.__actchip_outside_close_installed = true;
              document.addEventListener("click", (ev) => {{
                document.querySelectorAll('[id^="actpop-"]').forEach(p => {{
                  if (p.style.display === "none" || p.style.display === "") return;
                  if (p.contains(ev.target)) return;
                  // Don't close if the click was on our own chip
                  const popUid = p.id.replace("actpop-", "");
                  const chipEl = document.getElementById("actchip-" + popUid);
                  if (chipEl && chipEl.contains(ev.target)) return;
                  p.style.display = "none";
                }});
              }});
              // Reposition on scroll/resize so the popover tracks
              // its chip even as the page scrolls under it.
              const repositionAll = () => {{
                document.querySelectorAll('[id^="actpop-"]').forEach(p => {{
                  if (p.style.display === "none" || p.style.display === "") return;
                  const popUid = p.id.replace("actpop-", "");
                  const chipEl = document.getElementById("actchip-" + popUid);
                  if (!chipEl) return;
                  // Inline the same logic as positionPop() — kept
                  // duplicated rather than factored into a global
                  // because each popover's "POP_W" could differ in
                  // the future.
                  const POP_W = 280, POP_H_MAX = 420, GAP = 6;
                  const rect = chipEl.getBoundingClientRect();
                  const vw = window.innerWidth, vh = window.innerHeight;
                  let left = rect.right - POP_W;
                  if (left < 8) left = Math.min(rect.left, vw - POP_W - 8);
                  if (left < 8) left = 8;
                  let top = rect.bottom + GAP;
                  const room_below = vh - top, room_above = rect.top - GAP;
                  if (room_below < 180 && room_above > room_below) {{
                    top = Math.max(8, rect.top - GAP - POP_H_MAX);
                    if (top + POP_H_MAX > rect.top - GAP) {{
                      top = rect.top - GAP - Math.min(
                        POP_H_MAX, rect.top - GAP - 8
                      );
                    }}
                  }}
                  p.style.left = left + "px";
                  p.style.top  = top + "px";
                }});
              }};
              window.addEventListener("scroll", repositionAll, true);
              window.addEventListener("resize", repositionAll);
            }}
          }})();
        """)


# ── Public surface API ─────────────────────────────────────────────
def _render_empty_chip(chip_size: str = "sm") -> None:
    """Placeholder chip for wells/vessels with no audit activity yet.

    Dashed-circle outline with a muted history glyph and a "No
    activity yet" tooltip. Same footprint as a real chip so empty
    rows don't shift horizontal alignment in lists.
    """
    size_px = 22 if chip_size == "sm" else 28
    with ui.element("div").style(
        f"display:inline-flex; align-items:center; "
        f"justify-content:center; "
        f"width:{size_px}px; height:{size_px}px; "
        f"border-radius:{size_px // 2}px; "
        f"border:1px dashed #d1d5db; "
        f"background:#fafafa; "
        f"color:#9ca3af; flex-shrink:0; "
        f"cursor:default;"
    ) as ph:
        ui.icon("history").style(
            f"font-size:{size_px - 10}px; color:#9ca3af;"
        )
        ph.tooltip("No activity yet").style(
            "background:#1e2a3a; color:#fff; font-size:11px;"
        )


def activity_chip_for_well(
    well_id: int,
    chip_size: str = "sm",
    actions: list[str] | None = None,
) -> None:
    """Render an activity chip for a single well.

    `actions` (optional) restricts the chip to specific action names.
    The chip won't render at all if there are zero matching rows.

    Internally calls audit_repo.find_for_well for the latest row +
    the popover pages.
    """
    if well_id is None:
        return
    from repositories import audit_repo

    first_page = audit_repo.find_for_well(
        well_id, offset=0, limit=1, actions=actions,
    )
    rows = first_page.get("rows", [])
    if not rows:
        _render_empty_chip(chip_size)
        return

    def fetch_page(page: int, size: int) -> dict:
        return audit_repo.find_for_well(
            well_id, offset=page * size, limit=size, actions=actions,
        )

    _render_chip_with_popover(rows[0], fetch_page, chip_size=chip_size)


def activity_chip_for_vessel(
    vessel_id: int,
    chip_size: str = "sm",
    actions: list[str] | None = None,
) -> None:
    """Render an activity chip for a vessel — cross-target.

    `actions` (optional) restricts to a specific action whitelist
    (e.g. VESSEL_HEADER_ACTIONS for the vessel detail header).
    """
    if vessel_id is None:
        return
    from repositories import audit_repo

    first_page = audit_repo.find_for_vessel(
        vessel_id, offset=0, limit=1, actions=actions,
    )
    rows = first_page.get("rows", [])
    if not rows:
        return

    def fetch_page(page: int, size: int) -> dict:
        return audit_repo.find_for_vessel(
            vessel_id, offset=page * size, limit=size, actions=actions,
        )

    _render_chip_with_popover(rows[0], fetch_page, chip_size=chip_size)


def activity_chip_for_target(
    target_type: str,
    target_id: str | int,
    chip_size: str = "sm",
    actions: list[str] | None = None,
) -> None:
    """Generic activity chip for any (target_type, target_id) pair."""
    if not target_type or target_id is None:
        return
    from repositories import audit_repo

    first_page = audit_repo.find_for_target(
        target_type, target_id, offset=0, limit=1, actions=actions,
    )
    rows = first_page.get("rows", [])
    if not rows:
        return

    def fetch_page(page: int, size: int) -> dict:
        return audit_repo.find_for_target(
            target_type, target_id,
            offset=page * size, limit=size, actions=actions,
        )

    _render_chip_with_popover(rows[0], fetch_page, chip_size=chip_size)


def activity_chip_prefetched(
    prefetched_rows: list[dict],
    fetch_page: Callable[[int, int], dict] | None,
    chip_size: str = "sm",
) -> None:
    """Render a chip when the latest row is already in hand.

    Used by list pages that batched their queries (via
    audit_repo.find_for_wells etc.) — no per-chip round trip on the
    initial render. The popover still hits the DB on first open, via
    `fetch_page`.

    If `fetch_page` is None, the popover loses pagination — it shows
    only the prefetched rows (which the caller is expected to have
    provided with limit_per >= 1).
    """
    if not prefetched_rows:
        _render_empty_chip(chip_size)
        return
    last_row = prefetched_rows[0]

    if fetch_page is None:
        # Static popover: render just the prefetched rows, no fetcher.
        def _static_fetch(page: int, size: int) -> dict:
            return {
                "rows": prefetched_rows[page * size: (page + 1) * size],
                "total": len(prefetched_rows),
            }
        _render_chip_with_popover(
            last_row, _static_fetch, chip_size=chip_size,
        )
    else:
        _render_chip_with_popover(last_row, fetch_page, chip_size=chip_size)