"""
services/merit_sync.py
----------------------
Per-vessel Merit sync comparison engine.

One public function: `refresh_sync_for_vessel(vessel_id, cookies)`.

What it does:
    1. Load the vessel's rig_link (error if unlinked)
    2. Fetch Merit's operations for the linked rig
    3. For each MetOcean well on the vessel, classify it into:
           unpushed           — Merit has no matching operation
           synced_current     — exact date match, MetOcean has no new data
           synced_new_data    — exact date match, MetOcean has days Merit doesn't
           conflict           — a near-match exists but dates don't line up
                                (ongoing Merit op matching a closed MetOcean well
                                also counts — Merit hasn't been updated)
    4. For each Merit operation not matched, flag as "Merit-only" (informational)
    5. Cache all results in the DB (wells.merit_* columns + rig_links.last_sync_*)
    6. Return a SyncSummary dataclass the UI can render directly

Matching rules (per user decisions):
    - Strict: start_date AND end_date must match byte-for-byte (YYYY-MM-DD)
    - Merit has no ongoing MetOcean wells (confirmed wells always have an
      end date) — any Merit op with unlatchDate=null on the linked rig is
      always "Merit-only"
    - An exact match + MetOcean has daily weather dates Merit doesn't =
      "synced_new_data"

What this module does NOT do:
    - Push anything to Merit (see services/merit_push.py)
    - Modify well date ranges (user adjusts via existing well-edit dialog)
    - Resolve conflicts automatically (the user resolves them in the UI)
    - Schedule itself (always user-initiated via the refresh button)

All Merit calls go through a fresh MeritClient built from the user's
session cookies. The caller (UI layer) provides the cookies — this
module never touches app.storage.user directly.
"""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from database import get_connection
from repositories import rig_link_repo
from repositories import merit_daily_repo
from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritClient,
    MeritUnavailable,
    Operation,
)

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Sync state constants
# ──────────────────────────────────────────────────────────────────

STATE_UNPUSHED       = "unpushed"
STATE_SYNCED_CURRENT = "synced_current"
STATE_SYNCED_NEW     = "synced_new_data"
STATE_CONFLICT       = "conflict"

ALL_STATES = (
    STATE_UNPUSHED, STATE_SYNCED_CURRENT, STATE_SYNCED_NEW, STATE_CONFLICT,
)


# ──────────────────────────────────────────────────────────────────
# Return dataclasses — the UI renders these directly
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class WellSyncRow:
    """One MetOcean well + its classification result."""
    well_id: int
    well_name: str | None
    start_date: str          # YYYY-MM-DD (confirmed_start)
    end_date: str            # YYYY-MM-DD (confirmed_end)
    sync_state: str          # one of STATE_*
    merit_operation_id: str | None   # UUID if matched
    # For conflict display: the Merit op we considered but rejected
    conflict_merit_op_id: str | None = None
    conflict_merit_start: str | None = None
    conflict_merit_end:   str | None = None
    conflict_merit_well_name: str | None = None
    # For synced_new_data: how many MetOcean dates Merit doesn't have
    new_data_day_count: int = 0
    # Merit's well name on the matched operation. Used to surface
    # name-mismatches on synced rows. None when not matched (unpushed
    # / conflict, or matched but Merit-side has no name set).
    merit_well_name: str | None = None


@dataclass(frozen=True)
class MeritOnlyRow:
    """A Merit operation on the linked rig with no MetOcean well matching it."""
    merit_operation_id: str
    well_name: str
    start_date: str          # YYYY-MM-DD
    end_date: str | None     # YYYY-MM-DD, or None for ongoing


@dataclass
class SyncSummary:
    """Everything the UI needs to render the comparison for one vessel."""
    vessel_id: int
    merit_rig_id: str
    merit_rig_name: str
    checked_at_utc: str
    metocean_wells: list[WellSyncRow] = field(default_factory=list)
    merit_only:     list[MeritOnlyRow] = field(default_factory=list)
    merit_total_operations: int = 0
    # Per-state counts, computed for convenience
    counts: dict[str, int] = field(default_factory=dict)


# ──────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────

def refresh_sync_for_vessel(
    vessel_id: int,
    merit_cookies: dict[str, str],
) -> SyncSummary:
    """Run a fresh sync comparison for one linked vessel.

    Caller must be on a linked vessel. If the vessel has no rig_link,
    raises ValueError (UI shouldn't offer the refresh button in that case).

    On success, writes the classification back to the wells + rig_links
    tables, then returns a SyncSummary the UI can render.

    Raises
    ------
    ValueError
        Vessel is not linked to a Merit rig.
    MeritAuthError
        Merit session expired.
    MeritUnavailable
        Merit is unreachable / 5xx.
    MeritBadResponse
        Merit returned unexpected shape.
    """
    link = rig_link_repo.find_by_vessel_id(vessel_id)
    if link is None:
        raise ValueError(
            f"Vessel {vessel_id} is not linked to a Merit rig"
        )

    client = MeritClient(merit_cookies)

    # ── Fetch Merit operations for this rig ─────────────────────
    merit_ops: list[Operation] = client.list_operations(link.merit_rig_id)
    logger.info(
        "Merit sync: vessel=%d rig=%s — %d operations",
        vessel_id, link.merit_rig_name, len(merit_ops),
    )

    # Short-circuit: if Merit has nothing, everything is unpushed.
    # (We still update the cache so the UI shows the empty-merit state.)
    if not merit_ops:
        return _commit_empty_merit(vessel_id, link)

    # ── Fetch MetOcean wells for this vessel ────────────────────
    conn = get_connection()
    try:
        mo_wells = conn.execute(
            "SELECT id, well_name, confirmed_start, confirmed_end, is_ongoing "
            "FROM wells "
            "WHERE vessel_id = ? AND status = 'confirmed' "
            "ORDER BY confirmed_start ASC",
            (int(vessel_id),),
        ).fetchall()
    finally:
        conn.close()

    # ── Classify each MetOcean well ─────────────────────────────
    # Build TWO indexes of Merit ops:
    #   merit_by_dates    — (start, end) tuple → op, for closed↔closed matches
    #   merit_by_start    — start_date → op, ONLY for ongoing Merit ops, for
    #                       ongoing↔ongoing matching by start date alone
    # An ongoing MetOcean well must match an ongoing Merit op (unlatchDate=null)
    # by start date — that's the only way the two semantics can agree.
    merit_by_dates: dict[tuple[str, str], Operation] = {}
    merit_by_start_ongoing: dict[str, Operation] = {}
    for op in merit_ops:
        start = _date_str(op.latch_date)
        end = _date_str(op.unlatch_date)
        if start is None:
            continue  # malformed Merit op
        if end is None:
            # Ongoing Merit op — index by start for ongoing-well matching
            merit_by_start_ongoing.setdefault(start, op)
            continue
        # Closed Merit op — index by (start, end) for closed-well matching
        merit_by_dates.setdefault((start, end), op)

    # Classify
    well_rows: list[WellSyncRow] = []

    for w in mo_wells:
        classification = _classify_well(
            well_row=w,
            merit_by_dates=merit_by_dates,
            merit_by_start_ongoing=merit_by_start_ongoing,
            merit_ops=merit_ops,
            client=client,
        )
        well_rows.append(classification)

    # ── Build Merit-only list ───────────────────────────────────
    #
    # A Merit op is "Merit-only" if no MetOcean well either matches it
    # (synced) or flags it as a conflict partner. Conflict partners are
    # already displayed on the well card, so listing them again under
    # Merit-only would double-count the same operation.
    merit_only: list[MeritOnlyRow] = []
    mentioned_merit_op_ids: set[str] = set()
    for wr in well_rows:
        if wr.merit_operation_id:
            mentioned_merit_op_ids.add(wr.merit_operation_id)
        if wr.conflict_merit_op_id:
            mentioned_merit_op_ids.add(wr.conflict_merit_op_id)

    for op in merit_ops:
        if op.id in mentioned_merit_op_ids:
            continue
        merit_only.append(MeritOnlyRow(
            merit_operation_id=op.id,
            well_name=op.well_name or "(unnamed)",
            start_date=_date_str(op.latch_date) or "",
            end_date=_date_str(op.unlatch_date),
        ))

    # ── Cache results ───────────────────────────────────────────
    now_iso = _now_iso()
    _write_cache(vessel_id, link, well_rows, len(merit_ops), now_iso)

    # ── Summary counts ──────────────────────────────────────────
    counts = {s: 0 for s in ALL_STATES}
    for r in well_rows:
        counts[r.sync_state] = counts.get(r.sync_state, 0) + 1

    return SyncSummary(
        vessel_id=vessel_id,
        merit_rig_id=link.merit_rig_id,
        merit_rig_name=link.merit_rig_name,
        checked_at_utc=now_iso,
        metocean_wells=well_rows,
        merit_only=merit_only,
        merit_total_operations=len(merit_ops),
        counts=counts,
    )


def load_cached_sync(vessel_id: int) -> SyncSummary | None:
    """Load the last-computed sync state for a vessel, without any network call.

    Returns None if the vessel has never been synced (rig_link.last_sync_check_at
    is NULL) or if the vessel isn't linked.

    This is what the page shows between refresh clicks.
    """
    link = rig_link_repo.find_by_vessel_id(vessel_id)
    if link is None:
        return None

    # last_sync_check_at is set by the first refresh; if it's NULL we haven't
    # run a sync yet and have nothing to show.
    checked_at = _get_last_check_timestamp(vessel_id)
    if not checked_at:
        return None

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, well_name, confirmed_start, confirmed_end, "
            "       merit_operation_id, merit_sync_state, "
            "       merit_last_synced_at, merit_well_name, "
            "       merit_conflict_op_id, merit_conflict_start, "
            "       merit_conflict_end, merit_conflict_well_name "
            "FROM wells "
            "WHERE vessel_id = ? AND status = 'confirmed' "
            "ORDER BY confirmed_start ASC",
            (int(vessel_id),),
        ).fetchall()
        op_count_row = conn.execute(
            "SELECT last_sync_merit_op_count FROM rig_links "
            "WHERE metocean_vessel_id = ?",
            (int(vessel_id),),
        ).fetchone()
    finally:
        conn.close()

    merit_total = int(op_count_row["last_sync_merit_op_count"] or 0) if op_count_row else 0

    well_rows: list[WellSyncRow] = []
    counts: dict[str, int] = {s: 0 for s in ALL_STATES}
    for r in rows:
        state = r["merit_sync_state"] or STATE_UNPUSHED
        well_rows.append(WellSyncRow(
            well_id=int(r["id"]),
            well_name=r["well_name"],
            start_date=str(r["confirmed_start"] or ""),
            end_date=str(r["confirmed_end"] or ""),
            sync_state=state,
            merit_operation_id=r["merit_operation_id"],
            merit_well_name=r["merit_well_name"],
            conflict_merit_op_id=r["merit_conflict_op_id"],
            conflict_merit_start=r["merit_conflict_start"],
            conflict_merit_end=r["merit_conflict_end"],
            conflict_merit_well_name=r["merit_conflict_well_name"],
        ))
        counts[state] = counts.get(state, 0) + 1

    # We don't cache the Merit-only list in the DB (it could be large, and
    # it's not per-well). Returning [] here — the UI should show cached
    # state as a stale snapshot and prompt refresh for the full picture.
    return SyncSummary(
        vessel_id=vessel_id,
        merit_rig_id=link.merit_rig_id,
        merit_rig_name=link.merit_rig_name,
        checked_at_utc=checked_at,
        metocean_wells=well_rows,
        merit_only=[],
        merit_total_operations=merit_total,
        counts=counts,
    )


# ──────────────────────────────────────────────────────────────────
# Classification
# ──────────────────────────────────────────────────────────────────

def _classify_well(
    *,
    well_row,
    merit_by_dates: dict[tuple[str, str], Operation],
    merit_by_start_ongoing: dict[str, Operation],
    merit_ops: list[Operation],
    client: MeritClient,
) -> WellSyncRow:
    """Run the match algorithm for one MetOcean well.

    Five outcomes:
      synced_current  — exact match, no new MetOcean weather days
      synced_new_data — exact match, MetOcean has days Merit doesn't
      conflict        — Merit has a near-match (dates differ, OR
                        ongoing/closed semantics mismatch)
      unpushed        — no Merit operation found within 60 days
                        of the well's dates

    Ongoing semantics:
      * MetOcean ongoing + Merit ongoing with same start → synced
      * MetOcean ongoing + Merit closed (or vice versa) → conflict if
        dates are nearby, otherwise unpushed
    """
    wid = int(well_row["id"])
    wname = well_row["well_name"]
    w_start = str(well_row["confirmed_start"] or "")
    w_end = str(well_row["confirmed_end"] or "")
    w_ongoing = bool(well_row["is_ongoing"]) if "is_ongoing" in well_row.keys() else False

    # ── Exact-match branch ──
    # Two cases: ongoing↔ongoing (match by start) or closed↔closed
    # (match by full date pair).
    exact: Operation | None = None
    if w_ongoing:
        # An ongoing MetOcean well matches an ongoing Merit op by start date
        exact = merit_by_start_ongoing.get(w_start)
    else:
        if w_end:
            exact = merit_by_dates.get((w_start, w_end))

    if exact is not None:
        # Synced. For ongoing wells, count missing days against today.
        # For closed wells, count against the well's end.
        effective_end = (
            datetime.utcnow().strftime("%Y-%m-%d") if w_ongoing else w_end
        )
        new_day_count = _count_new_days(
            well_id=wid,
            w_start=w_start,
            w_end=effective_end,
            merit_op_id=exact.id,
            client=client,
        )
        state = (
            STATE_SYNCED_NEW if new_day_count > 0
            else STATE_SYNCED_CURRENT
        )
        return WellSyncRow(
            well_id=wid,
            well_name=wname,
            start_date=w_start,
            end_date=w_end,
            sync_state=state,
            merit_operation_id=exact.id,
            new_data_day_count=new_day_count,
            merit_well_name=exact.well_name or None,
        )

    # ── No exact match → near-match search for conflict ──
    # Pick the closest Merit op by total date difference.
    # Ongoing/closed semantics MISMATCH between MetOcean and Merit is
    # itself a conflict signal — we don't need a date diff to flag it
    # if a near-match exists.
    best_op: Operation | None = None
    best_diff = None
    today_str = datetime.utcnow().strftime("%Y-%m-%d")
    for op in merit_ops:
        op_start = _date_str(op.latch_date)
        op_end = _date_str(op.unlatch_date)
        if op_start is None:
            continue
        # Compute a diff appropriate to whether ends are present.
        # For ongoing-on-either-side, use today as a proxy for the open end.
        my_end_for_diff = w_end if not w_ongoing and w_end else today_str
        op_end_for_diff = op_end if op_end else today_str
        diff = _date_diff(w_start, op_start)
        if diff is None:
            continue
        end_diff = _date_diff(my_end_for_diff, op_end_for_diff)
        if end_diff is not None:
            diff += end_diff
        if best_diff is None or diff < best_diff:
            best_diff = diff
            best_op = op

    # If there's no operation on this rig within 60 days of the well,
    # don't call it a conflict — it's just unpushed. This prevents false
    # "conflicts" against ancient Merit ops on the same rig.
    CONFLICT_WINDOW_DAYS = 60
    if best_op is None or best_diff is None or best_diff > CONFLICT_WINDOW_DAYS:
        # Unpushed — no Merit operation within range. If we
        # previously cached Merit dailies for this well (because it
        # used to be synced), those rows are now stale: the op got
        # deleted or moved out of range. Clear them so the UI
        # doesn't keep showing yesterday's Merit data on a well
        # that no longer has a Merit-side counterpart.
        #
        # Wrapped in try/except — a cache clear failure is not a
        # reason to fail the sync state classification.
        try:
            merit_daily_repo.clear_for_well(wid)
        except Exception:
            logger.exception(
                "Failed to clear stale Merit cache for unpushed "
                "well_id=%d — UI may show stale Merit data until "
                "next successful sync",
                wid,
            )
        return WellSyncRow(
            well_id=wid,
            well_name=wname,
            start_date=w_start,
            end_date=w_end,
            sync_state=STATE_UNPUSHED,
            merit_operation_id=None,
        )

    # Conflict — Merit has a near-match op but dates/semantics
    # differ. Cache the candidate op's dailies so the wells-page UI
    # can show Merit's view of this well even while it's unresolved.
    # This is an EXTRA Merit call beyond the synced-wells path (we
    # didn't fetch dailies in the original conflict branch), but
    # it's bounded — only fires for actual conflict wells.
    try:
        conflict_reports = client.get_daily_reports(best_op.id, days=365)
        _cache_merit_dailies(
            well_id=wid,
            merit_op_id=best_op.id,
            merit_reports=conflict_reports,
        )
    except Exception:
        logger.exception(
            "Failed to fetch/cache Merit dailies for conflict well_id=%d "
            "op=%s — sync state still computed normally",
            wid, best_op.id,
        )

    return WellSyncRow(
        well_id=wid,
        well_name=wname,
        start_date=w_start,
        end_date=w_end,
        sync_state=STATE_CONFLICT,
        merit_operation_id=None,
        conflict_merit_op_id=best_op.id,
        conflict_merit_start=_date_str(best_op.latch_date),
        conflict_merit_end=_date_str(best_op.unlatch_date),
        conflict_merit_well_name=best_op.well_name or None,
    )


def _count_new_days(
    *,
    well_id: int,
    w_start: str,
    w_end: str,
    merit_op_id: str,
    client: MeritClient,
) -> int:
    """Count days in the well's date range that don't exist in Merit's
    daily reports for the matched operation.

    PRE-1B BEHAVIOUR — was data-driven: it counted dates where MetOcean
    had stored weather rows that Merit didn't. With the new "fetch
    weather only at push time" model, MetOcean's metocean_data is
    usually empty until push, so the data-driven count would always
    return 0 and synced_new_data would never appear.

    NEW BEHAVIOUR — range-driven: count days in [w_start, w_end] that
    Merit doesn't have a daily report for. This represents "days the
    user could push weather for." It correctly reflects the work
    remaining whether or not weather has been locally fetched.

    For ongoing wells, w_end is "today" (caller's responsibility) so
    the count grows daily until pushed.

    Returns 0 if anything goes wrong fetching Merit's daily reports
    — we'd rather under-report than spuriously flag work.
    """
    # Build the well's expected date range
    try:
        start_dt = datetime.strptime(w_start, "%Y-%m-%d").date()
        end_dt = datetime.strptime(w_end, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return 0
    if end_dt < start_dt:
        return 0

    n_days = (end_dt - start_dt).days + 1
    # Clamp for the Merit fetch — Merit's `days` param caps reasonable.
    fetch_days = max(1, min(n_days, 365))

    try:
        merit_reports = client.get_daily_reports(merit_op_id, days=fetch_days)
    except Exception:
        logger.exception(
            "Failed to fetch Merit daily reports for op=%s (well_id=%d)",
            merit_op_id, well_id,
        )
        return 0

    # Cache the response. Side effect of the call we're already
    # making. Failure here doesn't change the count we return —
    # the cache is a UI nicety; the sync state classification is
    # the actual job of this function.
    try:
        _cache_merit_dailies(
            well_id=well_id,
            merit_op_id=merit_op_id,
            merit_reports=merit_reports,
        )
    except Exception:
        logger.exception(
            "Failed to write Merit daily cache for well_id=%d", well_id,
        )

    merit_dates = set()
    for dr in merit_reports:
        d = _date_str(dr.date)
        if d:
            merit_dates.add(d)

    # Count days in [start, end] that Merit doesn't have
    from datetime import timedelta
    missing = 0
    cur = start_dt
    while cur <= end_dt:
        if cur.strftime("%Y-%m-%d") not in merit_dates:
            missing += 1
        cur += timedelta(days=1)
    return missing


def _cache_merit_dailies(
    *,
    well_id: int,
    merit_op_id: str,
    merit_reports: list,
) -> None:
    """Persist Merit's daily reports for one well to the local cache.

    Reshapes Merit's `DailyReport` objects into the row dicts that
    repositories/merit_daily_repo.replace_for_well expects. Only the
    4 weather fields are kept — drilling fields (riser_angle,
    overpull, mud_weight, etc.) are out of scope per the comparison
    use case (we never write them so the side-by-side wouldn't be
    symmetric).

    Replace-all semantics: every call wipes the well's previous
    cache and writes the fresh set. If `merit_reports` is empty the
    cache for that well is cleared.

    Callers wrap this in try/except — cache write failures must not
    cascade into sync-state miscomputation. The cache is a UI
    nicety, not a correctness primitive.
    """
    rows = []
    for dr in merit_reports:
        d_str = _date_str(dr.date)
        if not d_str:
            continue
        rows.append({
            "merit_daily_id":      getattr(dr, "id", None),
            "data_date":           d_str,
            "max_surface_current": getattr(dr, "max_surface_current", None),
            "max_wave_height":     getattr(dr, "max_wave_height", None),
            "wave_period":         getattr(dr, "wave_period", None),
            "current_duration":    getattr(dr, "current_duration", None),
        })
    merit_daily_repo.replace_for_well(
        well_id=well_id,
        merit_op_id=merit_op_id,
        rows=rows,
    )


# ──────────────────────────────────────────────────────────────────
# Cache writes
# ──────────────────────────────────────────────────────────────────

def _commit_empty_merit(vessel_id: int, link) -> SyncSummary:
    """Record an empty-Merit result: all wells become 'unpushed'.

    Also clears the Merit daily-report cache for every well on this
    vessel. Without the cache clear, the UI would keep showing
    yesterday's Merit data on wells whose Merit ops have all been
    deleted — exactly the case `_commit_empty_merit` handles.
    """
    now = _now_iso()
    conn = get_connection()
    try:
        # Mark every confirmed well for this vessel as unpushed.
        conn.execute(
            "UPDATE wells SET "
            "  merit_operation_id = NULL, "
            "  merit_sync_state = ?, "
            "  merit_last_synced_at = ? "
            "WHERE vessel_id = ? AND status = 'confirmed'",
            (STATE_UNPUSHED, now, int(vessel_id)),
        )
        conn.execute(
            "UPDATE rig_links SET "
            "  last_sync_check_at = ?, "
            "  last_sync_merit_op_count = 0 "
            "WHERE metocean_vessel_id = ?",
            (now, int(vessel_id)),
        )
        # Clear cached Merit dailies for every well on this vessel.
        # Subquery joins via the vessel_id since merit_daily_reports
        # has well_id only. Single DELETE — atomic with the
        # UPDATE above thanks to the implicit transaction.
        conn.execute(
            "DELETE FROM merit_daily_reports "
            "WHERE well_id IN ("
            "  SELECT id FROM wells "
            "  WHERE vessel_id = ? AND status = 'confirmed'"
            ")",
            (int(vessel_id),),
        )
        conn.commit()

        # Read back for the summary
        rows = conn.execute(
            "SELECT id, well_name, confirmed_start, confirmed_end "
            "FROM wells WHERE vessel_id = ? AND status = 'confirmed' "
            "ORDER BY confirmed_start ASC",
            (int(vessel_id),),
        ).fetchall()
    finally:
        conn.close()

    well_rows = [
        WellSyncRow(
            well_id=int(r["id"]),
            well_name=r["well_name"],
            start_date=str(r["confirmed_start"] or ""),
            end_date=str(r["confirmed_end"] or ""),
            sync_state=STATE_UNPUSHED,
            merit_operation_id=None,
        )
        for r in rows
    ]
    return SyncSummary(
        vessel_id=vessel_id,
        merit_rig_id=link.merit_rig_id,
        merit_rig_name=link.merit_rig_name,
        checked_at_utc=now,
        metocean_wells=well_rows,
        merit_only=[],
        merit_total_operations=0,
        counts={STATE_UNPUSHED: len(well_rows),
                STATE_SYNCED_CURRENT: 0,
                STATE_SYNCED_NEW: 0,
                STATE_CONFLICT: 0},
    )


def _write_cache(
    vessel_id: int,
    link,
    well_rows: list[WellSyncRow],
    merit_op_count: int,
    now_iso: str,
) -> None:
    """Persist classifications to wells + rig_links."""
    conn = get_connection()
    try:
        for wr in well_rows:
            # On non-conflict states, clear the conflict-related
            # fields so a previously-conflicting well that drifts
            # to synced/unpushed doesn't keep stale Merit IDs.
            is_conflict = (wr.sync_state == STATE_CONFLICT)
            conn.execute(
                "UPDATE wells SET "
                "  merit_operation_id = ?, "
                "  merit_sync_state = ?, "
                "  merit_last_synced_at = ?, "
                "  merit_well_name = ?, "
                "  merit_conflict_op_id = ?, "
                "  merit_conflict_start = ?, "
                "  merit_conflict_end = ?, "
                "  merit_conflict_well_name = ? "
                "WHERE id = ?",
                (
                    wr.merit_operation_id,
                    wr.sync_state,
                    now_iso,
                    # Persist Merit's well name on match; clear it on
                    # non-match states so a previously-synced well
                    # that drifts to conflict/unpushed doesn't keep
                    # a stale Merit name lying around.
                    wr.merit_well_name if wr.sync_state in (
                        STATE_SYNCED_CURRENT, STATE_SYNCED_NEW,
                    ) else None,
                    wr.conflict_merit_op_id        if is_conflict else None,
                    wr.conflict_merit_start        if is_conflict else None,
                    wr.conflict_merit_end          if is_conflict else None,
                    wr.conflict_merit_well_name    if is_conflict else None,
                    wr.well_id,
                ),
            )
        conn.execute(
            "UPDATE rig_links SET "
            "  last_sync_check_at = ?, "
            "  last_sync_merit_op_count = ? "
            "WHERE metocean_vessel_id = ?",
            (now_iso, int(merit_op_count), int(vessel_id)),
        )
        conn.commit()
    finally:
        conn.close()


def _get_last_check_timestamp(vessel_id: int) -> str | None:
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT last_sync_check_at FROM rig_links "
            "WHERE metocean_vessel_id = ?",
            (int(vessel_id),),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    val = row["last_sync_check_at"]
    return str(val) if val else None


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _date_str(d) -> str | None:
    """Convert a datetime.date (or None) to 'YYYY-MM-DD', or None."""
    if d is None:
        return None
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    # Merit types already return date/None; this is a safety belt.
    try:
        return str(d)[:10]
    except Exception:
        return None


def _date_diff(a: str | None, b: str | None) -> int | None:
    """|days between two YYYY-MM-DD strings|, or None if either is malformed."""
    if not a or not b:
        return None
    try:
        da = datetime.strptime(a, "%Y-%m-%d")
        db = datetime.strptime(b, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return abs((da - db).days)


def _days_between(a: str, b: str) -> int:
    """Days from a to b, inclusive of endpoints. Returns 1 if same day."""
    try:
        da = datetime.strptime(a, "%Y-%m-%d")
        db = datetime.strptime(b, "%Y-%m-%d")
        return abs((db - da).days)
    except (TypeError, ValueError):
        return 1


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")