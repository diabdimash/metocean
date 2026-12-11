"""
database/migrations/m004_ongoing_wells.py
-----------------------------------------
Migration 004 — wells.is_ongoing column.

Introduces "ongoing" as a first-class state for wells. A well is ongoing
when the vessel is still on station — detection has not observed a
departure (i.e. no later cluster has formed for this vessel).

Storage convention after this migration:

    is_ongoing = 1  +  confirmed_end IS NULL    → ongoing confirmed well
                                                  (vessel still drilling)

    is_ongoing = 0  +  confirmed_end = 'YYYY-MM-DD' → closed confirmed well

    Pending wells start with whatever detection produced. Detection
    produces is_ongoing=1 with confirmed_end NULL when the cluster is
    the latest for the vessel AND within `detection_gap_days` of today.

Why both a boolean AND a nullable end date?
    The end date being NULL alone isn't enough to distinguish "ongoing"
    from "we haven't yet edited this." The boolean makes the intent
    explicit so queries and UI can decide unambiguously.

This migration is additive-only — no existing data is touched. All
existing rows get is_ongoing=0 by default (matching their non-NULL
confirmed_end / detected_end). Detection will determine which currently-
confirmed wells should be flipped to ongoing on its next run; users can
re-confirm wells with the ongoing checkbox in the UI.
"""

import sqlite3


VERSION = 4
NAME = "ongoing_wells"


def up(cursor: sqlite3.Cursor) -> None:
    """Add the is_ongoing column."""
    if not _column_exists(cursor, "wells", "is_ongoing"):
        cursor.execute(
            "ALTER TABLE wells ADD COLUMN is_ongoing INTEGER NOT NULL DEFAULT 0"
        )

    # Partial index — most wells aren't ongoing, so the index stays tiny
    # and serves the "find ongoing wells for vessel X" query cheaply.
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wells_ongoing "
        "ON wells(vessel_id) WHERE is_ongoing = 1"
    )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if the is_ongoing column already exists on wells."""
    return _column_exists(cursor, "wells", "is_ongoing")


def _column_exists(cursor: sqlite3.Cursor, table: str, column: str) -> bool:
    rows = cursor.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)