"""
services/merit/types.py
-----------------------
Dataclasses for Merit concepts, using MetOcean naming conventions
(snake_case, unambiguous field names).

Merit's JSON uses camelCase on reads and lowercase on writes — both
inconsistencies are absorbed by client.py's parse/serialize methods.
Nothing outside services/merit/ should ever see Merit's raw field
names.

Terminology map:
    Merit term      MetOcean term         Physical thing
    ─────────────────────────────────────────────────────────────
    site            rig / vessel          Drilling rig or vessel
    operation       well                  One drilling job at one well
    dailyReport     daily_report          Day of data for an operation
"""

from dataclasses import dataclass, field
from datetime import date

ROLE_NAMES: dict[int, str] = {
    0: "Admin",
    1: "Owner Representative",
    2: "Owner Subsea Engineer",
    3: "Riser Inspector",
    4: "Riser Superintendent",
    5: "Riser Engineer",
    6: "Riser Manager",
    7: "Auditor",
    8: "Operations Manager",
    9: "Client Approver",
}

ADMIN_ROLE_IDS: frozenset[int] = frozenset({0, 6})

@dataclass(frozen=True)
class Permissions:
    """The signed-in user's permission flags + identity from Merit's
    /hasPermission endpoint.

    Source: POST /hasPermission

    Attributes:
        role_ids:     the role IDs the user holds (e.g. {6} for a
                      Riser Manager, {0, 6} for an admin who's also
                      a Riser Manager).
        role_names:   id -> human name lookup, taken from the
                      hard-coded ROLE_NAMES catalog. Merit doesn't
                      return a role-name catalog in this endpoint
                      so the catalog has to live on our side; if
                      Merit adds a new role we haven't seen yet,
                      its ID shows up as "Role <ID>" until we
                      update ROLE_NAMES.
        merit_name:   the user's real name as Merit knows it (e.g.
                      "María Pérez"). May be None on legacy Merit
                      servers that don't return it.
        merit_email:  the user's email as Merit knows it. Should
                      match the session email but we capture it
                      defensively in case Merit ever normalises
                      (e.g. canonicalising case).
        merit_userid: Merit's internal UUID for the user. Currently
                      unused by MetOcean but stored in case future
                      features need it.
    """
    role_ids:     frozenset[int]
    role_names:   dict[int, str]
    merit_name:   str | None = None
    merit_email:  str | None = None
    merit_userid: str | None = None

    def is_admin(self) -> bool:
        """True if any of the user's roles grants MetOcean admin
        access (see ADMIN_ROLE_IDS)."""
        return bool(self.role_ids & ADMIN_ROLE_IDS)

    def role_labels(self) -> list[str]:
        """Sorted list of human-readable role names the user has.
        Used by the profile modal."""
        return sorted(
            self.role_names.get(rid, f"Role {rid}")
            for rid in self.role_ids
        )
    
# ──────────────────────────────────────────────────────────────────
# Operator (Merit operator — oil company / NOC)
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Operator:
    """An operator (oil company) from Merit's /getAllCatalogs response.

    Each operation Merit stores has an operator_id referencing one of
    these rows. MetOcean needs the list so the rig-linking UI can
    present a dropdown instead of asking the user to type an ID.

    Source: GET /getAllCatalogs  →  data.Catalogs.Operators[*]
    """
    id: int
    name: str


# ──────────────────────────────────────────────────────────────────
# Rig (Merit "site")
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Rig:
    """A rig / vessel as it appears in Merit's /getAccountsWithSites
    response.

    `id` is an opaque UUID string. `name` is human-facing.
    `account_id` / `account_name` identify which Merit account
    (organization) owns this rig — retained so future features can
    filter or group the rig list by account, and so admin users with
    access to multiple accounts see the ownership context.

    Source: GET /getAccountsWithSites  →  data.accounts[].sites[*]
    """
    id: str
    name: str
    account_id: str = ""
    account_name: str = ""
    active_operation_count: int = 0


# ──────────────────────────────────────────────────────────────────
# Operation (Merit "operation" = MetOcean "well")
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Operation:
    """An operation summary as it appears in Merit's /searchOperations
    response. For full details (rig-level constants, flexball etc.)
    use OperationDetail from get_operation()."""
    id: str
    well_name: str
    well_api_number: str
    rig_id: str
    rig_name: str
    latch_date: date | None
    unlatch_date: date | None       # None = ongoing (unlatchDate is null)
    operator_id: int
    water_depth: float
    status: int                      # 1 = planned, 2 = active (per observed data)


@dataclass(frozen=True)
class OperationDetail:
    """Full operation data returned by /getOperation.

    Includes rig-level configuration constants (bopHeight, slipJoint*,
    rkbTo*, flexballToTelescope). These values are typically the same
    across all operations on a given rig, so MetOcean can cache them
    per rig-link and pre-fill create forms.
    """
    id: str
    well_name: str
    well_api_number: str
    rig_id: str
    rig_name: str
    latch_date: date | None
    unlatch_date: date | None
    operator_id: int
    water_depth: float
    status: int

    # Rig-level configuration
    bop_height: float
    slip_joint_length: float
    slip_joint_stroke: float
    rkb_to_wellhead: float
    rkb_to_flexball: float
    flexball_to_telescope: float

    # Optional location data
    field_name: str = ""
    latitude: float | None = None
    longitude: float | None = None

    # Permission flags Merit reports
    can_edit: bool = False


@dataclass
class OperationCreate:
    """Payload for creating a new operation in Merit.

    NOT frozen — UI code builds this up as the user fills in a form.
    Every field Merit requires on create is represented; callers must
    supply sensible values for all of them.

    Rig-level constants (bop_height etc.) are typically copied from
    the most recent operation on the target rig rather than collected
    from the user every time.
    """
    rig_id: str
    operator_id: int
    well_name: str
    well_api_number: str
    latch_date: date
    unlatch_date: date | None       # None sends null → ongoing

    water_depth: float

    bop_height: float
    slip_joint_length: float
    slip_joint_stroke: float
    rkb_to_wellhead: float
    rkb_to_flexball: float
    flexball_to_telescope: float

    field_name: str = ""
    latitude: float | None = None
    longitude: float | None = None


# ──────────────────────────────────────────────────────────────────
# Daily report
# ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class DailyReport:
    """One day of data attached to an operation.

    `id` is None for new records we're about to create. After
    save_daily_reports() returns, Merit assigns an ID we can store.

    Weather fields (current, wave, period, etc.) are what MetOcean can
    fill from Stormglass data. Drilling-op fields (overpull, riser
    angle, mud weight, etc.) are filled by humans in Merit — MetOcean
    leaves them None on create and never overwrites them.
    """
    id: str | None
    operation_id: str
    date: date

    # Fields MetOcean populates from Stormglass
    max_surface_current: float | None = None
    max_wave_height: float | None = None
    wave_period: float | None = None
    max_seabed_current: float | None = None
    current_duration: float | None = None

    # Fields MetOcean does NOT populate (drilling ops)
    max_riser_angle: float | None = None
    max_overpull: float | None = None
    min_overpull: float | None = None
    mud_weight: float | None = None
    vessel_offset: float | None = None

    # Free-text (human-entered in Merit)
    abnormalities: str = ""