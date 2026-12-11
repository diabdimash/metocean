"""
repositories/dashboard_repo.py
==============================
All database queries used by the dashboard. Lives here, not in
ui/, because every other DB-touching code in this project lives
under repositories/ — keeping the convention is what makes future
maintenance possible.

Public API
----------
    count_pending_candidates(vessel_ids=None)
        Count of pending wells, EXCLUDING extensions of confirmed
        wells. Pass vessel_ids to limit; None → all active vessels.

    list_pending_candidates(limit=None, vessel_ids=None)
        Full row list of pending CANDIDATES (no extensions). Each
        row carries a `_display_name` field: the well_name if set,
        else a per-vessel "W1"/"W2"/... index assigned in
        detected_start chronological order.

    count_confirmed_wells_by_state(state)
        How many confirmed wells are in the given merit_sync_state.
        Treats NULL as 'unpushed' to match services/merit_sync.py.

    list_confirmed_wells_by_state(state, limit=None)
        Confirmed wells in a state, joined with vessel name.

    vessel_well_summary()
        One row per active vessel: id, name, wells_count,
        merit_linked, operating_days (last 365 days).

    exceedance_counts_per_vessel(metric, cutoff_iso_date)
        For one metric, return {vessel_id: {"watch": N, "severe": M}}
        across the period.

    latest_value(table, column)
        Return MAX(column) of a table, or None if the table/column
        is missing (pre-migration databases). Used by system-health
        cells to derive "last activity at..." status.
"""

from __future__ import annotations

import logging

from database import get_connection
from core.exceedance_thresholds import metric_spec

logger = logging.getLogger(__name__)


# ────────────────────────────────────────────────────────────────────
# Pending candidates (excludes extensions)
# ────────────────────────────────────────────────────────────────────

def list_pending_candidates(
    limit: int | None = None,
    vessel_ids: list[int] | None = None,
) -> list[dict]:
    """All pending wells across active vessels, MINUS the ones that
    are extension proposals (their id appears in find_extensions
    output for their vessel). Each row gets a `_display_name`:
    well_name if non-empty, else "W{n}" per-vessel in detected_start
    chronological order.

    Args:
        limit:      cap on the returned list (None = no cap).
        vessel_ids: restrict to certain vessels; None = all active.
    """
    rows = _raw_pending_wells(vessel_ids=vessel_ids)
    if not rows:
        return []

    # Filter out extensions.
    ext_ids_by_vessel = _extension_pending_ids_by_vessel(
        [w["vessel_id"] for w in rows]
    )
    candidates = [
        w for w in rows
        if w["id"] not in ext_ids_by_vessel.get(w["vessel_id"], set())
    ]

    # Assign W-index per vessel (chronological).
    by_vessel: dict[int, list[dict]] = {}
    for w in candidates:
        by_vessel.setdefault(w["vessel_id"], []).append(w)
    for vid, ws in by_vessel.items():
        ws.sort(key=lambda r: (r.get("detected_start") or "", r.get("id") or 0))
        for idx, w in enumerate(ws, start=1):
            name = (w.get("well_name") or "").strip()
            w["_display_name"] = name if name else f"W{idx}"

    # Sort the OUTPUT by most recent detection first (the dashboard
    # shows newest first; W-index is preserved per vessel).
    candidates.sort(
        key=lambda r: (r.get("created_utc") or ""),
        reverse=True,
    )
    return candidates[:limit] if limit else candidates


def count_pending_candidates(vessel_ids: list[int] | None = None) -> int:
    """Same filter as list_pending_candidates, but just the count.
    Implemented by reusing list_ then len() because the extensions
    filter requires Python-side work (find_extensions). The cost is
    bounded by the active vessel count, which is small."""
    return len(list_pending_candidates(vessel_ids=vessel_ids))


def _raw_pending_wells(vessel_ids: list[int] | None) -> list[dict]:
    """All pending wells joined to vessels. No filtering."""
    conn = get_connection()
    try:
        if vessel_ids:
            placeholders = ",".join("?" for _ in vessel_ids)
            rows = conn.execute(
                f"SELECT w.id, w.vessel_id, w.well_name, w.status, "
                f"       w.detected_start, w.detected_end, w.created_utc, "
                f"       v.name AS vessel_name "
                f"FROM wells w "
                f"JOIN vessels v ON v.id = w.vessel_id "
                f"WHERE w.status = 'pending' "
                f"  AND v.active = 1 "
                f"  AND w.vessel_id IN ({placeholders}) "
                f"ORDER BY w.created_utc DESC",
                [int(v) for v in vessel_ids],
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT w.id, w.vessel_id, w.well_name, w.status, "
                "       w.detected_start, w.detected_end, w.created_utc, "
                "       v.name AS vessel_name "
                "FROM wells w "
                "JOIN vessels v ON v.id = w.vessel_id "
                "WHERE w.status = 'pending' AND v.active = 1 "
                "ORDER BY w.created_utc DESC"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _extension_pending_ids_by_vessel(
    vessel_ids: list[int],
) -> dict[int, set[int]]:
    """For each vessel_id, return the set of pending well ids that
    are flagged as extensions of confirmed wells (find_extensions
    output). Pending wells in those sets are NOT new detections --
    they're proposed extensions and shouldn't appear in the dashboard's
    "Confirm detections" bin.

    If find_extensions fails for any vessel (DB shape, missing
    detection config), the failure is logged and that vessel
    contributes an empty set -- i.e. we over-show rather than
    under-show, so analysts can still spot extensions visually."""
    if not vessel_ids:
        return {}

    # Avoid import cycle at module load -- well_detection imports
    # repositories too. Late-import is fine since this is called
    # from the dashboard route only.
    try:
        from services.well_detection import find_extensions
    except Exception:
        logger.exception("find_extensions import failed; skipping filter.")
        return {}

    from core.config import get as cfg
    try:
        radius_nm = float(cfg("detection_radius_nm") or 0.3)
    except (ValueError, TypeError):
        radius_nm = 0.3

    out: dict[int, set[int]] = {}
    for vid in set(vessel_ids):
        try:
            exts = find_extensions(vid, radius_nm)
            out[vid] = {e["pending_id"] for e in exts if e.get("pending_id")}
        except Exception:
            logger.exception("find_extensions failed for vessel %s.", vid)
            out[vid] = set()
    return out


# ────────────────────────────────────────────────────────────────────
# Confirmed wells by Merit sync state
# ────────────────────────────────────────────────────────────────────

def count_confirmed_wells_by_state(state: str) -> int:
    """Count confirmed wells in a given merit_sync_state.

    'unpushed' matches both the literal string AND NULL -- matches
    services/merit_sync.py and the wells page chip behaviour."""
    conn = get_connection()
    try:
        if state == "unpushed":
            return conn.execute(
                "SELECT COUNT(*) FROM wells w "
                "JOIN vessels v ON v.id = w.vessel_id "
                "WHERE w.status = 'confirmed' AND v.active = 1 "
                "  AND (w.merit_sync_state = 'unpushed' "
                "       OR w.merit_sync_state IS NULL)"
            ).fetchone()[0]
        return conn.execute(
            "SELECT COUNT(*) FROM wells w "
            "JOIN vessels v ON v.id = w.vessel_id "
            "WHERE w.status = 'confirmed' AND v.active = 1 "
            "  AND w.merit_sync_state = ?",
            (state,),
        ).fetchone()[0]
    finally:
        conn.close()


def list_confirmed_wells_by_state(
    state: str,
    limit: int | None = None,
) -> list[dict]:
    """Confirmed wells in a given merit_sync_state, joined to
    vessels. 'unpushed' matches NULL too (same as count_)."""
    conn = get_connection()
    try:
        if state == "unpushed":
            rows = conn.execute(
                "SELECT w.id, w.vessel_id, w.well_name, w.detected_start, "
                "       w.detected_end, w.created_utc, w.merit_sync_state, "
                "       v.name AS vessel_name "
                "FROM wells w "
                "JOIN vessels v ON v.id = w.vessel_id "
                "WHERE w.status = 'confirmed' AND v.active = 1 "
                "  AND (w.merit_sync_state = 'unpushed' "
                "       OR w.merit_sync_state IS NULL) "
                "ORDER BY w.created_utc DESC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT w.id, w.vessel_id, w.well_name, w.detected_start, "
                "       w.detected_end, w.created_utc, w.merit_sync_state, "
                "       v.name AS vessel_name "
                "FROM wells w "
                "JOIN vessels v ON v.id = w.vessel_id "
                "WHERE w.status = 'confirmed' AND v.active = 1 "
                "  AND w.merit_sync_state = ? "
                "ORDER BY w.created_utc DESC",
                (state,),
            ).fetchall()
        out = [dict(r) for r in rows]
        return out[:limit] if limit else out
    finally:
        conn.close()


# ────────────────────────────────────────────────────────────────────
# Vessel summary for weather-exceedance
# ────────────────────────────────────────────────────────────────────

def vessel_well_summary(cutoff_iso_date: str) -> list[dict]:
    """One row per active vessel:
      id, name, wells_count, merit_linked, operating_days

    operating_days = COUNT(DISTINCT data_date) in metocean_data
    across the vessel's confirmed wells over the period.
    """
    conn = get_connection()
    try:
        # Vessel + counts.
        rows = conn.execute(
            "SELECT v.id, v.name, "
            "       COUNT(CASE WHEN w.status='confirmed' THEN 1 END) "
            "         AS wells_count, "
            "       MAX(CASE WHEN w.merit_operation_id IS NOT NULL "
            "                THEN 1 ELSE 0 END) AS merit_linked "
            "FROM vessels v "
            "LEFT JOIN wells w ON w.vessel_id = v.id "
            "WHERE v.active = 1 "
            "GROUP BY v.id "
            "ORDER BY v.name"
        ).fetchall()
        vessels = [dict(r) for r in rows]

        # Operating-day counts, single query.
        op_rows = conn.execute(
            "SELECT w.vessel_id, COUNT(DISTINCT md.data_date) AS d "
            "FROM metocean_data md "
            "JOIN wells w ON w.id = md.well_id "
            "JOIN vessels v ON v.id = w.vessel_id "
            "WHERE v.active = 1 AND w.status = 'confirmed' "
            "  AND md.data_date >= ? "
            "GROUP BY w.vessel_id",
            (cutoff_iso_date,)
        ).fetchall()
        op_days = {r["vessel_id"]: r["d"] for r in op_rows}

        for v in vessels:
            v["operating_days"] = op_days.get(v["id"], 0)
            v["merit_linked"] = bool(v["merit_linked"])
        return vessels
    finally:
        conn.close()


def exceedance_counts_per_vessel(
    metric: str,
    cutoff_iso_date: str,
) -> dict[int, dict[str, int]]:
    """For one metric, return {vessel_id: {"watch": N, "severe": M}}
    over the period. Classification done in Python so thresholds
    come from core.exceedance_thresholds (single source of truth)
    rather than getting hardcoded into SQL.

    'Watch' and 'severe' are MUTUALLY EXCLUSIVE: a row in the severe
    band counts as severe only, not also as watch. This matches
    classify() in core.exceedance_thresholds.
    """
    spec = metric_spec(metric)
    col    = spec["db_col"]
    watch  = float(spec["watch"])
    severe = float(spec["severe"])

    conn = get_connection()
    try:
        rows = conn.execute(
            f"SELECT w.vessel_id, md.{col} AS val "
            f"FROM metocean_data md "
            f"JOIN wells w   ON w.id = md.well_id "
            f"JOIN vessels v ON v.id = w.vessel_id "
            f"WHERE v.active = 1 "
            f"  AND w.status = 'confirmed' "
            f"  AND md.data_date >= ? "
            f"  AND md.{col} IS NOT NULL",
            (cutoff_iso_date,),
        ).fetchall()
    finally:
        conn.close()

    out: dict[int, dict[str, int]] = {}
    for r in rows:
        vid, val = r["vessel_id"], r["val"]
        if val is None:
            continue
        d = out.setdefault(vid, {"watch": 0, "severe": 0})
        if val >= severe:
            d["severe"] += 1
        elif val >= watch:
            d["watch"] += 1
    return out


# ────────────────────────────────────────────────────────────────────
# Generic helper for system-health timestamps
# ────────────────────────────────────────────────────────────────────

def latest_value(table: str, column: str) -> str | None:
    """Return MAX(column) of `table`, or None if either is missing.

    Used by system-health cells to derive 'last activity at...'
    Doesn't blow up on pre-migration databases — the dashboard
    just shows 'no record' for that system instead.
    """
    conn = get_connection()
    try:
        row = conn.execute(f"SELECT MAX({column}) FROM {table}").fetchone()
        return row[0] if row else None
    except Exception:
        logger.debug("latest %s.%s failed", table, column)
        return None
    finally:
        conn.close()


def live_monitored_vessels() -> list[dict]:
    """Active vessels with live_monitoring=1. Used to compute AIS
    health; needs vessel id + name only."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, name FROM vessels "
            "WHERE active = 1 AND live_monitoring = 1 "
            "ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def database_size_summary() -> dict:
    """Approximate row count + file size, for the Database health cell.
    Returns:
        {"rows": int, "size_mb": float|None}
    size_mb is None if PRAGMA isn't supported (unlikely on SQLite).
    """
    conn = get_connection()
    try:
        v = conn.execute("SELECT COUNT(*) FROM vessels").fetchone()[0]
        w = conn.execute("SELECT COUNT(*) FROM wells").fetchone()[0]
        p = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        m = conn.execute("SELECT COUNT(*) FROM metocean_data").fetchone()[0]
        total = v + w + p + m
        try:
            page_count = conn.execute("PRAGMA page_count").fetchone()[0]
            page_size  = conn.execute("PRAGMA page_size").fetchone()[0]
            size_mb = (page_count * page_size) / (1024 * 1024)
        except Exception:
            size_mb = None
        return {"rows": total, "size_mb": size_mb}
    finally:
        conn.close()