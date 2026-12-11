"""
core/scheduler.py
-----------------
APScheduler configuration and background job definitions.

Jobs:
  sync_and_detect     — runs every 12 hours at 02:00 and 14:00 UTC.
                        For each live-monitored vessel: fetches latest
                        positions (Datalastic), runs detection on the
                        successes, then auto-fetches Stormglass weather
                        for any newly-missing days on the vessel's
                        confirmed wells (capped at 30 days per well
                        per cycle to spread quota usage).
  startup_catchup     — fires once, 5 seconds after the scheduler
                        starts. Runs the same flow as the cron for
                        any vessel whose last_attempt_utc is null or
                        older than 12 hours. Guarantees one sync per
                        12h window across app restarts.
"""

import logging
import time
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger  # kept for back-compat with code referring to it

from database import get_connection

logger    = logging.getLogger(__name__)
scheduler = BackgroundScheduler(timezone="UTC")


# ------------------------------------------------------------------ #
# Job: sync live vessels
# ------------------------------------------------------------------ #

# ------------------------------------------------------------------ #
# Shared helpers — used by both the cron job and the startup catch-up
# ------------------------------------------------------------------ #
#
# Both the daily 02:00 UTC cron and the startup catch-up do the same
# thing: sync a list of vessels, then run detection on the ones that
# synced successfully. Extracting helpers keeps the two callers thin
# and ensures any future tweak (e.g. add audit details, change delay,
# log differently) only needs to land in one place.

# Small delay between consecutive Datalastic calls so we don't burst
# the API. 1s/vessel keeps us well under any reasonable rate limit
# even with a 50-vessel fleet.
_SYNC_DELAY_SECONDS = 1.0

# Catch-up threshold — vessels whose last_attempt_utc is older than
# this (or null) are synced at startup. 12h matches the new
# every-12-hours cron cadence; anything within 12h is considered
# "we've tried recently, leave it alone."
_CATCHUP_AGE_HOURS = 12


def _sync_vessels_sequentially(vessels: list[dict], label: str) -> list[int]:
    """Sync a list of vessels one at a time, with a small delay.

    Args:
        vessels: list of dicts with keys 'id', 'imo', 'name'.
        label:   short string used in log messages ('cron sync',
                 'catch-up sync') so logs distinguish the two paths.

    Returns:
        List of vessel_ids that synced successfully — the input to
        the detection pass.

    Failures are recorded in vessel_sync_status by sync_vessel; this
    helper just logs them at WARNING level and continues.
    """
    import time
    from services.datalastic import sync_live_vessel

    if not vessels:
        return []

    successful: list[int] = []
    for i, v in enumerate(vessels):
        vid = v["id"]
        name = v["name"]
        imo = v["imo"]
        try:
            logger.info(
                "%s %d/%d: %s (id=%d)",
                label, i + 1, len(vessels), name, vid,
            )
            result = sync_live_vessel(vid, imo)
            if result.get("success"):
                successful.append(vid)
            else:
                logger.warning(
                    "%s failed for %s (id=%d): %s",
                    label, name, vid, result.get("error"),
                )
        except Exception:
            logger.exception(
                "%s raised for %s (id=%d)", label, name, vid,
            )
        # Delay before the next vessel — skip after the last one to
        # avoid wasting a second at the end.
        if i < len(vessels) - 1:
            time.sleep(_SYNC_DELAY_SECONDS)
    return successful


def _detect_on_vessels(vessel_ids: list[int], trigger_label: str) -> None:
    """Run detection on the given vessels with per-vessel params.

    Each successful detection produces a `detection_rerun` audit row
    tagged with `trigger=trigger_label` (so the vessel activity chip
    distinguishes cron from catch-up). Per-vessel parameter overrides
    are resolved via vessel_repo.get_detection_params — same path the
    manual 'Rerun detection' button uses.

    Args:
        vessel_ids:    list of vessel ids to run detection on.
        trigger_label: 'scheduled' for the daily cron, also used by
                       catch-up since the audit reader cares about
                       'cron vs manual vs post-fetch' but not about
                       'cron vs catch-up' specifically. Both paths
                       are effectively non-user-driven scheduled
                       work.
    """
    if not vessel_ids:
        return
    from services.well_detection import run_detection
    from repositories.vessel_repo import get_detection_params
    from repositories.audit_repo import record as audit_record

    for vid in vessel_ids:
        try:
            params = get_detection_params(vid)
            result = run_detection(
                vid,
                speed_threshold=params["speed_threshold"],
                radius_nm=      params["radius_nm"],
                min_days=       params["min_days"],
                gap_days=       params["gap_days"],
            )
            if not result.get("success"):
                logger.warning(
                    "Detection returned non-success for vessel %d: %s",
                    vid, result.get("error"),
                )
                continue
            # Audit the run — fire-and-forget; an audit failure must
            # not break the detection result, which is already saved.
            try:
                audit_record(
                    "detection_rerun",
                    user_email="system@scheduler",
                    target_type="vessel",
                    target_id=vid,
                    details={
                        "wells_found": result.get("wells_found", 0),
                        "trigger": trigger_label,
                        "speed_threshold": params["speed_threshold"],
                        "radius_nm":       params["radius_nm"],
                        "min_days":        params["min_days"],
                        "gap_days":        params["gap_days"],
                    },
                )
            except Exception:
                logger.exception(
                    "Audit write failed for scheduled detection on "
                    "vessel %d (detection result was saved).",
                    vid,
                )
            if result.get("wells_found", 0) > 0:
                logger.info(
                    "Detection found %d new well(s) for vessel %d.",
                    result["wells_found"], vid,
                )

            # Auto-fetch weather for this vessel's confirmed wells.
            # Best-effort: any failure here is logged but does not
            # mark the detection as failed. The detection result is
            # already saved by the time we get here.
            _autofetch_confirmed_weather(vid)
        except Exception:
            logger.exception("Detection raised for vessel %d", vid)


# ------------------------------------------------------------------ #
# Auto weather fetch (post-detection)                                 #
# ------------------------------------------------------------------ #

# Cap on how many missing days the auto-fetcher will request per well
# per cycle. Prevents a vessel with 300 days of unfetched history from
# burning the daily Stormglass quota in one cron run. Successive cycles
# (every 12h) catch up at this rate, so a 300-day gap fully backfills
# in ~5 days even from cold. 30 was chosen because:
#   - Stormglass charges per point-day; 30 stays under their daily free
#     tier (typically 50/day) for a single well call.
#   - It's enough to cover the typical "well finishes, weather gets
#     auto-fetched the next cycle" case in one shot (most wells run
#     <30 days).
_AUTOFETCH_MAX_DAYS_PER_WELL = 30

# Small delay between consecutive Stormglass calls (auto-fetch path
# only). Same rationale as _SYNC_DELAY_SECONDS but slightly shorter
# since Stormglass calls are independent per well (no shared session
# state).
_AUTOFETCH_DELAY_SECONDS = 0.5


def _autofetch_confirmed_weather(vessel_id: int) -> None:
    """Top up missing weather for this vessel's confirmed wells.

    Called after a successful detection run. The contract is:
      - Iterates only over `status='confirmed'` wells. Pending wells
        do NOT get auto-fetched here -- the user might reject them or
        edit dates, which would leave orphan metocean_data rows. By
        scoping to confirmed only, we use the same lifecycle as the
        manual fetch button: weather attaches to a date-stable well.
      - Per-well cap of _AUTOFETCH_MAX_DAYS_PER_WELL prevents
        first-run quota bursts for long-history vessels.
      - Already-fetched days are skipped inside fetch_metocean_for_well
        via _missing_dates(), so re-running this on a fully-covered
        well is a free no-op.
      - If the Stormglass API key isn't configured, silently returns.
        Live monitoring without weather is a valid setup; we just
        skip rather than crashing the sync cycle.
      - Per-well exceptions are logged and swallowed so one bad well
        doesn't block the others on the same vessel.

    Audit: each fetched well writes a 'stormglass_fetch_auto' audit
    row (separate from the user-driven 'stormglass_fetch_manual')
    so the dashboard's Stormglass-API health cell can distinguish
    automatic vs manual activity.
    """
    from database import get_setting
    if not get_setting("stormglass_api_key"):
        # No key configured -- nothing to do. Silent return rather
        # than logging at every cycle, since the user explicitly
        # chose not to set the key.
        return

    # Late import to avoid module-load-time circular dependency
    # (services.stormglass imports from elsewhere that may eventually
    # touch scheduler).
    from services.stormglass import fetch_metocean_for_well
    from repositories.audit_repo import record as audit_record

    conn = get_connection()
    well_ids = [
        r["id"] for r in conn.execute(
            "SELECT id FROM wells "
            "WHERE vessel_id = ? AND status = 'confirmed' "
            "ORDER BY COALESCE(confirmed_start, detected_start) ASC",
            (vessel_id,),
        ).fetchall()
    ]
    conn.close()

    if not well_ids:
        return

    logger.info(
        "Auto-fetch: vessel %d has %d confirmed well(s) to top up.",
        vessel_id, len(well_ids),
    )

    for wid in well_ids:
        try:
            result = fetch_metocean_for_well(
                wid, max_days=_AUTOFETCH_MAX_DAYS_PER_WELL,
            )
            # Only audit when we actually fetched something. A no-op
            # call (all dates already covered) doesn't deserve an
            # audit row; otherwise the audit log fills with noise
            # every 12h.
            if result.get("fetched", 0) > 0 or result.get("errors", 0) > 0:
                try:
                    audit_record(
                        "stormglass_fetch_auto",
                        user_email="system@scheduler",
                        target_type="well",
                        target_id=wid,
                        success=(result.get("errors", 0) == 0),
                        details={
                            "fetched":   result.get("fetched", 0),
                            "errors":    result.get("errors", 0),
                            "missing":   result.get("missing", 0),
                            "trigger":   "post_detection",
                        },
                    )
                except Exception:
                    logger.exception(
                        "Audit write failed for auto-fetch on well %d "
                        "(fetch result was saved).",
                        wid,
                    )
        except Exception:
            # One bad well shouldn't block the rest of the vessel's
            # wells. Common reasons: invalid lat/lon, Stormglass
            # 5xx, network error.
            logger.exception(
                "Auto-fetch failed for well %d on vessel %d "
                "(other wells may still succeed).",
                wid, vessel_id,
            )

        time.sleep(_AUTOFETCH_DELAY_SECONDS)


# ------------------------------------------------------------------ #
# Job: daily cron — sync + detect in one pass                        #
# ------------------------------------------------------------------ #

def job_sync_and_detect_live_vessels() -> None:
    """Daily cron job — sync all live-monitored vessels, then run
    detection on the ones that synced successfully.

    Previously this was two separate cron jobs (sync at 02:00,
    detection at 02:30). The split existed for historical reasons
    but creates two problems:
      1. The 30-minute gap is wasted time.
      2. Cron schedules don't know if the previous job finished, so
         the detection cron could (in theory) start before sync
         finished.

    Combining them into one job ensures detection ALWAYS runs
    immediately after sync, on exactly the vessels that synced
    successfully. The catch-up job uses the same pattern.
    """
    conn    = get_connection()
    vessels = [dict(r) for r in conn.execute("""
        SELECT id, imo, name
        FROM   vessels
        WHERE  active = 1 AND live_monitoring = 1
    """).fetchall()]
    conn.close()

    if not vessels:
        logger.debug("No live-monitored vessels — skipping daily run.")
        return

    logger.info(
        "Daily cron: syncing + detecting %d live vessel(s).",
        len(vessels),
    )
    synced = _sync_vessels_sequentially(vessels, "Daily sync")
    if not synced:
        logger.info("Daily cron: no successful syncs; skipping detection.")
        return
    logger.info(
        "Daily cron: running detection on %d successfully-synced vessel(s).",
        len(synced),
    )
    _detect_on_vessels(synced, trigger_label="scheduled")
    logger.info("Daily cron: complete.")


# Old job functions kept as thin wrappers for backward compatibility
# with any caller that imported them by name (the admin-page
# `trigger_sync_now` / `trigger_detection_now` helpers, plus any
# external code that might import the symbols). Both delegate to the
# new merged path or to the helper, so behaviour stays identical
# even if a caller still imports the old names.

def job_sync_live_vessels() -> None:
    """Backward-compat shim — delegates to the merged sync+detect job
    so legacy callers get the same modern behaviour (detection runs
    automatically after sync)."""
    job_sync_and_detect_live_vessels()


def job_run_well_detection() -> None:
    """Backward-compat shim — runs detection on all active vessels
    using the shared helper. Used by trigger_detection_now(None) for
    fleet-wide manual detection.
    """
    conn = get_connection()
    vessels = [dict(r) for r in conn.execute("""
        SELECT id FROM vessels WHERE active = 1
    """).fetchall()]
    conn.close()
    if not vessels:
        return
    _detect_on_vessels(
        [v["id"] for v in vessels], trigger_label="scheduled",
    )


# ------------------------------------------------------------------ #
# Job: startup catch-up                                              #
# ------------------------------------------------------------------ #


def job_startup_catchup() -> None:
    """One-shot catch-up sync, fired by start_scheduler.

    Goal: 'guarantee one sync per day' across app restarts and
    deployments. If the daily cron at 02:00 UTC was missed because
    the app was down, this picks up the slack — without piling up
    redundant calls if the cron DID run recently.

    Algorithm:
      1. SELECT live-monitored, active vessels.
      2. JOIN against vessel_sync_status to find each vessel's
         last_attempt_utc.
      3. For each vessel where last_attempt is null OR > 24h old:
            a. Run sync_live_vessel (records to vessel_sync_status).
            b. Sleep 1s.
      4. After all syncs, run detection on the vessels that
         successfully synced (so newly-arrived positions are
         detected, just like the daily cron pairs them).

    Failures are recorded in vessel_sync_status (success/failed +
    error message), so the admin page shows what happened.

    Implementation note — both the cron path and this catch-up path
    use the same `_sync_vessels_sequentially` and `_detect_on_vessels`
    helpers. The only difference is which vessels each path operates
    on (cron does all live-monitored; catch-up does the subset whose
    last_attempt_utc is null/stale).
    """
    conn = get_connection()
    rows = [dict(r) for r in conn.execute("""
        SELECT v.id, v.name, v.imo, vss.last_attempt_utc
        FROM vessels v
        LEFT JOIN vessel_sync_status vss ON vss.vessel_id = v.id
        WHERE v.active = 1 AND v.live_monitoring = 1
        ORDER BY v.id
    """).fetchall()]
    conn.close()

    if not rows:
        logger.info("Startup catch-up: no live-monitored vessels.")
        return

    # Decide which vessels are due. last_attempt_utc is in ISO 8601
    # format (with or without tz suffix); we tolerate both.
    cutoff = datetime.now(timezone.utc) - timedelta(hours=_CATCHUP_AGE_HOURS)
    due: list[dict] = []
    for r in rows:
        last = r["last_attempt_utc"]
        if not last:
            due.append(r)
            continue
        try:
            dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                # Tz-naive — assume UTC (which is what record_attempt
                # writes, but older rows were stored naive).
                dt = dt.replace(tzinfo=timezone.utc)
            if dt < cutoff:
                due.append(r)
        except (TypeError, ValueError):
            # Malformed timestamp — be safe, treat as due.
            due.append(r)

    if not due:
        logger.info(
            "Startup catch-up: all %d live vessel(s) synced within "
            "the last %dh; nothing to do.",
            len(rows), _CATCHUP_AGE_HOURS,
        )
        return

    logger.info(
        "Startup catch-up: %d of %d live vessel(s) are due for sync "
        "(threshold %dh). Running sequentially.",
        len(due), len(rows), _CATCHUP_AGE_HOURS,
    )
    synced = _sync_vessels_sequentially(due, "Catch-up sync")
    if not synced:
        logger.info("Startup catch-up: no successful syncs; "
                    "skipping detection.")
        return
    logger.info(
        "Startup catch-up: running detection on %d successfully-"
        "synced vessel(s).",
        len(synced),
    )
    _detect_on_vessels(synced, trigger_label="scheduled")

    logger.info("Startup catch-up: complete.")


# ------------------------------------------------------------------ #
# Job: process pending analysis jobs
# ------------------------------------------------------------------ #

def job_process_analysis_jobs() -> None:
    """
    Crash recovery only — resets jobs that got stuck in 'running' state
    for more than 1 hour (e.g. due to app restart mid-analysis).

    Normal backdate analysis runs immediately from the UI and never goes
    through this scheduler path. Pending jobs left over from older versions
    of the app are also reset here to avoid them running unexpectedly.
    """
    conn = get_connection()

    # Reset old-style pending jobs (created by old scheduler code)
    # These should never exist with new code but clean up any leftovers
    pending = conn.execute("""
        SELECT COUNT(*) FROM analysis_jobs WHERE status='pending'
    """).fetchone()[0]
    if pending:
        conn.execute("""
            UPDATE analysis_jobs SET status='complete', error_message='Auto-closed legacy pending job'
            WHERE status='pending'
        """)
        conn.commit()
        logger.info("Closed %d legacy pending job(s).", pending)

    # Reset genuinely stuck running jobs (running for > 1 hour)
    stuck = conn.execute("""
        SELECT id FROM analysis_jobs
        WHERE status='running'
        AND created_utc < datetime('now', '-1 hour')
    """).fetchall()
    conn.close()

    for job in stuck:
        logger.warning("Resetting stuck analysis job id=%d.", job["id"])
        conn = get_connection()
        conn.execute(
            "UPDATE analysis_jobs SET status='failed', error_message='Reset after crash' WHERE id=?",
            (job["id"],)
        )
        conn.commit()
        conn.close()


def _update_job_status(
    job_id:      int,
    status:      str,
    wells_found: int  = None,
    error:       str  = None,
) -> None:
    conn = get_connection()
    conn.execute("""
        UPDATE analysis_jobs
        SET    status        = ?,
               wells_found   = COALESCE(?, wells_found),
               error_message = ?,
               completed_utc = CASE WHEN ? IN ('complete', 'failed') THEN datetime('now') ELSE completed_utc END
        WHERE  id = ?
    """, (status, wells_found, error, status, job_id))
    conn.commit()
    conn.close()


# ------------------------------------------------------------------ #
# Scheduler lifecycle
# ------------------------------------------------------------------ #

def start_scheduler() -> None:
    """Register jobs and start the background scheduler.

    Schedule design:

      * **Daily cron at 02:00 UTC** — runs the combined
        sync+detection job. Sync fires first, then detection runs on
        the vessels that synced successfully. 02:00 UTC was picked
        because it's overnight in most active timezones, when API
        load is low. CronTrigger (not IntervalTrigger) so the
        schedule doesn't reset on every app restart.

      * **Startup catch-up** — registered as a DateTrigger job that
        fires once, 5 seconds after the scheduler starts. The
        function scans live-monitored vessels and runs sync +
        detection for any whose last_attempt_utc is null OR > 24h
        old. This is the safety net that 'guarantees one sync per
        day' across deployments / crashes / restarts.

    Both paths call the same helpers: sync sequentially with a 1s
    gap between vessels, then run detection immediately on the
    successes. No 30-minute gap, no separate cron job — detection
    starts as soon as the syncs are done.
    """
    if scheduler.running:
        return

    # Cron every 12 hours: 02:00 UTC and 14:00 UTC.
    # CronTrigger with hour="2,14" fires at minute 0 of both hours
    # (UTC). The two slots are chosen to be 12h apart and at off-peak
    # times in most active oilfield timezones. Sync + detection +
    # auto-fetch all run in this single pass.
    scheduler.add_job(
        func     = job_sync_and_detect_live_vessels,
        trigger  = CronTrigger(hour="2,14", minute=0, timezone="UTC"),
        id       = "sync_and_detect",
        name     = "Sync + detection (live vessels, every 12h)",
        replace_existing = True,
    )

    # Startup catch-up — fires once, 5 seconds after scheduler start.
    # We use a DateTrigger (one-shot) rather than calling the function
    # inline so it runs on the scheduler's worker thread without
    # blocking app startup. The 5-second delay gives the rest of the
    # app a moment to finish initialising (DB connections, etc.)
    # before catch-up starts hitting Datalastic.
    catchup_at = datetime.now(timezone.utc) + timedelta(seconds=5)
    scheduler.add_job(
        func     = job_startup_catchup,
        trigger  = DateTrigger(run_date=catchup_at),
        id       = "startup_catchup",
        name     = "Startup catch-up sync",
        replace_existing = True,
    )

    scheduler.start()

    # Crash-recovery janitor — run ONCE at startup (not on an
    # interval). It cleans up `analysis_jobs` rows left in
    # 'pending'/'running' state from a previous crash; with the
    # legacy `run_backdate` path dead, no new code path produces
    # those states, so periodic cleanup is dead weight. We still
    # run it once at startup as defence against:
    #   (a) the DB carrying stale rows from older app versions
    #   (b) future re-introduction of `run_backdate` that crashes
    # If `run_backdate` is ever brought back as a live path, this
    # should switch back to an interval (e.g. every 30 min).
    try:
        job_process_analysis_jobs()
    except Exception:
        logger.exception("Startup janitor failed; ignoring.")

    logger.info("Scheduler started — %d job(s) registered.", len(scheduler.get_jobs()))


def stop_scheduler() -> None:
    """Gracefully shut down the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped.")


# ────────────────────────────────────────────────────────────────────
# Admin-page helpers — read-only introspection + manual triggers.
# ────────────────────────────────────────────────────────────────────
#
# These functions exist so the admin page can show what the scheduler
# is doing without poking at the global `scheduler` directly. Read
# helpers return plain dicts so the page is decoupled from APScheduler
# internals; the page never imports APScheduler.

def scheduler_status() -> dict:
    """Return a snapshot of scheduler state for the admin page.

    {
      "running": bool,
      "timezone": str,
      "jobs": [
        {"id": str, "name": str, "next_run": str|None,
         "trigger": str},
        ...
      ],
    }

    `next_run` is an ISO 8601 string in the scheduler's timezone
    (UTC by config), or None if the job has no next scheduled run.
    """
    return {
        "running":  bool(scheduler.running),
        "timezone": str(scheduler.timezone),
        "jobs": [
            {
                "id":       job.id,
                "name":     job.name,
                "next_run": (
                    job.next_run_time.isoformat()
                    if job.next_run_time else None
                ),
                "trigger":  str(job.trigger),
            }
            for job in scheduler.get_jobs()
        ],
    }


def trigger_sync_now(vessel_id: int | None = None) -> dict:
    """Manually fire a sync.

    If vessel_id is None: runs the same job as the daily auto-sync
    (every live-monitored vessel). If vessel_id is given: syncs just
    that one vessel.

    Returns a small summary the admin page can display:
      {"success": bool, "synced": int, "failed": int,
       "error"?: str}

    Runs synchronously in the calling thread — the admin page will
    show a spinner while waiting. For one vessel this is a few
    seconds; for the full fleet it's roughly 5s × N vessels in the
    worst case.
    """
    from services.datalastic import sync_live_vessel
    from repositories.vessel_repo import get_imo

    if vessel_id is not None:
        try:
            imo = get_imo(vessel_id)
            result = sync_live_vessel(vessel_id, imo)
            if result.get("success"):
                return {"success": True, "synced": 1, "failed": 0}
            return {
                "success": False, "synced": 0, "failed": 1,
                "error": result.get("error", "Unknown failure"),
            }
        except Exception as e:
            logger.exception(
                "Manual sync failed for vessel_id=%d", vessel_id,
            )
            return {
                "success": False, "synced": 0, "failed": 1,
                "error": str(e),
            }

    # Fleet-wide path. Same SQL filter as the scheduled job.
    conn = get_connection()
    vessels = conn.execute("""
        SELECT id, name, imo
        FROM vessels
        WHERE active = 1 AND live_monitoring = 1
    """).fetchall()
    conn.close()

    synced = failed = 0
    for v in vessels:
        try:
            r = sync_live_vessel(v["id"], v["imo"])
            if r.get("success"):
                synced += 1
            else:
                failed += 1
        except Exception:
            logger.exception(
                "Manual fleet-sync: failed for vessel %s (id=%d)",
                v["name"], v["id"],
            )
            failed += 1
    return {
        "success": failed == 0,
        "synced": synced,
        "failed": failed,
    }


def trigger_detection_now(vessel_id: int | None = None) -> dict:
    """Manually fire the detection job — same code path as the daily
    scheduled detection. Honours per-vessel param overrides.

    If vessel_id is given, runs detection on that vessel only;
    otherwise on all active vessels (mirrors the scheduled job).

    Returns {"success": bool, "detected": int, "failed": int}.
    """
    from services.well_detection import run_detection
    from repositories.vessel_repo import get_detection_params

    if vessel_id is not None:
        try:
            params = get_detection_params(vessel_id)
            r = run_detection(
                vessel_id,
                speed_threshold=params["speed_threshold"],
                radius_nm=      params["radius_nm"],
                min_days=       params["min_days"],
                gap_days=       params["gap_days"],
            )
            return {
                "success": bool(r.get("success")),
                "detected": int(r.get("wells_found", 0)),
                "failed": 0 if r.get("success") else 1,
            }
        except Exception as e:
            logger.exception(
                "Manual detection failed for vessel_id=%d", vessel_id,
            )
            return {"success": False, "detected": 0, "failed": 1,
                    "error": str(e)}

    # Whole-fleet path — defer to the existing job function so the
    # behaviour matches the scheduled run exactly (audit + all).
    try:
        job_run_well_detection()
        return {"success": True, "detected": 0, "failed": 0}
    except Exception as e:
        logger.exception("Manual fleet-detection failed")
        return {"success": False, "detected": 0, "failed": 1,
                "error": str(e)}