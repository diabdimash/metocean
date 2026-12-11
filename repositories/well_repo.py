"""repositories/well_repo.py — Well and metocean data access."""

from database import get_connection


def find_confirmed() -> list[dict]:
    """All confirmed wells across active vessels, sorted by start
    date ascending (oldest first).

    Ascending order matches how the wells page renders them within
    each vessel section, so the page doesn't need to re-sort. If a
    new caller wants a different order, they should re-sort their
    slice — don't change this default.
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id "
        "WHERE w.status='confirmed' AND v.active=1 "
        "ORDER BY w.confirmed_start ASC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_by_id(well_id: int) -> dict | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id WHERE w.id=?",
        (well_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def find_by_job(vessel_id: int, job_id: int | None) -> list[dict]:
    """Load wells for a specific job, or live-detected wells if job_id is None."""
    conn = get_connection()
    if job_id:
        rows = conn.execute(
            "SELECT w.*, v.name AS vessel_name FROM wells w "
            "JOIN vessels v ON v.id=w.vessel_id "
            "WHERE w.analysis_job_id=? AND w.status!='rejected' "
            "ORDER BY w.detected_start",
            (job_id,),
        ).fetchall()
        if not rows:
            job = conn.execute(
                "SELECT date_from, date_to FROM analysis_jobs WHERE id=?",
                (job_id,),
            ).fetchone()
            if job:
                rows = conn.execute(
                    "SELECT w.*, v.name AS vessel_name FROM wells w "
                    "JOIN vessels v ON v.id=w.vessel_id "
                    "WHERE w.vessel_id=? AND w.detected_start>=? "
                    "AND (w.detected_end<=? OR w.detected_end IS NULL) "
                    "AND w.status!='rejected' ORDER BY w.detected_start",
                    (vessel_id, job["date_from"], job["date_to"]),
                ).fetchall()
                if rows:
                    ids = [r["id"] for r in rows]
                    placeholders = ",".join("?" * len(ids))
                    conn.execute(
                        f"UPDATE wells SET analysis_job_id=? "
                        f"WHERE id IN ({placeholders})",
                        [job_id, *ids],
                    )
                    conn.commit()
    else:
        rows = conn.execute(
            "SELECT w.*, v.name AS vessel_name FROM wells w "
            "JOIN vessels v ON v.id=w.vessel_id "
            "WHERE w.vessel_id=? AND w.analysis_job_id IS NULL "
            "AND w.status!='rejected' ORDER BY w.detected_start",
            (vessel_id,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_pending(limit: int = 10) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id "
        "WHERE w.status='pending' ORDER BY w.created_utc DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def count_pending() -> int:
    conn = get_connection()
    n = conn.execute(
        "SELECT COUNT(*) FROM wells WHERE status='pending'"
    ).fetchone()[0]
    conn.close()
    return n


def count_confirmed() -> int:
    conn = get_connection()
    n = conn.execute(
        "SELECT COUNT(*) FROM wells WHERE status='confirmed'"
    ).fetchone()[0]
    conn.close()
    return n


def metocean_coverage(well_id: int, duration_days: int) -> int:
    if not duration_days:
        return 0
    conn = get_connection()
    c = conn.execute(
        "SELECT COUNT(*) FROM metocean_data WHERE well_id=?",
        (well_id,),
    ).fetchone()[0]
    conn.close()
    return min(100, int(c / duration_days * 100))


def metocean_day_counts_for_wells(
    well_ids: list[int],
) -> dict[int, int]:
    """Bulk counterpart to metocean_coverage's COUNT query.

    Returns {well_id: row_count} — the raw count of metocean_data
    rows per well. Caller divides by the well's duration to get
    percentage, since duration is a per-well computation that
    doesn't belong in this query.

    Wells with no metocean_data rows are returned with count 0 (so
    callers can iterate well_ids without KeyError).
    """
    if not well_ids:
        return {}
    ids = [int(w) for w in well_ids if w is not None][:500]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    conn = get_connection()
    rows = conn.execute(
        f"SELECT well_id, COUNT(*) AS n FROM metocean_data "
        f"WHERE well_id IN ({placeholders}) GROUP BY well_id",
        ids,
    ).fetchall()
    conn.close()
    out = {wid: 0 for wid in ids}
    for r in rows:
        out[int(r["well_id"])] = int(r["n"])
    return out


def load_metocean(well_id: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM metocean_data WHERE well_id=? ORDER BY data_date",
        (well_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def load_metocean_for_wells(
    well_ids: list[int],
) -> dict[int, list[dict]]:
    """Bulk counterpart to load_metocean — returns {well_id: rows[]}.

    Wells with no rows get an empty list so callers can use
    .get(wid, []) or direct lookup without branching. Rows within
    each well's list are sorted by data_date ASC, matching the
    single-well function.
    """
    if not well_ids:
        return {}
    ids = [int(w) for w in well_ids if w is not None][:500]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM metocean_data "
        f"WHERE well_id IN ({placeholders}) "
        f"ORDER BY well_id ASC, data_date ASC",
        ids,
    ).fetchall()
    conn.close()
    out: dict[int, list[dict]] = {wid: [] for wid in ids}
    for r in rows:
        d = dict(r)
        out.setdefault(int(d["well_id"]), []).append(d)
    return out


def confirm_well(well_id: int, ongoing: bool = False):
    """Set status to confirmed and apply date defaults.

    For closed wells (ongoing=False, default), copies detected dates into
    confirmed columns if not already edited — preserves the existing
    behaviour.

    For ongoing wells (ongoing=True), forces confirmed_end to NULL and
    sets is_ongoing=1 regardless of what's currently in detected_end.
    The user's intent ("vessel is still on location") overrides whatever
    detection might have put in detected_end.
    """
    conn = get_connection()
    if ongoing:
        # Ongoing: explicit user choice. End date is NULL by definition —
        # for BOTH confirmed_end and detected_end. An ongoing well has no
        # end; a stale detected_end would only leak through display
        # fallbacks. The original detection end is kept in
        # notes.original_detected_end if it matters.
        conn.execute(
            "UPDATE wells SET "
            "  status = 'confirmed', "
            "  confirmed_utc = datetime('now'), "
            "  confirmed_start = COALESCE(confirmed_start, detected_start), "
            "  confirmed_end = NULL, "
            "  detected_end = NULL, "
            "  is_ongoing = 1 "
            "WHERE id = ?",
            (well_id,),
        )
    else:
        conn.execute(
            "UPDATE wells SET "
            "  status = 'confirmed', "
            "  confirmed_utc = datetime('now'), "
            "  confirmed_start = COALESCE(confirmed_start, detected_start), "
            "  confirmed_end = COALESCE(confirmed_end, detected_end), "
            "  is_ongoing = 0 "
            "WHERE id = ?",
            (well_id,),
        )
    conn.commit()
    conn.close()


def reject_well(well_id: int):
    conn = get_connection()
    conn.execute(
        "UPDATE wells SET status='rejected' WHERE id=?", (well_id,),
    )
    conn.commit()
    conn.close()


def update_details(well_id: int, name: str | None,
                   start: str | None, end: str | None,
                   lat: float, lon: float,
                   ongoing: bool = False):
    """Update a well's editable fields.

    When `ongoing` is True, `end` is forced to NULL regardless of what
    the caller passed — "ongoing" wins over any end date. is_ongoing is
    set to 1.

    When `ongoing` is False and `end` is a valid date, the well is
    treated as closed: end stored as confirmed_end, is_ongoing set to 0.

    duration_days is recomputed when both dates are known. For ongoing
    wells, duration_days is set to NULL — it's a moving target and
    computed on read.
    """
    conn = get_connection()
    if ongoing:
        # Ongoing — end is conceptually null. We null BOTH confirmed_end
        # and detected_end: an ongoing well has no end, and leaving a
        # stale detected_end behind only invites display bugs (it would
        # leak through any `confirmed_end or detected_end` fallback).
        # The original detection end, if it's worth keeping, lives in
        # notes.original_detected_end.
        conn.execute(
            "UPDATE wells SET "
            "  well_name = ?, "
            "  confirmed_start = ?, "
            "  confirmed_end = NULL, "
            "  detected_end = NULL, "
            "  lat = ?, lon = ?, "
            "  duration_days = NULL, "
            "  is_ongoing = 1 "
            "WHERE id = ?",
            (name, start, lat, lon, well_id),
        )
    else:
        # Closed — end is required for a sensible duration calc, but we
        # don't enforce non-null here; if end is None the SQL handles it.
        conn.execute(
            "UPDATE wells SET "
            "  well_name = ?, "
            "  confirmed_start = ?, "
            "  confirmed_end = ?, "
            "  lat = ?, lon = ?, "
            "  duration_days = CASE "
            "    WHEN ? IS NOT NULL AND ? IS NOT NULL "
            "    THEN CAST(julianday(?) - julianday(?) AS INTEGER) "
            "    ELSE duration_days END, "
            "  is_ongoing = 0 "
            "WHERE id = ?",
            (name, start, end, lat, lon,
             start, end, end, start, well_id),
        )
    conn.commit()
    conn.close()


def crop_weather(well_id: int, new_start: str, new_end: str) -> int:
    """Delete weather data outside the new date range. Returns count deleted."""
    conn = get_connection()
    cur = conn.execute(
        "DELETE FROM metocean_data WHERE well_id=? "
        "AND (data_date < ? OR data_date > ?)",
        (well_id, new_start, new_end),
    )
    deleted = cur.rowcount
    conn.commit()
    conn.close()
    return deleted


def check_overlap(vessel_id: int, well_id: int,
                  start: str, end: str) -> list[dict]:
    """Find other wells for this vessel that overlap the given date range."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, well_name, "
        "  COALESCE(confirmed_start, detected_start) AS start_date, "
        "  COALESCE(confirmed_end, detected_end) AS end_date "
        "FROM wells "
        "WHERE vessel_id=? AND id!=? AND status!='rejected' "
        "AND COALESCE(confirmed_start, detected_start) <= ? "
        "AND COALESCE(confirmed_end, detected_end, '9999-12-31') >= ?",
        (vessel_id, well_id, end, start),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Vessel-scoped queries (unified timeline) ──────────

def find_by_vessel(vessel_id: int) -> list[dict]:
    """All non-rejected wells for a vessel, sorted by start date."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id "
        "WHERE w.vessel_id=? AND w.status!='rejected' "
        "ORDER BY COALESCE(w.confirmed_start, w.detected_start)",
        (vessel_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_confirmed_by_vessel(vessel_id: int) -> list[dict]:
    """Confirmed wells for a single vessel, sorted by start ASC.

    Single-query version used by the wells page's per-vessel refresh.
    Pre-existing find_by_vessel includes pending wells too — this one
    is the wells-page-specific subset.
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id "
        "WHERE w.vessel_id=? AND w.status='confirmed' "
        "ORDER BY w.confirmed_start ASC",
        (vessel_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_by_vessel_in_range(vessel_id: int,
                            date_from: str, date_to: str) -> list[dict]:
    """Non-rejected wells overlapping a date range."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id=w.vessel_id "
        "WHERE w.vessel_id=? AND w.status!='rejected' "
        "AND COALESCE(w.confirmed_start, w.detected_start) <= ? "
        "AND COALESCE(w.confirmed_end, w.detected_end, '9999-12-31') >= ? "
        "ORDER BY COALESCE(w.confirmed_start, w.detected_start)",
        (vessel_id, date_to, date_from),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_pending_in_range(vessel_id: int, date_from: str, date_to: str):
    """Delete pending wells whose dates fall entirely within a range."""
    conn = get_connection()
    conn.execute(
        "DELETE FROM wells WHERE vessel_id=? AND status='pending' "
        "AND detected_start >= ? AND "
        "(detected_end <= ? OR detected_end IS NULL)",
        (vessel_id, date_from, date_to),
    )
    conn.commit()
    conn.close()


def extend_well(well_id: int, new_end: str):
    """Extend a confirmed well's end date."""
    conn = get_connection()
    conn.execute(
        "UPDATE wells SET confirmed_end=? WHERE id=?",
        (new_end, well_id),
    )
    conn.commit()
    conn.close()


def apply_extension(confirmed_id: int, pending_id: int | None, new_end: str):
    """
    Extend a confirmed well's end date forward.

    Two call patterns:

    A) Legacy: pending_id is a real well id (older code paths
       that still use find_extensions output directly). The pending
       well's detected_end is carried over to keep it fresh, then the
       pending row is deleted.

    B) Proposal-driven: pending_id is None. The new_end
       date is authoritative — it came from the proposal's payload.
       No pending well to read or delete (pending wells are no longer
       part of proposal identity). detected_end is left as-is on the
       confirmed well.

    No-op when pending_id is set but the row no longer exists — a
    single pending well can produce multiple proposals (forward +
    backward); accepting one deletes the row; accepting the sibling
    proposal before the UI reloads must not corrupt state.
    """
    conn = get_connection()
    pend_detected_end = None
    if pending_id is not None:
        pend = conn.execute(
            "SELECT detected_end FROM wells WHERE id = ?", (pending_id,)
        ).fetchone()
        if pend is None:
            # Pending well already absorbed by a sibling proposal — nothing to do.
            conn.close()
            return
        pend_detected_end = pend["detected_end"]

    # Extend the confirmed well. detected_end is updated to the
    # pending's value when we have one (legacy path); otherwise
    # left as-is (proposal path — pending wells aren't referenced).
    conn.execute("""
        UPDATE wells SET
            confirmed_end = ?,
            detected_end = COALESCE(?, detected_end),
            duration_days = CAST(julianday(?) -
                julianday(COALESCE(confirmed_start, detected_start)) AS INTEGER)
        WHERE id = ?
    """, (new_end, pend_detected_end, new_end, confirmed_id))
    if pending_id is not None:
        # Legacy cleanup: delete the absorbed pending well.
        conn.execute("DELETE FROM wells WHERE id = ?", (pending_id,))
    conn.commit()
    conn.close()


def apply_extension_start(confirmed_id: int, pending_id: int | None, new_start: str):
    """Roll a confirmed well's start date backward.

    Two call patterns — see apply_extension for the full explanation:
      A) Legacy: pending_id is a real well id; pending row is deleted.
      B) Proposal-driven: pending_id is None; no cleanup.

    The end of the existing confirmed well is left untouched. If the
    well is ongoing (confirmed_end IS NULL), it stays ongoing.

    No-op when pending_id is set but the row no longer exists (sibling
    proposal absorbed it).
    """
    conn = get_connection()
    if pending_id is not None:
        exists = conn.execute(
            "SELECT 1 FROM wells WHERE id = ?", (pending_id,)
        ).fetchone()
        if exists is None:
            conn.close()
            return
    # Roll the start back. Recompute duration only if there's an end
    # (closed wells); for ongoing wells, duration stays NULL.
    conn.execute("""
        UPDATE wells SET
            confirmed_start = ?,
            duration_days = CASE
                WHEN confirmed_end IS NOT NULL
                    THEN CAST(julianday(confirmed_end) - julianday(?) AS INTEGER)
                ELSE NULL
            END
        WHERE id = ?
    """, (new_start, new_start, confirmed_id))
    if pending_id is not None:
        conn.execute("DELETE FROM wells WHERE id = ?", (pending_id,))
    conn.commit()
    conn.close()


def apply_extension_reopen(confirmed_id: int, pending_id: int | None):
    """Reopen a closed confirmed well as ongoing.

    Two call patterns — see apply_extension for the full explanation:
      A) Legacy: pending_id is a real well id. Read its notes for the
         original_detected_end diagnostic, merge into the confirmed
         well's notes, delete the pending row.
      B) Proposal-driven: pending_id is None. The
         diagnostic last_seen_day already lives in the proposal's
         payload, not in the wells table — the caller (well_card's
         on_extend) audits it from there. No pending well to read or
         delete.

    Effect on the confirmed well (both patterns):
        confirmed_end  = NULL
        detected_end   = NULL
        is_ongoing     = 1
        duration_days  = NULL
        notes          = (legacy only) merged with the pending's
                         original_detected_end. In pattern B, notes
                         are left as-is.
    """
    import json
    conn = get_connection()

    original_end = None
    if pending_id is not None:
        # Legacy: read the pending's notes for the diagnostic.
        pend = conn.execute(
            "SELECT detected_end, notes FROM wells WHERE id = ?", (pending_id,)
        ).fetchone()
        if pend is None:
            # Already absorbed by a sibling proposal.
            conn.close()
            return
        try:
            pmeta = json.loads(pend["notes"]) if pend["notes"] else {}
            original_end = pmeta.get("original_detected_end")
        except Exception:
            pmeta = {}
        if not original_end:
            original_end = pend["detected_end"]

    # Merge the diagnostic into the confirmed well's notes (legacy
    # only — in pattern B, original_end is None and notes are left
    # untouched).
    if original_end is not None:
        conf = conn.execute(
            "SELECT notes FROM wells WHERE id = ?", (confirmed_id,)
        ).fetchone()
        try:
            cmeta = json.loads(conf["notes"]) if conf and conf["notes"] else {}
        except Exception:
            cmeta = {}
        cmeta["original_detected_end"] = original_end
        merged_notes = json.dumps(cmeta)
        conn.execute(
            "UPDATE wells SET "
            "  confirmed_end = NULL, "
            "  detected_end = NULL, "
            "  is_ongoing = 1, "
            "  duration_days = NULL, "
            "  notes = ? "
            "WHERE id = ?",
            (merged_notes, confirmed_id),
        )
    else:
        # Pattern B — leave notes alone.
        conn.execute(
            "UPDATE wells SET "
            "  confirmed_end = NULL, "
            "  detected_end = NULL, "
            "  is_ongoing = 1, "
            "  duration_days = NULL "
            "WHERE id = ?",
            (confirmed_id,),
        )
    if pending_id is not None:
        conn.execute("DELETE FROM wells WHERE id = ?", (pending_id,))
    conn.commit()
    conn.close()


def ignore_extension(pending_id: int):
    """Reject a pending well that was offered as an extension."""
    conn = get_connection()
    conn.execute(
        "UPDATE wells SET status='rejected' WHERE id=?", (pending_id,),
    )
    conn.commit()
    conn.close()


# ── Ongoing-well helpers ─────────────────────────────────────────

def find_ongoing_for_vessel(vessel_id: int) -> list[dict]:
    """Return all ongoing confirmed wells for a vessel.

    "Ongoing" means: status='confirmed' AND is_ongoing=1. A vessel can
    have multiple ongoing wells in theory (rare, but possible if two
    drilling locations were both confirmed without an explicit close).
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT w.*, v.name AS vessel_name FROM wells w "
        "JOIN vessels v ON v.id = w.vessel_id "
        "WHERE w.vessel_id = ? AND w.status = 'confirmed' "
        "AND w.is_ongoing = 1 "
        "ORDER BY COALESCE(w.confirmed_start, w.detected_start) DESC",
        (vessel_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def compute_duration(well: dict) -> int:
    """Effective duration in days for a well, computed from its dates.

    For closed wells, returns the stored `duration_days` if present,
    otherwise computes from start/end. For ongoing wells, computes from
    start → today. Always returns at least 1.

    UI code that displays a duration ("31d") should go through this
    helper rather than reading `duration_days` directly, so ongoing
    wells show a current and growing number.
    """
    from datetime import datetime, date
    is_ongoing = bool(well.get("is_ongoing"))

    # Always prefer recomputing from confirmed dates when present —
    # `duration_days` can go stale if confirmed_* was edited after
    # detection (the detection-time value was computed from raw
    # vessel-position timestamps and may include loiter days that
    # don't correspond to actual operations).
    start_str = well.get("confirmed_start") or well.get("detected_start")
    end_str = (
        None if is_ongoing
        else (well.get("confirmed_end") or well.get("detected_end"))
    )
    if start_str and (end_str or is_ongoing):
        try:
            start = datetime.strptime(start_str, "%Y-%m-%d").date()
            end = (datetime.strptime(end_str, "%Y-%m-%d").date()
                   if end_str else date.today())
            return max(1, (end - start).days + 1)   # +1 = inclusive
        except (TypeError, ValueError):
            pass

    # Fallback to stored value if dates are unparseable.
    if not is_ongoing and well.get("duration_days"):
        return int(well["duration_days"])
    return 1