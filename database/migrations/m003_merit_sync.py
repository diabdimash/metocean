"""
database/migrations/m003_merit_sync.py
--------------------------------------
Migration 003 — Merit sync state columns.

Adds columns to existing tables:
    wells.merit_operation_id
    wells.merit_sync_state
    wells.merit_last_synced_at
    wells.merit_first_pushed_at
    rig_links.last_sync_check_at
    rig_links.last_sync_merit_op_count

Plus two indexes on wells for the common lookup shapes.

This migration is additive-only. No data is changed, no columns are
removed. Existing rows have NULL values for the new columns until the
user triggers a sync refresh.
"""

import sqlite3


VERSION = 3
NAME = "merit_sync"


# (table, column, column_def) — we ALTER TABLE ADD COLUMN each
_COLUMNS = [
    ("wells",     "merit_operation_id",       "TEXT"),
    ("wells",     "merit_sync_state",         "TEXT"),
    ("wells",     "merit_last_synced_at",     "TEXT"),
    ("wells",     "merit_first_pushed_at",    "TEXT"),
    ("rig_links", "last_sync_check_at",       "TEXT"),
    ("rig_links", "last_sync_merit_op_count", "INTEGER"),
]


def up(cursor: sqlite3.Cursor) -> None:
    # ALTER TABLE ADD COLUMN is not idempotent in SQLite — fails if the
    # column exists. Check first, add only missing.
    for table, col, col_def in _COLUMNS:
        if not _column_exists(cursor, table, col):
            cursor.execute(
                f"ALTER TABLE {table} ADD COLUMN {col} {col_def}"
            )

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wells_merit_operation_id "
        "ON wells(merit_operation_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wells_merit_sync_state "
        "ON wells(merit_sync_state)"
    )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if the merit_sync_state column exists on wells.

    Using one of the columns as the sentinel. If it's there, this
    migration has been applied.
    """
    return _column_exists(cursor, "wells", "merit_sync_state")


def _column_exists(cursor: sqlite3.Cursor, table: str, column: str) -> bool:
    rows = cursor.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)
