"""
database/migrations/m006_proposals.py
=====================================
Migration 006 — proposals table.

Creates a single new table to persist extension proposals (forward,
backward, reopen) across detection runs. This is the foundation of
the proposal/notification feature: ignored proposals are remembered,
re-detected proposals dedupe in place, and a badge count can sum
outstanding work.

NO EXISTING TABLE IS MODIFIED. The migration is fully additive — it
can't touch existing data even theoretically.

DESIGN ANCHORS (see the conversation for the full reasoning)

  * Identity is (confirmed_well_id, direction). Both are stable:
    confirmed wells aren't churned by detection, and direction is one
    of three fixed values. UNIQUE constraint enforces this — no
    duplicates possible.

  * pending_well_id is deliberately NOT stored. Pending wells are
    deleted-and-reinserted on every detection run, so storing their
    ids would orphan every proposal. The pending well is transient
    evidence consumed by sync_from_detection, never a stored ref.

  * Payload stores ABSOLUTE target dates (new_end / new_start /
    last_seen_day), never relative offsets. Absolute payloads can't
    drift between proposal-creation and accept. extra_days is kept
    as a display field only — recomputed on each sync, never used
    for the accept's date math.

  * FK cascade on the confirmed_well_id removes proposals
    automatically when the underlying well is deleted. No dangling
    rows.

  * status is one of: 'active' | 'ignored' | 'accepted'.
    There is no 'stale' state — proposals not re-produced by a
    detection run are simply deleted.

INDEXES

  * UNIQUE(confirmed_well_id, direction) — the identity key. Also
    serves as the lookup index for the sync upsert.
  * idx_proposals_status — the badge count query reads everything
    where status IN ('active','ignored') across all vessels.
  * idx_proposals_vessel — the per-vessel UI reads filter by
    vessel_id.

The columns vessel_id and confirmed_well_id are both foreign keys
even though vessel_id is technically derivable from the well. Keeping
it denormalised lets the vessel-scoped reads avoid a join, and lets
ON DELETE CASCADE work from either direction.
"""

import sqlite3


VERSION = 6
NAME = "proposals"


_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS proposals (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    vessel_id         INTEGER NOT NULL,
    confirmed_well_id INTEGER NOT NULL,
    direction         TEXT NOT NULL
                          CHECK (direction IN ('forward','backward','reopen')),
    status            TEXT NOT NULL DEFAULT 'active'
                          CHECK (status IN ('active','ignored','accepted')),
    extra_days        INTEGER,
    payload           TEXT NOT NULL DEFAULT '{}',
    first_seen_utc    TEXT NOT NULL,
    last_seen_utc     TEXT NOT NULL,
    resolved_utc      TEXT,
    FOREIGN KEY (vessel_id)         REFERENCES vessels(id) ON DELETE CASCADE,
    FOREIGN KEY (confirmed_well_id) REFERENCES wells(id)   ON DELETE CASCADE,
    UNIQUE (confirmed_well_id, direction)
);
"""

_INDEX_STATUS_SQL = """
CREATE INDEX IF NOT EXISTS idx_proposals_status
    ON proposals (status);
"""

_INDEX_VESSEL_SQL = """
CREATE INDEX IF NOT EXISTS idx_proposals_vessel
    ON proposals (vessel_id, status);
"""


def up(cursor: sqlite3.Cursor) -> None:
    """Create the proposals table and its indexes.

    The runner commits once at the end of the batch — we don't commit
    here. The runner's cursor has row_factory set.
    """
    cursor.execute(_CREATE_SQL)
    cursor.execute(_INDEX_STATUS_SQL)
    cursor.execute(_INDEX_VESSEL_SQL)


def detect(cursor: sqlite3.Cursor) -> bool:
    """True iff the proposals table already exists.

    Used for legacy-DB backfill — if some prior path created the
    table by hand, this lets the runner mark m006 applied without
    trying to re-run up().
    """
    row = cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type='table' AND name='proposals'"
    ).fetchone()
    return row is not None