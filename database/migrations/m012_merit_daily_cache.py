"""
database/migrations/m012_merit_daily_cache.py
----------------------------------------------
Migration 012 — cache Merit's daily-report data per well.

Why
---

The merit_sync engine already fetches Merit's daily reports for
every synced well (to count missing days) and for every conflict
well (to know which Merit op is the conflict candidate). Today we
throw away everything except the date set. This migration adds the
table that captures the response so the UI can show Merit's view
of each well side-by-side with ours on the wells page and on
/wells/{id} without making new Merit calls at render time.

Scope:
  * Just the 4 weather fields we push: max_surface_current,
    max_wave_height, wave_period, current_duration. (Merit's
    drilling fields — riser_angle, overpull, mud_weight, etc. —
    are out of scope; we never write them so the comparison
    isn't symmetric.)
  * One row per (well_id, data_date). Replace-all on each sync
    so the cache mirrors Merit's current state exactly.
  * `merit_op_id` is stored alongside the well_id so we can tell
    "which Merit op did this row come from" — important for
    conflict wells where the row might be from a candidate op
    that isn't the well's synced op.

Schema:

    merit_daily_reports
        id                    INTEGER PK
        well_id               INTEGER FK → wells(id)
        merit_op_id           TEXT    — Merit's operation UUID
                                        (synced op for synced
                                        wells, conflict candidate
                                        for conflict wells)
        merit_daily_id        TEXT    — Merit's per-row UUID, if
                                        present; null otherwise
        data_date             TEXT    — YYYY-MM-DD
        max_surface_current   REAL
        max_wave_height       REAL
        wave_period           REAL
        current_duration      REAL
        fetched_utc           TEXT    — when we cached this row
        UNIQUE(well_id, data_date)

Idempotent — checks for table existence before creating.
"""

import sqlite3


VERSION = 12
NAME = "merit_daily_cache"


def up(cursor: sqlite3.Cursor) -> None:
    """Create the merit_daily_reports table + index."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS merit_daily_reports (
            id                    INTEGER PRIMARY KEY AUTOINCREMENT,
            well_id               INTEGER NOT NULL REFERENCES wells(id),
            merit_op_id           TEXT    NOT NULL,
            merit_daily_id        TEXT,
            data_date             TEXT    NOT NULL,
            max_surface_current   REAL,
            max_wave_height       REAL,
            wave_period           REAL,
            current_duration      REAL,
            fetched_utc           TEXT    NOT NULL DEFAULT (datetime('now')),
            UNIQUE(well_id, data_date)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_merit_dailies_well_id
        ON merit_daily_reports(well_id)
    """)


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if merit_daily_reports table already exists."""
    row = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='merit_daily_reports'"
    ).fetchone()
    return row is not None