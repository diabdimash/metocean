"""
repositories/rig_link_repo.py
-----------------------------
CRUD for the `rig_links` table.

Responsibilities (kept narrow — no Merit API knowledge here):
    * Insert a new rig link
    * Load a link by vessel_id or merit_rig_id
    * Update the rig-level defaults on an existing link
    * Delete a link (unlink)
    * List all links (for display in a future admin view)

All functions operate on a simple dataclass (`RigLink`) so callers deal
in typed objects rather than row dicts. UI/service code never touches
SQL directly.

Design notes:
    * `find_by_vessel_id` returns None if no link exists — used for
      "is this vessel linked?" checks.
    * `find_by_rig_id` is the other direction — used to warn "this
      Merit rig is already linked to a different vessel".
    * `upsert_defaults` updates an existing row's default_* columns
      and bumps updated_at_utc. Used when the user edits their link.
    * Vessel deactivation does NOT cascade (policy = orphan). The
      link row survives; the vessel's `active` flag going to 0 is
      what suppresses pushes in the UI.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from database import get_connection

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Dataclass
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class RigLink:
    """One row of the rig_links table."""
    id: int
    metocean_vessel_id: int
    merit_rig_id: str
    merit_rig_name: str

    default_operator_id: int
    default_operator_name: str
    default_bop_height: float
    default_slip_joint_length: float
    default_slip_joint_stroke: float
    default_rkb_to_wellhead: float
    default_rkb_to_flexball: float
    default_flexball_to_telescope: float

    linked_by_email: str
    linked_at_utc: str
    updated_at_utc: str


# ──────────────────────────────────────────────────────────────────
# Reads
# ──────────────────────────────────────────────────────────────────

def find_by_vessel_id(vessel_id: int) -> RigLink | None:
    """Return the rig link for this MetOcean vessel, or None."""
    if vessel_id is None:
        return None
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM rig_links WHERE metocean_vessel_id = ?",
            (int(vessel_id),),
        ).fetchone()
    finally:
        conn.close()
    return _row_to_riglink(row)


def find_by_rig_id(merit_rig_id: str) -> RigLink | None:
    """Return the rig link for this Merit rig, or None.

    Used to detect "this Merit rig is already linked to a different
    MetOcean vessel" when the user opens the link dialog.
    """
    if not merit_rig_id:
        return None
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM rig_links WHERE merit_rig_id = ?",
            (str(merit_rig_id),),
        ).fetchone()
    finally:
        conn.close()
    return _row_to_riglink(row)


def list_all() -> list[RigLink]:
    """Return every rig link, ordered by linked_at descending (newest first)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM rig_links ORDER BY linked_at_utc DESC"
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_riglink(r) for r in rows if r is not None]


# ──────────────────────────────────────────────────────────────────
# Writes
# ──────────────────────────────────────────────────────────────────

def create(
    *,
    metocean_vessel_id: int,
    merit_rig_id: str,
    merit_rig_name: str,
    default_operator_id: int,
    default_operator_name: str,
    default_bop_height: float,
    default_slip_joint_length: float,
    default_slip_joint_stroke: float,
    default_rkb_to_wellhead: float,
    default_rkb_to_flexball: float,
    default_flexball_to_telescope: float,
    linked_by_email: str,
) -> int:
    """Insert a new rig link. Returns the new row's id.

    Raises sqlite3.IntegrityError if the vessel or rig is already linked
    (UNIQUE constraint). Callers should check first via
    find_by_vessel_id / find_by_rig_id and surface a clear error.
    """
    if not merit_rig_id or not merit_rig_name:
        raise ValueError("merit_rig_id and merit_rig_name are required")
    if not linked_by_email:
        raise ValueError("linked_by_email is required")

    now_iso = _now_iso()
    conn = get_connection()
    try:
        cur = conn.execute(
            """
            INSERT INTO rig_links (
                metocean_vessel_id, merit_rig_id, merit_rig_name,
                default_operator_id, default_operator_name,
                default_bop_height,
                default_slip_joint_length, default_slip_joint_stroke,
                default_rkb_to_wellhead, default_rkb_to_flexball,
                default_flexball_to_telescope,
                linked_by_email, linked_at_utc, updated_at_utc
            ) VALUES (?, ?, ?,  ?, ?,  ?,  ?, ?,  ?, ?, ?,  ?, ?, ?)
            """,
            (
                int(metocean_vessel_id), str(merit_rig_id), str(merit_rig_name),
                int(default_operator_id), str(default_operator_name or ""),
                float(default_bop_height),
                float(default_slip_joint_length),
                float(default_slip_joint_stroke),
                float(default_rkb_to_wellhead),
                float(default_rkb_to_flexball),
                float(default_flexball_to_telescope),
                str(linked_by_email), now_iso, now_iso,
            ),
        )
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    logger.info(
        "Rig linked: vessel_id=%d → %s (%s) by %s",
        metocean_vessel_id, merit_rig_name, merit_rig_id, linked_by_email,
    )
    return int(new_id)


def update_defaults(
    *,
    vessel_id: int,
    default_operator_id: int | None = None,
    default_operator_name: str | None = None,
    default_bop_height: float | None = None,
    default_slip_joint_length: float | None = None,
    default_slip_joint_stroke: float | None = None,
    default_rkb_to_wellhead: float | None = None,
    default_rkb_to_flexball: float | None = None,
    default_flexball_to_telescope: float | None = None,
) -> bool:
    """Sparse update of one or more default_* fields. Returns True if the
    row existed and was updated, False otherwise.

    Bumps updated_at_utc even if the values didn't change (keeps "last
    edited" accurate for the UI).
    """
    # Collect only the provided fields
    sets: list[str] = []
    params: list = []

    candidates = {
        "default_operator_id":           default_operator_id,
        "default_operator_name":         default_operator_name,
        "default_bop_height":            default_bop_height,
        "default_slip_joint_length":     default_slip_joint_length,
        "default_slip_joint_stroke":     default_slip_joint_stroke,
        "default_rkb_to_wellhead":       default_rkb_to_wellhead,
        "default_rkb_to_flexball":       default_rkb_to_flexball,
        "default_flexball_to_telescope": default_flexball_to_telescope,
    }
    for col, val in candidates.items():
        if val is None:
            continue
        sets.append(f"{col} = ?")
        if col == "default_operator_id":
            params.append(int(val))
        elif col == "default_operator_name":
            params.append(str(val))
        else:
            params.append(float(val))

    if not sets:
        # Nothing to update — but DO bump updated_at so the caller knows
        # "touched but unchanged" is distinguishable from "failed".
        pass

    sets.append("updated_at_utc = ?")
    params.append(_now_iso())
    params.append(int(vessel_id))

    sql = f"UPDATE rig_links SET {', '.join(sets)} WHERE metocean_vessel_id = ?"

    conn = get_connection()
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        updated = cur.rowcount or 0
    finally:
        conn.close()
    if updated:
        logger.info("Rig link defaults updated: vessel_id=%d", vessel_id)
    return bool(updated)


def delete_by_vessel_id(vessel_id: int) -> bool:
    """Remove the rig link for this vessel. Returns True if a row was
    deleted, False if there was no link to remove.

    Does NOT touch anything in Merit — operations already pushed remain
    there, unaffected. This just severs the MetOcean-side connection.
    """
    if vessel_id is None:
        return False
    conn = get_connection()
    try:
        cur = conn.execute(
            "DELETE FROM rig_links WHERE metocean_vessel_id = ?",
            (int(vessel_id),),
        )
        conn.commit()
        deleted = cur.rowcount or 0
    finally:
        conn.close()
    if deleted:
        logger.info("Rig link deleted: vessel_id=%d", vessel_id)
    return bool(deleted)


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

def _row_to_riglink(row) -> RigLink | None:
    if row is None:
        return None
    return RigLink(
        id=int(row["id"]),
        metocean_vessel_id=int(row["metocean_vessel_id"]),
        merit_rig_id=str(row["merit_rig_id"]),
        merit_rig_name=str(row["merit_rig_name"]),
        default_operator_id=int(row["default_operator_id"]),
        default_operator_name=str(row["default_operator_name"] or ""),
        default_bop_height=float(row["default_bop_height"]),
        default_slip_joint_length=float(row["default_slip_joint_length"]),
        default_slip_joint_stroke=float(row["default_slip_joint_stroke"]),
        default_rkb_to_wellhead=float(row["default_rkb_to_wellhead"]),
        default_rkb_to_flexball=float(row["default_rkb_to_flexball"]),
        default_flexball_to_telescope=float(row["default_flexball_to_telescope"]),
        linked_by_email=str(row["linked_by_email"]),
        linked_at_utc=str(row["linked_at_utc"]),
        updated_at_utc=str(row["updated_at_utc"]),
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")