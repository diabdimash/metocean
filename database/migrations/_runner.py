"""
database/migrations/_runner.py
------------------------------
Versioned schema migration runner.

Walks the sibling files in this folder (m000_initial.py, m001_audit.py,
m002_rig_links.py, ...), sorts them by VERSION, and applies any that
haven't been applied yet.

Tracks applied versions in a `schema_migrations` table.

Safe to call on every application startup.

Backfill behavior (the critical piece)
--------------------------------------
An existing MetOcean database — one that was created before this
migration system existed — will have tables like `vessels`, `audit_log`,
`rig_links`, etc. but will NOT have a `schema_migrations` table.

If we naively run every migration's up() on such a database, we'd get
"table already exists" errors immediately.

To handle this, every migration module defines a `detect(cursor)`
function that returns True if the migration's effect is ALREADY visible
on the current database. On first run against a legacy DB, the runner:

    1. Creates the schema_migrations table
    2. For each migration, calls detect() — if True, marks it applied
       without running up()
    3. For remaining migrations, calls up() and records them

After the first run, schema_migrations is authoritative and detect() is
never called again.

Migration module contract
-------------------------
Each migration file must export:

    VERSION: int          — unique, strictly increasing integer
    NAME:    str          — short human-readable label, for logs
    def up(cursor) -> None        — apply the migration
    def detect(cursor) -> bool    — True if already applied on this DB

Migrations should only use SQL that's safe with SQLite. No `cursor.commit()`
inside up() — the runner commits once at the end of the full batch.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
import sqlite3
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The table we use to track which migrations have been applied. Created
# on first run if missing.
_TRACKING_TABLE = "schema_migrations"


@dataclass(frozen=True)
class _Migration:
    version: int
    name: str
    module: object


def run_pending(cursor: sqlite3.Cursor) -> int:
    """Apply any migrations that haven't yet been applied on this DB.

    Returns the number of migrations actually applied in this call.
    Does not commit — caller is expected to commit the containing
    transaction.
    """
    _ensure_tracking_table(cursor)

    migrations = _discover_migrations()
    if not migrations:
        logger.warning("No migration modules found")
        return 0

    applied = _load_applied_versions(cursor)

    # Legacy-database backfill: if tracking table is empty but some
    # migrations look applied (via detect()), record them as applied
    # without running up() again.
    if not applied:
        backfilled = _backfill_legacy_if_needed(cursor, migrations)
        if backfilled:
            applied = _load_applied_versions(cursor)

    # Apply anything still pending, in version order.
    count = 0
    for m in migrations:
        if m.version in applied:
            continue
        logger.info("Applying migration %03d — %s", m.version, m.name)
        try:
            m.module.up(cursor)
        except Exception:
            logger.exception(
                "Migration %03d (%s) FAILED — aborting",
                m.version, m.name,
            )
            raise
        cursor.execute(
            f"INSERT INTO {_TRACKING_TABLE} (version, name, applied_at) "
            f"VALUES (?, ?, datetime('now'))",
            (m.version, m.name),
        )
        count += 1

    if count:
        logger.info("Applied %d new migration(s)", count)
    else:
        logger.debug("No new migrations to apply")
    return count


def list_applied(cursor: sqlite3.Cursor) -> list[tuple[int, str, str]]:
    """Return the list of applied migrations as (version, name, applied_at).

    Used by diagnostics / the planned /admin view. Not called during
    normal app startup.
    """
    _ensure_tracking_table(cursor)
    rows = cursor.execute(
        f"SELECT version, name, applied_at FROM {_TRACKING_TABLE} "
        f"ORDER BY version ASC"
    ).fetchall()
    # Rows from sqlite3.Row-factory connections support index access,
    # but we coerce to tuples for caller simplicity.
    return [(int(r["version"]), str(r["name"]), str(r["applied_at"])) for r in rows]


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

def _ensure_tracking_table(cursor: sqlite3.Cursor) -> None:
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {_TRACKING_TABLE} (
            version     INTEGER PRIMARY KEY,
            name        TEXT    NOT NULL,
            applied_at  TEXT    NOT NULL DEFAULT (datetime('now'))
        )
        """
    )


def _load_applied_versions(cursor: sqlite3.Cursor) -> set[int]:
    rows = cursor.execute(
        f"SELECT version FROM {_TRACKING_TABLE}"
    ).fetchall()
    return {int(r["version"]) for r in rows}


def _discover_migrations() -> list[_Migration]:
    """Find and import every m*.py module in the current package.

    Returns a list sorted by VERSION ascending.
    """
    # Import the parent package so we can walk its files.
    pkg = importlib.import_module(__package__)
    out: list[_Migration] = []
    for info in pkgutil.iter_modules(pkg.__path__):
        name = info.name
        if not name.startswith("m") or name.startswith("_"):
            continue
        # Accept names like m000_initial, m001_audit, etc.
        mod = importlib.import_module(f"{__package__}.{name}")
        version = getattr(mod, "VERSION", None)
        label = getattr(mod, "NAME", name)
        if version is None or not hasattr(mod, "up"):
            logger.warning(
                "Skipping %s — not a valid migration module "
                "(missing VERSION or up())",
                name,
            )
            continue
        out.append(_Migration(version=int(version), name=str(label), module=mod))

    # Detect duplicate version numbers — programming error, fail loud.
    seen: set[int] = set()
    for m in out:
        if m.version in seen:
            raise RuntimeError(
                f"Duplicate migration VERSION {m.version} — check migration files"
            )
        seen.add(m.version)

    out.sort(key=lambda m: m.version)
    return out


def _backfill_legacy_if_needed(
    cursor: sqlite3.Cursor,
    migrations: list[_Migration],
) -> int:
    """Handle databases that pre-date the migration system.

    If `detect()` returns True for any migration, mark it (and all
    earlier ones, transitively) as applied without running up().

    We don't trust migrations to be strictly-ordered-detectable — a
    later migration might detect True without an earlier one's
    detect() also being True (e.g. if someone manually dropped a
    column). To be safe, we only backfill CONTIGUOUS detected versions
    starting from version 0. Any gap → we stop backfilling there and
    apply the rest normally.
    """
    if not migrations:
        return 0

    count = 0
    for m in migrations:
        detect_fn = getattr(m.module, "detect", None)
        if detect_fn is None:
            # No detect function — we can't verify, so stop here.
            break
        try:
            already_applied = bool(detect_fn(cursor))
        except Exception:
            logger.exception(
                "detect() for migration %03d (%s) raised — stopping backfill",
                m.version, m.name,
            )
            break
        if not already_applied:
            break
        # Record as applied — legacy-detected
        cursor.execute(
            f"INSERT INTO {_TRACKING_TABLE} (version, name, applied_at) "
            f"VALUES (?, ?, datetime('now'))",
            (m.version, m.name),
        )
        count += 1
        logger.info(
            "Detected migration %03d (%s) already applied — backfilled",
            m.version, m.name,
        )

    if count:
        logger.info(
            "Backfilled %d pre-existing migration(s) into tracking table",
            count,
        )
    return count
