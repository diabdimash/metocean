"""
database/migrations/m008_vessel_sync_status.py
-----------------------------------------------
Migration 008 — split sync telemetry off `vessels` into its own table.

`vessels` was accumulating columns of two different shapes:
  * vessel identity + user configuration (rare writes, semi-permanent)
  * sync telemetry (frequent writes by the scheduler)

This migration splits telemetry into `vessel_sync_status`. Each vessel
gets one row that's UPSERTed on every sync attempt. The old
`last_sync_utc` column on `vessels` is dropped after its values are
copied over to `vessel_sync_status.last_success_utc` (clearer name —
that column was specifically "last SUCCESSFUL sync", though the name
didn't say so).

After migration, sync recording flows through `vessel_sync_repo`
instead of UPDATE-ing the vessels table.

Schema layout:

    vessel_sync_status (
      vessel_id          PRIMARY KEY → vessels(id) ON DELETE CASCADE
      last_success_utc   ISO 8601 string, null if never succeeded
      last_attempt_utc   ISO 8601 string, null if never attempted
      last_status        'success' | 'failed' | NULL
      last_error         brief error message (failed status only)
      last_inserted      positions inserted on last successful sync
    )

Notes:
  * SQLite 3.35+ supports ALTER TABLE DROP COLUMN; we rely on that.
    Production deployments must ship Python 3.10+ which bundles
    SQLite ≥ 3.35.
  * ON DELETE CASCADE means if a vessel is hard-deleted, its sync
    history goes with it. (Today vessels are soft-deleted via
    active=0, so this is forward-looking.)
"""

import sqlite3


VERSION = 8
NAME = "vessel_sync_status"


def up(cursor: sqlite3.Cursor) -> None:
    """Idempotent: create table, copy data, drop the old column."""
    # 1) Create the new table.
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS vessel_sync_status (
            vessel_id          INTEGER PRIMARY KEY,
            last_success_utc   TEXT,
            last_attempt_utc   TEXT,
            last_status        TEXT,
            last_error         TEXT,
            last_inserted      INTEGER,
            FOREIGN KEY (vessel_id) REFERENCES vessels(id)
                ON DELETE CASCADE
        )
        """
    )

    # 2) Copy existing last_sync_utc into the new table — but only
    #    if the column still exists on vessels (idempotency).
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(vessels)"
    ).fetchall()}
    if "last_sync_utc" in cols:
        # Treat any existing last_sync_utc as a past SUCCESS — that's
        # what it meant under the old schema (only success ever wrote
        # to it). Vessels with NULL stay NULL.
        cursor.execute(
            """
            INSERT OR IGNORE INTO vessel_sync_status
                (vessel_id, last_success_utc, last_attempt_utc,
                 last_status)
            SELECT id, last_sync_utc, last_sync_utc,
                   CASE WHEN last_sync_utc IS NOT NULL
                        THEN 'success' ELSE NULL END
            FROM vessels
            """
        )
        # 3) Drop the now-redundant column.
        cursor.execute("ALTER TABLE vessels DROP COLUMN last_sync_utc")

    # 4) Ensure every active vessel has a vessel_sync_status row
    #    (even ones that never had last_sync_utc set). Some places
    #    in code will look up status by vessel_id and expect at most
    #    one row; we keep the contract clean by guaranteeing one
    #    row per vessel from migration time onward.
    cursor.execute(
        """
        INSERT OR IGNORE INTO vessel_sync_status (vessel_id)
        SELECT id FROM vessels
        """
    )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if the new table exists AND the old column is gone."""
    has_table = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='vessel_sync_status'"
    ).fetchone() is not None
    if not has_table:
        return False
    vessel_cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(vessels)"
    ).fetchall()}
    return "last_sync_utc" not in vessel_cols