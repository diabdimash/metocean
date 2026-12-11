"""
core/audit_retention.py
-----------------------
Tiered audit-log retention.

The `audit_log` table records every user-triggered write. But not all
audit rows have the same long-term value. We classify each action
into one of three tiers and apply per-tier retention:

    EPHEMERAL   90 days   logins, button clicks initiated by humans
                          for UI-level operations (sync refresh,
                          re-running detection by hand). Operational
                          telemetry. No long-term forensic value.

    OPERATIONAL 730 days  configuration changes, link create/delete,
    (2 years)             ignored proposals, weather fetches, AND
                          scheduler-initiated background work
                          (daily detection cron, startup catchup).
                          Useful for "did the cron actually run on
                          April 14th last year?" and "who tweaked
                          the threshold last fall?" but not for
                          5+ years.

    PERMANENT   NEVER     pushes to Merit, well confirm/reject/edit
    (forever)             /extend/reopen. These are the data-of-record
                          actions -- "who confirmed this well", "who
                          pushed this op to Merit". They answer
                          questions that come up years later, like
                          "why does Merit have a well we don't?" or
                          "why is this confirmed-but-the-dates-are-
                          wrong?"

Operations:

  * `prune_audit_log()` is what the scheduler calls. It runs each
    finite-retention tier (EPHEMERAL, OPERATIONAL) as a separate
    indexed DELETE. PERMANENT is never touched.
  * `tier_for(action)` is exposed for tests and the inspection script.
  * Unknown actions default to PERMANENT (keep-forever). This is the
    safe direction -- adding a new audit type without updating this
    file just means it accumulates instead of being silently deleted.

Environment overrides:

    AUDIT_EPHEMERAL_RETENTION_DAYS    override the 90-day default
    AUDIT_OPERATIONAL_RETENTION_DAYS  override the 730-day default
    AUDIT_RETENTION_DISABLED=1        disable pruning entirely
                                      (everything kept forever)

Idempotent. Safe to call any time. Returns counts per tier so the
scheduler can log them.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from database.connection import db_connection

logger = logging.getLogger(__name__)


# === Tier definitions ============================================
#
# Action names must match the literal strings passed to audit_action /
# audit_repo.record in the rest of the codebase. To verify the list
# stays in sync, run:
#
#   python scripts/audit_inspect.py
#
# The inspector flags any actions in the DB that aren't in any tier
# (it lists them as UNCLASSIFIED and notes they default to PERMANENT).


# 90 days. Human-triggered button clicks and UI-level operations
# that have no value once the day is over. Logins/logouts. Manual
# refresh buttons in the UI (Merit sync refresh, manual Datalastic
# fetch, manual detection rerun from a vessel page).
#
# Notably NOT here: weather fetches (moved to OPERATIONAL since
# they cost money) and scheduler-initiated work (moved to
# OPERATIONAL for the audit trail).
EPHEMERAL_ACTIONS: frozenset[str] = frozenset({
    "login",
    "logout",
    "merit_sync_refresh",
    "vessel_fetch_positions",   # user-triggered Datalastic re-fetch
    "detection_rerun",          # user-triggered, from a vessel page
})


# 730 days (2 years). Two categories share this tier:
#
#   1. Configuration changes -- settings, links, ignored proposals.
#      "Who changed the threshold last year?"
#
#   2. Cost-incurring or background-system actions worth keeping
#      a longer trail of:
#        * stormglass_fetch_manual: each fetch hits Stormglass and
#          costs API quota; the audit trail is useful for cost
#          accounting and for "why did we burn through quota last
#          August?" investigations.
#        * detection_scheduled: the daily detection cron + startup
#          catchup, run with user_email="system@scheduler". Keeps
#          a 2-year record of "did the cron actually run on day X?"
#          and how many wells it found each day.
OPERATIONAL_ACTIONS: frozenset[str] = frozenset({
    # Configuration changes
    "settings_api_key_set",
    "settings_save",
    "vessel_add",
    "vessel_toggle_monitoring",
    "vessel_parameter_change",
    "rig_link_create",
    "rig_link_update",
    "rig_link_delete",
    "well_extension_ignore",
    "well_extension_unignore",
    # Cost-incurring + background system actions
    "stormglass_fetch_manual",  # Stormglass API spend; keep a 2y trail
    "detection_scheduled",       # cron + catchup runs
})


# NEVER pruned. Data-of-record actions that document who-changed-the-
# truth on a well, or who-pushed-what-to-Merit.
#
# Test of inclusion: "in 5 years, if Merit and MetOcean disagree about
# a well's dates, would I want to know who originally confirmed/edited
# it and who pushed it?" If yes, the action goes here.
PERMANENT_ACTIONS: frozenset[str] = frozenset({
    # Pushes INTO Merit -- other systems see these
    "merit_push_operation_create",
    "merit_push_operation_update",
    "merit_push_daily_reports",
    "merit_accept_merit_dates",
    # Changes to well-truth in our DB
    "well_confirm",
    "well_reject",
    "well_edit",
    "well_extend",
    "well_extend_start",
    "well_reopen",
})


# === Defaults (overridable via env) ==============================

_DEFAULT_EPHEMERAL_DAYS = 90
_DEFAULT_OPERATIONAL_DAYS = 730


def _env_int(key: str, default: int) -> int:
    """Read an integer env var, falling back to default with a
    warning if the value isn't parseable. Returns default if unset."""
    raw = os.environ.get(key)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning(
            "%s=%r is not an integer; using default %d",
            key, raw, default,
        )
        return default


def _disabled() -> bool:
    """True if AUDIT_RETENTION_DISABLED is set to anything truthy."""
    raw = (os.environ.get("AUDIT_RETENTION_DISABLED") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


# === Public API ==================================================


def tier_for(action: str) -> str:
    """Return the tier name for an action.

    Unknown actions return 'PERMANENT' -- the fail-safe direction.
    If you add a new audit_action() call site, add it to one of the
    sets above; until then it just accumulates.
    """
    if action in EPHEMERAL_ACTIONS:
        return "EPHEMERAL"
    if action in OPERATIONAL_ACTIONS:
        return "OPERATIONAL"
    return "PERMANENT"  # explicit + unknown both go here


@dataclass(frozen=True)
class PruneResult:
    """Outcome of one prune_audit_log() call.

    counts is keyed by tier name; values are rows deleted from that
    tier. The PERMANENT tier is always 0 (never touched).
    """
    counts: dict[str, int]
    disabled: bool
    total_deleted: int


def prune_audit_log() -> PruneResult:
    """Apply the tiered retention policy to audit_log.

    Runs one indexed DELETE per finite-retention tier. PERMANENT is
    never touched.

    Returns a PruneResult so the scheduler can log a clear summary.
    Never raises -- errors are logged and the function returns
    whatever it managed to do.
    """
    if _disabled():
        logger.info("Audit retention disabled (AUDIT_RETENTION_DISABLED).")
        return PruneResult({}, disabled=True, total_deleted=0)

    eph_days = _env_int(
        "AUDIT_EPHEMERAL_RETENTION_DAYS", _DEFAULT_EPHEMERAL_DAYS,
    )
    ops_days = _env_int(
        "AUDIT_OPERATIONAL_RETENTION_DAYS", _DEFAULT_OPERATIONAL_DAYS,
    )

    # Build the per-tier work items: (tier_name, days, action_set).
    # If a tier's retention is <= 0 we treat it as PERMANENT for
    # that run -- operator wanted to disable that specific tier
    # without disabling the others.
    work: list[tuple[str, int, frozenset[str]]] = []
    if eph_days > 0:
        work.append(("EPHEMERAL", eph_days, EPHEMERAL_ACTIONS))
    else:
        logger.info("EPHEMERAL retention <= 0 -- skipped.")
    if ops_days > 0:
        work.append(("OPERATIONAL", ops_days, OPERATIONAL_ACTIONS))
    else:
        logger.info("OPERATIONAL retention <= 0 -- skipped.")

    counts: dict[str, int] = {}
    total = 0
    now = datetime.now(timezone.utc)

    try:
        with db_connection() as conn:
            for tier_name, days, actions in work:
                if not actions:
                    counts[tier_name] = 0
                    continue
                cutoff = now - timedelta(days=days)
                cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")

                # Single DELETE per tier. Both the action filter and
                # the timestamp filter are indexed (idx_audit_action
                # and idx_audit_time), so this is fast even when the
                # table is millions of rows.
                placeholders = ",".join("?" * len(actions))
                cur = conn.execute(
                    f"DELETE FROM audit_log "
                    f"WHERE action IN ({placeholders}) "
                    f"AND timestamp_utc < ?",
                    list(actions) + [cutoff_str],
                )
                deleted = cur.rowcount
                counts[tier_name] = deleted
                total += deleted
                logger.info(
                    "Audit retention [%s]: deleted %d row(s) older "
                    "than %s (retention=%dd)",
                    tier_name, deleted, cutoff_str, days,
                )
            conn.commit()
    except Exception:
        # Don't propagate -- retention is a janitor, not a critical
        # path. Log and return whatever we got.
        logger.exception("Audit retention failed mid-prune.")

    return PruneResult(counts=counts, disabled=False, total_deleted=total)