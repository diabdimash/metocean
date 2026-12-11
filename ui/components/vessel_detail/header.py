"""
ui/components/vd3_header.py — Breadcrumb + compact vessel header.

Emitted as a single ui.html() block so there are no NiceGUI wrapper tags
(`<nicegui-element>`, `<nicegui-html>`) inside the flex card layout —
those wrappers default to `display: inline` and break flex alignment.
"""

from datetime import datetime
from nicegui import ui


def vd3_breadcrumb(vessel_name: str):
    link = ui.html(
        f'<div class="vd3-breadcrumb">'
        f'<a data-go="back">Vessels</a>'
        f'<span class="sep">›</span>'
        f'<span class="current">{_esc(vessel_name)}</span>'
        f'</div>'
    ).classes("w-full")
    link.on("click", lambda _e=None: ui.navigate.to("/vessels"))


def vd3_header(state: dict):
    """
    One-line vessel header card with live/stale/offline badge, name,
    meta, and right-aligned stat badges (confirmed / pending / pts-on-day).

    Liveness indicator rules:
      • If vessel.live_monitoring is falsy → no badge shown at all.
      • Else classify by age of the most recent AIS position:
          < 6 h            → LIVE    (green, pulsing)
          6 h – 72 h       → STALE   (amber)
          > 72 h or none   → OFFLINE (gray)

    The exact age is included as a `title` tooltip on the badge so
    operators can see the precise "last seen" value on hover.
    """
    v = state["vessel"]
    wells = state.get("all_wells", state.get("wells", []))
    n_conf = sum(1 for w in wells if w.get("status") == "confirmed")
    n_pend = sum(1 for w in wells if w.get("status") == "pending")

    sel_day = state.get("selected_day")
    if sel_day:
        n_pts = sum(
            1 for p in state.get("positions", [])
            if (p.get("position_utc") or "")[:10] == sel_day
        )
        day_lbl = f"on {_fmt_day(sel_day)}"
    else:
        n_pts = len(state.get("positions", []))
        day_lbl = "in focus"

    meta_parts = []
    if v.get("vessel_type"): meta_parts.append(_esc(v["vessel_type"]))
    meta_parts.append(f"IMO {_esc(v['imo'])}")
    if v.get("flag"): meta_parts.append(_esc(v["flag"]))
    meta_str = " · ".join(meta_parts)

    # ── Liveness badge ─────────────────────────────
    # Always rendered. When live_monitoring is off we show OFFLINE
    # regardless of recent position data — the vessel isn't being
    # actively tracked, so liveness doesn't apply.
    if not v.get("live_monitoring"):
        state_cls, label, tooltip = (
            "offline", "OFFLINE", "Live monitoring disabled for this vessel",
        )
    else:
        age_h = state.get("last_position_age_h")
        state_cls, label, tooltip = _liveness_badge_state(age_h)

    # Enrich the tooltip with the actual sync status from
    # vessel_sync_status when available. Tooltip becomes a small
    # multi-line summary:
    #   Last position 18h ago
    #   Last sync attempt: 14h ago (success)
    #   Next scheduled sync: at 02:00 UTC
    # If sync status hasn't been recorded yet (newly added vessel,
    # never synced), only the position-age line is shown — same as
    # before.
    tooltip = _augment_tooltip(tooltip, state)

    badge_html = (
        f'<span class="live-badge {state_cls}" title="{_esc(tooltip)}">'
        f'<span class="dot"></span>{label}</span>'
    )

    # Layout: shrink the three metric badges slightly so the
    # chip can sit on the far right at a larger size. The metrics
    # keep their existing position (next to the title) but their
    # padding/font shrink to make room.
    ui.html(f'''
      <div class="vh-card" style="position:relative;">
        {badge_html}
        <div class="vh-title-block">
          <div class="vh-name">{_esc(v["name"])}</div>
          <div class="vh-meta">{meta_str}</div>
        </div>
        <div class="vh-spacer"></div>
        <div class="vh-badges vh-badges-compact">
          <span class="vh-badge"
                style="background:var(--success-bg);color:var(--success);">
            <span class="val">{n_conf}</span>
            <span class="lab">confirmed</span>
          </span>
          <span class="vh-badge"
                style="background:#fffbeb;color:#b45309;">
            <span class="val">{n_pend}</span>
            <span class="lab">pending</span>
          </span>
          <span class="vh-badge"
                style="background:var(--surface-alt);color:var(--text-2);">
            <span class="val">{n_pts:,}</span>
            <span class="lab">pts {_esc(day_lbl)}</span>
          </span>
        </div>
        <div id="vh-activity-{state.get("vessel_id")}-mount"
             class="vh-activity-slot"
             style="margin-left:8px; display:flex; align-items:center;">
        </div>
      </div>
      <style>
        /* Compact variant of the metric badges — narrower padding +
           slightly smaller font so the chip on the far right has
           room without crowding. Only applies to .vh-badges-compact. */
        .vh-badges.vh-badges-compact .vh-badge {{
          padding: 3px 7px;
          gap: 4px;
        }}
        .vh-badges.vh-badges-compact .vh-badge .val {{
          font-size: 13px;
        }}
        .vh-badges.vh-badges-compact .vh-badge .lab {{
          font-size: 9px;
          letter-spacing: 0.3px;
        }}
        .vh-activity-slot:empty {{ display:none !important; }}
      </style>
    ''').classes("w-full")

    # Vessel-scoped activity chip (filtered to vessel-level actions).
    # Mounted into the .vh-activity-slot div via a small one-shot JS
    # teleport. Rendered LARGER (md = 28px) per the design — the
    # vessel chip is the most prominent attribution surface on the
    # whole vessel page.
    vessel_id = state.get("vessel_id")
    if vessel_id is not None:
        from ui.components.shared.activity_chip import (
            activity_chip_for_vessel, VESSEL_HEADER_ACTIONS,
        )
        chip_holder_id = f"vh-activity-{vessel_id}-holder"
        with ui.element("div").props(f'id="{chip_holder_id}"').style(
            "display:none;"
        ):
            activity_chip_for_vessel(
                vessel_id, chip_size="md",
                actions=VESSEL_HEADER_ACTIONS,
            )
        # Teleport children into the mount slot. We use the holder's
        # innerHTML test (not a dataset flag) so a fresh refresh that
        # creates a NEW holder always teleports. The OLD holder has
        # already been removed from the DOM by the refresh.
        ui.run_javascript(f"""
          (function() {{
            const holder = document.getElementById("{chip_holder_id}");
            const mount  = document.getElementById(
                "vh-activity-{vessel_id}-mount"
            );
            if (!holder || !mount) return;
            // Move children only if the mount is still empty.
            // (Idempotent: a no-op if a previous run already did it.)
            if (mount.children.length > 0) return;
            while (holder.firstChild) {{
              mount.appendChild(holder.firstChild);
            }}
            holder.style.display = "none";
          }})();
        """)


def _liveness_badge_state(age_h):
    """Returns (css_class, label, tooltip) for a given last-position age
    in hours. age_h=None means no recent data available.

    Threshold rationale:
      LIVE   age < 25h     — vessels are auto-synced once every 24h,
                             so anything within ~one sync cycle counts
                             as "live data." The extra hour absorbs
                             clock drift and scheduling jitter.
      STALE  25h - 168h    — between one day and one week. The sync
                             ran but recently failed, OR live monitoring
                             is off and the vessel hasn't been manually
                             fetched recently.
      OFFLINE  > 168h      — more than a week without an update.
                             Probably ought to be re-fetched manually.
    """
    if age_h is None:
        return (
            "offline", "OFFLINE",
            "No AIS position in the last 7 days",
        )
    if age_h < 25:
        return (
            "live", "LIVE",
            f"Last position {_fmt_age(age_h)} ago",
        )
    if age_h <= 168:  # 7 days
        return (
            "stale", "STALE",
            f"Last position {_fmt_age(age_h)} ago",
        )
    return (
        "offline", "OFFLINE",
        f"Last position {_fmt_age(age_h)} ago",
    )


def _fmt_age(h: float) -> str:
    """Format an age in hours into a short human string."""
    if h < 1:
        m = int(h * 60)
        return f"{m} min" if m else "<1 min"
    if h < 24:
        whole = int(h)
        mins = int((h - whole) * 60)
        return f"{whole}h {mins:02d}m" if mins else f"{whole}h"
    days = int(h / 24)
    rem_h = int(h - days * 24)
    return f"{days}d {rem_h}h" if rem_h else f"{days}d"


def _augment_tooltip(base: str, state: dict) -> str:
    """Append a sync-status summary to the liveness-badge tooltip.

    Reads state['sync_status'] which is a dict shaped like
    vessel_sync_repo.get() output. Returns the original tooltip
    unchanged when sync_status is missing or unhelpful.

    Output is a multi-line string — \\n breaks render as separate
    lines in browser native `title` tooltips on Linux/Mac/Windows
    (slight rendering differences but readable everywhere).
    """
    s = state.get("sync_status") or {}
    if not s:
        return base
    parts: list[str] = [base]

    attempt_iso = s.get("last_attempt_utc")
    last_status = s.get("last_status")
    last_error  = s.get("last_error")
    last_inserted = s.get("last_inserted")

    if attempt_iso:
        try:
            from datetime import datetime as _dt, timezone as _tz
            dt = _dt.fromisoformat(attempt_iso.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_tz.utc)
            age_secs = (_dt.now(_tz.utc) - dt).total_seconds()
            age_str = _fmt_age(age_secs / 3600.0) if age_secs > 0 else "just now"
        except (TypeError, ValueError):
            age_str = "(unknown time)"

        if last_status == "success":
            extra = f" ({last_inserted} pts)" if last_inserted else ""
            parts.append(f"Last sync: {age_str} ago — success{extra}")
        elif last_status == "failed":
            err = (last_error or "").strip()
            if err:
                # Trim long messages to keep tooltip readable.
                if len(err) > 80:
                    err = err[:77] + "…"
                parts.append(f"Last sync: {age_str} ago — failed: {err}")
            else:
                parts.append(f"Last sync: {age_str} ago — failed")
        else:
            parts.append(f"Last sync attempt: {age_str} ago")
    else:
        parts.append("No sync attempted yet")

    parts.append("Next scheduled sync: 02:00 UTC daily")

    return "\n".join(parts)


def _fmt_day(iso: str) -> str:
    try:
        return datetime.strptime(iso, "%Y-%m-%d").strftime("%b %d")
    except Exception:
        return iso


def _esc(s) -> str:
    if s is None: return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))