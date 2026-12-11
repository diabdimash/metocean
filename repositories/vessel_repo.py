"""repositories/vessel_repo.py — Vessel and position data access."""

import math
from datetime import datetime, timedelta, date, timezone

from database import get_connection
from models import VesselWithStats, Vessel


def find_all_active() -> list[Vessel]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM vessels WHERE active=1 ORDER BY name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_all_with_stats() -> list[VesselWithStats]:
    """Vessels enriched with position/well counts and latest position."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT v.*,
            (SELECT COUNT(*) FROM positions
             WHERE vessel_id=v.id) AS position_count,
            (SELECT COUNT(*) FROM wells
             WHERE vessel_id=v.id AND status='confirmed')
             AS confirmed_count,
            (SELECT COUNT(*) FROM wells
             WHERE vessel_id=v.id AND status='pending')
             AS pending_count,
            (SELECT lat FROM positions WHERE vessel_id=v.id
             ORDER BY position_utc DESC LIMIT 1) AS last_lat,
            (SELECT lon FROM positions WHERE vessel_id=v.id
             ORDER BY position_utc DESC LIMIT 1) AS last_lon,
            (SELECT position_utc FROM positions WHERE vessel_id=v.id
             ORDER BY position_utc DESC LIMIT 1) AS last_position_utc
        FROM vessels v WHERE v.active=1 ORDER BY v.name
    """).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_by_id(vessel_id: int) -> Vessel | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM vessels WHERE id=?", (vessel_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def find_by_imo(imo: str) -> Vessel | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM vessels WHERE imo=?", (imo,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def create(name: str, imo: str, mmsi: str, vessel_type: str, flag: str) -> int:
    conn = get_connection()
    conn.execute(
        "INSERT INTO vessels (name,imo,mmsi,vessel_type,flag) "
        "VALUES (?,?,?,?,?)",
        (name, imo, mmsi, vessel_type, flag),
    )
    conn.commit()
    vid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    # Seed a blank vessel_sync_status row so the new vessel has
    # well-defined telemetry from day one (the admin page reads
    # status by vessel_id; a missing row would render as "unknown"
    # which is correct but the absence of the row also breaks any
    # JOIN-based listings). Local import avoids a circular ref at
    # module-load time.
    try:
        from repositories.vessel_sync_repo import ensure_row
        ensure_row(vid)
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "ensure_row(vessel_sync_status) failed for new vessel %d "
            "— vessel is created, telemetry row will be lazily "
            "created on first sync attempt.",
            vid,
        )
    return vid


def set_monitoring(vessel_id: int, on: bool):
    conn = get_connection()
    conn.execute(
        "UPDATE vessels SET live_monitoring=? WHERE id=?",
        (1 if on else 0, vessel_id),
    )
    conn.commit()
    conn.close()


def deactivate(vessel_id: int):
    conn = get_connection()
    conn.execute(
        "UPDATE vessels SET active=0, live_monitoring=0 WHERE id=?",
        (vessel_id,),
    )
    conn.commit()
    conn.close()


def reactivate(vessel_id: int):
    conn = get_connection()
    conn.execute(
        "UPDATE vessels SET active=1 WHERE id=?",
        (vessel_id,),
    )
    conn.commit()
    conn.close()


def get_imo(vessel_id: int) -> str:
    conn = get_connection()
    row = conn.execute(
        "SELECT imo FROM vessels WHERE id=?", (vessel_id,)
    ).fetchone()
    conn.close()
    return row["imo"] if row else ""


def earliest_position(vessel_id: int) -> str | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT MIN(position_utc) FROM positions WHERE vessel_id=?",
        (vessel_id,),
    ).fetchone()
    conn.close()
    return (row[0] or "")[:10] if row and row[0] else None


def load_positions(vessel_id: int, date_from: str, date_to: str) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM positions WHERE vessel_id=? "
        "AND position_utc>=? AND position_utc<=? ORDER BY position_utc",
        (vessel_id, date_from, date_to + "T23:59:59"),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def position_date_range(vessel_id: int) -> tuple[str | None, str | None]:
    """Return (earliest_date, latest_date) as YYYY-MM-DD strings."""
    conn = get_connection()
    row = conn.execute(
        "SELECT MIN(position_utc), MAX(position_utc) "
        "FROM positions WHERE vessel_id=?",
        (vessel_id,),
    ).fetchone()
    conn.close()
    if not row or not row[0]:
        return None, None
    return (row[0] or "")[:10], (row[1] or "")[:10]


# ─────────────────────────────────────────────────────────────────────
# Fleet-page data (derived status, sparkline, current well, etc.)
# ─────────────────────────────────────────────────────────────────────

_AT_WELL_RADIUS_NM   = 0.9     # ≈ radius * 3 from detection config
_STALE_HOURS         = 25      # matches the vessel-detail LIVE badge
                                # threshold — anything older than one
                                # full sync cycle (24h) plus a 1h
                                # buffer is considered stale.
_SPEED_STATIONARY    = 0.5
_SPEED_TRANSIT       = 1.5


def _haversine_nm(lat1, lon1, lat2, lon2) -> float:
    R = 3440.065
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 2 * R * math.asin(math.sqrt(a))


def _parse_utc(ts: str) -> datetime:
    if not ts:
        return None
    ts = ts.replace("Z", "").replace("+00:00", "")
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None


def _mins_ago(ts: str, now: datetime) -> int | None:
    dt = _parse_utc(ts)
    if not dt:
        return None
    return max(0, int((now - dt).total_seconds() / 60))


def _derive_status_and_well(
    v: dict, wells: list[dict], now: datetime,
) -> tuple[str, str | None, int | None]:
    """
    Returns (status, current_well_name, current_well_id).
    Status is one of: at-well, transit, idle, stale, offline.

    The well id is returned alongside the name so the fleet row can
    render the well name as a clickable link to /wells/{id}.
    None unless the vessel is currently at-well.
    """
    if not v.get("active") or not v.get("live_monitoring"):
        return "offline", None, None

    last_utc = v.get("last_position_utc")
    mins = _mins_ago(last_utc, now) if last_utc else None
    if mins is None:
        return "offline", None, None
    if mins > _STALE_HOURS * 60:
        return "stale", None, None

    speed = v.get("last_speed") or 0
    lat, lon = v.get("last_lat"), v.get("last_lon")

    well_name = None
    well_id = None
    if lat is not None and lon is not None:
        for w in wells:
            if w["vessel_id"] != v["id"]:
                continue
            if _haversine_nm(lat, lon, w["lat"], w["lon"]) <= _AT_WELL_RADIUS_NM:
                well_name = w["well_name"] or f"Well #{w['id']}"
                well_id = w["id"]
                break

    if speed > _SPEED_TRANSIT:
        return "transit", None, None
    if well_name:
        return "at-well", well_name, well_id
    if speed < _SPEED_STATIONARY:
        return "idle", None, None
    return "transit", None, None


def _build_sparkline(conn, vessel_id: int, today: date, days: int = 30) -> list[int]:
    """
    30-day per-day activity classification.
      0 = transit / no-data  (light gray in UI)
      1 = slow / idle        (amber)
      2 = stationary / at-well (accent colour)
    """
    start = today - timedelta(days=days - 1)
    rows = conn.execute(
        "SELECT substr(position_utc, 1, 10) AS d, "
        "AVG(COALESCE(speed, 0)) AS avg_speed "
        "FROM positions WHERE vessel_id=? AND position_utc>=? "
        "GROUP BY d",
        (vessel_id, start.isoformat()),
    ).fetchall()
    by_day = {r["d"]: r["avg_speed"] or 0.0 for r in rows}

    out = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        if d not in by_day:
            out.append(0)
            continue
        avg = by_day[d]
        if avg < _SPEED_STATIONARY:
            out.append(2)
        elif avg < 3.0:
            out.append(1)
        else:
            out.append(0)
    return out


def find_all_for_fleet() -> list[dict]:
    """
    Returns every active vessel enriched with everything the fleet page needs:
      - all VesselWithStats columns
      - last_speed, last_course, last_heading
      - status   ∈ {at-well, transit, idle, stale, offline}
      - current_well (name or None)
      - sparkline (list[int] length 30)
      - mins_ago (int | None)
    """
    now = datetime.utcnow()
    today = now.date()

    conn = get_connection()

    # 1) Vessels with counts + latest position (speed/course/heading included)
    rows = conn.execute("""
        SELECT v.*,
            (SELECT COUNT(*) FROM positions
                WHERE vessel_id=v.id) AS position_count,
            (SELECT COUNT(*) FROM wells
                WHERE vessel_id=v.id AND status='confirmed')
                AS confirmed_count,
            (SELECT COUNT(*) FROM wells
                WHERE vessel_id=v.id AND status='pending')
                AS pending_count,
            p.lat          AS last_lat,
            p.lon          AS last_lon,
            p.speed        AS last_speed,
            p.course       AS last_course,
            p.heading      AS last_heading,
            p.position_utc AS last_position_utc
        FROM vessels v
        LEFT JOIN positions p
          ON p.id = (
               SELECT id FROM positions
               WHERE vessel_id = v.id
               ORDER BY position_utc DESC LIMIT 1
             )
        WHERE v.active = 1
        ORDER BY v.name
    """).fetchall()
    vessels = [dict(r) for r in rows]

    # 2) Confirmed wells once, used for 'at-well' detection
    wells = [dict(r) for r in conn.execute(
        "SELECT id, vessel_id, lat, lon, well_name FROM wells "
        "WHERE status = 'confirmed'"
    ).fetchall()]

    # 3) Derive status, current_well, sparkline per vessel
    for v in vessels:
        status, well_name, well_id = _derive_status_and_well(v, wells, now)
        v["status"] = status
        v["current_well"] = well_name
        v["current_well_id"] = well_id
        v["mins_ago"] = _mins_ago(v.get("last_position_utc"), now)
        v["sparkline"] = (
            _build_sparkline(conn, v["id"], today)
            if v.get("position_count") else [0] * 30
        )

    conn.close()
    return vessels

# ── Detection parameters: per-vessel override + global fallback ───
# Added m007. Each vessel has four nullable columns:
#   detection_speed_threshold, detection_radius_nm,
#   detection_min_days, detection_gap_days
# NULL means "use global default from app_settings". Non-null means
# "this vessel has its own override". The resolver below merges the
# two sources so callers get one dict of effective values plus a
# set of which keys are overridden (for UI display).

_DETECTION_PARAM_KEYS = (
    "speed_threshold",
    "radius_nm",
    "min_days",
    "gap_days",
)

# Map UI-side names -> DB column names. The DB names have the
# 'detection_' prefix to keep them namespaced inside the vessels row.
_DB_COL = {
    "speed_threshold": "detection_speed_threshold",
    "radius_nm":       "detection_radius_nm",
    "min_days":        "detection_min_days",
    "gap_days":        "detection_gap_days",
}

# Map UI-side names -> the global-default keys in app_settings.
_GLOBAL_KEY = {
    "speed_threshold": "detection_speed_threshold",
    "radius_nm":       "detection_radius_nm",
    "min_days":        "detection_min_days",
    "gap_days":        "detection_gap_days",
}

# Final-fallback values, used if BOTH per-vessel and app_settings are
# missing — same numbers vessel_detail.py uses today via `cfg(...) or X`.
_DEFAULTS = {
    "speed_threshold": 0.5,
    "radius_nm":       0.3,
    "min_days":        7,
    "gap_days":        5,
}

# Type coercion per param. Floats for speed/radius, ints for the
# two day counts.
_COERCE = {
    "speed_threshold": float,
    "radius_nm":       float,
    "min_days":        int,
    "gap_days":        int,
}


def get_detection_params(vessel_id: int) -> dict:
    """Return the resolved detection parameters for one vessel.

    Resolution order (per key):
        1. vessels.detection_<key>   (non-NULL → use it)
        2. app_settings 'detection_<key>'
        3. hard-coded final default

    Returns:
        {
            "speed_threshold": float,
            "radius_nm":       float,
            "min_days":        int,
            "gap_days":        int,
            # Which keys are vessel-specific overrides (rest follow
            # the global default). The UI uses this to mark inputs.
            "overrides": set[str],
            # The global defaults, for "reset to default" UX.
            "defaults": {"speed_threshold": ..., ...},
        }
    """
    # Import locally to avoid a circular import at module load time.
    from core.config import get as cfg_get

    conn = get_connection()
    row = conn.execute(
        "SELECT detection_speed_threshold, detection_radius_nm, "
        "       detection_min_days, detection_gap_days "
        "FROM vessels WHERE id = ?",
        (vessel_id,),
    ).fetchone()
    conn.close()

    # If the vessel disappeared, just hand back globals so callers
    # don't crash on a missing fk. This shouldn't normally happen.
    if row is None:
        defaults = _resolve_defaults(cfg_get)
        return {
            **defaults,
            "overrides": set(),
            "defaults":  dict(defaults),
        }

    defaults = _resolve_defaults(cfg_get)
    out: dict = {}
    overrides: set[str] = set()
    for key in _DETECTION_PARAM_KEYS:
        db_col = _DB_COL[key]
        per_vessel = row[db_col]
        if per_vessel is not None:
            out[key] = _COERCE[key](per_vessel)
            overrides.add(key)
        else:
            out[key] = defaults[key]
    out["overrides"] = overrides
    out["defaults"] = dict(defaults)
    return out


def set_detection_params(vessel_id: int, **changes) -> None:
    """Set one or more per-vessel detection parameter overrides.

    Each kwarg is one of {speed_threshold, radius_nm, min_days,
    gap_days}. Pass a numeric value to set the override; pass None
    to CLEAR the override (so the vessel falls back to the global
    default).

    Unknown kwargs are ignored — keeps the call safe if a caller
    forgets to remove a stale key after a refactor.
    """
    if not changes:
        return
    set_clauses: list[str] = []
    values: list = []
    for key, val in changes.items():
        if key not in _DB_COL:
            continue
        col = _DB_COL[key]
        # Coerce or NULL. Passing None means "reset to default" which
        # we represent as a NULL column value.
        if val is None:
            set_clauses.append(f"{col} = NULL")
        else:
            set_clauses.append(f"{col} = ?")
            values.append(_COERCE[key](val))
    if not set_clauses:
        return
    values.append(int(vessel_id))
    conn = get_connection()
    try:
        conn.execute(
            f"UPDATE vessels SET {', '.join(set_clauses)} WHERE id = ?",
            values,
        )
        conn.commit()
    finally:
        conn.close()


def _resolve_defaults(cfg_get) -> dict:
    """Read the global defaults from app_settings, falling back to
    the hard-coded values for any missing keys."""
    out = {}
    for key in _DETECTION_PARAM_KEYS:
        raw = cfg_get(_GLOBAL_KEY[key])
        if raw is None or raw == "":
            out[key] = _DEFAULTS[key]
        else:
            try:
                out[key] = _COERCE[key](raw)
            except (TypeError, ValueError):
                # Garbled setting — fall back to default.
                out[key] = _DEFAULTS[key]
    return out