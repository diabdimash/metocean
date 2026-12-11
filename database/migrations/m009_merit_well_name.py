"""
database/migrations/m009_merit_well_name.py
--------------------------------------------
Migration 009 — store Merit's well name on each well for name-mismatch
detection.

The sync engine matches MetOcean wells to Merit operations by DATE.
Date-match success does not imply name-match — Merit might have
"Unknown Well Test" while MetOcean has "Unknown Well". The user has
no way to see this without opening Merit's UI.

This migration adds one column:
    wells.merit_well_name  TEXT  -- name as Merit reported it on last
                                    successful sync match; NULL when
                                    not synced or no match found.

The wells page compares this against
wells.well_name on synced rows and renders a small "name differs"
indicator when they don't match. The indicator is passive — the
sync state stays 'synced_current' / 'synced_new_data' because the
data is in sync; only metadata differs.

Forward-only — drop is reversible via ALTER TABLE DROP COLUMN
(SQLite 3.35+) but we don't ship a down() because we don't need
rollback for a nullable additive column.
"""

import sqlite3


VERSION = 9
NAME = "merit_well_name"


def up(cursor: sqlite3.Cursor) -> None:
    """Idempotent: add the column if it doesn't already exist."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(wells)"
    ).fetchall()}
    if "merit_well_name" not in cols:
        cursor.execute(
            "ALTER TABLE wells ADD COLUMN merit_well_name TEXT"
        )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if the column already exists."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(wells)"
    ).fetchall()}
    return "merit_well_name" in cols