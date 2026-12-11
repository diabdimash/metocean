"""
database/migrations/m010_merit_conflict_fields.py
--------------------------------------------------
Migration 010 — persist Merit-side conflict info on wells.

The sync engine computes conflict info (Merit op ID, dates, name) at
sync time but only carries them on the in-memory `WellSyncRow`
dataclass. They never reach the DB. Between syncs they're gone —
which means:

  * The dual timeline can't draw the conflict-side Merit bar
    (load_cached_sync returns conflict_merit_start=None).
  * The "Resolve conflict" dialog can't show Merit's dates or name
    without a live refresh first.
  * The conflict-side bar tooltip can't show Merit's actual well
    name, only the truncated op ID.

This migration adds four nullable columns to `wells`:
    merit_conflict_op_id        TEXT  -- the Merit op ID we considered
    merit_conflict_start        TEXT  -- YYYY-MM-DD (or NULL)
    merit_conflict_end          TEXT  -- YYYY-MM-DD or NULL for ongoing
    merit_conflict_well_name    TEXT  -- the Merit op's wellName

The sync engine writes these on conflict state and clears them
(sets NULL) on any non-conflict state.

Idempotent — checks for existing columns before adding.
"""

import sqlite3


VERSION = 10
NAME = "merit_conflict_fields"


def up(cursor: sqlite3.Cursor) -> None:
    """Add the conflict columns if they don't already exist."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(wells)"
    ).fetchall()}
    to_add = [
        ("merit_conflict_op_id",     "TEXT"),
        ("merit_conflict_start",     "TEXT"),
        ("merit_conflict_end",       "TEXT"),
        ("merit_conflict_well_name", "TEXT"),
    ]
    for name, type_ in to_add:
        if name not in cols:
            cursor.execute(
                f"ALTER TABLE wells ADD COLUMN {name} {type_}"
            )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if all four columns are present."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(wells)"
    ).fetchall()}
    return all(c in cols for c in (
        "merit_conflict_op_id",
        "merit_conflict_start",
        "merit_conflict_end",
        "merit_conflict_well_name",
    ))