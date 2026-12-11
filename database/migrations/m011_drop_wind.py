"""
database/migrations/m011_drop_wind.py
-------------------------------------
Migration 011 — drop the `max_wind_speed_kts` column from
`metocean_data`.

Why: wind speed isn't a field Merit's daily-report payload accepts,
and we previously showed it on the wells page only to push nothing
to Merit. Pulling and storing it from Stormglass on every fetch was
pure waste. After this migration:

  * Stormglass requests no longer include the `windSpeed` parameter
    (smaller API spend, faster responses).
  * The metocean_data table is one column lighter.
  * The /wells page sparklines and /wells/{id} stats/charts no
    longer include a Wind metric.

If Merit ever adds wind support, we'd add the column back in a new
migration and re-enable the Stormglass param. That's cheap; the
opposite (keeping a column we never use) is the silent tax.

This migration uses SQLite's table-recreate idiom (CREATE → INSERT
SELECT → DROP → RENAME). SQLite 3.35+ supports `ALTER TABLE … DROP
COLUMN` natively, but the recipe approach works on every version
and is the documented portable path. SQLite docs:
https://www.sqlite.org/lang_altertable.html#otheralter

Idempotent — checks for the column before recreating.
"""

import sqlite3


VERSION = 11
NAME = "drop_wind"


def up(cursor: sqlite3.Cursor) -> None:
    """Drop max_wind_speed_kts from metocean_data."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(metocean_data)"
    ).fetchall()}
    if "max_wind_speed_kts" not in cols:
        return  # Already dropped.

    # The table-recreate recipe.
    # 1. Make a new table with the desired schema (column omitted).
    cursor.execute("""
        CREATE TABLE metocean_data_new (
            id                      INTEGER PRIMARY KEY AUTOINCREMENT,
            well_id                 INTEGER NOT NULL REFERENCES wells(id),
            data_date               TEXT    NOT NULL,
            max_current_kts         REAL,
            max_wave_height_ft      REAL,
            wave_period_sec         REAL,
            hours_current_over_2kts REAL,
            raw_json                TEXT,
            fetched_utc             TEXT    NOT NULL DEFAULT (datetime('now')),
            UNIQUE(well_id, data_date)
        )
    """)

    # 2. Copy data over, omitting the wind column.
    cursor.execute("""
        INSERT INTO metocean_data_new (
            id, well_id, data_date,
            max_current_kts, max_wave_height_ft, wave_period_sec,
            hours_current_over_2kts, raw_json, fetched_utc
        )
        SELECT
            id, well_id, data_date,
            max_current_kts, max_wave_height_ft, wave_period_sec,
            hours_current_over_2kts, raw_json, fetched_utc
        FROM metocean_data
    """)

    # 3. Drop the old table and rename the new one into place.
    cursor.execute("DROP TABLE metocean_data")
    cursor.execute("ALTER TABLE metocean_data_new RENAME TO metocean_data")

    # 4. Recreate the index (dropped with the table).
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_metocean_well_id
        ON metocean_data(well_id)
    """)


def detect(cursor: sqlite3.Cursor) -> bool:
    """True if max_wind_speed_kts is already gone."""
    cols = {r["name"] for r in cursor.execute(
        "PRAGMA table_info(metocean_data)"
    ).fetchall()}
    return "max_wind_speed_kts" not in cols