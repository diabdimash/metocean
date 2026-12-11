"""
repositories/vessel_sync_repo.py
---------------------------------
Read/write access to `vessel_sync_status`.

Per-vessel sync telemetry — separated from the `vessels` table in
migration m008 because telemetry has a different update cadence
(every sync attempt) and lifecycle (per-attempt overwriting) than
vessel identity and configuration.

Schema (one row per vessel, vessel_id as PK):

    vessel_id          int        — PK, FK → vessels(id)
    last_success_utc   str|None   — last sync that completed OK
    last_attempt_utc   str|None   — most recent sync attempt
                                     regardless of outcome
    last_status        str|None   — 'success' | 'failed' | NULL
    last_error         str|None   — error message (failed status only)
    last_inserted      int|None   — positions inserted on last success

There is intentionally NO history. Each sync attempt OVERWRITES the
row for that vessel. If per-attempt history is needed later, add a
separate `vessel_sync_attempts` append-only table; this current-state
table can be re-derived from history at any time.
"""

from datetime import datetime, timezone

from database import get_connection


# ── Read helpers ───────────────────────────────────────────────────


def get(vessel_id: int) -> dict | None:
    """Return the sync status for one vessel, or None if no row.

    Newly-added vessels get a row via migration / on vessel-create
    (see ensure_row below) so in practice this returns a dict for
    every active vessel — but defensive None handling is safer for
    callers that don't know.
    """
    if vessel_id is None:
        return None
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM vessel_sync_status WHERE vessel_id = ?",
            (int(vessel_id),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_many(vessel_ids: list[int] | None = None) -> list[dict]:
    """Return status rows for several vessels in one query.

    If vessel_ids is None, returns ALL rows (admin page).
    Order is stable on vessel_id ascending so callers can match
    against a sorted vessel list without re-sorting.
    """
    conn = get_connection()
    try:
        if vessel_ids is None:
            rows = conn.execute(
                "SELECT * FROM vessel_sync_status ORDER BY vessel_id"
            ).fetchall()
        else:
            if not vessel_ids:
                return []
            placeholders = ",".join("?" for _ in vessel_ids)
            rows = conn.execute(
                f"SELECT * FROM vessel_sync_status "
                f"WHERE vessel_id IN ({placeholders}) "
                f"ORDER BY vessel_id",
                [int(v) for v in vessel_ids],
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Write helpers ──────────────────────────────────────────────────


def ensure_row(vessel_id: int) -> None:
    """Insert a blank status row for a vessel if one doesn't exist.

    Called from vessel_repo.create so newly-added vessels start with
    a status row (rather than missing one until the first sync
    attempt). Idempotent — INSERT OR IGNORE keeps existing rows.

    Foreign key constraint is enforced (PRAGMA foreign_keys=ON), so
    passing a non-existent vessel_id will raise IntegrityError.
    Callers must only ensure_row for valid vessel ids.
    """
    conn = get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO vessel_sync_status (vessel_id) "
            "VALUES (?)",
            (int(vessel_id),),
        )
        conn.commit()
    finally:
        conn.close()


def record_attempt(
    vessel_id: int,
    status: str,
    *,
    error: str | None = None,
    inserted: int | None = None,
) -> None:
    """Record one sync attempt for a vessel.

    Args:
        vessel_id: PK of the vessel.
        status:    'success' or 'failed'. Anything else is treated as
                   'failed' to avoid silent miscoding.
        error:     short error message — captured when status='failed';
                   ignored on success. Long stack traces should be
                   logged separately; this column is for human glance
                   on the admin page.
        inserted:  positions inserted by this sync — captured only on
                   success; null on failure.

    Behaviour:
        * `last_attempt_utc` is always updated to now (UTC ISO).
        * `last_status` is always updated.
        * `last_error` is set to `error` on failure, NULL on success
          (we clear stale error messages so the admin page doesn't
          show last failure indefinitely after a recovery).
        * `last_success_utc` and `last_inserted` are updated only on
          success — failed attempts don't disturb the last-known-good
          timestamp.

    Uses UPSERT (INSERT … ON CONFLICT) so the function works whether
    or not a row already exists for the vessel.
    """
    now = datetime.now(timezone.utc).isoformat()
    is_success = (status == "success")
    norm_status = "success" if is_success else "failed"

    conn = get_connection()
    try:
        if is_success:
            conn.execute(
                """
                INSERT INTO vessel_sync_status
                    (vessel_id, last_attempt_utc, last_success_utc,
                     last_status, last_error, last_inserted)
                VALUES (?, ?, ?, 'success', NULL, ?)
                ON CONFLICT(vessel_id) DO UPDATE SET
                    last_attempt_utc = excluded.last_attempt_utc,
                    last_success_utc = excluded.last_success_utc,
                    last_status      = 'success',
                    last_error       = NULL,
                    last_inserted    = excluded.last_inserted
                """,
                (int(vessel_id), now, now,
                 int(inserted) if inserted is not None else None),
            )
        else:
            # Failed — preserve last_success_utc + last_inserted from
            # whatever the row already had (don't touch them).
            conn.execute(
                """
                INSERT INTO vessel_sync_status
                    (vessel_id, last_attempt_utc, last_status,
                     last_error)
                VALUES (?, ?, 'failed', ?)
                ON CONFLICT(vessel_id) DO UPDATE SET
                    last_attempt_utc = excluded.last_attempt_utc,
                    last_status      = 'failed',
                    last_error       = excluded.last_error
                """,
                (int(vessel_id), now,
                 (error or "")[:500]),  # cap stored error length
            )
        conn.commit()
    finally:
        conn.close()