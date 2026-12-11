"""
database/migrations/m007_vessel_detection_params.py
----------------------------------------------------
Migration 007 — per-vessel detection parameters.

Adds four nullable override columns to `vessels`:

    detection_speed_threshold  REAL     NULL
    detection_radius_nm        REAL     NULL
    detection_min_days         INTEGER  NULL
    detection_gap_days         INTEGER  NULL

NULL means "use the global default from the app_settings table"
(detection_speed_threshold, detection_radius_nm, etc). A non-null
value means "this vessel has an override — use it instead of the
global."

This preserves the inheritance relationship: if you later change
a global default, vessels with NULL track the new default; vessels
that explicitly set their own value stay at that value. Storing
the current global as a snapshot on every vessel-add would freeze
each vessel at "whatever the global was that day," which is
behaviour we don't want.

Migration is additive-only — every existing vessel gets all four
columns = NULL, meaning their effective params don't change. The
get_detection_params() helper in vessel_repo resolves the override-
or-default chain.
"""

import sqlite3


VERSION = 7
NAME = "vessel_detection_params"


_COLUMNS = [
    ("detection_speed_threshold", "REAL"),
    ("detection_radius_nm",       "REAL"),
    ("detection_min_days",        "INTEGER"),
    ("detection_gap_days",        "INTEGER"),
]


def up(cursor: sqlite3.Cursor) -> None:
    """Add the four override columns (idempotent — checks each)."""
    for name, sql_type in _COLUMNS:
        if not _column_exists(cursor, "vessels", name):
            cursor.execute(
                f"ALTER TABLE vessels ADD COLUMN {name} {sql_type}"
            )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if ALL four columns are already on the vessels table."""
    existing = {r["name"] for r in
                cursor.execute("PRAGMA table_info(vessels)").fetchall()}
    return all(name in existing for name, _ in _COLUMNS)


def _column_exists(cursor: sqlite3.Cursor, table: str, column: str) -> bool:
    rows = cursor.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)