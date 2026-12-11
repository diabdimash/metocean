"""
database/migrations/m002_rig_links.py
-------------------------------------
Migration 002 — rig_links table.

Connects MetOcean vessels to Merit rigs, and stores the rig-level
configuration values needed to create operations in Merit (bop_height,
slip_joint_*, rkb_*, etc.).

One-to-one: each MetOcean vessel can link to at most one Merit rig,
and each Merit rig can be linked by at most one vessel. Enforced by
UNIQUE constraints.
"""

import sqlite3


VERSION = 2
NAME = "rig_links"


def up(cursor: sqlite3.Cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS rig_links (
            id                              INTEGER PRIMARY KEY AUTOINCREMENT,

            metocean_vessel_id              INTEGER NOT NULL UNIQUE,
            merit_rig_id                    TEXT    NOT NULL UNIQUE,
            merit_rig_name                  TEXT    NOT NULL,

            -- Rig-level defaults, all required for a Merit 'create operation'
            default_operator_id             INTEGER NOT NULL,
            default_operator_name           TEXT    NOT NULL DEFAULT '',
            default_bop_height              REAL    NOT NULL,
            default_slip_joint_length       REAL    NOT NULL,
            default_slip_joint_stroke       REAL    NOT NULL,
            default_rkb_to_wellhead         REAL    NOT NULL,
            default_rkb_to_flexball         REAL    NOT NULL,
            default_flexball_to_telescope   REAL    NOT NULL,

            -- Audit trail
            linked_by_email                 TEXT    NOT NULL,
            linked_at_utc                   TEXT    NOT NULL
                                                    DEFAULT (datetime('now')),
            updated_at_utc                  TEXT    NOT NULL
                                                    DEFAULT (datetime('now')),

            FOREIGN KEY (metocean_vessel_id) REFERENCES vessels(id)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_rig_links_vessel "
        "ON rig_links(metocean_vessel_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_rig_links_rig "
        "ON rig_links(merit_rig_id)"
    )


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if rig_links exists."""
    row = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='rig_links'"
    ).fetchone()
    return row is not None
