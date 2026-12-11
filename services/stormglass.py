"""
services/stormglass.py
----------------------
Stormglass historical weather API integration.

Fetches hourly metocean data for confirmed well coordinates and
summarises into daily records stored in the metocean_data table.

Parameters fetched:
    waveHeight    m   → ft   (× 3.28084)
    wavePeriod    sec
    currentSpeed  m/s → kts  (× 1.94384)

Daily summaries produced:
    max_current_kts           peak current speed
    max_wave_height_ft        peak significant wave height
    wave_period_sec           wave period at time of peak wave height
    hours_current_over_2kts   count of hours where current > 2 kts

Note: we used to fetch `windSpeed` too, but Merit's daily-report
payload doesn't accept wind, so showing it on the wells page was
pure decoration. Dropping wind here trims the API spend and one
column from metocean_data. See migration m011 for the schema side.
"""

import logging
import requests
from datetime import datetime, timedelta, date, timezone

from database import get_connection
from core.config import get as get_setting

logger = logging.getLogger(__name__)

STORMGLASS_URL     = "https://api.stormglass.io/v2/weather/point"
MAX_DAYS_PER_CHUNK = 10       # conservative to stay within daily quota

M_TO_FT    = 3.28084
MS_TO_KTS  = 1.94384
CURRENT_THRESHOLD_KTS = 2.0

PARAMS = ",".join(["waveHeight", "wavePeriod", "currentSpeed"])


# ------------------------------------------------------------------ #
# Public API
# ------------------------------------------------------------------ #

def fetch_metocean_for_well(well_id: int, max_days: int | None = None) -> dict:
    """
    Fetch all missing daily metocean records for a confirmed well.
    Determines missing dates, fetches from Stormglass, stores results.

    Args:
        well_id:  the well to fetch weather for.
        max_days: optional cap on how many missing days to fetch in
                  this call. If the well has more missing days than
                  max_days, only the OLDEST max_days are fetched and
                  the rest stays missing (a subsequent call picks them
                  up). Default None = no cap (fetch everything). The
                  cap exists for the auto-fetch path so a vessel with
                  300 days of unfetched history doesn't burn the
                  Stormglass daily quota in a single cron cycle —
                  instead it spreads over many cycles.

                  Oldest-first because users tend to need historical
                  daily reports for Merit push (which works
                  chronologically), so backfill from the start of
                  the gap gives the most useful coverage first.

    Returns:
        {"success": bool, "fetched": int, "errors": int, "missing": int}
        - "missing" is the number of days actually attempted (post-cap),
          not the total gap. The audit message reads "fetched X of Y".
    """
    api_key = get_setting("stormglass_api_key")
    if not api_key:
        raise ValueError("Stormglass API key not configured.")

    well = _load_well(well_id)
    if not well:
        raise ValueError(f"Well ID {well_id} not found.")

    lat, lon   = well["lat"], well["lon"]
    date_from, date_to = _well_date_range(well)
    missing    = _missing_dates(well_id, date_from, date_to)

    # Apply the max_days cap if provided. _missing_dates returns dates
    # in chronological order, so slicing from the front keeps the
    # oldest gap days. The remainder is left for the next call.
    if max_days is not None and len(missing) > max_days:
        missing = missing[:max_days]

    if not missing:
        return {"success": True, "fetched": 0, "errors": 0, "missing": 0}

    logger.info("Well %d: fetching %d missing dates at (%.4f, %.4f)", well_id, len(missing), lat, lon)

    total_fetched = 0
    total_errors  = 0

    for chunk in _chunk_dates(missing, MAX_DAYS_PER_CHUNK):
        hourly = _fetch_stormglass(api_key, lat, lon, chunk[0], chunk[-1])
        if hourly is None:
            total_errors += len(chunk)
            continue

        summaries = _hourly_to_daily(hourly, chunk)
        stored    = _store_summaries(well_id, summaries)
        total_fetched += stored

    return {
        "success": total_errors == 0,
        "fetched": total_fetched,
        "errors":  total_errors,
        "missing": len(missing),
    }


# ------------------------------------------------------------------ #
# Data loading helpers
# ------------------------------------------------------------------ #

def _load_well(well_id: int) -> dict | None:
    conn = get_connection()
    row  = conn.execute("SELECT * FROM wells WHERE id=?", (well_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def _well_date_range(well: dict) -> tuple[date, date]:
    """Return the effective (start, end) dates for a well.

    For ongoing wells (is_ongoing=1), the end is ALWAYS today — never
    the stored detected_end, which may be a stale value left over from
    before the well was marked ongoing. Without this guard, weather
    would only be fetched through that stale date.
    """
    start_str = well["confirmed_start"] or well["detected_start"]
    is_ongoing = bool(well.get("is_ongoing"))
    # Ongoing → end is today. Closed → confirmed_end, else detected_end.
    if is_ongoing:
        end_str = None
    else:
        end_str = well["confirmed_end"] or well["detected_end"]

    if not start_str:
        raise ValueError(f"Well {well['id']} has no start date.")

    date_from = datetime.strptime(start_str, "%Y-%m-%d").date()
    date_to   = datetime.strptime(end_str,   "%Y-%m-%d").date() if end_str else date.today()
    return date_from, date_to


def _missing_dates(well_id: int, date_from: date, date_to: date) -> list[date]:
    """Return dates within the range that have no metocean record yet."""
    conn     = get_connection()
    existing = {
        row["data_date"]
        for row in conn.execute(
            "SELECT data_date FROM metocean_data WHERE well_id=?", (well_id,)
        ).fetchall()
    }
    conn.close()

    missing = []
    current = date_from
    while current <= date_to:
        if current.strftime("%Y-%m-%d") not in existing:
            missing.append(current)
        current += timedelta(days=1)
    return missing


# ------------------------------------------------------------------ #
# Stormglass API call
# ------------------------------------------------------------------ #

def _fetch_stormglass(
    api_key:   str,
    lat:       float,
    lon:       float,
    date_from: date,
    date_to:   date,
) -> list[dict] | None:
    """
    Call Stormglass for hourly data over a date range.
    Returns the list of hourly records, or None on failure.
    """
    start_ts = int(datetime(date_from.year, date_from.month, date_from.day,
                            0, 0, 0, tzinfo=timezone.utc).timestamp())
    end_ts   = int(datetime(date_to.year,   date_to.month,   date_to.day,
                            23, 59, 59, tzinfo=timezone.utc).timestamp())
    try:
        response = requests.get(
            STORMGLASS_URL,
            headers={"Authorization": api_key},
            params={
                "lat":    lat,
                "lng":    lon,
                "params": PARAMS,
                "start":  start_ts,
                "end":    end_ts,
                "source": "sg",
            },
            timeout=30,
        )
        response.raise_for_status()
        return response.json().get("hours", [])

    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else "?"
        if status == 402:
            logger.error("Stormglass quota exceeded.")
        else:
            logger.error("Stormglass HTTP %s: %s", status, e)
        return None
    except requests.RequestException as e:
        logger.error("Stormglass request failed: %s", e)
        return None


# ------------------------------------------------------------------ #
# Hourly → daily processing
# ------------------------------------------------------------------ #

def _hourly_to_daily(hourly: list[dict], dates: list[date]) -> list[dict]:
    """Group hourly records by date and summarise each day."""
    by_date: dict[str, list[dict]] = {}
    for hour in hourly:
        day = (hour.get("time") or "")[:10]
        if day:
            by_date.setdefault(day, []).append(hour)

    summaries = []
    for d in dates:
        day_str = d.strftime("%Y-%m-%d")
        hours   = by_date.get(day_str, [])
        if not hours:
            logger.warning("No Stormglass data for %s", day_str)
            continue
        summary = _summarise_day(day_str, hours)
        if summary:
            summaries.append(summary)
    return summaries


def _summarise_day(day_str: str, hours: list[dict]) -> dict | None:
    """Reduce one day of hourly records to a single summary dict."""
    current_kts  = [v * MS_TO_KTS for v in _extract_series(hours, "currentSpeed") if v is not None]
    wave_ht_ft   = [v * M_TO_FT   for v in _extract_series(hours, "waveHeight")   if v is not None]
    wave_periods = [v              for v in _extract_series(hours, "wavePeriod")   if v is not None]

    if not current_kts and not wave_ht_ft:
        return None

    # Wave period at the hour of maximum wave height
    wave_period_at_max = None
    if wave_ht_ft and wave_periods:
        peak_idx = wave_ht_ft.index(max(wave_ht_ft))
        if peak_idx < len(wave_periods):
            wave_period_at_max = wave_periods[peak_idx]

    return {
        "data_date":               day_str,
        "max_current_kts":         _round_or_none(max(current_kts) if current_kts else None, 2),
        "max_wave_height_ft":      _round_or_none(max(wave_ht_ft)  if wave_ht_ft  else None, 2),
        "wave_period_sec":         _round_or_none(wave_period_at_max, 1),
        "hours_current_over_2kts": sum(1 for c in current_kts if c > CURRENT_THRESHOLD_KTS),
        "raw_json":                None,
    }


def _extract_series(hours: list[dict], param: str) -> list[float | None]:
    """Extract the 'sg' source value for a parameter across all hours."""
    result = []
    for hour in hours:
        entry = hour.get(param)
        if isinstance(entry, dict):
            result.append(entry.get("sg") or next(iter(entry.values()), None))
        else:
            result.append(None)
    return result


def _round_or_none(value: float | None, decimals: int) -> float | None:
    return round(value, decimals) if value is not None else None


# ------------------------------------------------------------------ #
# Persistence
# ------------------------------------------------------------------ #

def _store_summaries(well_id: int, summaries: list[dict]) -> int:
    """Store daily summaries. Uses INSERT OR REPLACE to handle re-fetches."""
    if not summaries:
        return 0

    conn     = get_connection()
    inserted = 0

    for s in summaries:
        try:
            conn.execute("""
                INSERT OR REPLACE INTO metocean_data
                    (well_id, data_date, max_current_kts, max_wave_height_ft,
                     wave_period_sec, hours_current_over_2kts, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                well_id,
                s["data_date"],
                s["max_current_kts"],
                s["max_wave_height_ft"],
                s["wave_period_sec"],
                s["hours_current_over_2kts"],
                s["raw_json"],
            ))
            inserted += 1
        except Exception:
            logger.exception("Failed to store summary for %s", s.get("data_date"))

    conn.commit()
    conn.close()
    return inserted


# ------------------------------------------------------------------ #
# Date utilities
# ------------------------------------------------------------------ #

def _chunk_dates(dates: list[date], chunk_size: int) -> list[list[date]]:
    """Split a list of dates into contiguous chunks of at most chunk_size."""
    if not dates:
        return []

    chunks:  list[list[date]] = []
    current: list[date]       = [dates[0]]

    for d in dates[1:]:
        if (d - current[-1]).days == 1 and len(current) < chunk_size:
            current.append(d)
        else:
            chunks.append(current)
            current = [d]

    chunks.append(current)
    return chunks