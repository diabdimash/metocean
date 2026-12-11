"""repositories/analysis_repo.py — Analysis job data access."""

from database import get_connection
from models import VesselAnalysisOverview, AnalysisJob


def find_jobs_by_vessel(vessel_id: int) -> list[AnalysisJob]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM analysis_jobs "
        "WHERE vessel_id=? ORDER BY created_utc DESC",
        (vessel_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def create_job(vessel_id: int, date_from: str, date_to: str) -> int:
    conn = get_connection()
    conn.execute(
        "INSERT INTO analysis_jobs (vessel_id,date_from,date_to,status) "
        "VALUES (?,?,?,'running')",
        (vessel_id, date_from, date_to),
    )
    conn.commit()
    jid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()
    return jid


def complete_job(job_id: int, wells_found: int):
    conn = get_connection()
    conn.execute(
        "UPDATE analysis_jobs SET status='complete', wells_found=?, "
        "completed_utc=datetime('now') WHERE id=?",
        (wells_found, job_id),
    )
    conn.commit()
    conn.close()


def fail_job(job_id: int, error: str):
    conn = get_connection()
    conn.execute(
        "UPDATE analysis_jobs SET status='failed', "
        "error_message=? WHERE id=?",
        (error, job_id),
    )
    conn.commit()
    conn.close()


def load_job_with_vessel(job_id: int) -> dict | None:
    conn = get_connection()
    row = conn.execute(
        "SELECT aj.*, v.name AS vessel_name "
        "FROM analysis_jobs aj "
        "JOIN vessels v ON v.id=aj.vessel_id WHERE aj.id=?",
        (job_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def load_overview() -> list[VesselAnalysisOverview]:
    """Load all active vessels with jobs and well counts."""
    conn = get_connection()
    vessels = conn.execute(
        "SELECT * FROM vessels WHERE active=1 ORDER BY name"
    ).fetchall()
    result = []
    for v in vessels:
        vid = v["id"]
        jobs = conn.execute(
            "SELECT * FROM analysis_jobs "
            "WHERE vessel_id=? ORDER BY created_utc DESC",
            (vid,),
        ).fetchall()
        live_wells = conn.execute(
            "SELECT COUNT(*) FROM wells "
            "WHERE vessel_id=? AND analysis_job_id IS NULL "
            "AND status!='rejected'",
            (vid,),
        ).fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM wells "
            "WHERE vessel_id=? AND status='pending'",
            (vid,),
        ).fetchone()[0]
        confirmed = conn.execute(
            "SELECT COUNT(*) FROM wells "
            "WHERE vessel_id=? AND status='confirmed'",
            (vid,),
        ).fetchone()[0]
        earliest = conn.execute(
            "SELECT MIN(position_utc) FROM positions WHERE vessel_id=?",
            (vid,),
        ).fetchone()
        result.append({
            **dict(v),
            "jobs": [dict(j) for j in jobs],
            "live_wells_count": live_wells,
            "pending_wells": pending,
            "confirmed_wells": confirmed,
            "earliest_position": (
                (earliest[0] or "")[:10]
                if earliest and earliest[0] else None
            ),
        })
    conn.close()
    return result
