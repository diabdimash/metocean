"""
repositories/audit_repo.py
--------------------------
Append-only audit log for user-triggered writes.

Two ways to record events:

1) Direct call for ad-hoc / conditional cases:

    from repositories.audit_repo import record

    try:
        confirm_well(well_id)
        record("well_confirm",
               user_email=session.user_email,
               target_type="well", target_id=str(well_id))
    except Exception as e:
        record("well_confirm",
               user_email=session.user_email,
               target_type="well", target_id=str(well_id),
               success=False, error_message=str(e))
        raise

2) Decorator for the common "do the thing, record success/failure" pattern:

    from repositories.audit_repo import audited

    @audited("well_confirm", target_type="well", target_id_arg="well_id")
    def handle_confirm(well_id, user_email):
        confirm_well(well_id)

The decorator requires the wrapped function to accept a `user_email`
keyword argument. It reads target_id from whichever argument name you
specify in target_id_arg (defaults to "target_id").

QUERY FUNCTIONS
---------------
list_recent(limit)            — newest N rows, for an admin "what's
                                happening" view
list_by_user(email, limit)    — everything one person did
list_by_target(ttype, tid)    — history of one entity (e.g. a well)

All queries return rows as plain dicts, ordered newest-first.

DESIGN NOTES
------------
* record() NEVER raises. Audit failures would otherwise mask or corrupt
  the actual operation they're trying to record. Write errors are logged
  to the module logger and swallowed.
* details_json is freeform — callers decide what goes in. Nothing
  enforces a schema; a missing field is fine.
* No deletes. Retention policy is a future concern.
"""

import json
import logging
from datetime import datetime, timezone
from functools import wraps
from typing import Any, Callable

from database import get_connection

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Write
# ──────────────────────────────────────────────────────────────────

def record(
    action: str,
    *,
    user_email: str,
    target_type: str | None = None,
    target_id: str | int | None = None,
    details: dict | None = None,
    success: bool = True,
    error_message: str | None = None,
) -> None:
    """Insert one audit row. Never raises — failures are logged.

    Parameters
    ----------
    action
        Short identifier like "login", "well_confirm", "merit_push".
        By convention lowercase, underscore-separated, noun_verb or
        subject_action form. Keep these consistent across the codebase.
    user_email
        The authenticated user who triggered the action. Required —
        no such thing as an anonymous audited action.
    target_type
        What kind of thing was acted on: "vessel", "well", "rig_link",
        "merit_operation", "settings", etc. Optional for actions like
        "login" that don't have a single target.
    target_id
        Identifier of the thing acted on. Stored as a string so both
        integer primary keys and UUIDs fit. Optional.
    details
        Freeform dict that gets JSON-encoded. Use for fields you want
        to recover later but don't want to index: "original_name",
        "new_name", "wells_found", etc.
    success
        False if the operation failed. Failure rows are kept so
        "why did user X fail to push this well" can be answered.
    error_message
        Human-readable failure description. Ignored if success=True.
    """
    if not action:
        logger.warning("audit_repo.record: empty action — ignored")
        return
    if not user_email:
        # Intentionally still record the row — the action happened —
        # but flag the actor as missing for later investigation.
        logger.warning("audit_repo.record: missing user_email for action=%s", action)
        user_email = "<unknown>"

    details_str: str | None = None
    if details is not None:
        try:
            details_str = json.dumps(details, default=str, separators=(",", ":"))
        except (TypeError, ValueError) as e:
            # Don't let a bad details payload fail the audit. Record
            # what we can and note the problem.
            logger.warning("audit_repo.record: details not JSON-serializable: %s", e)
            details_str = json.dumps({"_serialization_error": str(e)})

    try:
        conn = get_connection()
        try:
            conn.execute(
                """
                INSERT INTO audit_log
                    (timestamp_utc, user_email, action,
                     target_type, target_id,
                     success, details_json, error_message)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _now_iso(),
                    user_email,
                    action,
                    target_type,
                    str(target_id) if target_id is not None else None,
                    1 if success else 0,
                    details_str,
                    error_message,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        # Never let an audit failure break the caller.
        logger.exception(
            "audit_repo.record failed for action=%s user=%s",
            action, user_email,
        )


# ──────────────────────────────────────────────────────────────────
# Decorator
# ──────────────────────────────────────────────────────────────────

def audited(
    action: str,
    *,
    target_type: str | None = None,
    target_id_arg: str = "target_id",
):
    """Decorator that records success or failure of a function call.

    The wrapped function MUST accept a `user_email` keyword argument
    (positional works too, by name). `target_id_arg` names the
    argument to read target_id from — defaults to "target_id" so you
    can rename it per call site.

    Usage:

        @audited("merit_push_well", target_type="well", target_id_arg="well_id")
        def push_well(well_id: int, user_email: str, ...):
            ...

    On success: records one row with success=1.
    On failure: records one row with success=0, error_message set,
                then re-raises the exception.
    """
    def decorator(func: Callable[..., Any]):
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Resolve arguments by binding to the function signature.
            # This lets the caller pass things positionally or by keyword
            # without the decorator needing to care which.
            import inspect
            sig = inspect.signature(func)
            try:
                bound = sig.bind_partial(*args, **kwargs)
            except TypeError:
                # Let the function raise its own TypeError with a clear
                # message — we don't try to pre-empt it.
                return func(*args, **kwargs)
            resolved = bound.arguments

            user_email = resolved.get("user_email", "") or ""
            target_id = resolved.get(target_id_arg)

            try:
                result = func(*args, **kwargs)
            except Exception as e:
                record(
                    action,
                    user_email=user_email,
                    target_type=target_type,
                    target_id=target_id,
                    success=False,
                    error_message=_short_err(e),
                )
                raise

            record(
                action,
                user_email=user_email,
                target_type=target_type,
                target_id=target_id,
                success=True,
            )
            return result

        return wrapper
    return decorator


# ──────────────────────────────────────────────────────────────────
# Reads
# ──────────────────────────────────────────────────────────────────

def list_recent(limit: int = 50) -> list[dict]:
    """Return the most recent `limit` audit rows, newest first."""
    return _query(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
        (max(1, min(int(limit), 1000)),),
    )


def list_by_user(user_email: str, limit: int = 100) -> list[dict]:
    """Return audit rows for a specific user, newest first."""
    if not user_email:
        return []
    return _query(
        "SELECT * FROM audit_log WHERE user_email = ? "
        "ORDER BY id DESC LIMIT ?",
        (user_email, max(1, min(int(limit), 1000))),
    )


def list_by_target(
    target_type: str,
    target_id: str | int,
    limit: int = 100,
) -> list[dict]:
    """Return audit rows for a specific thing, newest first."""
    if not target_type or target_id is None:
        return []
    return _query(
        "SELECT * FROM audit_log "
        "WHERE target_type = ? AND target_id = ? "
        "ORDER BY id DESC LIMIT ?",
        (target_type, str(target_id), max(1, min(int(limit), 1000))),
    )


# ──────────────────────────────────────────────────────────────────
# Activity-chip helpers
# ──────────────────────────────────────────────────────────────────
# These are tailored for the activity_chip component — paginated
# queries that also return a total count, plus a batched query for
# rendering many chips on one page. Each helper accepts an optional
# `actions` filter: a list of action names to restrict to. This is
# used by per-surface chips to show only contextually-relevant
# actions (well card → just decisions, wells page → just Merit, etc.).


def _actions_clause(actions: list[str] | None) -> tuple[str, list]:
    """Build a SQL fragment for an `action IN (...)` filter.

    Returns:
        ("", [])                       if actions is None or empty
        (" AND action IN (?,?,...)", [...])   otherwise

    The fragment includes the leading " AND " so callers can append
    it directly to an existing WHERE clause without thinking about
    it.
    """
    if not actions:
        return "", []
    placeholders = ",".join("?" for _ in actions)
    return f" AND action IN ({placeholders})", list(actions)


def find_for_target(
    target_type: str,
    target_id: str | int,
    offset: int = 0,
    limit: int = 5,
    actions: list[str] | None = None,
) -> dict:
    """One page of audit rows for a single target.

    Args:
        target_type, target_id: identify the target.
        offset, limit: pagination.
        actions: optional list of action names to restrict to (the
            surface decides what's relevant — e.g. well card shows
            only well-decision actions, wells page only Merit ops).

    Returns:
        {"rows": [...], "total": int}
        - rows: list of audit dicts (newest first), starting at offset
        - total: COUNT(*) of all matching rows (for pagination UI)
    """
    if not target_type or target_id is None:
        return {"rows": [], "total": 0}
    act_sql, act_params = _actions_clause(actions)
    rows = _query(
        f"SELECT * FROM audit_log "
        f"WHERE target_type = ? AND target_id = ?{act_sql} "
        f"ORDER BY id DESC LIMIT ? OFFSET ?",
        (target_type, str(target_id), *act_params,
         max(1, min(int(limit), 100)), max(0, int(offset))),
    )
    conn = get_connection()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM audit_log "
            f"WHERE target_type = ? AND target_id = ?{act_sql}",
            (target_type, str(target_id), *act_params),
        ).fetchone()["c"]
    finally:
        conn.close()
    return {"rows": rows, "total": total}


def find_for_targets(
    target_type: str,
    target_ids: list[int | str],
    limit_per: int = 1,
) -> dict[str, list[dict]]:
    """Batched: return the latest N audit rows per target_id.

    Used by list pages (vessel detail card list, wells page) where
    many chips render at once. One query instead of N. Returns a
    dict mapping str(target_id) → list of audit dicts (newest first).

    Targets with no audit entries are omitted from the result (the
    caller treats absence as "no chip"). limit_per defaults to 1 —
    the chip only needs the most recent action to render. Increase
    if you want to prefetch a few for the popover.
    """
    if not target_type or not target_ids:
        return {}
    ids_str = [str(t) for t in target_ids if t is not None]
    if not ids_str:
        return {}
    # SQLite has a 999-parameter limit by default; we never have
    # that many targets on one page, but cap for safety.
    ids_str = ids_str[:500]
    placeholders = ",".join("?" for _ in ids_str)
    sql = (
        "SELECT * FROM audit_log "
        f"WHERE target_type = ? AND target_id IN ({placeholders}) "
        "ORDER BY id DESC"
    )
    rows = _query(sql, (target_type, *ids_str))

    grouped: dict[str, list[dict]] = {}
    for r in rows:
        tid = r.get("target_id")
        if tid is None:
            continue
        bucket = grouped.setdefault(str(tid), [])
        if len(bucket) < limit_per:
            bucket.append(r)
    return grouped


def find_for_vessel(
    vessel_id: int,
    offset: int = 0,
    limit: int = 5,
    actions: list[str] | None = None,
) -> dict:
    """One page of audit rows touching this vessel — across targets.

    Includes:
        * target_type='vessel'   AND target_id=vessel_id
        * target_type='well'     AND target_id IN (wells of this vessel)
        * target_type='proposal' AND target_id IN (proposals of this vessel)

    `actions` (optional) restricts to specific action names; useful
    for the vessel header chip which only wants vessel-scoped actions
    (detection_rerun, vessel_fetch_positions, vessel_toggle_-
    monitoring, vessel_add).

    Returns {"rows": [...], "total": int} like find_for_target.
    """
    if vessel_id is None:
        return {"rows": [], "total": 0}
    where = (
        "((target_type = 'vessel' AND target_id = ?) "
        "OR (target_type = 'well' AND target_id IN ("
        "      SELECT CAST(id AS TEXT) FROM wells WHERE vessel_id = ?"
        "    )) "
        "OR (target_type = 'proposal' AND target_id IN ("
        "      SELECT CAST(id AS TEXT) FROM proposals WHERE vessel_id = ?"
        "    )))"
    )
    act_sql, act_params = _actions_clause(actions)
    rows = _query(
        f"SELECT * FROM audit_log WHERE {where}{act_sql} "
        "ORDER BY id DESC LIMIT ? OFFSET ?",
        (str(vessel_id), int(vessel_id), int(vessel_id),
         *act_params,
         max(1, min(int(limit), 100)), max(0, int(offset))),
    )
    conn = get_connection()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM audit_log WHERE {where}{act_sql}",
            (str(vessel_id), int(vessel_id), int(vessel_id), *act_params),
        ).fetchone()["c"]
    finally:
        conn.close()
    return {"rows": rows, "total": total}


def find_all(
    user_email: str | None = None,
    action: str | None = None,
    target_type: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    offset: int = 0,
    limit: int = 50,
    *,
    q: str | None = None,
    failed_only: bool = False,
) -> dict:
    """Paginated audit query with filters — for the admin audit page.

    All filters are optional and combine with AND. date_from /
    date_to are 'YYYY-MM-DD' strings compared against the date
    portion of timestamp_utc. Returns {"rows": [...], "total": int}.

    Extra keyword-only filters used by the audit page:

    q
        Free-text substring match against user_email, action,
        target_type, target_id, details_json, and error_message.
        Case-insensitive via SQLite's LOWER(). Empty/None disables
        the filter.
    failed_only
        When True, return only rows where success = 0. Combines
        with everything else.
    """
    where_parts = []
    params: list = []
    if user_email:
        where_parts.append("user_email = ?")
        params.append(user_email)
    if action:
        where_parts.append("action = ?")
        params.append(action)
    if target_type:
        where_parts.append("target_type = ?")
        params.append(target_type)
    if date_from:
        where_parts.append("date(timestamp_utc) >= date(?)")
        params.append(date_from)
    if date_to:
        where_parts.append("date(timestamp_utc) <= date(?)")
        params.append(date_to)
    if failed_only:
        where_parts.append("success = 0")
    if q:
        # Free-text: match the query case-insensitively against the
        # set of columns most likely to contain user-visible text.
        # details_json is included so a search for e.g. a well name
        # buried in details still surfaces the row.
        needle = f"%{q.strip().lower()}%"
        where_parts.append(
            "("
            " LOWER(user_email) LIKE ? OR"
            " LOWER(action) LIKE ? OR"
            " LOWER(IFNULL(target_type,'')) LIKE ? OR"
            " LOWER(IFNULL(target_id,'')) LIKE ? OR"
            " LOWER(IFNULL(details_json,'')) LIKE ? OR"
            " LOWER(IFNULL(error_message,'')) LIKE ?"
            ")"
        )
        params.extend([needle] * 6)
    where = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    rows = _query(
        f"SELECT * FROM audit_log{where} "
        f"ORDER BY id DESC LIMIT ? OFFSET ?",
        (*params, max(1, min(int(limit), 500)), max(0, int(offset))),
    )
    conn = get_connection()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM audit_log{where}",
            tuple(params),
        ).fetchone()["c"]
    finally:
        conn.close()
    return {"rows": rows, "total": total}


def find_for_well(
    well_id: int,
    offset: int = 0,
    limit: int = 5,
    actions: list[str] | None = None,
) -> dict:
    """One page of audit rows touching this well — across target types.

    Includes:
        * target_type='well'     AND target_id=well_id
        * target_type='proposal' AND target_id IN (proposals on this well)

    The proposal subquery means ignore/accept/unignore actions on the
    well's proposals surface on the well's activity chip too. Without
    this, a well that's only had proposal-level actions would show
    no chip even though the user clearly did things related to it.

    `actions` (optional) restricts to specific action names — used by
    surface-specific filtering (well card vs wells page each have
    their own action whitelists).

    Returns {"rows": [...], "total": int} like find_for_target.
    """
    if well_id is None:
        return {"rows": [], "total": 0}
    where = (
        "((target_type = 'well' AND target_id = ?) "
        "OR (target_type = 'proposal' AND target_id IN ("
        "      SELECT CAST(id AS TEXT) FROM proposals "
        "      WHERE confirmed_well_id = ?"
        "    )))"
    )
    act_sql, act_params = _actions_clause(actions)
    rows = _query(
        f"SELECT * FROM audit_log WHERE {where}{act_sql} "
        "ORDER BY id DESC LIMIT ? OFFSET ?",
        (str(well_id), int(well_id), *act_params,
         max(1, min(int(limit), 100)), max(0, int(offset))),
    )
    conn = get_connection()
    try:
        total = conn.execute(
            f"SELECT COUNT(*) AS c FROM audit_log WHERE {where}{act_sql}",
            (str(well_id), int(well_id), *act_params),
        ).fetchone()["c"]
    finally:
        conn.close()
    return {"rows": rows, "total": total}


def find_for_wells(
    well_ids: list[int],
    limit_per: int = 1,
) -> dict[str, list[dict]]:
    """Batched find_for_well — returns dict mapping str(well_id) →
    latest N audit rows. Includes proposal-targeted rows scoped to
    each well's proposals.

    Used by the wells list page + vessel detail card list to render
    chips on many wells with one round-trip rather than N.
    """
    if not well_ids:
        return {}
    ids = [int(w) for w in well_ids if w is not None][:500]
    if not ids:
        return {}
    well_placeholders = ",".join("?" for _ in ids)
    # Two ways an audit row may belong to a well:
    #   target_type='well' AND target_id in (well ids)        → tagged with well_id
    #   target_type='proposal' AND proposals.confirmed_well_id in (well ids)
    #                                                          → tagged with proposal's well
    # We compute the well attribution in SQL so we can sort/group
    # without an extra join in Python.
    sql = f"""
        SELECT a.*,
               CASE
                 WHEN a.target_type = 'well' THEN CAST(a.target_id AS INTEGER)
                 ELSE p.confirmed_well_id
               END AS _attrib_well
        FROM audit_log a
        LEFT JOIN proposals p
            ON a.target_type = 'proposal' AND a.target_id = CAST(p.id AS TEXT)
        WHERE
          (a.target_type = 'well' AND CAST(a.target_id AS INTEGER) IN ({well_placeholders}))
          OR (a.target_type = 'proposal' AND p.confirmed_well_id IN ({well_placeholders}))
        ORDER BY a.id DESC
    """
    conn = get_connection()
    try:
        rows = conn.execute(sql, (*ids, *ids)).fetchall()
    finally:
        conn.close()

    grouped: dict[str, list[dict]] = {}
    for r in rows:
        d = dict(r)
        attrib = d.get("_attrib_well")
        if attrib is None:
            continue
        # Parse details_json like _query does.
        if d.get("details_json"):
            try:
                d["details"] = json.loads(d["details_json"])
            except json.JSONDecodeError:
                d["details"] = None
        else:
            d["details"] = None
        bucket = grouped.setdefault(str(attrib), [])
        if len(bucket) < limit_per:
            bucket.append(d)
    return grouped


def distinct_users() -> list[str]:
    """All user_emails that have ever recorded an action. For the
    admin page's user filter dropdown."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT DISTINCT user_email FROM audit_log "
            "WHERE user_email IS NOT NULL AND user_email <> '' "
            "ORDER BY user_email"
        ).fetchall()
    finally:
        conn.close()
    return [r["user_email"] for r in rows]


def distinct_actions() -> list[str]:
    """All distinct action names that have been recorded. For the
    admin page's action filter dropdown."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT DISTINCT action FROM audit_log ORDER BY action"
        ).fetchall()
    finally:
        conn.close()
    return [r["action"] for r in rows]


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

def _query(sql: str, params: tuple) -> list[dict]:
    """Run a SELECT and return rows as plain dicts with details parsed."""
    conn = get_connection()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    out: list[dict] = []
    for r in rows:
        d = dict(r)
        # Parse details_json lazily so callers get a dict, not a string.
        if d.get("details_json"):
            try:
                d["details"] = json.loads(d["details_json"])
            except json.JSONDecodeError:
                d["details"] = None
        else:
            d["details"] = None
        out.append(d)
    return out


def _now_iso() -> str:
    """UTC timestamp in the same format as SQLite's datetime('now')."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _short_err(exc: BaseException, maxlen: int = 500) -> str:
    """Render an exception to a human-readable one-liner."""
    msg = f"{type(exc).__name__}: {exc}".strip()
    return msg[:maxlen] + "…" if len(msg) > maxlen else msg