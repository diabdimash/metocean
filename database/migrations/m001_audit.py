"""
database/migrations/m001_audit.py
---------------------------------
Migration 001 — audit_log table.

Append-only record of every user-triggered write. Used across every
feature area, so it gets its own migration rather than living inside
any single feature's schema.
"""

import sqlite3


VERSION = 1
NAME = "audit"


def up(cursor: sqlite3.Cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp_utc   TEXT    NOT NULL DEFAULT (datetime('now')),
            user_email      TEXT    NOT NULL,
            action          TEXT    NOT NULL,
            target_type     TEXT,
            target_id       TEXT,
            success         INTEGER NOT NULL DEFAULT 1,
            details_json    TEXT,
            error_message   TEXT
        )
    """)
    # Indexes support the three query shapes the viewer will use:
    # "what did user X do", "what happened to thing Y", "what recently".
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_user "
        "ON audit_log(user_email)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_action "
        "ON audit_log(action)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_target "
        "ON audit_log(target_type, target_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_time "
        "ON audit_log(timestamp_utc)"
    )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if audit_log exists."""
    row = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='audit_log'"
    ).fetchone()
    return row is not None
