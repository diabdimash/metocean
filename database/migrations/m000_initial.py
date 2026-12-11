"""
database/migrations/m000_initial.py
-----------------------------------
Baseline schema: vessels, positions, wells, metocean_data, settings,
analysis_jobs, upload_log.

These tables existed before the migration system was introduced, so on
legacy databases detect() returns True and the runner backfills this
version into schema_migrations without re-running up().

On a fresh machine, up() creates all baseline tables + indexes + seeds
default settings.

Everything that follows (audit, rig_links, merit_sync) is a separate
migration file.
"""

import sqlite3


VERSION = 0
NAME = "initial"


def up(cursor: sqlite3.Cursor) -> None:
    """Create baseline tables on a fresh database."""

    # ── Vessels ──────────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS vessels (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT    NOT NULL,
            imo             TEXT    UNIQUE NOT NULL,
            mmsi            TEXT,
            vessel_type     TEXT,
            flag            TEXT,
            active          INTEGER NOT NULL DEFAULT 1,
            live_monitoring INTEGER NOT NULL DEFAULT 0,
            last_sync_utc   TEXT,
            created_utc     TEXT    NOT NULL DEFAULT (datetime('now'))
        )
    """)

    # ── Analysis jobs (backdate requests) ────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS analysis_jobs (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            vessel_id       INTEGER NOT NULL REFERENCES vessels(id),
            date_from       TEXT    NOT NULL,
            date_to         TEXT    NOT NULL,
            status          TEXT    NOT NULL DEFAULT 'pending',
            wells_found     INTEGER          DEFAULT 0,
            error_message   TEXT,
            created_utc     TEXT    NOT NULL DEFAULT (datetime('now')),
            completed_utc   TEXT
        )
    """)

    # ── Positions ────────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS positions (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            vessel_id    INTEGER NOT NULL REFERENCES vessels(id),
            lat          REAL    NOT NULL,
            lon          REAL    NOT NULL,
            speed        REAL,
            course       REAL,
            heading      REAL,
            destination  TEXT,
            position_utc TEXT    NOT NULL,
            fetched_utc  TEXT    NOT NULL DEFAULT (datetime('now'))
        )
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_vessel_time
        ON positions(vessel_id, position_utc)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_positions_vessel_id
        ON positions(vessel_id)
    """)

    # ── Wells ────────────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wells (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            vessel_id       INTEGER NOT NULL REFERENCES vessels(id),
            analysis_job_id INTEGER REFERENCES analysis_jobs(id),
            well_name       TEXT,
            lat             REAL    NOT NULL,
            lon             REAL    NOT NULL,
            detected_start  TEXT    NOT NULL,
            detected_end    TEXT,
            confirmed_start TEXT,
            confirmed_end   TEXT,
            duration_days   INTEGER,
            status          TEXT    NOT NULL DEFAULT 'pending',
            confidence      REAL,
            notes           TEXT,
            created_utc     TEXT    NOT NULL DEFAULT (datetime('now')),
            confirmed_utc   TEXT
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_wells_vessel_id
        ON wells(vessel_id)
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_wells_status
        ON wells(status)
    """)

    # ── Metocean data ────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS metocean_data (
            id                      INTEGER PRIMARY KEY AUTOINCREMENT,
            well_id                 INTEGER NOT NULL REFERENCES wells(id),
            data_date               TEXT    NOT NULL,
            max_current_kts         REAL,
            max_wave_height_ft      REAL,
            wave_period_sec         REAL,
            max_wind_speed_kts      REAL,
            hours_current_over_2kts REAL,
            raw_json                TEXT,
            fetched_utc             TEXT    NOT NULL DEFAULT (datetime('now')),
            UNIQUE(well_id, data_date)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_metocean_well_id
        ON metocean_data(well_id)
    """)

    # ── Upload log ───────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS upload_log (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            well_id      INTEGER NOT NULL REFERENCES wells(id),
            data_date    TEXT    NOT NULL,
            status       TEXT    NOT NULL,
            message      TEXT,
            uploaded_utc TEXT    NOT NULL DEFAULT (datetime('now'))
        )
    """)

    # ── Settings ─────────────────────────────────────────────────
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    # Default settings are seeded by database.connection._seed_default_settings
    # after all migrations run. That function runs on every init_db() call
    # and uses INSERT OR IGNORE, so it backfills new default keys without
    # overwriting existing values.


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if this migration's effect is already on the database.

    Test: does the `vessels` table exist? If yes, this migration has
    been applied (either by legacy core/database.py init_db, or by a
    previous run of up()).
    """
    row = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='vessels'"
    ).fetchone()
    return row is not None
