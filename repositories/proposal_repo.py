"""
repositories/proposal_repo.py
=============================
The single API for everything proposal-related.

A "proposal" is a row in the `proposals` table — a persistent record
of an extension suggestion (forward / backward / reopen) attached to
a confirmed well. Proposals survive across detection runs so the user
can ignore one and have it stay ignored, or revisit it later from a
notification panel.

DESIGN ANCHORS (from the conversation — repeated here for the next
person who reads this file):

  identity                  (confirmed_well_id, direction). UNIQUE.
  pending well id           not stored. Pending wells churn every
                            detection run, so they're transient
                            evidence consumed by sync_from_detection.
  payload                   ABSOLUTE target dates only — never
                            relative offsets. accept reads payload
                            verbatim, so the date that appears in the
                            notification panel is the date that gets
                            written.
  status                    active | ignored | accepted. No 'stale'.
                            A proposal not re-produced by a detection
                            run is just deleted.
  cascade                   FK on confirmed_well_id → wells.id ON
                            DELETE CASCADE handles well deletes.

SYNC RULES (sync_from_detection — the only place upserts happen):

  For each (well, direction) returned by find_extensions:
    * not in table                              → INSERT as 'active'  → BADGE++
    * in table, status='active', same target    → update payload+
                                                  last_seen only
    * in table, status='active', different tgt  → update payload+
                                                  last_seen, status
                                                  stays 'active'      (badge already counts it)
    * in table, status='ignored', same target   → update payload+
                                                  last_seen, stay
                                                  'ignored'           (silent re-surface)
    * in table, status='ignored', different tgt → reset to 'active'   → BADGE++
    * in table, status='accepted', same target  → no-op (already done)
    * in table, status='accepted', different tgt→ reset to 'active'   → BADGE++

  For each (well, direction) IN the table for this vessel but NOT
  returned by find_extensions this run:
    * status='active' or 'ignored'              → DELETE (evidence gone)
    * status='accepted'                         → keep (history)

  "Different target" means the absolute target date in the payload
  changed. Day-count tweaks for ACTIVE proposals (the day count is
  derived from the target and the well's current end/start) are
  swallowed silently. We only resurrect resolved proposals when the
  TARGET itself moved.

PRECONDITION CHECK (check_precondition — guards accept):

  forward:   well must still be is_ongoing=0 AND
             COALESCE(confirmed_end, detected_end) < payload.new_end
  backward:  well must still have a start AND
             COALESCE(confirmed_start, detected_start) > payload.new_start
  reopen:    well must still be is_ongoing=0

  If the precondition fails, accept refuses with a reason. The user
  reruns detection; next sync either re-produces the proposal in
  updated form, or drops it.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from database import get_connection


logger = logging.getLogger(__name__)


# ── helpers ─────────────────────────────────────────────────────────

def _utc_now_iso() -> str:
    """UTC timestamp in ISO format, second precision. Used for
    first_seen_utc / last_seen_utc / resolved_utc. We use UTC + ISO
    so the values sort lexicographically and don't depend on the
    server's local tz."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _target_of_payload(direction: str, payload: dict) -> str | None:
    """The absolute target date the payload encodes for this direction.

    This is what we compare to decide if a proposal is 'materially
    different' from its previous incarnation. forward → new_end,
    backward → new_start, reopen → last_seen_day.

    Returns None if the payload is malformed for this direction; the
    caller treats None as 'same as before' to avoid spurious resets
    when an upstream change loses a field temporarily.
    """
    if not isinstance(payload, dict):
        return None
    if direction == "forward":
        return payload.get("new_end")
    if direction == "backward":
        return payload.get("new_start")
    if direction == "reopen":
        return payload.get("last_seen_day")
    return None


def _extension_to_payload(ext: dict) -> dict:
    """Translate one find_extensions() result into the absolute-date
    payload we store. Keeps the storage schema independent of the
    in-memory shape find_extensions happens to use.

    All three direction payloads also carry a `position_count` for
    the human-readable detail line ("+11 days · 47 positions").
    """
    direction = ext.get("direction", "forward")
    payload = {
        "position_count": ext.get("extra_positions", 0),
    }
    if direction == "forward":
        payload["new_end"] = ext.get("new_end")
        payload["confirmed_end_at_create"] = ext.get("confirmed_end")
    elif direction == "backward":
        payload["new_start"] = ext.get("new_start")
        payload["confirmed_start_at_create"] = ext.get("confirmed_start")
    elif direction == "reopen":
        payload["last_seen_day"] = ext.get("new_end")
        payload["confirmed_end_at_create"] = ext.get("confirmed_end")
    return payload


# ── core: sync from detection (the upsert) ─────────────────────────

def sync_from_detection(
    vessel_id: int,
    extensions: list[dict],
    *,
    prune: bool = True,
) -> dict:
    """Reconcile the proposals table with the latest find_extensions
    result for one vessel.

    prune (keyword-only, default True)
        True  — full reconcile, INCLUDING the delete sweep. This is
                the detection-run behaviour and the historical
                default: proposals whose evidence disappeared are
                removed. detect_wells / analysis_service use this.

        False — upsert only, NO deletes. Used by read-mostly callers
                (the vessel-detail page load) that want the proposals
                table to reflect current evidence so the actionable
                card appears immediately, but must never destroy a
                proposal — in particular must never silently discard
                a user's 'ignored' decision.

                Why this matters: the page-load caller may compute
                find_extensions with a slightly different radius than
                the detection run did (per-vessel override vs global).
                A different radius yields a different extension set,
                and with prune=True that difference would DELETE
                proposals that detection legitimately created. Only
                the detection run is authoritative enough to prune.

    This is the SINGLE WRITE PATH from detection to the proposals
    table. detect_wells() calls this exactly once per detection run
    after _save_wells, passing the result of find_extensions(vessel_id).

    Returns a small dict with counts, useful for logging:
        {
            'inserted':    int,   # new (well, direction) pairs
            'updated':     int,   # existing pairs, payload touched
            'resurrected': int,   # ignored/accepted → active again
            'deleted':     int,   # active/ignored not re-produced
            'unchanged':   int,   # noop (e.g. accepted same target)
        }

    All work happens in a single transaction. Either every change
    lands, or none does — no partial sync states.
    """
    conn = get_connection()
    cur = conn.cursor()
    now = _utc_now_iso()

    counts = {"inserted": 0, "updated": 0, "resurrected": 0,
              "deleted": 0, "unchanged": 0}

    # Load every existing proposal for this vessel — keyed by
    # (confirmed_well_id, direction).
    existing = {}
    for row in cur.execute(
        "SELECT id, confirmed_well_id, direction, status, payload "
        "FROM proposals WHERE vessel_id = ?",
        (vessel_id,),
    ):
        try:
            old_payload = json.loads(row["payload"]) if row["payload"] else {}
        except (TypeError, ValueError):
            old_payload = {}
        existing[(row["confirmed_well_id"], row["direction"])] = {
            "id": row["id"],
            "status": row["status"],
            "old_payload": old_payload,
        }

    # The set of (well, direction) pairs produced THIS run. Used at
    # the end to know which existing proposals to delete.
    produced = set()

    for ext in extensions:
        confirmed_id = ext.get("confirmed_id")
        direction = ext.get("direction")
        if confirmed_id is None or direction not in ("forward", "backward", "reopen"):
            logger.warning("sync_from_detection: skipping malformed ext %s", ext)
            continue

        key = (confirmed_id, direction)
        produced.add(key)
        payload = _extension_to_payload(ext)
        payload_json = json.dumps(payload)
        new_target = _target_of_payload(direction, payload)
        extra_days = ext.get("extra_days")

        prior = existing.get(key)

        if prior is None:
            # New proposal — INSERT, active, badge ticks.
            cur.execute(
                "INSERT INTO proposals "
                "  (vessel_id, confirmed_well_id, direction, status, "
                "   extra_days, payload, first_seen_utc, last_seen_utc) "
                "VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
                (vessel_id, confirmed_id, direction, extra_days,
                 payload_json, now, now),
            )
            counts["inserted"] += 1
            continue

        # Already exists. Decide whether the target moved.
        old_target = _target_of_payload(direction, prior["old_payload"])
        target_changed = (
            new_target is not None
            and old_target is not None
            and new_target != old_target
        )

        if prior["status"] == "active":
            # Active stays active. Payload/extra_days/last_seen always
            # update so the panel shows the current numbers. Badge
            # already counts this proposal — no change either way.
            cur.execute(
                "UPDATE proposals SET extra_days = ?, payload = ?, "
                "  last_seen_utc = ? WHERE id = ?",
                (extra_days, payload_json, now, prior["id"]),
            )
            counts["updated"] += 1

        elif prior["status"] == "ignored":
            if target_changed:
                # Resurrect — different target means materially new
                # evidence the user hasn't decided on. Goes back to
                # active; resolved_utc cleared.
                cur.execute(
                    "UPDATE proposals SET status='active', extra_days = ?, "
                    "  payload = ?, last_seen_utc = ?, resolved_utc = NULL "
                    "WHERE id = ?",
                    (extra_days, payload_json, now, prior["id"]),
                )
                counts["resurrected"] += 1
            else:
                # Same target — silent re-surface. Bump last_seen and
                # refresh extra_days so the panel stays current, but
                # leave status = 'ignored'.
                cur.execute(
                    "UPDATE proposals SET extra_days = ?, payload = ?, "
                    "  last_seen_utc = ? WHERE id = ?",
                    (extra_days, payload_json, now, prior["id"]),
                )
                counts["unchanged"] += 1

        elif prior["status"] == "accepted":
            if target_changed:
                # The well has been extended/reopened (this proposal
                # was accepted), but detection now wants to extend it
                # FURTHER (or in a way the previous accept didn't
                # cover). That's a fresh proposal in spirit — reset
                # to active, clear resolved_utc.
                cur.execute(
                    "UPDATE proposals SET status='active', extra_days = ?, "
                    "  payload = ?, last_seen_utc = ?, resolved_utc = NULL "
                    "WHERE id = ?",
                    (extra_days, payload_json, now, prior["id"]),
                )
                counts["resurrected"] += 1
            else:
                # Same target as what was accepted — already done.
                # Do not touch last_seen_utc: this row is historical
                # now, the re-detection is informational only.
                counts["unchanged"] += 1

    # Sweep: any (well, direction) we had but didn't see this run.
    # Active and ignored are deleted (evidence gone). Accepted are
    # kept as history.
    #
    # Skipped entirely when prune=False — see the docstring. A
    # non-pruning sync can only add or refresh, never remove, so a
    # caller that isn't authoritative about the full evidence set
    # cannot destroy proposals it simply didn't happen to produce.
    to_delete = []
    if prune:
        for key, prior in existing.items():
            if key in produced:
                continue
            if prior["status"] in ("active", "ignored"):
                to_delete.append(prior["id"])
    if to_delete:
        # Single batched delete — safe because we're inside the same
        # transaction as the upserts.
        qmarks = ",".join("?" for _ in to_delete)
        cur.execute(
            f"DELETE FROM proposals WHERE id IN ({qmarks})",
            to_delete,
        )
        counts["deleted"] = len(to_delete)

    conn.commit()
    conn.close()
    return counts


# ── reads ──────────────────────────────────────────────────────────

def list_proposals(
    vessel_id: int | None = None,
    status: str | list[str] | None = None,
) -> list[dict]:
    """List proposals, optionally filtered.

    Args:
        vessel_id: if given, only this vessel.
        status: 'active' | 'ignored' | 'accepted' | list of those |
                None for all.

    Returns: list of dicts, one per proposal, with payload pre-decoded
    into a dict for ergonomics. Ordered by status (active first), then
    last_seen_utc descending (most recent first).
    """
    where = []
    params: list = []
    if vessel_id is not None:
        where.append("vessel_id = ?")
        params.append(vessel_id)
    if status is not None:
        if isinstance(status, str):
            where.append("status = ?")
            params.append(status)
        else:
            qmarks = ",".join("?" for _ in status)
            where.append(f"status IN ({qmarks})")
            params.extend(status)
    sql = (
        "SELECT id, vessel_id, confirmed_well_id, direction, status, "
        "       extra_days, payload, first_seen_utc, last_seen_utc, "
        "       resolved_utc FROM proposals"
    )
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += (
        " ORDER BY CASE status "
        "  WHEN 'active' THEN 0 WHEN 'ignored' THEN 1 ELSE 2 END, "
        " last_seen_utc DESC"
    )

    conn = get_connection()
    rows = conn.execute(sql, params).fetchall()
    conn.close()

    out = []
    for r in rows:
        try:
            payload = json.loads(r["payload"]) if r["payload"] else {}
        except (TypeError, ValueError):
            payload = {}
        out.append({
            "id":                r["id"],
            "vessel_id":         r["vessel_id"],
            "confirmed_well_id": r["confirmed_well_id"],
            "direction":         r["direction"],
            "status":            r["status"],
            "extra_days":        r["extra_days"],
            "payload":           payload,
            "first_seen_utc":    r["first_seen_utc"],
            "last_seen_utc":     r["last_seen_utc"],
            "resolved_utc":      r["resolved_utc"],
        })
    return out


def ignored_keys(vessel_id: int) -> set:
    """Return the set of (confirmed_well_id, direction) keys for
    proposals currently in 'ignored' status on this vessel.

    Used by the UI to suppress ignored proposals from ribbon overlays
    and timeline badges — the user dismissed them, so they shouldn't
    visually clutter the bands. The pending well that produced them
    should still be hidden from "wells as their own bands" though
    (otherwise it would re-appear as a phantom W5/W6 — see
    vessel_detail.py for how this is wired).

    Returns a set of tuples: {(confirmed_id, "forward"), ...}.
    Empty set means nothing is ignored — the caller's filter becomes
    a no-op, which is the common case.
    """
    conn = get_connection()
    rows = conn.execute(
        "SELECT confirmed_well_id, direction FROM proposals "
        "WHERE vessel_id = ? AND status = 'ignored'",
        (vessel_id,),
    ).fetchall()
    conn.close()
    return {(r["confirmed_well_id"], r["direction"]) for r in rows}


def list_proposals_as_extensions(vessel_id: int) -> list[dict]:
    """Return active AND ignored proposals shaped like find_extensions
    output — so the well-card UI (which expects this shape) can split
    them into inline panels (active) vs bell popover (ignored) by
    filtering on the `status` field.

    Accepted proposals are NOT returned — they're terminal history,
    irrelevant to the per-vessel UI.

    Each returned dict has:
        proposal_id      — id in the proposals table; used in event
                            payloads so the accept handler can look
                            the proposal back up and run precondition.
        pending_id       — always None (legacy field, kept so old
                            call sites don't KeyError; proposals don't
                            reference pending wells).
        confirmed_id     — target confirmed well.
        confirmed_name   — display name of the target well, or "".
        direction        — 'forward' | 'backward' | 'reopen'.
        status           — 'active' | 'ignored'. The UI uses this to
                            decide inline-panel vs bell-popover.
        extra_days       — for the panel detail line.
        extra_positions  — for the panel detail line.
        new_end          — absolute target (forward; also surfaced
                            for reopen as 'last seen').
        new_start        — absolute target (backward).
        confirmed_end    — snapshot at proposal create (for display).
        confirmed_start  — snapshot at proposal create (for display).
    """
    rows = list_proposals(vessel_id=vessel_id, status=["active", "ignored"])
    if not rows:
        return []

    # Pull well names for display ("Well X" target labels). Single
    # query, indexed by id.
    conn = get_connection()
    well_names = {}
    cur = conn.execute(
        "SELECT id, well_name FROM wells WHERE vessel_id = ?",
        (vessel_id,),
    )
    for r in cur:
        well_names[r["id"]] = r["well_name"] or ""
    conn.close()

    out = []
    for p in rows:
        payload = p["payload"] or {}
        direction = p["direction"]
        # Map payload's direction-specific fields back to the
        # find_extensions shape. new_end is set for forward AND reopen
        # because reopen's panel labels it "last seen <new_end>".
        new_end = None
        new_start = None
        if direction == "forward":
            new_end = payload.get("new_end")
        elif direction == "backward":
            new_start = payload.get("new_start")
        elif direction == "reopen":
            new_end = payload.get("last_seen_day")

        out.append({
            "proposal_id":     p["id"],
            "pending_id":      None,
            "confirmed_id":    p["confirmed_well_id"],
            "confirmed_name":  well_names.get(p["confirmed_well_id"], ""),
            "direction":       direction,
            "status":          p["status"],
            "extra_days":      p["extra_days"] or 0,
            "extra_positions": payload.get("position_count", 0),
            "new_end":         new_end,
            "new_start":       new_start,
            "confirmed_end":   payload.get("confirmed_end_at_create"),
            "confirmed_start": payload.get("confirmed_start_at_create"),
        })
    return out


def count_for_badge() -> int:
    """The header bell's count — active + ignored, across all vessels.

    Per the design decision: the badge is a persistent 'outstanding'
    count, not a 'new since you last looked' count. Ignoring a
    proposal moves it into the ignored bucket but doesn't decrement
    the badge. The badge only drops when a proposal is accepted or
    its evidence vanishes from detection.

    Accepted proposals do NOT count — they're history, not work to do.
    """
    conn = get_connection()
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM proposals "
        "WHERE status IN ('active','ignored')"
    ).fetchone()
    conn.close()
    return row["c"] if row else 0


def find_one(proposal_id: int) -> dict | None:
    """Single proposal by id, payload decoded. None if not found."""
    conn = get_connection()
    r = conn.execute(
        "SELECT id, vessel_id, confirmed_well_id, direction, status, "
        "       extra_days, payload, first_seen_utc, last_seen_utc, "
        "       resolved_utc FROM proposals WHERE id = ?",
        (proposal_id,),
    ).fetchone()
    conn.close()
    if r is None:
        return None
    try:
        payload = json.loads(r["payload"]) if r["payload"] else {}
    except (TypeError, ValueError):
        payload = {}
    return {
        "id":                r["id"],
        "vessel_id":         r["vessel_id"],
        "confirmed_well_id": r["confirmed_well_id"],
        "direction":         r["direction"],
        "status":            r["status"],
        "extra_days":        r["extra_days"],
        "payload":           payload,
        "first_seen_utc":    r["first_seen_utc"],
        "last_seen_utc":     r["last_seen_utc"],
        "resolved_utc":      r["resolved_utc"],
    }


# ── transitions ────────────────────────────────────────────────────

def ignore(proposal_id: int) -> bool:
    """Move an active proposal to 'ignored'. No-op for any other
    status (already ignored, already accepted, doesn't exist).
    Returns True iff the row's status actually changed."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "UPDATE proposals SET status = 'ignored', "
        "  resolved_utc = ? "
        "WHERE id = ? AND status = 'active'",
        (_utc_now_iso(), proposal_id),
    )
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def unignore(proposal_id: int) -> bool:
    """Move an ignored proposal back to 'active'. Returns True iff
    the row's status actually changed."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "UPDATE proposals SET status = 'active', resolved_utc = NULL "
        "WHERE id = ? AND status = 'ignored'",
        (proposal_id,),
    )
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed


def mark_accepted(proposal_id: int) -> bool:
    """Mark an active proposal as accepted. Used by the apply_extension
    paths after the well update succeeds. Idempotent — already-accepted
    rows return False.

    NOTE: this only flips the proposal row. The actual well update
    happens elsewhere (apply_extension / apply_extension_start /
    apply_extension_reopen). Callers must do both inside the same
    transaction conceptually (see well_card's accept flow).
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        "UPDATE proposals SET status = 'accepted', resolved_utc = ? "
        "WHERE id = ? AND status IN ('active','ignored')",
        (_utc_now_iso(), proposal_id),
    )
    changed = cur.rowcount > 0
    conn.commit()
    conn.close()
    return changed


# ── precondition (guards accept) ───────────────────────────────────

def check_precondition(proposal_id: int) -> tuple[bool, str]:
    """Verify the proposal can still be applied safely.

    Returns (ok, reason). When ok is False, reason is a short
    human-readable explanation suitable for surfacing in the UI.

    The check guards against the well's state having moved between
    proposal-creation and accept. Without it, an absolute payload
    could still silently corrupt state — e.g. accepting a forward
    extension on a well that's been reopened as ongoing in the
    interim would un-ongoing it.

    Each direction has its own definition of 'compatible state':

      forward:   well closed, current end before the proposed new_end
      backward:  well has a start that's after the proposed new_start
      reopen:    well still closed (reopening an ongoing well is
                 incoherent)

    Also fails if the proposal itself is not active, or the well is
    gone (the FK cascade should have removed the proposal, but we
    check defensively).
    """
    prop = find_one(proposal_id)
    if prop is None:
        return False, "Proposal no longer exists."
    if prop["status"] != "active":
        return False, f"Proposal is already {prop['status']}."

    conn = get_connection()
    well = conn.execute(
        "SELECT id, is_ongoing, confirmed_start, confirmed_end, "
        "       detected_start, detected_end "
        "FROM wells WHERE id = ?",
        (prop["confirmed_well_id"],),
    ).fetchone()
    conn.close()
    if well is None:
        return False, "The target well no longer exists."

    direction = prop["direction"]
    payload = prop["payload"]
    well_is_ongoing = bool(well["is_ongoing"])
    well_start = well["confirmed_start"] or well["detected_start"]
    well_end = well["confirmed_end"] or well["detected_end"]

    if direction == "forward":
        new_end = payload.get("new_end")
        if new_end is None:
            return False, "Proposal payload is missing new_end."
        if well_is_ongoing:
            return False, (
                "Well has been reopened as ongoing — extending its "
                "end no longer makes sense."
            )
        if well_end is None:
            return False, "Well no longer has an end date."
        if well_end >= new_end:
            return False, (
                f"Well already ends on {well_end}, at or after the "
                f"proposed {new_end}."
            )
        return True, ""

    if direction == "backward":
        new_start = payload.get("new_start")
        if new_start is None:
            return False, "Proposal payload is missing new_start."
        if well_start is None:
            return False, "Well no longer has a start date."
        if well_start <= new_start:
            return False, (
                f"Well already starts on {well_start}, at or before "
                f"the proposed {new_start}."
            )
        return True, ""

    if direction == "reopen":
        if well_is_ongoing:
            return False, "Well is already ongoing."
        # Snapshot-stale check: if the well's current end is LATER
        # than what this proposal saw at create-time, somebody (often
        # a previously-accepted forward proposal) extended the well
        # past the reopen's diagnostic window. Accepting the reopen
        # would silently overwrite that extension (set end=NULL),
        # which is almost certainly not what the user wants.
        #
        # Common case this catches: user un-ignores an old reopen
        # AND a forward, accepts the forward (well extends), then
        # tries to accept the reopen. The reopen's snapshot is now
        # stale — refuse and tell the user to rerun detection so the
        # reopen gets re-evaluated against the new state.
        #
        # Fresh reopens after a forward accept still pass: the next
        # detection run produces a new reopen with confirmed_end_at_-
        # create equal to the new (post-extension) end, so
        # current_end == snapshot_end and we let it through.
        snapshot_end = payload.get("confirmed_end_at_create")
        if (well_end is not None
                and snapshot_end is not None
                and well_end > snapshot_end):
            return False, (
                f"Well's end has been extended from {snapshot_end} to "
                f"{well_end} since this proposal was created. "
                f"Please rerun detection to re-evaluate."
            )
        return True, ""

    return False, f"Unknown direction: {direction!r}"