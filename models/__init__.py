"""
models/__init__.py — Domain types.

TypedDicts provide type documentation and IDE support without
requiring runtime conversion from sqlite3.Row dicts.
"""

from __future__ import annotations
from typing import TypedDict, Optional


class Vessel(TypedDict):
    id: int
    name: str
    imo: str
    mmsi: Optional[str]
    vessel_type: Optional[str]
    flag: Optional[str]
    active: int
    live_monitoring: int
    # last_sync_utc was dropped in migration m008. Sync telemetry now
    # lives in `vessel_sync_status` — see repositories/vessel_sync_repo
    # and the schema doc on m008. Keeping the field out of this dict
    # prevents accidental UI code from depending on a column that no
    # longer exists on the row.
    created_utc: str


class VesselWithStats(Vessel):
    """Vessel enriched with aggregated counts and latest position."""
    position_count: int
    confirmed_count: int
    pending_count: int
    last_lat: Optional[float]
    last_lon: Optional[float]
    last_position_utc: Optional[str]


class AnalysisJob(TypedDict):
    id: int
    vessel_id: int
    date_from: str
    date_to: str
    status: str
    wells_found: Optional[int]
    error_message: Optional[str]
    created_utc: str
    completed_utc: Optional[str]


class VesselAnalysisOverview(Vessel):
    """Vessel with analysis jobs and well counts for the overview page."""
    jobs: list[AnalysisJob]
    live_wells_count: int
    pending_wells: int
    confirmed_wells: int
    earliest_position: Optional[str]


class Well(TypedDict):
    id: int
    vessel_id: int
    analysis_job_id: Optional[int]
    well_name: Optional[str]
    lat: float
    lon: float
    detected_start: str
    detected_end: Optional[str]
    confirmed_start: Optional[str]
    confirmed_end: Optional[str]
    duration_days: Optional[int]
    status: str
    confidence: Optional[float]
    notes: Optional[str]
    created_utc: str
    confirmed_utc: Optional[str]
    vessel_name: Optional[str]


class Position(TypedDict):
    id: int
    vessel_id: int
    lat: float
    lon: float
    speed: Optional[float]
    course: Optional[float]
    heading: Optional[float]
    destination: Optional[str]
    position_utc: str
    fetched_utc: str


class MetoceanDay(TypedDict):
    id: int
    well_id: int
    data_date: str
    max_current_kts: Optional[float]
    max_wave_height_ft: Optional[float]
    wave_period_sec: Optional[float]
    hours_current_over_2kts: Optional[float]


class DashboardStats(TypedDict):
    vessels: int
    live: int
    pending: int
    confirmed: int
    running: int