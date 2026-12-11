"""
services/dashboard_service.py
=============================
Assembly layer for the dashboard. Pulls data from repositories,
shapes it for the UI, computes derived values (counts, scaling).

The UI imports load_dashboard_data() and renders the result. The
UI never imports repositories or database — that's enforced
implicitly here: this is the only file the UI calls into for data.

Performance notes
-----------------
load_dashboard_data() is called once per page render. In real
operation that's the dashboard mount (auto-load on visit) plus the
refresh-button handler — both user-driven, infrequent. The
underlying queries are cheap (~10 SQLite reads on indexed columns,
plus one find_extensions call per vessel that has pending wells).

No caching layer: SQLite reads are fast enough, and caching would
introduce an invalidation problem (when does the cache get
invalidated after a Merit refresh elsewhere in the app?).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from core.exceedance_thresholds import all_metrics
from repositories import dashboard_repo, vessel_sync_repo

logger = logging.getLogger(__name__)


# ────────────────────────────────────────────────────────────────────
# Output shape
# ────────────────────────────────────────────────────────────────────

@dataclass
class DashboardData:
    """Everything the dashboard needs to render. Plain data; the UI
    layer reads this and renders without re-touching the database."""

    # --- Pending actions (counts + sample items per bin) ---
    confirm:      list[dict] = field(default_factory=list)
    create_merit: list[dict] = field(default_factory=list)
    push_dailies: list[dict] = field(default_factory=list)
    conflicts:    list[dict] = field(default_factory=list)
    confirm_count:      int = 0
    create_merit_count: int = 0
    push_dailies_count: int = 0
    conflicts_count:    int = 0

    # --- Weather exceedance ---
    exceedance_rows: list[dict] = field(default_factory=list)
    exceedance_scale: dict = field(default_factory=dict)

    # --- System health (the 8 cells) ---
    systems: list[dict] = field(default_factory=list)

    # --- Meta ---
    loaded_at_utc: str = ""


# ────────────────────────────────────────────────────────────────────
# Public entry point
# ────────────────────────────────────────────────────────────────────

def load_dashboard_data(sample_size: int = 3) -> DashboardData:
    """Gather everything the dashboard needs.

    Args:
        sample_size: items per pending-actions bin preview. Counts
                     are independent and may be larger than this.
    """
    d = DashboardData()
    d.loaded_at_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    _section_01_pending_actions(d, sample_size=sample_size)
    _section_02_weather_exceedance(d)
    _section_03_system_health(d)
    return d


# ════════════════════════════════════════════════════════════════════
# 01 · Pending actions
# ════════════════════════════════════════════════════════════════════

def _section_01_pending_actions(d: DashboardData, sample_size: int) -> None:
    # ── Bin 1: pending CANDIDATES (excludes extensions) ──
    candidates = dashboard_repo.list_pending_candidates()
    d.confirm_count = len(candidates)
    d.confirm = [
        {
            "primary":   f"{w['vessel_name']} · {w['_display_name']}",
            "secondary": _confirm_secondary(w),
            "vessel_id": w["vessel_id"],
            "well_id":   w["id"],
        }
        for w in candidates[:sample_size]
    ]

    # ── Bin 2: confirmed wells with sync_state = 'unpushed' ──
    d.create_merit_count = dashboard_repo.count_confirmed_wells_by_state("unpushed")
    d.create_merit = [
        {
            "primary":   w["well_name"] or f"Well #{w['id']}",
            "secondary": f"{w['vessel_name']} · {_duration_label(w)}",
            "well_id":   w["id"],
        }
        for w in dashboard_repo.list_confirmed_wells_by_state(
            "unpushed", limit=sample_size,
        )
    ]

    # ── Bin 3: confirmed wells with sync_state = 'synced_new_data' ──
    d.push_dailies_count = dashboard_repo.count_confirmed_wells_by_state(
        "synced_new_data"
    )
    d.push_dailies = [
        {
            "primary":   w["well_name"] or f"Well #{w['id']}",
            "secondary": f"{w['vessel_name']} · {_duration_label(w)}",
            "well_id":   w["id"],
        }
        for w in dashboard_repo.list_confirmed_wells_by_state(
            "synced_new_data", limit=sample_size,
        )
    ]

    # ── Bin 4: confirmed wells with sync_state = 'conflict' ──
    d.conflicts_count = dashboard_repo.count_confirmed_wells_by_state("conflict")
    d.conflicts = [
        {
            "primary":   w["well_name"] or f"Well #{w['id']}",
            "secondary": (
                f"{w['vessel_name']} · "
                f"{_relative_age(w.get('created_utc'))} open"
            ),
            "well_id":   w["id"],
        }
        for w in dashboard_repo.list_confirmed_wells_by_state(
            "conflict", limit=sample_size,
        )
    ]


def _confirm_secondary(w: dict) -> str:
    """Build the bin's secondary line for a pending well."""
    start = w.get("detected_start")
    end   = w.get("detected_end")
    if start and end:
        try:
            return f"{(_parse_date(end) - _parse_date(start)).days}d window"
        except (TypeError, ValueError):
            return "Pending review"
    if start and not end:
        try:
            days = (datetime.now(timezone.utc).date() - _parse_date(start)).days
            return f"{days}d so far · ongoing"
        except (TypeError, ValueError):
            return "Ongoing"
    return "Pending review"


def _duration_label(w: dict) -> str:
    """'42d', or '12d so far' (ongoing). Same convention as wells page."""
    start = w.get("detected_start")
    end   = w.get("detected_end")
    if start and end:
        try:
            return f"{(_parse_date(end) - _parse_date(start)).days}d"
        except (TypeError, ValueError):
            return "—"
    if start and not end:
        try:
            days = (datetime.now(timezone.utc).date() - _parse_date(start)).days
            return f"{days}d so far"
        except (TypeError, ValueError):
            return "ongoing"
    return "—"


# ════════════════════════════════════════════════════════════════════
# 02 · Weather exceedance
# ════════════════════════════════════════════════════════════════════

def _section_02_weather_exceedance(d: DashboardData) -> None:
    """For each active vessel, count days in the last 365 where one
    of its confirmed wells exceeded watch / severe thresholds.

    Bars scale to the WORST vessel in the fleet for each metric --
    so the worst-affected vessel reaches 100% and the rest scale
    below it."""
    cutoff = (datetime.now(timezone.utc).date()
              - timedelta(days=365)).isoformat()

    vessels = dashboard_repo.vessel_well_summary(cutoff_iso_date=cutoff)
    by_metric = {
        m: dashboard_repo.exceedance_counts_per_vessel(m, cutoff_iso_date=cutoff)
        for m in all_metrics()
    }

    rows = []
    for v in vessels:
        if v["wells_count"] == 0:
            # Vessels with no confirmed wells contribute no exceedance
            # to the chart. Hide them entirely.
            continue
        row = {
            "vessel_id":      v["id"],
            "vessel":         v["name"],
            "wells_count":    v["wells_count"],
            "merit_linked":   bool(v["merit_linked"]),
            "operating_days": v["operating_days"],
        }
        for metric in all_metrics():
            row[metric] = by_metric[metric].get(
                v["id"], {"watch": 0, "severe": 0}
            )
        rows.append(row)

    rows.sort(key=_total_exceedance_days, reverse=True)

    scale = {}
    for metric in all_metrics():
        max_v = max(
            (r[metric]["watch"] + r[metric]["severe"] for r in rows),
            default=1,
        )
        scale[metric] = max(max_v, 1)

    d.exceedance_rows = rows
    d.exceedance_scale = scale


def _total_exceedance_days(row: dict) -> int:
    return sum(
        row[m]["watch"] + row[m]["severe"]
        for m in all_metrics()
    )


# ════════════════════════════════════════════════════════════════════
# 03 · System health
# ════════════════════════════════════════════════════════════════════
#
# Each cell uses one of two rules to compute its status:
#
#   ERROR-BASED rule (for external APIs that are only called on demand):
#     - ok   if no failures recorded
#     - down if a recent call FAILED (audit_log.success=0 within window)
#     - We don't penalize lack of activity. If nobody hit Stormglass for
#       a month, that means the API itself is fine -- it just wasn't
#       called. The API failing is the only thing we can really report
#       on.
#
#   TIME-BASED rule (for things that SHOULD run on a schedule):
#     - ok   if last activity < 6h ago (within the daily-run cadence)
#     - warn if 6-24h since last activity
#     - down if > 24h or scheduler not running
#     - Used for detection job and the scheduler itself, which both
#       should fire at least daily.
#
# The split matters because in dormant test environments the
# error-based systems (Stormglass, Datalastic / position fetcher,
# Merit sync) shouldn't pulse red just because no one's pushed a
# button lately. Only the daily-scheduled jobs are time-sensitive.

def _section_03_system_health(d: DashboardData) -> None:
    systems = []

    # 1. Stormglass API — error-based.
    # Health = "did any Stormglass call fail recently?"
    s, det = _audit_error_health(
        action_prefix="stormglass",
        success_word="weather fetch",
        window_hours=72,
    )
    systems.append(_cell("stormglass", "Stormglass API", s, det))

    # 2. Position fetcher (Datalastic) — error-based.
    s, det = _audit_error_health(
        action_prefix="vessel_fetch_positions",
        success_word="position fetch",
        window_hours=72,
    )
    systems.append(_cell("position_fetcher", "Position fetcher", s, det))

    # 3. Detection job — time-based.
    # Detection should run at least once per day on the cron schedule
    # (see core/scheduler.py: 02:00 UTC daily). If the last
    # analysis_jobs row is more than a day old, something stopped it.
    last_job = dashboard_repo.latest_value("analysis_jobs", "created_utc")
    s, det = _time_based_health(last_job, "run")
    systems.append(_cell("detection_job", "Detection job", s, det))

    # 4. Merit sync — error-based, but with a special "never run"
    # message because Merit sync is fully user-triggered (no cron).
    s, det = _audit_error_health(
        action_prefix="merit_sync",
        success_word="Merit sync",
        window_hours=72,
        idle_message="No Merit syncs recorded",
    )
    systems.append(_cell("merit_sync", "Merit sync", s, det))

    # 5. Database — direct check (row count + file size). Only goes
    # 'down' if the SQLite call actually fails.
    s, det = _db_health()
    systems.append(_cell("database", "Database", s, det))

    # 6. Job scheduler — direct check on APScheduler state. Time-
    # adjacent: if the scheduler isn't running, ALL background jobs
    # are dead.
    s, det = _scheduler_health()
    systems.append(_cell("scheduler", "Job scheduler", s, det))

    # 7. Auth — sessions are delegated to Merit; static text.
    systems.append(_cell(
        "auth", "Auth · sessions",
        "ok", "Sessions delegated to Merit",
    ))

    # 8. AIS — live-monitored vessels with recent sync. This IS
    # time-based (24h staleness matters because we want fresh
    # positions for any live rig). Uses the vessel_sync_status
    # table on post-m008 DBs, falls back to vessels.last_sync_utc
    # otherwise.
    s, det = _ais_health()
    systems.append(_cell("ais", "AIS · live vessels", s, det))

    d.systems = systems


def _cell(_id, label, status, detail):
    return {"id": _id, "label": label, "status": status, "detail": detail}


# ────────────────────────────────────────────────────────────────────
# Health rules
# ────────────────────────────────────────────────────────────────────

def _audit_error_health(
    action_prefix: str,
    success_word: str,
    window_hours: int = 72,
    idle_message: str | None = None,
) -> tuple[str, str]:
    """Error-based health: check audit_log for recent failures.

    - If a recent failure exists within the window → 'down', show error
    - If only successes recorded → 'ok', show last-success age
    - If nothing recorded in the window → 'ok' with an idle message
      (no news is good news for on-demand operations)

    Args:
        action_prefix:  audit_log.action LIKE '<prefix>%'. e.g.
                        "stormglass" matches stormglass_fetch_manual,
                        stormglass_fetch_auto, etc.
        success_word:   noun used in detail strings ("weather fetch")
        window_hours:   how far back to look. Default 72h: short enough
                        to detect persistent failures, long enough that
                        a single click yesterday lights it green.
        idle_message:   shown when no activity at all in the window.
                        None falls back to a generic "no recent X".
    """
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=window_hours))
    cutoff_iso = cutoff.strftime("%Y-%m-%d %H:%M:%S")

    from database import get_connection
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT timestamp_utc, success, error_message "
            "FROM audit_log "
            "WHERE action LIKE ? "
            "  AND timestamp_utc >= ? "
            "ORDER BY timestamp_utc DESC",
            (f"{action_prefix}%", cutoff_iso),
        ).fetchall()
    except Exception:
        logger.exception("audit health check failed for %s", action_prefix)
        return "warn", "Health check unavailable"
    finally:
        conn.close()

    if not rows:
        # Nothing in the window. For an error-based check this is
        # neither good nor bad — show 'ok' with a neutral message
        # so the cell doesn't pulse falsely.
        msg = idle_message or f"No recent {success_word} calls"
        return "ok", msg

    # Look at the most recent attempt. If it succeeded, we're healthy
    # even if there were failures earlier. If it failed, surface the
    # error.
    last = dict(rows[0])
    last_age = _age_minutes(last["timestamp_utc"])
    if last["success"]:
        return "ok", f"Last {success_word} {_friendly_age(last_age)} ago"

    err = (last["error_message"] or "Unknown error")[:60]
    return "down", f"Failed {_friendly_age(last_age)} ago: {err}"


def _time_based_health(
    last_utc: str | None,
    word: str,
) -> tuple[str, str]:
    """Time-based health for things that SHOULD run on a schedule.
       <  6h   → ok      "Last {word} 12m ago"
       6-24h   → warn    "Last {word} 11h ago"
       > 24h   → down    "No {word} in 2d"
       never   → warn    "No {word} on record"

    Used for jobs that ought to fire at least daily (e.g. detection
    cron job at 02:00 UTC). NOT used for on-demand operations like
    Stormglass — see _audit_error_health for those.
    """
    if not last_utc:
        return "warn", f"No {word} on record yet"
    age = _age_minutes(last_utc)
    if age is None:
        return "warn", f"Unparseable timestamp: {last_utc}"
    if age < 60 * 6:
        return "ok",   f"Last {word} {_friendly_age(age)} ago"
    if age < 60 * 24:
        return "warn", f"Last {word} {_friendly_age(age)} ago"
    return "down", f"No {word} in {_friendly_age(age)}"


def _db_health() -> tuple[str, str]:
    try:
        s = dashboard_repo.database_size_summary()
    except Exception:
        logger.exception("DB health check failed")
        return "down", "Database error"
    if s["size_mb"] is not None:
        return "ok", f"{s['size_mb']:.0f} MB · {s['rows']:,} rows"
    return "ok", f"{s['rows']:,} rows"


def _scheduler_health() -> tuple[str, str]:
    try:
        from core.scheduler import scheduler_status
        status = scheduler_status()
    except Exception:
        return "warn", "Scheduler status unavailable"
    if not status.get("running"):
        return "down", "Scheduler not running"
    jobs = status.get("jobs") or []
    next_runs = [j["next_run"] for j in jobs if j.get("next_run")]
    if not next_runs:
        return "warn", f"{len(jobs)} jobs · none scheduled"
    return "ok", f"{len(jobs)} jobs · next {_friendly_iso(min(next_runs))}"


def _ais_health() -> tuple[str, str]:
    """Check that every live-monitored vessel has had a recent sync
    attempt. Uses vessel_sync_status if available (post-m008),
    otherwise falls back to vessels.last_sync_utc (pre-m008)."""
    live = dashboard_repo.live_monitored_vessels()
    if not live:
        return "ok", "No live-monitored vessels"

    # Try the post-m008 table first.
    try:
        sync_rows = {
            r["vessel_id"]: r for r in vessel_sync_repo.get_many(
                [v["id"] for v in live]
            )
        }
    except Exception:
        sync_rows = {}

    stale = 0
    for v in live:
        s = sync_rows.get(v["id"]) or {}
        last = s.get("last_success_utc") or s.get("last_attempt_utc")
        if last is None:
            # Fall back to vessels.last_sync_utc on pre-m008 schemas.
            # If that column was already dropped, the fallback also
            # returns None and we count this vessel as stale.
            last = _legacy_vessel_last_sync(v["id"])
        age = _age_minutes(last) if last else None
        if age is None or age > 60 * 24:
            stale += 1

    total = len(live)
    if stale == 0:
        return "ok", f"{total} live vessels · all current"
    if stale == total:
        return "down", f"All {total} live vessels stale (>24h)"
    return "warn", f"{stale}/{total} live vessels stale"


def _legacy_vessel_last_sync(vessel_id: int) -> str | None:
    """Return vessels.last_sync_utc on pre-m008 databases. Returns
    None if the column has been dropped or any other failure."""
    from database import get_connection
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT last_sync_utc FROM vessels WHERE id = ?",
            (vessel_id,),
        ).fetchone()
        return row["last_sync_utc"] if row else None
    except Exception:
        return None
    finally:
        conn.close()


# ════════════════════════════════════════════════════════════════════
# Time / date helpers
# ════════════════════════════════════════════════════════════════════

def _parse_date(s: str | None):
    if not s:
        return None
    if "T" in s or " " in s:
        return datetime.fromisoformat(s.replace("Z", "")).date()
    return datetime.fromisoformat(s).date()


def _age_minutes(utc_str: str | None) -> int | None:
    if not utc_str:
        return None
    try:
        s = utc_str.replace("Z", "")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt
        return int(delta.total_seconds() / 60)
    except (ValueError, TypeError):
        return None


def _friendly_age(minutes: int) -> str:
    if minutes < 1:        return "just now"
    if minutes < 60:       return f"{minutes}m"
    if minutes < 60 * 24:  return f"{minutes // 60}h"
    return f"{minutes // (60 * 24)}d"


def _friendly_iso(iso: str) -> str:
    """'2026-05-21T02:00:00+00:00' → 'in 3h' / 'in 2d' / 'overdue'."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", ""))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        minutes = (dt - datetime.now(timezone.utc)).total_seconds() / 60
        if minutes < 0:        return "overdue"
        if minutes < 60:       return f"in {int(minutes)}m"
        if minutes < 60 * 24:  return f"in {int(minutes // 60)}h"
        return f"in {int(minutes // (60 * 24))}d"
    except (ValueError, TypeError):
        return iso[:16]


def _relative_age(utc_str: str | None) -> str:
    if not utc_str:
        return "—"
    age = _age_minutes(utc_str)
    if age is None:
        return utc_str[:10]
    return _friendly_age(age)