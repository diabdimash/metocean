"""
services/merit_push.py
----------------------
Push-action orchestration.

Sits between the UI dialogs and the MeritClient. Handles:

    * Building Merit payloads from the combination of:
        - The MetOcean well (dates, name, coords)
        - The rig_link defaults (bop_height, operator, etc.)
        - Optional user overrides from the confirmation form
    * Client-side validation (bopheight 10..100, required fields present)
    * Invoking the MeritClient
    * Classifying failures into user-actionable error types
    * Writing success/failure to the audit log with rich details
    * Updating local well state on success (merit_operation_id, etc.)
    * Auto-refreshing the vessel's sync state so the UI reflects reality

What this module does NOT do:

    * Any UI. The caller (dialog) is responsible for confirmation,
      button handling, rendering errors.
    * Any direct Merit HTTP. It goes through MeritClient.
    * Any scheduling. Every push is user-initiated.
    * Recovery after network timeout. We trust the subsequent sync
      refresh to reconcile truth with Merit — we never ask the user
      to verify manually.

Public API
----------

    push_new_operation(well_id, cookies, overrides, user_email) -> str
    push_daily_reports(well_id, cookies, dates, user_email) -> int
    accept_merit_dates(well_id, cookies, user_email) -> None
    push_metocean_dates(well_id, cookies, user_email) -> None

All four raise PushError subclasses on failure. Caller UI should catch
PushError and display .user_message. Nothing else leaks.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from database import get_connection
from repositories import audit_repo, rig_link_repo, well_repo
from services import merit_sync
from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritClient,
    MeritUnavailable,
)
from services.merit.types import DailyReport, OperationCreate

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────────────────────────
# Error hierarchy
# ──────────────────────────────────────────────────────────────────
#
# Every push method raises a PushError subclass on failure. The UI
# catches the base class and displays e.user_message. The subclass
# tells the UI whether to bounce to login (auth), let the user retry
# (unavailable), edit their input (validation), etc.

class PushError(Exception):
    """Base class for all push failures. UI catches this."""
    def __init__(self, user_message: str, *, detail: str = ""):
        super().__init__(user_message)
        self.user_message = user_message
        self.detail = detail       # longer tech detail for logs

    def __str__(self) -> str:
        return self.user_message


class PushValidationError(PushError):
    """Local validation caught a problem before we hit Merit.
    Example: bopheight out of the 10..100 range, required field missing.
    UI: show the message, keep the form open for the user to fix."""


class PushAuthError(PushError):
    """Merit's session cookies no longer work. User needs to re-login.
    UI: bounce to /login."""


class PushUnavailableError(PushError):
    """Merit unreachable or 5xx. Retry likely works.
    UI: show 'try again in a moment'."""


class PushMeritRejectError(PushError):
    """Merit returned a logical error — the request was well-formed
    but Merit refused it (permission denied, data constraint, etc.).
    UI: show Merit's error message, suggest the user investigate."""


class PushUnknownError(PushError):
    """Something weird happened — malformed response from Merit, or an
    internal bug. UI: show the message, sync refresh will reconcile
    reality."""


# ──────────────────────────────────────────────────────────────────
# Validation
# ──────────────────────────────────────────────────────────────────

# Merit's UI enforces this range; we enforce it too so the user gets
# a friendly error before we ever hit the network. Anything Merit
# enforces that we don't know about will surface as PushMeritRejectError.
_BOP_HEIGHT_MIN = 10.0
_BOP_HEIGHT_MAX = 100.0


def _validate_create_spec(spec: OperationCreate) -> None:
    """Raise PushValidationError if `spec` fails client-side rules."""
    problems: list[str] = []

    # Required-ish fields
    if not spec.rig_id:
        problems.append("rig is not linked")
    if not (spec.well_name or "").strip():
        problems.append("well name is required")
    if not (spec.well_api_number or "").strip():
        problems.append("well API number is required")
    if spec.operator_id is None or int(spec.operator_id) <= 0:
        problems.append("operator is required")
    if spec.latch_date is None:
        problems.append("latch date is required")

    # Numeric ranges
    bh = float(spec.bop_height or 0)
    if not (_BOP_HEIGHT_MIN <= bh <= _BOP_HEIGHT_MAX):
        problems.append(
            f"BOP height must be between {_BOP_HEIGHT_MIN:g} and "
            f"{_BOP_HEIGHT_MAX:g} (got {bh:g})"
        )

    # Everything else just needs to be present and >0 (Merit enforces
    # specifics). We don't want the user tripping on silly defaults
    # like slip_joint_length=0 which Merit would also reject but more
    # cryptically.
    for name, val in [
        ("slip joint length",     spec.slip_joint_length),
        ("slip joint stroke",     spec.slip_joint_stroke),
        ("RKB to wellhead",       spec.rkb_to_wellhead),
        ("RKB to flexball",       spec.rkb_to_flexball),
        ("flexball to telescope", spec.flexball_to_telescope),
        ("water depth",           spec.water_depth),
    ]:
        if val is None or float(val) <= 0:
            problems.append(f"{name} must be positive")

    if problems:
        raise PushValidationError(
            "Please fix the following before pushing: "
            + "; ".join(problems)
        )


# ──────────────────────────────────────────────────────────────────
# Merit-client error translation
# ──────────────────────────────────────────────────────────────────

def _translate(e: Exception, default_prefix: str) -> PushError:
    """Convert a MeritClient exception into the right PushError subclass.

    Centralized so every push method handles failures the same way.
    Unknown exceptions become PushUnknownError so nothing leaks.
    """
    if isinstance(e, MeritAuthError):
        return PushAuthError(
            "Your Merit session has expired. Please sign out and "
            "sign back in.",
            detail=str(e),
        )
    if isinstance(e, MeritUnavailable):
        return PushUnavailableError(
            "Merit is unreachable. Please try again in a moment.",
            detail=str(e),
        )
    if isinstance(e, MeritBadResponse):
        # This typically carries Merit's own error message in str(e)
        # (from a "message" field in Merit's JSON error body). Show it.
        msg = str(e).strip() or "Merit returned an unexpected response."
        return PushMeritRejectError(
            f"{default_prefix}: {msg}",
            detail=str(e),
        )
    # Truly unexpected — don't lose it, but don't pretend to know what it is.
    return PushUnknownError(
        f"{default_prefix}: unexpected error — {e}",
        detail=repr(e),
    )


# ──────────────────────────────────────────────────────────────────
# Spec building from well + rig_link + overrides
# ──────────────────────────────────────────────────────────────────

def _build_create_spec(
    well: dict,
    link,                                   # RigLink from rig_link_repo
    overrides: dict | None,
) -> OperationCreate:
    """Combine the well, its rig link's defaults, and the user's
    overrides into a concrete OperationCreate.

    Priority (highest first):
        1. overrides (user's form edits in the confirmation dialog)
        2. rig link defaults (bop_height etc.)
        3. the well itself (dates, name, coords)
    """
    overrides = dict(overrides or {})

    # Dates from well (confirmed_*, falling back to detected_*).
    latch_str = well.get("confirmed_start") or well.get("detected_start")
    unlatch_str = well.get("confirmed_end")   # None → ongoing; Merit accepts null

    latch_date = _parse_date(overrides.pop("latch_date", None) or latch_str)
    unlatch_date = _parse_date(overrides.pop("unlatch_date", None) or unlatch_str)

    # Well identifiers — allow override, default to what the well has.
    # well_name is not mandatory in MetOcean ("Well 1" fallback), so the
    # user is expected to type a real name in the dialog for first push.
    well_name = str(overrides.pop("well_name", well.get("well_name") or "")).strip()
    well_api = str(overrides.pop(
        "well_api_number",
        well.get("well_name") or "",     # default: use well_name as api too
    )).strip()

    # Coords from the well (AIS-derived).
    lat = overrides.pop("latitude", well.get("lat"))
    lon = overrides.pop("longitude", well.get("lon"))

    # Rig-level constants — from link defaults unless overridden.
    # water_depth: MetOcean doesn't track this, so we require an override.
    water_depth = overrides.pop("water_depth", None)
    if water_depth is None:
        raise PushValidationError(
            "Water depth is required — MetOcean doesn't track it, so "
            "the user needs to supply it at push time."
        )

    # Numbers can come in as str from form fields. Coerce.
    def _num(v, default=None):
        if v is None or v == "":
            return default
        try:
            return float(v)
        except (TypeError, ValueError):
            return default

    # Defaults come from the link; overrides win.
    def _field(name: str, link_default: float) -> float:
        v = _num(overrides.pop(name, None), link_default)
        return v if v is not None else link_default

    spec = OperationCreate(
        rig_id=link.merit_rig_id,
        operator_id=int(overrides.pop("operator_id", link.default_operator_id)),
        well_name=well_name,
        well_api_number=well_api,
        latch_date=latch_date,
        unlatch_date=unlatch_date,
        water_depth=_num(water_depth) or 0.0,
        bop_height=_field("bop_height",           link.default_bop_height),
        slip_joint_length=_field("slip_joint_length", link.default_slip_joint_length),
        slip_joint_stroke=_field("slip_joint_stroke", link.default_slip_joint_stroke),
        rkb_to_wellhead=_field("rkb_to_wellhead",      link.default_rkb_to_wellhead),
        rkb_to_flexball=_field("rkb_to_flexball",      link.default_rkb_to_flexball),
        flexball_to_telescope=_field("flexball_to_telescope", link.default_flexball_to_telescope),
        field_name=str(overrides.pop("field_name", "") or ""),
        latitude=_num(lat),
        longitude=_num(lon),
    )

    if overrides:
        # Anything left over the caller misnamed — surface it loudly
        # so we don't silently ignore user edits.
        logger.warning(
            "_build_create_spec: unknown override keys ignored: %s",
            sorted(overrides.keys()),
        )

    return spec


# ──────────────────────────────────────────────────────────────────
# Action: push new operation (Unpushed → create in Merit)
# ──────────────────────────────────────────────────────────────────

def push_new_operation(
    well_id: int,
    cookies: dict[str, str],
    overrides: dict | None,
    user_email: str,
) -> str:
    """Create a new Merit operation for an unpushed well.

    Steps:
        1. Load the well + its vessel's rig_link
        2. Build an OperationCreate from well + link + overrides
        3. Validate client-side
        4. Reserve UUID + POST /saveOperation
        5. Write merit_operation_id + merit_first_pushed_at on the well
        6. Audit (success)
        7. Auto-refresh the vessel's sync state

    Returns
    -------
    The newly-created Merit operation ID.

    Raises
    ------
    PushValidationError, PushAuthError, PushUnavailableError,
    PushMeritRejectError, PushUnknownError.
    """
    well = _require_well(well_id)
    link = _require_link_for_well(well)

    # Build + validate BEFORE we do anything with Merit.
    try:
        spec = _build_create_spec(well, link, overrides)
    except PushValidationError:
        # Early exit, nothing to undo. Still worth auditing though —
        # validation errors are user errors and may be a signal.
        _audit_failure(
            "merit_push_operation_create", well_id, user_email,
            "validation", "spec build failed",
            details={"overrides": (overrides or {})},
        )
        raise
    _validate_create_spec(spec)

    # Push.
    client = MeritClient(cookies)
    try:
        new_op_id = client.create_operation(spec)
    except Exception as e:
        err = _translate(e, "Could not create operation")
        _audit_failure(
            "merit_push_operation_create", well_id, user_email,
            type(err).__name__, err.detail or err.user_message,
            details={
                "well_name": spec.well_name,
                "rig_id":    spec.rig_id,
            },
        )
        raise err from e

    # Write local state.
    _record_first_push(well_id, new_op_id)

    # Audit success.
    audit_repo.record(
        "merit_push_operation_create",
        user_email=user_email,
        target_type="well",
        target_id=str(well_id),
        details={
            "merit_operation_id": new_op_id,
            "well_name":          spec.well_name,
            "well_api_number":    spec.well_api_number,
            "rig_id":             spec.rig_id,
            "latch_date":         spec.latch_date.isoformat() if spec.latch_date else None,
            "unlatch_date":       spec.unlatch_date.isoformat() if spec.unlatch_date else None,
        },
        success=True,
    )

    # Auto-refresh the vessel's sync state so the UI reflects reality.
    _refresh_sync_silent(well["vessel_id"], cookies)

    return new_op_id


# ──────────────────────────────────────────────────────────────────
# Action: push daily reports (synced_new_data → push missing dates)
# ──────────────────────────────────────────────────────────────────

def push_daily_reports(
    well_id: int,
    cookies: dict[str, str],
    dates: list[str] | None,
    user_email: str,
) -> int:
    """Push MetOcean daily weather data to Merit for a synced well.

    Behavior:
        1. Load the well — must be bound to a merit_operation_id.
        2. Trigger a Stormglass fetch for any dates in the well's date
           range that don't yet have weather data. This is the
           "lazy fetch" model — weather is pulled on-demand at push
           time, not on a background scheduler.
        3. Load weather rows from metocean_data.
        4. Filter to:
             a. The dates the caller asked to push (or all, if None).
             b. Dates within the well's CURRENT [start, end] range —
                drops orphan rows from earlier ongoing periods.
             c. Dates Merit doesn't already have (re-checked against
                Merit's live daily list right before sending — guards
                against duplicates if the dialog data was stale).
        5. POST to Merit's /saveDailyReports.

    The (b) and (c) filters are defensive belts-and-suspenders. The
    dialog already filters by range and known-Merit-dates at open
    time, but the dialog data can go stale if the user leaves it
    open for a while. The backend re-checks to be safe.

    Args:
        well_id: the well whose weather we're pushing.
        cookies: session cookies.
        dates: a list of YYYY-MM-DD strings to push, OR None meaning
               "push every date MetOcean has that Merit doesn't" —
               in practice the UI will usually pass an explicit list
               because the user deselected some dates in the dialog.
        user_email: for audit.

    Returns the number of daily reports actually sent.

    Requires the well to already have a merit_operation_id (i.e. the
    operation exists in Merit). If it doesn't, raises PushValidationError.
    """
    well = _require_well(well_id)
    merit_op_id = well.get("merit_operation_id")
    if not merit_op_id:
        raise PushValidationError(
            "This well hasn't been pushed to Merit yet — push the "
            "operation first, then push its daily reports."
        )

    # Step 1: lazy-fetch weather. The Stormglass module already handles
    # ongoing wells (treats end as today when confirmed_end is NULL) and
    # only fetches missing dates, so it's cheap if everything's cached.
    # Failure here is non-fatal — we proceed with whatever weather is
    # already in metocean_data so an API outage doesn't block a push.
    try:
        from services.stormglass import fetch_metocean_for_well
        fetch_result = fetch_metocean_for_well(well_id)
        logger.info(
            "Lazy weather fetch for well %d: %s",
            well_id, fetch_result,
        )
    except Exception:
        logger.exception(
            "Lazy weather fetch failed for well %d — proceeding with "
            "existing metocean_data rows",
            well_id,
        )

    # Step 2: load MetOcean weather rows for this well.
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT data_date, max_current_kts, max_wave_height_ft, "
            "       wave_period_sec, hours_current_over_2kts "
            "FROM metocean_data WHERE well_id = ? ORDER BY data_date ASC",
            (int(well_id),),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise PushValidationError(
            "MetOcean has no weather data for this well, and the lazy "
            "fetch couldn't retrieve any. Check the Stormglass API key "
            "and the well's coordinates."
        )

    # Step 3 — defense: filter rows by the well's CURRENT date range.
    #
    # `metocean_data` can contain rows outside the well's current
    # [start, end] if the well used to be longer and was shrunk
    # without cleanup (or before the well_card.py cropping fix
    # landed). Pushing those orphans to Merit would create dailies
    # dated outside the operation's latch/unlatch range — wrong on
    # Merit's side and confusing to anyone reading the operation
    # record. So we hard-filter to the well's current range,
    # regardless of what's in metocean_data.
    range_start_str = (
        well.get("confirmed_start") or well.get("detected_start") or ""
    )
    is_ongoing = bool(well.get("is_ongoing"))
    range_end_str = (
        None if is_ongoing
        else (well.get("confirmed_end") or well.get("detected_end") or "")
    )
    if range_end_str is None:
        # Ongoing — accept anything up to today.
        range_end_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Step 4 — defense: fetch Merit's current dailies right before the
    # send and skip any dates Merit already has.
    #
    # This catches the case where the user opened the push dialog,
    # walked away, and confirmed an hour later — Merit could have
    # acquired dailies in the meantime (another engineer typing them
    # in directly, an import, etc.). Without this, our `id=None`
    # creates would duplicate Merit's existing dailies.
    #
    # We fall back to "no Merit-side data" if the fetch fails — the
    # original sync state was good enough at dialog time, the dialog
    # already filtered out Merit's known dates, and the user has
    # already confirmed. We don't want a flaky Merit read to block
    # the actual push.
    client = MeritClient(cookies)
    merit_existing_dates: set[str] = set()
    try:
        existing = client.get_daily_reports(merit_op_id, days=365)
        for dr in existing:
            if dr.date:
                merit_existing_dates.add(dr.date.strftime("%Y-%m-%d"))
    except Exception:
        logger.exception(
            "Failed to re-fetch Merit dailies before push for well %d "
            "— proceeding without dedup check",
            well_id,
        )

    # Build DailyReport objects. Two filters:
    #   * `wanted`: dates the user picked in the dialog (or None for all)
    #   * range filter: drop rows outside the well's current dates
    #   * dedup filter: drop dates Merit already has
    wanted = set(dates) if dates else None
    dailies: list[DailyReport] = []
    skipped_out_of_range = 0
    skipped_already_in_merit = 0
    for r in rows:
        d_str = str(r["data_date"])[:10]
        if wanted is not None and d_str not in wanted:
            continue
        # Range filter
        if not (range_start_str <= d_str <= range_end_str):
            skipped_out_of_range += 1
            continue
        # Dedup filter — never re-push something Merit already has.
        if d_str in merit_existing_dates:
            skipped_already_in_merit += 1
            continue
        dailies.append(DailyReport(
            id=None,                        # NEW daily — client will reserve UUIDs
            operation_id=merit_op_id,
            date=_parse_date(d_str),
            # MetOcean → Merit field mapping. MetOcean stores knots and
            # feet; Merit's fields don't specify units — we pass the
            # numbers through unchanged. If unit conversion is needed,
            # it'd go here.
            #
            # current_duration: Merit's name for "hours over the 2kt
            # threshold" — same semantic as our computed
            # hours_current_over_2kts (counted in stormglass.py against
            # CURRENT_THRESHOLD_KTS). We always had the value; we just
            # weren't pushing it.
            max_surface_current=_opt_float(r["max_current_kts"]),
            max_wave_height=_opt_float(r["max_wave_height_ft"]),
            wave_period=_opt_float(r["wave_period_sec"]),
            current_duration=_opt_float(r["hours_current_over_2kts"]),
        ))

    if skipped_out_of_range or skipped_already_in_merit:
        logger.info(
            "push_daily_reports well=%d: filtered %d out-of-range, "
            "%d already-in-merit; sending %d",
            well_id, skipped_out_of_range, skipped_already_in_merit,
            len(dailies),
        )

    if not dailies:
        # Provide a more informative error than the generic one when
        # the cause is "Merit already has everything we'd send."
        if skipped_already_in_merit and not skipped_out_of_range:
            raise PushValidationError(
                "Merit already has daily reports for every date you "
                "selected. Nothing left to push."
            )
        if skipped_out_of_range and not skipped_already_in_merit:
            raise PushValidationError(
                "None of the selected dates fall within this well's "
                f"current range ({range_start_str} → "
                f"{range_end_str if not is_ongoing else 'ongoing'}). "
                "If the well's dates changed recently, the orphan "
                "weather data has been kept locally but won't be sent."
            )
        raise PushValidationError(
            "None of the specified dates matched MetOcean weather data."
        )

    # Push.
    try:
        sent_ids = client.save_daily_reports(merit_op_id, dailies)
    except Exception as e:
        err = _translate(e, "Could not push daily reports")
        _audit_failure(
            "merit_push_daily_reports", well_id, user_email,
            type(err).__name__, err.detail or err.user_message,
            details={
                "merit_operation_id": merit_op_id,
                "attempted_count":    len(dailies),
            },
        )
        raise err from e

    audit_repo.record(
        "merit_push_daily_reports",
        user_email=user_email,
        target_type="well",
        target_id=str(well_id),
        details={
            "merit_operation_id":         merit_op_id,
            "count":                      len(sent_ids),
            "dates":                      [d.date.isoformat() for d in dailies],
            "skipped_out_of_range":       skipped_out_of_range,
            "skipped_already_in_merit":   skipped_already_in_merit,
        },
        success=True,
    )

    _refresh_sync_silent(well["vessel_id"], cookies)

    return len(sent_ids)


# ──────────────────────────────────────────────────────────────────
# Action: accept Merit's dates (conflict resolution — local only)
# ──────────────────────────────────────────────────────────────────

def accept_merit_dates(
    well_id: int,
    cookies: dict[str, str],
    user_email: str,
) -> None:
    """Resolve a conflict by accepting Merit's dates as authoritative.

    This action does NOT call Merit. It only updates MetOcean's local
    state:
        * Binds the well to the conflicting Merit operation via
          merit_operation_id
        * Updates confirmed_start / confirmed_end to Merit's latch /
          unlatch dates
        * Preserves detected_start / detected_end (historical AIS record)
        * Preserves all existing metocean_data rows even if some now
          fall outside the new confirmed range (see user decisions)

    After, triggers a sync refresh so the conflict clears and the well
    rolls to synced_current (or synced_new_data if MetOcean has dates
    Merit doesn't).

    Raises PushValidationError if the well isn't in a conflict state.
    """
    well = _require_well(well_id)

    # Only makes sense for conflicts — the cached sync state tells us
    # what Merit op the conflict is against. We need fresh Merit data
    # to know the actual latch/unlatch to copy, so we do a sync refresh
    # FIRST to populate the info.
    summary = merit_sync.refresh_sync_for_vessel(well["vessel_id"], cookies)
    row = _find_well_row_in_summary(summary, well_id)
    if row is None:
        raise PushValidationError(
            "Couldn't find this well in the current sync summary."
        )
    if row.sync_state != merit_sync.STATE_CONFLICT:
        raise PushValidationError(
            f"Cannot accept Merit's dates — well is in state "
            f"'{row.sync_state}', not 'conflict'."
        )
    if not row.conflict_merit_op_id or not row.conflict_merit_start:
        raise PushValidationError(
            "No Merit operation to accept dates from."
        )

    old_start = well.get("confirmed_start")
    old_end = well.get("confirmed_end")
    new_start = row.conflict_merit_start
    new_end = row.conflict_merit_end     # may be None → ongoing on Merit side

    # Apply locally.
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE wells SET "
            "  confirmed_start = ?, "
            "  confirmed_end = ?, "
            "  merit_operation_id = ? "
            "WHERE id = ?",
            (new_start, new_end, row.conflict_merit_op_id, int(well_id)),
        )
        conn.commit()
    finally:
        conn.close()

    audit_repo.record(
        "merit_accept_merit_dates",
        user_email=user_email,
        target_type="well",
        target_id=str(well_id),
        details={
            "merit_operation_id":   row.conflict_merit_op_id,
            "old_confirmed_start":  old_start,
            "new_confirmed_start":  new_start,
            "old_confirmed_end":    old_end,
            "new_confirmed_end":    new_end,
        },
        success=True,
    )

    # Re-refresh so the UI shows the resolved state.
    _refresh_sync_silent(well["vessel_id"], cookies)


# ──────────────────────────────────────────────────────────────────
# Action: push MetOcean's dates (conflict resolution — writes to Merit)
# ──────────────────────────────────────────────────────────────────

def push_metocean_dates(
    well_id: int,
    cookies: dict[str, str],
    user_email: str,
) -> None:
    """Resolve a conflict by updating Merit's operation to match
    MetOcean's dates.

    Sparse update — only latchdate and unlatchdate are sent. Merit
    leaves bopheight, operator, etc. alone.

    Requires the well to be in conflict state with a known Merit op ID.
    """
    well = _require_well(well_id)

    summary = merit_sync.refresh_sync_for_vessel(well["vessel_id"], cookies)
    row = _find_well_row_in_summary(summary, well_id)
    if row is None:
        raise PushValidationError("Couldn't find well in current sync summary.")
    if row.sync_state != merit_sync.STATE_CONFLICT:
        raise PushValidationError(
            f"Cannot push dates — well is in state '{row.sync_state}', "
            f"not 'conflict'."
        )
    if not row.conflict_merit_op_id:
        raise PushValidationError(
            "No Merit operation to update."
        )

    mo_latch = _parse_date(well.get("confirmed_start") or well.get("detected_start"))
    mo_unlatch = _parse_date(well.get("confirmed_end"))
    if mo_latch is None:
        raise PushValidationError("This well has no start date to push.")

    merit_op_id = row.conflict_merit_op_id
    changes: dict[str, object] = {
        "latchdate":   mo_latch,
        "unlatchdate": mo_unlatch,        # None → JSON null → ongoing
    }

    client = MeritClient(cookies)
    try:
        client.update_operation(merit_op_id, changes)
    except Exception as e:
        err = _translate(e, "Could not update Merit dates")
        _audit_failure(
            "merit_push_operation_update", well_id, user_email,
            type(err).__name__, err.detail or err.user_message,
            details={
                "merit_operation_id": merit_op_id,
                "attempted_changes":  {
                    k: (v.isoformat() if hasattr(v, "isoformat") else v)
                    for k, v in changes.items()
                },
            },
        )
        raise err from e

    # Bind the well to this Merit op now — the dates match so it'll
    # flip to synced_current after the sync refresh.
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE wells SET merit_operation_id = ? WHERE id = ?",
            (merit_op_id, int(well_id)),
        )
        conn.commit()
    finally:
        conn.close()

    audit_repo.record(
        "merit_push_operation_update",
        user_email=user_email,
        target_type="well",
        target_id=str(well_id),
        details={
            "merit_operation_id": merit_op_id,
            "old_latch_merit":    row.conflict_merit_start,
            "old_unlatch_merit":  row.conflict_merit_end,
            "new_latch":          mo_latch.isoformat(),
            "new_unlatch":        mo_unlatch.isoformat() if mo_unlatch else None,
        },
        success=True,
    )

    _refresh_sync_silent(well["vessel_id"], cookies)


# ──────────────────────────────────────────────────────────────────
# Internals
# ──────────────────────────────────────────────────────────────────

def _require_well(well_id: int) -> dict:
    """Load a well row as dict, or raise PushValidationError."""
    well = well_repo.find_by_id(int(well_id))
    if not well:
        raise PushValidationError(f"Well {well_id} not found.")
    return well


def _require_link_for_well(well: dict):
    """Load the rig_link for the well's vessel, or raise."""
    vid = well.get("vessel_id")
    if vid is None:
        raise PushValidationError("Well has no vessel.")
    link = rig_link_repo.find_by_vessel_id(int(vid))
    if link is None:
        raise PushValidationError(
            "This vessel is not linked to a Merit rig. Link it first."
        )
    return link


def _record_first_push(well_id: int, merit_operation_id: str) -> None:
    """Write merit_operation_id + merit_first_pushed_at after a successful
    create. Safe to call once — subsequent pushes don't hit this path."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_connection()
    try:
        conn.execute(
            "UPDATE wells SET "
            "  merit_operation_id    = ?, "
            "  merit_first_pushed_at = ? "
            "WHERE id = ?",
            (merit_operation_id, now, int(well_id)),
        )
        conn.commit()
    finally:
        conn.close()


def _refresh_sync_silent(vessel_id: int, cookies: dict[str, str]) -> None:
    """Best-effort sync refresh after a successful push.

    If this fails, the push was still successful — we don't raise. The
    user will see a stale sync summary until they click Refresh manually,
    but nothing is corrupt. We log it.
    """
    try:
        merit_sync.refresh_sync_for_vessel(int(vessel_id), cookies)
    except Exception:
        logger.exception(
            "Post-push sync refresh failed for vessel %s — push itself "
            "succeeded; the user may need to click Refresh manually.",
            vessel_id,
        )


def _find_well_row_in_summary(summary, well_id: int):
    for r in summary.metocean_wells:
        if r.well_id == int(well_id):
            return r
    return None


def _audit_failure(
    action: str,
    well_id: int,
    user_email: str,
    error_class: str,
    error_message: str,
    *,
    details: dict,
) -> None:
    """Record a failed push attempt. Wraps audit_repo.record() with
    shape consistent with the success-path call."""
    audit_repo.record(
        action,
        user_email=user_email,
        target_type="well",
        target_id=str(well_id),
        success=False,
        error_message=f"{error_class}: {error_message}"[:500],
        details=details,
    )


def _parse_date(v):
    """Accept date | datetime | 'YYYY-MM-DD' str | None → date | None."""
    if v is None or v == "":
        return None
    if hasattr(v, "year") and hasattr(v, "month") and hasattr(v, "day"):
        # date or datetime
        from datetime import date as _date
        if isinstance(v, _date):
            return v
        try:
            return v.date()
        except AttributeError:
            pass
    try:
        s = str(v)[:10]
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _opt_float(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None