"""
services/merit/client.py
------------------------
High-level Merit API wrapper.

One MeritClient instance per authenticated user. Construct with the
cookies returned from transport.login(), then call methods like
.list_rigs(), .create_operation(...), etc.

All Merit-specific knowledge — URL paths, payload structure, field-name
casing mismatches between read and write paths — lives in this one
class. Callers deal only in MetOcean-shaped dataclasses.

The client is deliberately stateless beyond its cookies:
  * No caching (callers decide when to cache)
  * No retries (transport is idempotent for reads, but writes must NOT
    be silently retried since we don't know if they succeeded partially)
  * No hidden background work

If Merit changes an endpoint or payload, this is the only file that
needs to change.
"""

import logging
from datetime import date, datetime, timezone
from typing import Any

from services.merit import transport
from services.merit.errors import MeritBadResponse
from services.merit.types import (
    DailyReport,
    Operation,
    OperationCreate,
    OperationDetail,
    Operator,
    Permissions,
    Rig,
    ROLE_NAMES,
)

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Date helpers
# ──────────────────────────────────────────────────────────────────
# Merit stores unix-second timestamps verbatim. Its WEB UI displays
# them in the viewer's browser local timezone (via JavaScript
# `moment(new Date(ts*1000)).format('YYYY-MM-DD')`).
#
# That has a subtle consequence for the timestamps we choose to send.
# If we send "Oct 31 00:00 UTC" (= unix 1761868800), a Merit user in
# Houston (UTC-5/-6) sees "Oct 30 18:00 / 19:00" in their browser,
# which moment formats as "2025-10-30". The viewer sees the date as
# one day earlier than we intended.
#
# Solution: send NOON UTC instead of midnight UTC. Noon UTC sits
# between 02:00 and 22:00 local time across the entire UTC-10 to
# UTC+10 band (which covers every practically-deployed timezone
# except a handful of UTC+11 to +14 places). In all of those it
# renders as the same wall-clock date the user typed in.
#
# This is the well-established convention for date-only-as-unix
# values — same trick PostgreSQL's `date_to_timestamp` and many
# REST APIs use.
#
# When reading: `_unix_to_date` interprets the unix as UTC and
# truncates to the date. That round-trips correctly for any
# timestamp we wrote (noon UTC → date), and correctly for any
# operator-entered timestamp within ±12h of UTC midnight (which is
# the case for every timezone from UTC-12 to UTC+11).


def _unix_to_date(ts: int | None) -> date | None:
    """Interpret a Merit unix-seconds timestamp as a calendar date in
    UTC.

    Note: assumes the operator who entered the date is in a timezone
    no more than ~12 hours from UTC. Operators in UTC+12 to +14 (NZ
    DST, Tonga, Kiribati) writing a midnight-local timestamp would
    appear here as the previous day. None of our current deployments
    overlap with that region.
    """
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).date()
    except (ValueError, OSError, TypeError):
        return None


def _date_to_unix(d: date | None) -> int | None:
    """Convert a calendar date to a Merit-compatible unix-seconds
    timestamp.

    Uses NOON UTC (not midnight UTC). See the module-level comment
    above for the timezone-display rationale.

    Examples:
        _date_to_unix(date(2025, 10, 31))  ->  1761912000
        # = Oct 31 12:00 UTC
        # = Oct 31 07:00 EDT  (Houston in summer)
        # = Oct 31 06:00 CST  (Houston in winter)
        # = Oct 31 21:00 JST  (Tokyo)
        # = Nov 1 01:00 NZDT  (Wellington — only TZ that breaks)
    """
    if d is None:
        return None
    return int(
        datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    )


def _as_float(v: Any) -> float:
    """Merit occasionally returns numeric fields as strings. Coerce, falling
    back to 0.0 rather than raising, because a partial read is better than
    nothing when values are only used for display."""
    if v is None:
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _as_int(v: Any) -> int:
    if v is None:
        return 0
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _as_str(v: Any) -> str:
    return "" if v is None else str(v)


# ──────────────────────────────────────────────────────────────────
# MeritClient
# ──────────────────────────────────────────────────────────────────

class MeritClient:
    """Authenticated Merit API wrapper. One instance per user session."""

    def __init__(self, cookies: dict[str, str]):
        """Bind a new client to a set of session cookies.

        Cookies come from transport.login() or from MetOcean's session
        store. The constructor copies them defensively so later mutations
        to the caller's dict don't silently change our auth state.
        """
        if not cookies:
            raise ValueError("MeritClient requires session cookies")
        self._cookies = dict(cookies)

        # UUID pool for creates — Merit hands out fresh UUIDs via
        # /getIds?num=N so the client never has to invent its own. See
        # _reserve_uuid() / _reserve_uuids() for the allocation logic.
        # Pool is instance-scoped and short-lived: a MeritClient is
        # typically built per-action, used, then discarded. Any leftover
        # UUIDs die with the instance — matching Merit's own web-UI
        # behavior which also fetches 100 per page load.
        self._uuid_pool: list[str] = []

    # ── UUID reservation ────────────────────────────────────────
    #
    # Every entity-creating POST needs an ID that Merit will accept.
    # Merit's web UI fetches batches of fresh UUIDs via /getIds?num=N
    # up front and pops one per create. We do the same, with the
    # invariant that EVERY UUID used on a write comes from Merit's
    # allocator — we never generate our own.
    #
    # The pool holds unused UUIDs from the most recent /getIds call.
    # When empty, we refill lazily from Merit. Pool size (100 per
    # batch) matches Merit's own web UI.

    _POOL_BATCH_SIZE = 100

    def _reserve_uuid(self) -> str:
        """Return one fresh Merit-allocated UUID.

        Raises MeritBadResponse if Merit's /getIds returns something
        unexpected. Raises MeritUnavailable if Merit is unreachable.
        """
        return self._reserve_uuids(1)[0]

    def _reserve_uuids(self, n: int) -> list[str]:
        """Return n fresh Merit-allocated UUIDs.

        Refills the pool from Merit as needed. Pool is in pop-order
        (end-first) so the caller is guaranteed to get the most-
        recently-fetched UUIDs last — doesn't actually matter to us
        since Merit's UUIDs are unordered-equivalent, but it matches
        the behavior of Merit's own web UI using `_idList.pop()`.

        Args:
            n: how many UUIDs the caller needs. Must be ≥ 1.

        Returns:
            A list of length n with freshly reserved UUIDs. Caller owns
            them — never returned to the pool.
        """
        if n < 1:
            raise ValueError("_reserve_uuids requires n >= 1")

        while len(self._uuid_pool) < n:
            # Ask Merit for a batch. Request slightly more than we need
            # so subsequent small calls don't trigger another round trip.
            want = max(self._POOL_BATCH_SIZE, n - len(self._uuid_pool))
            # /getIds returns a bare JSON array, not the {data, success}
            # envelope most Merit endpoints use — so we use the list-shaped
            # transport helper, not get_json.
            batch = transport.get_json_list(
                "/getIds", {"num": want}, self._cookies,
            )
            if not batch:
                raise MeritBadResponse("getIds: returned empty list")
            # Defensive: Merit is supposed to return string UUIDs.
            for item in batch:
                if not isinstance(item, str) or not item.strip():
                    raise MeritBadResponse(
                        "getIds: contained a non-string or empty entry"
                    )
            self._uuid_pool.extend(batch)
            logger.debug(
                "Reserved %d UUIDs from Merit; pool now has %d",
                len(batch), len(self._uuid_pool),
            )

        reserved = [self._uuid_pool.pop() for _ in range(n)]
        return reserved

    # ── Reads ───────────────────────────────────────────────────

    def get_permissions(self) -> Permissions:
        """Fetch the current user's permission flags + identity from Merit.

        Calls Merit's /hasPermission via POST. Merit treats this
        endpoint as "what permissions does this user have on page
        X?" -- the response always includes the user's full role
        set + identity regardless of which page is named, so we
        just pick a stable one (operations).

        The session cookie identifies which user is asking; we
        don't pass an email field. Merit's web UI doesn't either.

        Response shape (the parts we use; Merit returns more flags
        we ignore like `hascmsaccess`, `useraccounts`, `usersites`):

            {
                "email":   "name.surname@example.com",
                "name":    "Name Surname",
                "roles":   {"6": true},          # role IDs the user has
                "success": true,
                "userid":  "<uuid>"
            }

        The `roles` map is keyed by role ID as a STRING (Merit's
        JSON quirk -- it's a JS object literal). Values are
        booleans; only truthy entries represent roles the user
        actually holds.

        Returns:
            Permissions with the user's role IDs, identity (name +
            email + userid), and a role name lookup populated from
            the hard-coded ROLE_NAMES catalog. Merit does NOT
            return a role-name catalog in this endpoint, so the
            catalog has to live on our side -- if Merit adds a new
            role we haven't seen yet, it'll show up as "Role <ID>"
            until we update ROLE_NAMES.

        Raises:
            MeritAuthError    — session rejected
            MeritUnavailable  — network / 5xx
            MeritBadResponse  — couldn't parse the response shape

        Note: /hasPermission does NOT use the standard
        {data: ..., success: bool} envelope; the fields are at the
        top level. We handle both shapes defensively in case Merit
        ever starts wrapping it.
        """
        # POST with the page-context payload Merit's /hasPermission
        # actually expects. Sending an empty body, `{}`, or just
        # `{"email": ...}` all produce HTTP 500 from Merit:
        #   * empty:      {"error":"Expecting value: line 1 column 1..."}
        #   * `{}`:       same (Merit's json.loads() succeeds but
        #                 the handler then trips on a missing field)
        #   * email-only: {"error":"'action'"}
        # The handler dereferences action / url / search without
        # null checks, so all three fields must be present.
        #
        # Other valid actions Merit's web UI uses: "inventory",
        # "documents", etc. -- the response is the same identity +
        # roles regardless of which page is named. Swap "operations"
        # below if /operations ever stops being a stable choice.
        #
        # The `url` field appears to be telemetry/referer metadata
        # Merit logs; we send a plausible value matching what its
        # web UI sends. Merit doesn't validate that the host
        # matches anything callable.
        payload = {
            "action": "operations",
            "url":    "https://merit.mertonriser.com/operations.html",
            "search": "",
        }
        body = transport.post_json(
            "/hasPermission", payload, self._cookies,
        )

        # Defensive against either shape. Most Merit endpoints wrap
        # in {data: {...}}; /hasPermission flattens to the top
        # level. If `data` is a dict, prefer it; otherwise use the
        # body itself.
        if isinstance(body.get("data"), dict):
            payload = body["data"]
        else:
            payload = body

        raw_roles = payload.get("roles")
        if not isinstance(raw_roles, dict):
            # No `roles` field at all -- treat as "no permissions"
            # rather than blowing up. The user just won't see any
            # admin surfaces. Logged so an operator can investigate
            # if a user reports missing admin access.
            logger.warning(
                "Merit /hasPermission returned no 'roles' field"
            )
            raw_roles = {}

        # Collect truthy role IDs. Merit's keys are strings, so we
        # convert. Non-numeric keys (shouldn't happen, but be safe)
        # are skipped with a warning.
        role_ids: set[int] = set()
        for key, val in raw_roles.items():
            if not val:
                continue
            try:
                role_ids.add(int(key))
            except (TypeError, ValueError):
                logger.warning(
                    "Merit /hasPermission: non-numeric role key %r", key
                )

        # Identity fields. We prefer Merit's `name` over the
        # email-derived display name from user_chip.display_name_for
        # because Merit knows the user's real name from their
        # account record (e.g. "María Pérez" vs the lossy
        # "maria.perez" extracted from an email).
        merit_name = payload.get("name")
        merit_email = payload.get("email")
        merit_userid = payload.get("userid")

        return Permissions(
            role_ids=frozenset(role_ids),
            role_names=dict(ROLE_NAMES),
            merit_name=str(merit_name) if merit_name else None,
            merit_email=str(merit_email) if merit_email else None,
            merit_userid=str(merit_userid) if merit_userid else None,
        )

    def list_rigs(self) -> list[Rig]:
        """Return all rigs visible to this user, flattened from Merit's
        account-grouped response.

        Merit's /getAccountsWithSites returns:
            {"data": {"accounts": [
                {"id": "<acct-uuid>", "name": "<Account Name>",
                 "sites": [
                    {"id": "<rig-uuid>", "name": "<Rig Name>"},
                    ...
                 ]},
                ...
            ]}}

        We flatten this into a single list of `Rig` objects, preserving
        the account_id and account_name on each rig so downstream code
        can still group/filter by account. Sorted by rig name
        alphabetically for a predictable UI.

        Note: /getAccountsWithSites does not return `riserCount`
        (active operation count). If you need that, you'd have to
        call /searchOperations per rig — we don't bother since
        the link dialog doesn't use it.
        """
        body = transport.get_json(
            "/getAccountsWithSites", None, self._cookies,
        )
        accounts = body.get("data", {}).get("accounts") or []
        if not isinstance(accounts, list):
            raise MeritBadResponse(
                "getAccountsWithSites: 'accounts' was not a list"
            )

        rigs: list[Rig] = []
        for acct in accounts:
            if not isinstance(acct, dict):
                continue
            acct_id = _as_str(acct.get("id"))
            acct_name = _as_str(acct.get("name")) or "Unknown account"
            sites = acct.get("sites") or []
            if not isinstance(sites, list):
                continue
            for s in sites:
                if not isinstance(s, dict) or not s.get("id"):
                    continue
                rigs.append(Rig(
                    id=_as_str(s.get("id")),
                    name=_as_str(s.get("name")) or "Unknown",
                    account_id=acct_id,
                    account_name=acct_name,
                    active_operation_count=0,  # not in this response
                ))
        rigs.sort(key=lambda r: r.name.lower())
        return rigs

    def list_operators(self) -> list[Operator]:
        """Return all operators (oil companies / NOCs) visible to this user.

        Calls Merit's /getAllCatalogs. That endpoint returns MANY catalogs
        (Anomalies, various drilling-related lookups, etc.) — we only want
        `Operators`.

        Response shape:
            { "Catalogs": { "Operators": [ {"ID": int, "Name": str}, ... ],
                            ... many other catalogs ... } }

        Used by the rig-linking UI to populate the operator dropdown.
        Cached by the caller if needed; this method makes one network
        call per invocation.
        """
        # /getAllCatalogs is a GET with no parameters.
        body = transport.get_json("/getAllCatalogs", None, self._cookies)

        catalogs = body.get("data", {}).get("Catalogs") or body.get("Catalogs")
        if not isinstance(catalogs, dict):
            raise MeritBadResponse("getAllCatalogs: no 'Catalogs' in response")

        ops = catalogs.get("Operators") or []
        if not isinstance(ops, list):
            raise MeritBadResponse("getAllCatalogs: 'Operators' was not a list")

        out: list[Operator] = []
        for row in ops:
            if not isinstance(row, dict):
                continue
            op_id = row.get("ID")
            op_name = row.get("Name")
            if op_id is None or not op_name:
                continue
            try:
                out.append(Operator(id=int(op_id), name=str(op_name)))
            except (TypeError, ValueError):
                continue
        # Sort alphabetically so the dropdown is predictable
        out.sort(key=lambda o: o.name.lower())
        return out

    def list_operations(self, rig_id: str) -> list[Operation]:
        """Return operations for one rig, most recent first.

        Merit's /searchOperations returns summary objects without the
        rig-level constants (bopHeight etc.). If you need those, call
        get_operation(op_id) for the specific operation you want.
        """
        if not rig_id:
            raise ValueError("rig_id is required")
        payload = {
            "data": {
                "term": "",
                "count": 100,
                "page": 1,
                "sortDir": "desc",
                "sortCol": "latchdate",
                "siteids": [rig_id],
                "filters": {"confirmedWells": [], "latchedWells": []},
            }
        }
        body = transport.post_json("/searchOperations", payload, self._cookies)
        ops = body.get("data", {}).get("operations") or []
        if not isinstance(ops, list):
            raise MeritBadResponse("searchOperations: 'operations' was not a list")
        return [self._parse_operation(op) for op in ops if isinstance(op, dict)]

    def get_operation(self, operation_id: str) -> OperationDetail:
        """Fetch full operation details including rig-level constants."""
        if not operation_id:
            raise ValueError("operation_id is required")
        body = transport.get_json(
            "/getOperation",
            {"id": operation_id},
            self._cookies,
        )
        data = body.get("data")
        if not isinstance(data, dict):
            raise MeritBadResponse("getOperation: missing 'data'")
        return self._parse_operation_detail(data)

    def get_daily_reports(
        self,
        operation_id: str,
        days: int = 365,
    ) -> list[DailyReport]:
        """Fetch daily reports for an operation.

        `days` is Merit's lookback parameter; 365 captures a full year
        which covers all realistic well durations.
        """
        if not operation_id:
            raise ValueError("operation_id is required")
        body = transport.get_json(
            "/getDailyReports",
            {"operationid": operation_id, "days": days},
            self._cookies,
        )
        dailies = body.get("data", {}).get("dailyReports") or []
        if not isinstance(dailies, list):
            raise MeritBadResponse("getDailyReports: 'dailyReports' was not a list")
        return [
            self._parse_daily(operation_id, d)
            for d in dailies
            if isinstance(d, dict)
        ]

    # ── Writes ──────────────────────────────────────────────────

    def create_operation(self, spec: OperationCreate) -> str:
        """Create a new operation in Merit. Returns the new operation's ID.

        The ID is reserved from Merit's /getIds allocator BEFORE the
        POST, so we know the operation's UUID up-front. This is how
        Merit's own web UI does it — see view.operationedit.js, method
        `generateNewIds` which pre-fetches 100 UUIDs and pops one per
        new operation.

        Wire format
        -----------
        POST /saveOperation with body:

            {"data": {"operation": {
                "action":        "create",
                "id":            "<reserved-uuid>",
                "refoperationid": null,
                "siteid":        "<rig-uuid>",
                "operator":      "<operator-id-as-str>",
                "wellname":      ...,
                "wellapinumber": ...,
                "latchdate":     <unix-seconds>,
                "unlatchdate":   <unix-seconds> | null,
                "waterdepth":    "<stringified-number>",
                "bopheight":     ...,      # 10..100 per Merit validation
                "slipjointstroke": ...,
                "slipjointlength": ...,
                "rkbtowellhead": ...,
                "rkbtoflexball": ...,
                "flexballtotelescope": ...,
                "fieldname":     "<optional>",
                "latitude":      "<stringified-number-or-empty>",
                "longitude":     "<stringified-number-or-empty>",
            }}}

        Merit returns no useful body on success — we confirm success by
        the 200 status and return the UUID we reserved.

        On failure, Merit returns {"message": "<reason>"} which the
        transport layer surfaces via MeritBadResponse.

        Args:
            spec: OperationCreate with every required field populated.

        Returns:
            The reserved Merit operation ID. Caller should store this
            on the local well as merit_operation_id.

        Raises:
            MeritAuthError, MeritUnavailable, MeritBadResponse
        """
        # Reserve the UUID FIRST. If this fails (e.g. Merit is down),
        # we haven't sent anything and there's nothing to clean up.
        new_id = self._reserve_uuid()

        operation = {
            "action":              "create",
            "id":                  new_id,
            "refoperationid":      None,
            "siteid":              spec.rig_id,
            "operator":            str(spec.operator_id),
            "wellname":            spec.well_name,
            "wellapinumber":       spec.well_api_number,
            "latchdate":           _date_to_unix(spec.latch_date),
            "unlatchdate":         _date_to_unix(spec.unlatch_date),
            "waterdepth":          str(spec.water_depth),
            "bopheight":           str(spec.bop_height),
            "slipjointstroke":     str(spec.slip_joint_stroke),
            "slipjointlength":     str(spec.slip_joint_length),
            "rkbtowellhead":       str(spec.rkb_to_wellhead),
            "rkbtoflexball":       str(spec.rkb_to_flexball),
            "flexballtotelescope": str(spec.flexball_to_telescope),
            "fieldname":           spec.field_name or "",
            "latitude":            "" if spec.latitude is None else str(spec.latitude),
            "longitude":           "" if spec.longitude is None else str(spec.longitude),
        }

        payload = {"data": {"operation": operation}}
        transport.post_json("/saveOperation", payload, self._cookies)

        logger.info(
            "Merit operation created: id=%s well=%r rig=%s",
            new_id, spec.well_name, spec.rig_id,
        )
        return new_id

    def update_operation(
        self,
        operation_id: str,
        changes: dict[str, Any],
    ) -> None:
        """Sparse update. Only the fields in `changes` are sent to Merit.

        This matches Merit's own UI behavior — see view.operationedit.js
        `getPostData` where each field is conditionally added only if it
        changed. A sparse update is SAFE because Merit leaves other
        fields alone; we can update just `latchdate` without risking
        overwriting a bop height an operator set correctly.

        Wire format
        -----------
        POST /saveOperation with body:

            {"data": {"operation": {
                "action": "update",
                "id":     "<operation-uuid>",
                <...only the fields in `changes`...>
            }}}

        Accepted field keys (Merit's lowercase write-path names):
            wellname, wellapinumber, fieldname,
            operator,  siteid,  refoperationid,
            latchdate, unlatchdate,
            waterdepth, bopheight, slipjointlength, slipjointstroke,
            rkbtowellhead, rkbtoflexball, flexballtotelescope,
            latitude, longitude

        Values may be Python natives:
          * date / datetime → converted to unix seconds
          * int / float     → stringified (Merit's write path uses strings
                              for numerics)
          * None            → sent as JSON null
          * str             → passed through

        Do not pass `id` or `action` in `changes`; this method supplies
        them.

        Args:
            operation_id: the UUID of the operation to update.
            changes: dict of {field_name: new_value}.

        Raises:
            ValueError if operation_id is empty or changes is empty or
            contains 'id'/'action'.
            MeritAuthError, MeritUnavailable, MeritBadResponse on Merit errors.
        """
        if not operation_id:
            raise ValueError("operation_id is required")
        if not changes:
            raise ValueError("update_operation called with no changes")

        op_payload: dict[str, Any] = {"action": "update", "id": operation_id}
        for k, v in changes.items():
            if k in ("action", "id"):
                raise ValueError(f"do not pass {k!r} in changes")
            if isinstance(v, date):
                op_payload[k] = _date_to_unix(v)
            elif v is None:
                op_payload[k] = None
            elif isinstance(v, (int, float)):
                # Write path uses strings for numerics.
                op_payload[k] = str(v)
            else:
                op_payload[k] = str(v)

        payload = {"data": {"operation": op_payload}}
        transport.post_json("/saveOperation", payload, self._cookies)
        logger.info(
            "Merit operation %s updated: fields=%s",
            operation_id, sorted(changes.keys()),
        )

    def save_daily_reports(
        self,
        operation_id: str,
        dailies: list[DailyReport],
    ) -> list[str]:
        """Batch create or update daily reports for one operation.

        Each DailyReport is routed by its `id` attribute:
          * id is None → this daily will be CREATED. A fresh UUID is
                         reserved from Merit's /getIds allocator.
          * id is set  → this daily will be UPDATED. Only the non-None
                         measurement fields are sent; human-entered
                         drilling fields (overpull, mud weight, etc.)
                         that we don't touch are left alone by Merit.

        This is the same pattern as Merit's own web UI for daily report
        creation — see view.operationedit.js where 100 IDs are pre-
        fetched from /getIds and popped per new row.

        Wire format
        -----------
        POST /saveDailyReports with body:

            {"data": {
                "operation": {"id": "<operation-uuid>"},
                "dailies":   [
                    {"action":      "create" | "update",
                     "operationId": "<operation-uuid>",
                     "id":          "<daily-uuid>",   # reserved for creates
                     "date":        <unix-seconds>,
                     "maxSurfaceCurrent": <number>,   # camelCase on writes!
                     "maxWaveHeight":     <number>,
                     "wavePeriod":        <number>,
                     ...
                    },
                    ...
                ]
            }}

        Note the field-naming inconsistency vs operation create/update:
        daily-report fields are camelCase on the write path (matching
        the read path), whereas operation fields are lowercase on write.
        This is Merit's quirk, not ours.

        Args:
            operation_id: the parent operation's UUID.
            dailies: a list of DailyReport dataclass instances. Empty
                     list returns [].

        Returns:
            A list of the Merit IDs of the saved reports, in the same
            order as the input. For newly-created rows, this is the
            UUID we reserved. For updates, this echoes the input ID.

        Raises:
            ValueError if operation_id is empty.
            MeritAuthError, MeritUnavailable, MeritBadResponse on Merit errors.
        """
        if not operation_id:
            raise ValueError("operation_id is required")
        if not dailies:
            return []

        # Reserve UUIDs up-front for every row that doesn't already
        # have an ID. Doing this in one call is more efficient than
        # reserving one-at-a-time per daily; it also establishes the
        # invariant "we own N specific UUIDs before we write anything."
        create_count = sum(1 for d in dailies if not d.id)
        reserved_ids: list[str] = []
        if create_count > 0:
            reserved_ids = self._reserve_uuids(create_count)

        # Assign reserved UUIDs to the create rows in order.
        assigned_ids: list[str] = []        # what we'll return, aligned to input
        payload_dailies: list[dict[str, Any]] = []
        reserved_idx = 0
        for d in dailies:
            if d.id:
                row_id = d.id
                action = "update"
            else:
                row_id = reserved_ids[reserved_idx]
                reserved_idx += 1
                action = "create"

            assigned_ids.append(row_id)

            entry: dict[str, Any] = {
                "action":      action,
                "operationId": operation_id,
                "id":          row_id,
                "date":        _date_to_unix(d.date),
            }

            # Only send values we actually have. Merit interprets missing
            # keys as "don't touch" — exactly what we want, so we never
            # overwrite a human-entered drilling field with our None.
            _add_if_not_none(entry, "maxSurfaceCurrent", d.max_surface_current)
            _add_if_not_none(entry, "maxWaveHeight",     d.max_wave_height)
            _add_if_not_none(entry, "wavePeriod",        d.wave_period)
            _add_if_not_none(entry, "maxSeabedCurrent",  d.max_seabed_current)
            _add_if_not_none(entry, "currentDuration",   d.current_duration)
            _add_if_not_none(entry, "maxRiserAngle",     d.max_riser_angle)
            _add_if_not_none(entry, "maxOverpull",       d.max_overpull)
            _add_if_not_none(entry, "minOverpull",       d.min_overpull)
            _add_if_not_none(entry, "mudWeight",         d.mud_weight)
            _add_if_not_none(entry, "vesselOffset",      d.vessel_offset)

            if d.abnormalities:
                entry["abnormalities"] = d.abnormalities

            payload_dailies.append(entry)

        payload = {
            "data": {
                "operation": {"id": operation_id},
                "dailies":   payload_dailies,
            }
        }
        transport.post_json("/saveDailyReports", payload, self._cookies)

        logger.info(
            "Saved %d daily reports for operation %s (%d new, %d updated)",
            len(assigned_ids), operation_id,
            create_count, len(assigned_ids) - create_count,
        )
        return assigned_ids

    def update_daily_report(
        self,
        operation_id: str,
        daily_id: str,
        changes: dict[str, Any],
    ) -> None:
        """Sparse update of a single existing daily report.

        Analogous to update_operation: only the fields in `changes` are
        sent. Merit leaves other fields (including `date`) untouched.

        This matches the pattern where Merit's own UI saves a single
        edited value — e.g. setting maxRiserAngle from 2 → 1 POSTs
        just:

            {"data": {
                "operation": {"id": "<op-uuid>"},
                "dailies": [{
                    "action":      "update",
                    "operationId": "<op-uuid>",
                    "id":          "<daily-uuid>",
                    "maxRiserAngle": 1
                }]
            }}

        Prefer save_daily_reports() when creating new dailies or when
        you have a full DailyReport dataclass. Use this when you only
        want to change one or two fields on an existing row.

        Accepted field keys (Merit's camelCase daily-field names):
            date,
            maxSurfaceCurrent, maxWaveHeight, wavePeriod,
            maxSeabedCurrent, currentDuration,
            maxRiserAngle, maxOverpull, minOverpull,
            mudWeight, vesselOffset, abnormalities

        Values may be Python natives:
          * date / datetime → converted to unix seconds
          * int / float     → passed through as numbers (Merit's daily
                              write path accepts numeric types)
          * str             → passed through
          * None            → sent as JSON null (use with care — this
                              will CLEAR the field on Merit's side)

        Args:
            operation_id: parent operation's UUID (sent in both the
                          outer envelope and each daily's `operationId`).
            daily_id: the daily report's UUID.
            changes: dict of {field_name: new_value}. Must not contain
                     'id', 'action', or 'operationId' — this method
                     supplies those.

        Raises:
            ValueError: arguments malformed (empty id, empty changes,
                        reserved keys in changes).
            MeritAuthError / MeritUnavailable / MeritBadResponse: on
                        Merit errors.
        """
        if not operation_id:
            raise ValueError("operation_id is required")
        if not daily_id:
            raise ValueError("daily_id is required")
        if not changes:
            raise ValueError("update_daily_report called with no changes")

        reserved_keys = {"id", "action", "operationId"}
        conflicting = reserved_keys & set(changes.keys())
        if conflicting:
            raise ValueError(
                f"do not pass {sorted(conflicting)!r} in changes"
            )

        entry: dict[str, Any] = {
            "action":      "update",
            "operationId": operation_id,
            "id":          daily_id,
        }
        for k, v in changes.items():
            if isinstance(v, date):
                entry[k] = _date_to_unix(v)
            else:
                # Unlike operation updates, daily-report values stay
                # as their native types — numbers as numbers, strings
                # as strings. Matches the capture: "maxRiserAngle": 1
                # not "maxRiserAngle": "1".
                entry[k] = v

        payload = {
            "data": {
                "operation": {"id": operation_id},
                "dailies":   [entry],
            }
        }
        transport.post_json("/saveDailyReports", payload, self._cookies)
        logger.info(
            "Daily report %s updated (op=%s): fields=%s",
            daily_id, operation_id, sorted(changes.keys()),
        )

    # ── Parsers (Merit read-path JSON → our dataclasses) ────────

    def _parse_operation(self, op: dict) -> Operation:
        """Parse a /searchOperations entry."""
        operator = op.get("operator")
        operator_id = (
            operator.get("id") if isinstance(operator, dict) else operator
        )
        site = op.get("site") or {}
        if not isinstance(site, dict):
            site = {}
        return Operation(
            id=_as_str(op.get("id")),
            well_name=_as_str(op.get("wellName")),
            well_api_number=_as_str(op.get("wellAPINumber")),
            rig_id=_as_str(site.get("id")),
            rig_name=_as_str(site.get("name")),
            latch_date=_unix_to_date(op.get("latchDate")),
            unlatch_date=_unix_to_date(op.get("unlatchDate")),
            operator_id=_as_int(operator_id),
            water_depth=_as_float(op.get("waterDepth")),
            status=_as_int(op.get("status")),
        )

    def _parse_operation_detail(self, data: dict) -> OperationDetail:
        """Parse a /getOperation response (full detail)."""
        op = data.get("operation") or {}
        if not isinstance(op, dict) or not op.get("id"):
            raise MeritBadResponse("getOperation: no operation in response")

        rig = op.get("rig") or {}
        if not isinstance(rig, dict):
            rig = {}

        operator = op.get("operator")
        operator_id = (
            operator.get("id") if isinstance(operator, dict) else operator
        )

        status = op.get("status")
        status_id = status.get("id") if isinstance(status, dict) else status

        return OperationDetail(
            id=_as_str(op.get("id")),
            well_name=_as_str(op.get("wellName")),
            well_api_number=_as_str(op.get("wellApiNumber")),
            rig_id=_as_str(rig.get("id")),
            rig_name=_as_str(rig.get("name")),
            latch_date=_unix_to_date(op.get("latchDate")),
            unlatch_date=_unix_to_date(op.get("unlatchDate")),
            operator_id=_as_int(operator_id),
            water_depth=_as_float(op.get("waterDepth")),
            status=_as_int(status_id),
            bop_height=_as_float(op.get("bopHeight")),
            slip_joint_length=_as_float(op.get("slipJointLength")),
            slip_joint_stroke=_as_float(op.get("slipJointStroke")),
            rkb_to_wellhead=_as_float(op.get("rkbToWellhead")),
            rkb_to_flexball=_as_float(op.get("rkbToFlexball")),
            flexball_to_telescope=_as_float(op.get("flexballToTelescope")),
            field_name=_as_str(op.get("fieldName")),
            latitude=op.get("latitude"),  # may be None; don't coerce
            longitude=op.get("longitude"),
            can_edit=bool(data.get("canEditOperation")),
        )

    def _parse_daily(self, operation_id: str, d: dict) -> DailyReport:
        return DailyReport(
            id=_as_str(d.get("id")) or None,
            operation_id=operation_id,
            date=_unix_to_date(d.get("date")) or date.min,
            max_surface_current=_nullable_float(d.get("maxSurfaceCurrent")),
            max_wave_height=_nullable_float(d.get("maxWaveHeight")),
            wave_period=_nullable_float(d.get("wavePeriod")),
            max_seabed_current=_nullable_float(d.get("maxSeabedCurrent")),
            current_duration=_nullable_float(d.get("currentDuration")),
            max_riser_angle=_nullable_float(d.get("maxRiserAngle")),
            max_overpull=_nullable_float(d.get("maxOverpull")),
            min_overpull=_nullable_float(d.get("minOverpull")),
            mud_weight=_nullable_float(d.get("mudWeight")),
            vessel_offset=_nullable_float(d.get("vesselOffset")),
            abnormalities=_as_str(d.get("abnormalities")),
        )


def _add_if_not_none(d: dict, key: str, value: Any) -> None:
    if value is not None:
        d[key] = value


def _nullable_float(v: Any) -> float | None:
    """Like _as_float but preserves None. Merit uses null for 'no value'."""
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None