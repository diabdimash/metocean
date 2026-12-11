"""
services/analysis_service.py — Analysis business logic.

Orchestrates: fetch AIS → detect wells → log results.
"""

from datetime import datetime
from database import get_connection
from repositories import vessel_repo, analysis_repo
from repositories.well_repo import delete_pending_in_range
from services.datalastic import sync_vessel
from services.well_detection import (
    run_detection, detect_wells, _save_wells,
)


def run_backdate(vessel_id: int, date_from: str, date_to: str,
                 on_progress=None) -> dict:
    """Run a complete backdate analysis (legacy — used by dialogs)."""
    imo = vessel_repo.get_imo(vessel_id)
    job_id = analysis_repo.create_job(vessel_id, date_from, date_to)

    try:
        if on_progress:
            on_progress("fetch", "Fetching positions…")

        sync = sync_vessel(
            vessel_id, imo,
            datetime.strptime(date_from, "%Y-%m-%d").date(),
            datetime.strptime(date_to, "%Y-%m-%d").date(),
        )
        if not sync["success"]:
            raise RuntimeError(sync.get("error", "Fetch failed"))

        if on_progress:
            on_progress("detect", f"{sync['inserted']} positions. Detecting…")

        det = run_detection(vessel_id, date_from, date_to, job_id)
        wells_found = det.get("wells_found", 0)
        analysis_repo.complete_job(job_id, wells_found)

        return {
            "success": True,
            "job_id": job_id,
            "wells_found": wells_found,
            "positions_inserted": sync["inserted"],
        }
    except Exception as e:
        analysis_repo.fail_job(job_id, str(e))
        return {
            "success": False,
            "job_id": job_id,
            "wells_found": 0,
            "error": str(e),
        }


# ── Vessel-scoped methods (unified timeline) ──────────

def fetch_positions(vessel_id: int, date_from: str, date_to: str) -> dict:
    """
    Fetch AIS positions for a vessel and date range.
    Returns: {"success": bool, "inserted": int, "error"?: str}
    """
    imo = vessel_repo.get_imo(vessel_id)
    try:
        return sync_vessel(
            vessel_id, imo,
            datetime.strptime(date_from, "%Y-%m-%d").date(),
            datetime.strptime(date_to, "%Y-%m-%d").date(),
        )
    except Exception as e:
        return {"success": False, "inserted": 0, "error": str(e)}


def rerun_detection(
    vessel_id: int,
    date_from: str,
    date_to: str,
    speed_threshold: float = 0.5,
    radius_nm: float = 0.3,
    min_days: int = 7,
    gap_days: int = 5,
) -> dict:
    """
    Delete pending wells in range, re-detect, save, sync proposals, log.
    Confirmed wells are preserved.

    Returns: {"wells_found": int}
    """
    # Delete pending in range
    delete_pending_in_range(vessel_id, date_from, date_to)

    # Detect with params
    cands = detect_wells(
        vessel_id, date_from, date_to,
        speed_threshold=speed_threshold,
        radius_nm=radius_nm,
        min_days=min_days,
        gap_days=gap_days,
    )
    _save_wells(vessel_id, cands)

    # Sync the proposals table for this vessel — same call run_detection
    # makes, kept identical so both code paths behave the same way.
    # Wrapped in try/except so a sync failure doesn't break the rerun;
    # the wells are saved successfully either way.
    try:
        from services.well_detection import find_extensions
        from repositories.proposal_repo import sync_from_detection
        exts = find_extensions(vessel_id, radius_nm)
        counts = sync_from_detection(vessel_id, exts)
        import logging
        logging.getLogger(__name__).info(
            "Proposals synced after rerun for vessel %d: %s",
            vessel_id, counts,
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Proposal sync failed after rerun for vessel %d — wells "
            "saved but proposals table may be stale.",
            vessel_id,
        )

    # Log as fetch entry
    conn = get_connection()
    conn.execute(
        "INSERT INTO analysis_jobs (vessel_id, date_from, date_to, "
        "status, wells_found, completed_utc) "
        "VALUES (?, ?, ?, 'complete', ?, datetime('now'))",
        (vessel_id, date_from, date_to, len(cands)),
    )
    conn.commit()
    conn.close()

    return {"wells_found": len(cands)}