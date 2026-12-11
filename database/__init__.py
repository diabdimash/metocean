"""
database/
---------
Database connection management + schema migrations.

Public API:
    get_connection()    — returns a fresh sqlite3.Connection
    init_db()           — applies pending migrations (idempotent)
    get_setting(k)      — read one setting value
    set_setting(k, v)   — upsert one setting value
    get_all_settings()  — all settings as a dict
    DB_PATH             — absolute path to the SQLite file

Typical usage:
    from database import get_connection, init_db

    init_db()
    conn = get_connection()

Schema is defined under `database/migrations/`. See that package's
__init__.py for how to add a new migration.
"""

from database.connection import (
    DB_PATH,
    get_all_settings,
    get_connection,
    get_setting,
    init_db,
    set_setting,
)

__all__ = [
    "DB_PATH",
    "get_connection",
    "init_db",
    "get_setting",
    "set_setting",
    "get_all_settings",
]
