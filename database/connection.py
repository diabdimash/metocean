"""
database/connection.py
----------------------
SQLite connection management + legacy settings helpers.

This module replaces the old `core/database.py`. It no longer owns
any schema — all table definitions live under `database/migrations/`.

`init_db()` now just opens a connection and asks the migration runner
to apply any pending migrations.

Public exports (preserved for backwards compatibility):
    DB_PATH              — absolute path to metocean.db
    get_connection()     — returns a fresh sqlite3.Connection
    db_connection()      — context manager wrapping get_connection()
                           with try/finally close (preferred for new code)
    init_db()            — runs pending migrations
    get_setting(key)     — reads one setting
    set_setting(k, v)    — upserts one setting
    get_all_settings()   — returns all settings as dict
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3

logger = logging.getLogger(__name__)


# Database lives at the project root — one level up from this package.
#   project_root/database/connection.py  →  project_root/metocean.db
DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "metocean.db")
)


# Busy-wait budget in milliseconds. SQLite is single-writer; a concurrent
# writer (e.g. the scheduler's detection batch holding the lock) makes
# every other write block until either the lock is released OR this
# timeout expires. The Python `sqlite3` module's default is 5,000 ms,
# which is too tight under realistic load:
#
#   * The startup catch-up syncs N vessels sequentially with a 1 s gap
#     between each and a few hundred milliseconds of DB writes per
#     vessel. For N=9, the writer-side work alone is ~10–15 seconds —
#     comfortably past 5 s.
#   * A detection batch saving 10 wells, plus a proposal sync that
#     writes ~30 rows, can run a single transaction for several
#     seconds against a fragmented WAL.
#
# 30 seconds is generous enough that scheduler-vs-UI contention almost
# never surfaces as `OperationalError: database is locked`, but short
# enough that a genuinely stuck connection (e.g. a forgotten BEGIN)
# still fails loudly rather than hanging forever.
_BUSY_TIMEOUT_MS = 30_000


# ──────────────────────────────────────────────────────────────────
# Connection
# ──────────────────────────────────────────────────────────────────

def get_connection() -> sqlite3.Connection:
    """Return a new SQLite connection with sensible defaults.

    - WAL mode: allows concurrent readers with a single writer
    - busy_timeout: wait this long for a lock before raising
                    `OperationalError: database is locked`
    - Foreign keys: enforced
    - Row factory: rows behave like dicts (sqlite3.Row)
    - synchronous=NORMAL: fast writes, still safe under WAL

    Prefer `db_connection()` (a context manager) in new code so the
    connection is always closed even when an exception propagates.
    """
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
    return conn


@contextlib.contextmanager
def db_connection():
    """Context-manager wrapper around `get_connection()`.

    Guarantees the connection is closed on every exit path including
    exceptions, which the bare `get_connection()` pattern (open → run
    → close) does NOT, since the `close()` call is skipped when any
    intermediate statement raises.

    Usage:
        with db_connection() as conn:
            row = conn.execute("SELECT * FROM ...").fetchone()
            # If anything in here raises, the connection still closes.

    For writes, the caller still owns `conn.commit()` — this manager
    only handles the close, not the transaction boundary.
    """
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


# ──────────────────────────────────────────────────────────────────
# Schema initialisation
# ──────────────────────────────────────────────────────────────────


def init_db() -> None:
    """Apply any pending migrations, then seed default settings.

    Idempotent — safe on every startup.

    On a fresh machine, this creates every table (via m000_initial and
    subsequent migrations). On a legacy machine (tables exist but no
    schema_migrations), the runner backfills the tracking table on
    first call. On an up-to-date machine, it does nothing.

    Default settings are seeded via INSERT OR IGNORE after migrations
    run, so that existing user values are never overwritten but any
    new keys the app expects get backfilled.
    """
    # Local import — avoids a circular dependency at module load time,
    # and keeps this module importable for unit tests that mock the DB.
    from database.migrations import run_pending

    with db_connection() as conn:
        cursor = conn.cursor()
        run_pending(cursor)
        _seed_default_settings(cursor)
        conn.commit()
    logger.info("Database ready at %s", DB_PATH)


# Default values for the settings table. Keys are seeded on every
# init_db() call via INSERT OR IGNORE — existing values are preserved.
# This runs AFTER migrations, so the settings table is guaranteed
# to exist.
_DEFAULT_SETTINGS: dict[str, str] = {
    "datalastic_api_key":        "",
    "stormglass_api_key":        "",
    "detection_speed_threshold": "0.5",
    "detection_radius_nm":       "0.3",
    "detection_min_days":        "7",
    "detection_gap_days":        "5",
}


def _seed_default_settings(cursor) -> None:
    """Insert any missing default settings. Idempotent."""
    for key, value in _DEFAULT_SETTINGS.items():
        cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            (key, value),
        )


# ──────────────────────────────────────────────────────────────────
# Settings helpers (read/write a single key)
# ──────────────────────────────────────────────────────────────────


def get_setting(key: str) -> str:
    """Read a single settings value, empty string if missing."""
    with db_connection() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key=?", (key,)
        ).fetchone()
        return (row["value"] if row else "") or ""


def set_setting(key: str, value: str) -> None:
    """Upsert a single settings value."""
    with db_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()


def get_all_settings() -> dict[str, str]:
    """Return all settings as a {key: value} dict."""
    with db_connection() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: (r["value"] or "") for r in rows}