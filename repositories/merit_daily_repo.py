"""
repositories/merit_daily_repo.py
---------------------------------
Read/write access to the `merit_daily_reports` cache.

Purpose
-------

Caches Merit's daily-report data (4 weather fields) per well so the
wells page can render Merit's view side-by-side with ours without
hitting the Merit API at render time. Populated as a side effect of
merit_sync; read by the UI layer.

See migration m012 for the schema. See services/merit_sync.py for
the population path. See ui/pages/wells.py for the read path.

Replace-all semantics
---------------------

Each sync attempt for a well writes its full daily dataset by
DELETE-then-INSERT (in a transaction). Old rows are not preserved.
This is correct because Merit is the source of truth — if a daily
disappeared on Merit's side, our cache should reflect that.

Note: there's no per-row staleness check. Freshness is implied by
the parent vessel's sync timestamp (vessel_sync_status); the UI
shows "synced 4h ago" off that, not off these rows.
"""

import logging
from datetime import datetime, timezone

from database import get_connection


logger = logging.getLogger(__name__)


# ── Writes ────────────────────────────────────────────────────────


def replace_for_well(
    well_id: int,
    merit_op_id: str,
    rows: list[dict],
) -> int:
    """Replace this well's entire Merit-daily cache.

    `rows` is a list of dicts with keys:
        merit_daily_id      (str | None)
        data_date           (str, YYYY-MM-DD)
        max_surface_current (float | None)
        max_wave_height     (float | None)
        wave_period         (float | None)
        current_duration    (float | None)

    The DELETE + INSERT happens in a single transaction so a partial
    failure leaves the previous cache intact. Returns the number of
    rows inserted.

    If the rows list is empty, the cache for this well is cleared.
    Useful when Merit returns no dailies for an op.
    """
    if not isinstance(well_id, int) or well_id <= 0:
        raise ValueError(f"invalid well_id: {well_id!r}")
    if not merit_op_id:
        raise ValueError("merit_op_id is required")

    conn = get_connection()
    try:
        # Single transaction. SQLite default is autocommit per
        # execute(); BEGIN starts an explicit transaction we can
        # COMMIT or ROLLBACK as a unit.
        conn.execute("BEGIN")
        conn.execute(
            "DELETE FROM merit_daily_reports WHERE well_id = ?",
            (well_id,),
        )
        inserted = 0
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        for r in rows:
            d_str = r.get("data_date")
            if not d_str:
                continue
            try:
                conn.execute(
                    """
                    INSERT INTO merit_daily_reports (
                        well_id, merit_op_id, merit_daily_id, data_date,
                        max_surface_current, max_wave_height,
                        wave_period, current_duration, fetched_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        well_id,
                        merit_op_id,
                        r.get("merit_daily_id"),
                        d_str,
                        r.get("max_surface_current"),
                        r.get("max_wave_height"),
                        r.get("wave_period"),
                        r.get("current_duration"),
                        now,
                    ),
                )
                inserted += 1
            except Exception:
                # Row-level failures (duplicate date, bad values) are
                # logged and skipped so one bad row doesn't blow up
                # the whole sync. The transaction continues.
                logger.exception(
                    "Failed to cache Merit daily for well %d date %s",
                    well_id, d_str,
                )
        conn.execute("COMMIT")
        return inserted
    except Exception:
        # Surface unexpected errors so the sync caller can decide
        # whether to fail the sync or carry on. The caller wraps in
        # its own try/except — see merit_sync's cache-write helper.
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


# ── Reads ─────────────────────────────────────────────────────────


def load_for_well(well_id: int) -> list[dict]:
    """Return all cached Merit dailies for a well, ordered by date.

    Empty list if no rows. The wells page calls this once per linked
    well to render the Merit-side sparklines.
    """
    if not isinstance(well_id, int) or well_id <= 0:
        return []
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT data_date, max_surface_current, max_wave_height,
                   wave_period, current_duration
            FROM merit_daily_reports
            WHERE well_id = ?
            ORDER BY data_date ASC
            """,
            (well_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def load_bulk_for_wells(well_ids: list[int]) -> dict[int, list[dict]]:
    """Bulk read: { well_id: [rows] } for many wells in one query.

    The wells page renders many rows; using load_for_well per row
    would issue one query per row. This single-query variant matches
    the bulk pattern already used in metocean data loading.

    Wells with no cached rows get an empty list (not omitted from
    the result map).
    """
    result: dict[int, list[dict]] = {wid: [] for wid in well_ids if wid}
    if not result:
        return result

    placeholders = ",".join("?" * len(result))
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT well_id, data_date, max_surface_current,
                   max_wave_height, wave_period, current_duration
            FROM merit_daily_reports
            WHERE well_id IN ({placeholders})
            ORDER BY well_id ASC, data_date ASC
            """,
            tuple(result.keys()),
        ).fetchall()
    finally:
        conn.close()

    for r in rows:
        wid = r["well_id"]
        if wid in result:
            result[wid].append({
                "data_date":           r["data_date"],
                "max_surface_current": r["max_surface_current"],
                "max_wave_height":     r["max_wave_height"],
                "wave_period":         r["wave_period"],
                "current_duration":    r["current_duration"],
            })
    return result


def day_counts_for_wells(well_ids: list[int]) -> dict[int, int]:
    """Bulk read: { well_id: count_of_cached_dailies } in one query.

    Used by the wells-page render to compute a Merit coverage % per
    well without loading every row. Parallel to the
    metocean_day_counts_for_wells helper in well_repo.

    Wells with no cached rows get 0 (not omitted from the map).
    """
    result: dict[int, int] = {wid: 0 for wid in well_ids if wid}
    if not result:
        return result

    placeholders = ",".join("?" * len(result))
    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT well_id, COUNT(*) AS c
            FROM merit_daily_reports
            WHERE well_id IN ({placeholders})
            GROUP BY well_id
            """,
            tuple(result.keys()),
        ).fetchall()
    finally:
        conn.close()

    for r in rows:
        wid = r["well_id"]
        if wid in result:
            result[wid] = r["c"]
    return result


# ── Maintenance ───────────────────────────────────────────────────


def clear_for_well(well_id: int) -> int:
    """Delete all cached Merit dailies for a well. Returns count.

    Used when a well becomes unlinked or transitions to the
    "unpushed" sync state — the old cache is no longer relevant
    (Merit's view of this well has gone away or moved). Without
    the clear, the UI would keep showing yesterday's Merit data
    on a well that no longer has a Merit-side counterpart.
    """
    if not isinstance(well_id, int) or well_id <= 0:
        return 0
    conn = get_connection()
    try:
        cur = conn.execute(
            "DELETE FROM merit_daily_reports WHERE well_id = ?",
            (well_id,),
        )
        # Without commit, SQLite rolls back the DELETE when the
        # connection closes — silently. The function would return
        # the deleted row count but the rows would still be in the
        # table. Commit makes the delete permanent.
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()