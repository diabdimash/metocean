"""
database/migrations/
--------------------
Versioned schema migrations.

Each file `mNNN_slug.py` defines one migration. See `_runner.py` for
the module contract and the backfill logic for legacy databases.

Adding a new migration
----------------------
1. Create `database/migrations/mNNN_description.py` with the next
   unused version number (e.g. m004_some_feature.py).
2. Fill in VERSION, NAME, up(cursor), detect(cursor).
3. Restart the app — the runner will pick it up and apply it on
   next startup.

Never edit an applied migration. If you need to change something a
previous migration set up, add a new migration.
"""

from database.migrations._runner import list_applied, run_pending

__all__ = ["run_pending", "list_applied"]
