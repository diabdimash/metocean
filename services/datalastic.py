"""
services/datalastic.py
----------------------
Datalastic AIS API integration.

Responsibilities:
- Vessel lookup by IMO
- Historical position fetching with automatic pagination
- Storing positions in the database (deduplication via UNIQUE index)
- Live sync helper used by the scheduler
"""

import logging
import requests
from datetime import datetime, timedelta, date

from database import get_connection
from core.config import get as get_setting

logger = logging.getLogger(__name__)

DATALASTIC_BASE    = "https://api.datalastic.com/api/v0"
MAX_DAYS_PER_CHUNK = 30   # Datalastic hard limit per request


# ------------------------------------------------------------------ #
# Vessel lookup
# ------------------------------------------------------------------ #

def lookup_vessel(imo: str) -> dict | None:
    """
    Look up a vessel by IMO from Datalastic.
    Returns a normalised dict or None if not found / API error.
    """
    api_key = get_setting("datalastic_api_key")
    if not api_key:
        raise ValueError("Datalastic API key not configured.")

    try:
        response = requests.get(
            f"{DATALASTIC_BASE}/vessel",
            params={"api-key": api_key, "imo": imo},
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()

        if not data.get("meta", {}).get("success"):
            return None

        d = data.get("data") or {}
        if not d.get("imo"):
            return None

        return {
            "name":        d.get("name", ""),
            "imo":         d.get("imo", imo),
            "mmsi":        d.get("mmsi", ""),
            "vessel_type": d.get("type_specific") or d.get("type", ""),
            "flag":        d.get("country_iso", ""),
        }

    except requests.RequestException as e:
        logger.error("Datalastic lookup failed for IMO %s: %s", imo, e)
        return None


# ------------------------------------------------------------------ #
# Position fetching
# ------------------------------------------------------------------ #

def fetch_positions(imo: str, date_from: date, date_to: date) -> list[dict]:
    """
    Fetch all AIS positions for a vessel between two dates.
    Automatically paginates in 30-day chunks.

    Args:
        imo:       Vessel IMO number
        date_from: Start date (inclusive)
        date_to:   End date (inclusive)

    Returns:
        List of raw position dicts from Datalastic.
    """
    api_key = get_setting("datalastic_api_key")
    if not api_key:
        raise ValueError("Datalastic API key not configured.")

    all_positions: list[dict] = []
    chunk_start = date_from

    while chunk_start <= date_to:
        chunk_end  = min(chunk_start + timedelta(days=MAX_DAYS_PER_CHUNK - 1), date_to)
        positions  = _fetch_chunk(api_key, imo, chunk_start, chunk_end)
        all_positions.extend(positions)

        logger.debug(
            "IMO %s: %d positions for %s → %s",
            imo, len(positions), chunk_start, chunk_end,
        )
        chunk_start = chunk_end + timedelta(days=1)

    logger.info("IMO %s: %d total positions fetched (%s → %s)", imo, len(all_positions), date_from, date_to)
    return all_positions


def _fetch_chunk(api_key: str, imo: str, date_from: date, date_to: date) -> list[dict]:
    """Fetch a single ≤30-day chunk of position history from Datalastic."""
    try:
        response = requests.get(
            f"{DATALASTIC_BASE}/vessel_history",
            params={
                "api-key": api_key,
                "imo":     imo,
                "from":    date_from.strftime("%Y-%m-%d"),
                "to":      date_to.strftime("%Y-%m-%d"),
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()

        if not data.get("meta", {}).get("success"):
            logger.warning("Datalastic non-success response for IMO %s: %s", imo, data)
            return []

        return data.get("data", {}).get("positions") or []

    except requests.RequestException as e:
        logger.error("Datalastic chunk fetch failed for IMO %s: %s", imo, e)
        return []


# ------------------------------------------------------------------ #
# Persistence
# ------------------------------------------------------------------ #

def store_positions(vessel_id: int, positions: list[dict]) -> int:
    """
    Persist fetched positions to the database.
    Duplicates are silently skipped via the UNIQUE index on (vessel_id, position_utc).

    Returns:
        Number of new rows inserted.
    """
    if not positions:
        return 0

    conn     = get_connection()
    inserted = 0

    for pos in positions:
        position_utc = pos.get("last_position_UTC")
        if not position_utc:
            continue

        conn.execute("""
            INSERT OR IGNORE INTO positions
                (vessel_id, lat, lon, speed, course, heading, destination, position_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            vessel_id,
            pos.get("lat"),
            pos.get("lon"),
            pos.get("speed"),
            pos.get("course"),
            pos.get("heading"),
            pos.get("destination"),
            position_utc,
        ))
        if conn.execute("SELECT changes()").fetchone()[0] > 0:
            inserted += 1

    conn.commit()
    conn.close()

    logger.info("vessel_id=%d: %d new positions stored (%d duplicates skipped)",
                vessel_id, inserted, len(positions) - inserted)
    return inserted


# ------------------------------------------------------------------ #
# Sync helpers
# ------------------------------------------------------------------ #

def sync_vessel(vessel_id: int, imo: str, date_from: date, date_to: date) -> dict:
    """Fetch and store positions for a specific date range.

    Records the attempt in vessel_sync_status (success or failure)
    via vessel_sync_repo.record_attempt — this replaces the old
    UPDATE on vessels.last_sync_utc (column dropped in migration
    m008).

    Returns:
        Summary dict with success, fetched, inserted counts. On
        failure, dict has success=False, fetched/inserted=0, and
        an "error" key with the error message.
    """
    # Import locally so this module doesn't pull in the repos at
    # import time (keeps the import graph clean against the older
    # legacy `from services.datalastic import sync_vessel` call
    # sites).
    from repositories import vessel_sync_repo

    try:
        positions = fetch_positions(imo, date_from, date_to)
        inserted  = store_positions(vessel_id, positions)

        # Record success — clears any prior failure message and
        # updates both last_attempt_utc and last_success_utc.
        try:
            vessel_sync_repo.record_attempt(
                vessel_id, "success", inserted=inserted,
            )
        except Exception:
            # Telemetry write failure must NOT cause the sync to
            # report failure. The positions ARE saved; we just lost
            # the bookkeeping row. Log and proceed.
            logger.exception(
                "Telemetry write failed for vessel_id=%d after "
                "successful sync (positions are saved).",
                vessel_id,
            )

        return {
            "success":  True,
            "fetched":  len(positions),
            "inserted": inserted,
            "skipped":  len(positions) - inserted,
        }

    except Exception as e:
        logger.exception("sync_vessel failed for vessel_id=%d", vessel_id)
        # Record the failure — preserves last_success_utc but updates
        # last_attempt_utc, sets status='failed', stores error msg.
        try:
            vessel_sync_repo.record_attempt(
                vessel_id, "failed", error=str(e),
            )
        except Exception:
            logger.exception(
                "Telemetry write failed for vessel_id=%d after "
                "failed sync.",
                vessel_id,
            )
        return {"success": False, "error": str(e), "fetched": 0, "inserted": 0}


def sync_live_vessel(vessel_id: int, imo: str) -> dict:
    """
    Sync the last 2 days for a live-monitored vessel.
    Fetches 2 days to safely handle day-boundary edge cases.
    Called by the daily scheduler.
    """
    today      = date.today()
    date_from  = today - timedelta(days=2)
    return sync_vessel(vessel_id, imo, date_from, today)