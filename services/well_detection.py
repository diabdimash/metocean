"""
services/well_detection.py
--------------------------
Well detection algorithm with rich metadata and flags.
"""

import math
import logging
from datetime import datetime, timedelta, date

from database import get_connection
from core.config import get as get_setting

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# Geometry
# ------------------------------------------------------------------ #

def haversine_nm(lat1, lon1, lat2, lon2) -> float:
    R = 3440.065
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 2 * R * math.asin(math.sqrt(a))


# ------------------------------------------------------------------ #
# Public API
# ------------------------------------------------------------------ #

def run_detection(
    vessel_id: int,
    date_from: str = None,
    date_to: str = None,
    analysis_job_id: int = None,
    *,
    speed_threshold: float | None = None,
    radius_nm:       float | None = None,
    min_days:        int   | None = None,
    gap_days:        int   | None = None,
) -> dict:
    """Run well detection for a vessel.

    The per-param keyword args are optional. When None, the function
    falls back to the global defaults from app_settings (the historic
    behaviour). When provided, they override on a per-call basis;
    the scheduler uses this to pass per-vessel parameter overrides
    resolved from `vessels.detection_*` columns.

    Callers that manage their own param resolution (rerun_detection
    in analysis_service.py, the manual rerun button) call
    `detect_wells` directly instead.
    """
    try:
        candidates = detect_wells(
            vessel_id, date_from, date_to,
            speed_threshold=speed_threshold,
            radius_nm=radius_nm,
            min_days=min_days,
            gap_days=gap_days,
        )
        inserted   = _save_wells(vessel_id, candidates, analysis_job_id=analysis_job_id)
        # Sync the proposals table for this vessel. find_extensions runs
        # against the wells we just saved (pending + confirmed), and
        # proposal_repo.sync_from_detection upserts the result —
        # preserving ignored/accepted states across runs and deleting
        # proposals whose evidence is gone. This is the SINGLE write
        # path from detection into the proposals table.
        #
        # find_extensions needs ONE param — radius_nm — to decide how
        # close a position has to be to count as "at" a known well.
        # Use the per-vessel override when provided, otherwise the
        # global config default (preserves existing behaviour).
        try:
            from repositories.proposal_repo import sync_from_detection
            if radius_nm is not None:
                effective_radius = float(radius_nm)
            else:
                cfg = _load_config()
                effective_radius = float(cfg.get("radius_nm") or 0.3)
            exts = find_extensions(vessel_id, effective_radius)
            counts = sync_from_detection(vessel_id, exts)
            logger.info(
                "Proposals synced for vessel %d: %s", vessel_id, counts,
            )
        except Exception:
            # A failure in proposal sync must NOT break detection — the
            # wells were saved successfully, the user sees a successful
            # run. Log and move on; next run re-syncs from scratch.
            logger.exception(
                "Proposal sync failed for vessel %d — wells were saved "
                "but the proposals table may be stale until next run.",
                vessel_id,
            )
        return {"success": True, "wells_found": inserted}
    except Exception as e:
        logger.exception("Detection failed for vessel_id=%d", vessel_id)
        return {"success": False, "error": str(e), "wells_found": 0}


def detect_wells(
    vessel_id:       int,
    date_from:       str   = None,
    date_to:         str   = None,
    speed_threshold: float = None,
    radius_nm:       float = None,
    min_days:        int   = None,
    gap_days:        int   = None,
    preview:         bool  = False,   # if True, skip duplicate filtering (for UI preview)
) -> list[dict]:
    cfg_vals = _load_config()
    # Allow per-call overrides (used by the inline preview in review page)
    if speed_threshold is not None: cfg_vals["speed_threshold"] = speed_threshold
    if radius_nm       is not None: cfg_vals["radius_nm"]       = radius_nm
    if min_days        is not None: cfg_vals["min_days"]        = int(min_days)
    if gap_days        is not None: cfg_vals["gap_days"]        = int(gap_days)
    cfg = cfg_vals
    positions  = _load_positions(vessel_id, date_from, date_to)
    if not positions:
        return []

    stationary = [p for p in positions if (p.get("speed") or 0.0) <= cfg["speed_threshold"]]
    if not stationary:
        return []

    clusters   = _cluster_by_proximity(stationary, cfg["radius_nm"])
    segments   = _split_by_absence(clusters)
    candidates = []
    for segment in segments:
        c = _build_candidate(
            segment, cfg["min_days"], cfg["gap_days"],
            analysis_from=date_from, analysis_to=date_to,
        )
        if c:
            candidates.append(c)

    # Mark the latest candidate as ongoing if its end touches "now"
    # (within gap_days). Only relevant for live mode — backdate ranges
    # that end in the past won't have an ongoing well. See
    # _mark_latest_ongoing for the full rule.
    _mark_latest_ongoing(candidates, cfg["gap_days"])

    logger.info(
        "CANDIDATES: %d segments → %d passed min_days (%dd)",
        len(segments), len(candidates), cfg["min_days"],
    )
    for i, c in enumerate(candidates, 1):
        end_label = "ONGOING" if c.get("is_ongoing") else c["detected_end"]
        logger.info(
            "  ✓ Well %d: %s → %s (%s, %d pos, %.5f/%.5f)",
            i, c["detected_start"], end_label,
            f"{c['duration_days']}d" if c.get('duration_days') else "—",
            c["position_count"], c["lat"], c["lon"],
        )

    if preview:
        return candidates

    filtered = _filter_existing(vessel_id, candidates, cfg["radius_nm"])
    if len(filtered) < len(candidates):
        logger.info(
            "FILTER: %d → %d candidates (%d removed as duplicates)",
            len(candidates), len(filtered), len(candidates) - len(filtered),
        )
    return filtered

# ------------------------------------------------------------------ #
# Config
# ------------------------------------------------------------------ #

def _load_config() -> dict:
    return {
        "speed_threshold": float(get_setting("detection_speed_threshold") or 0.5),
        "radius_nm":       float(get_setting("detection_radius_nm")        or 0.3),
        "min_days":        int(float(get_setting("detection_min_days")  or 7)),
        "gap_days":        int(float(get_setting("detection_gap_days")  or 5)),
    }


# ------------------------------------------------------------------ #
# Data loading
# ------------------------------------------------------------------ #

def _load_positions(vessel_id, date_from, date_to) -> list[dict]:
    conn   = get_connection()
    q      = "SELECT * FROM positions WHERE vessel_id=?"
    params = [vessel_id]
    if date_from:
        q += " AND position_utc >= ?"; params.append(date_from)
    if date_to:
        q += " AND position_utc <= ?"; params.append(date_to + "T23:59:59")
    q += " ORDER BY position_utc ASC"
    rows = conn.execute(q, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ #
# Clustering
# ------------------------------------------------------------------ #

def _cluster_by_proximity(positions: list[dict], radius_nm: float) -> list[list[dict]]:
    """
    Cluster stationary positions by proximity with anchored centroids.
    """
    SEED_COUNT = 3
    SEED_RADIUS = radius_nm * 0.5

    clusters: list[list[dict]] = []
    anchors: list[tuple[float, float] | None] = []

    for pos in positions:
        placed = False
        for i, cluster in enumerate(clusters):
            if anchors[i] is not None:
                alat, alon = anchors[i]
                if haversine_nm(pos["lat"], pos["lon"], alat, alon) <= radius_nm:
                    cluster.append(pos)
                    placed = True
                    break
            else:
                ref = cluster[0]
                if haversine_nm(pos["lat"], pos["lon"], ref["lat"], ref["lon"]) <= SEED_RADIUS:
                    cluster.append(pos)
                    if len(cluster) >= SEED_COUNT:
                        anchors[i] = _centroid(cluster)
                    placed = True
                    break

        if not placed:
            clusters.append([pos])
            anchors.append(None)

    # ── Diagnostics ────────────────────────────────────────
    logger.info("=" * 60)
    logger.info("CLUSTERING RESULTS: %d clusters from %d positions (radius=%.2f NM)",
                len(clusters), len(positions), radius_nm)
    for i, cl in enumerate(clusters):
        if len(cl) < 3:
            continue
        anch = anchors[i]
        times = sorted(p["position_utc"][:10] for p in cl)
        lat, lon = _centroid(cl)
        logger.info(
            "  Cluster %d: %d positions, anchor=%s, "
            "centroid=(%.5f, %.5f), span=%s → %s",
            i + 1, len(cl),
            f"({anch[0]:.5f}, {anch[1]:.5f})" if anch else "NONE",
            lat, lon, times[0], times[-1],
        )
    # Distances between cluster anchors
    anchored = [(i, a) for i, a in enumerate(anchors) if a and len(clusters[i]) >= 3]
    for j in range(len(anchored)):
        for k in range(j + 1, len(anchored)):
            idx_j, a_j = anchored[j]
            idx_k, a_k = anchored[k]
            d = haversine_nm(a_j[0], a_j[1], a_k[0], a_k[1])
            logger.info(
                "  Distance cluster %d ↔ %d: %.3f NM %s",
                idx_j + 1, idx_k + 1, d,
                "⚠ OVERLAP POSSIBLE" if d < radius_nm * 2 else "✓ well separated",
            )
    logger.info("=" * 60)

    return clusters


def _centroid(positions: list[dict]) -> tuple[float, float]:
    n = len(positions)
    return sum(p["lat"] for p in positions)/n, sum(p["lon"] for p in positions)/n


# ------------------------------------------------------------------ #
# Absence-based splitting
# ------------------------------------------------------------------ #

def _split_by_absence(clusters: list[list[dict]]) -> list[list[dict]]:
    """
    Split clusters where the vessel left for another location and returned.

    For each cluster, scan chronologically for gaps > 1 day. If during
    a gap the vessel has positions at ANY other cluster, the vessel
    genuinely left — split here. If no other cluster has data during
    the gap, it's missing AIS data — bridge it.

    This replaces the old gap_days-based splitting with evidence-based
    splitting: we only cut when we KNOW the vessel was elsewhere.
    """
    # Build day → set of cluster indices
    day_to_clusters: dict[str, set[int]] = {}
    for ci, cluster in enumerate(clusters):
        for p in cluster:
            day = p["position_utc"][:10]
            if day not in day_to_clusters:
                day_to_clusters[day] = set()
            day_to_clusters[day].add(ci)

    result = []
    for ci, cluster in enumerate(clusters):
        sorted_pos = sorted(cluster, key=lambda p: p["position_utc"])
        if len(sorted_pos) < 3:
            result.append(sorted_pos)
            continue

        segments = []
        current_seg = [sorted_pos[0]]

        for i in range(1, len(sorted_pos)):
            prev_day = datetime.strptime(
                sorted_pos[i - 1]["position_utc"][:10], "%Y-%m-%d"
            )
            curr_day = datetime.strptime(
                sorted_pos[i]["position_utc"][:10], "%Y-%m-%d"
            )
            gap = (curr_day - prev_day).days

            if gap > 1:
                # Check if vessel was at another cluster during this gap
                vessel_elsewhere = False
                check = prev_day + timedelta(days=1)
                while check < curr_day:
                    day_str = check.strftime("%Y-%m-%d")
                    others = day_to_clusters.get(day_str, set()) - {ci}
                    if others:
                        vessel_elsewhere = True
                        break
                    check += timedelta(days=1)

                if vessel_elsewhere:
                    # Vessel was at a different well — split
                    if len(current_seg) >= 1:
                        segments.append(current_seg)
                    current_seg = [sorted_pos[i]]
                else:
                    # No evidence vessel left — bridge the gap
                    current_seg.append(sorted_pos[i])
            else:
                current_seg.append(sorted_pos[i])

        if current_seg:
            segments.append(current_seg)

        if len(segments) > 1:
            logger.info(
                "  Cluster %d split into %d segments "
                "(vessel visited other locations)",
                ci + 1, len(segments),
            )
            for si, seg in enumerate(segments):
                times = sorted(p["position_utc"][:10] for p in seg)
                logger.info(
                    "    Segment %d: %d positions, %s → %s",
                    si + 1, len(seg), times[0], times[-1],
                )

        result.extend(segments)

    return result

def _build_candidate(
    cluster:       list[dict],
    min_days:      int,
    gap_days:      int,
    analysis_from: str = None,
    analysis_to:   str = None,
) -> dict | None:
    """
    Build a well candidate from a spatial cluster.

    All positions in the cluster are at the same location (within radius_nm).
    We use the FULL time span — data gaps don't split the well because
    the vessel clearly didn't move (same location before and after gap).
    gap_days is used for flagging data quality, not splitting.
    """
    if not cluster:
        return None

    cluster = sorted(cluster, key=lambda p: p["position_utc"])
    times   = [_parse_utc(p["position_utc"]) for p in cluster]

    # Full span of the segment
    well_start = times[0]
    well_end   = times[-1]
    duration_days = (well_end - well_start).days
    if duration_days < min_days:
        lat, lon = _centroid(cluster)
        logger.info(
            "  ✗ Segment discarded: %d positions, %dd duration < %dd min "
            "(%.5f, %.5f) %s → %s",
            len(cluster), duration_days, min_days,
            lat, lon,
            well_start.strftime("%Y-%m-%d"),
            well_end.strftime("%Y-%m-%d"),
        )
        return None

    # Analyse gaps (for flags only, not for splitting)
    all_gaps = []
    large_gaps = []
    for i in range(1, len(times)):
        gap_d = (times[i] - times[i-1]).total_seconds() / 86400
        if gap_d > 1.0:
            all_gaps.append(round(gap_d, 1))
            if gap_d > gap_days:
                large_gaps.append(round(gap_d, 1))

    lat, lon   = _centroid(cluster)
    confidence = _confidence_score(cluster, lat, lon)
    spread_nm  = _max_spread(cluster, lat, lon)

    # ── Flags ───────────────────────────────────────────────────── #
    flags = []
    today = datetime.utcnow()

    if all_gaps:
        flags.append({
            "type":  "gap",
            "label": f"{len(all_gaps)} data gap(s), largest {max(all_gaps):.1f} days",
            "colour": "#d97706",
        })

    if large_gaps:
        total_missing = sum(large_gaps)
        flags.append({
            "type":  "large_gap",
            "label": (
                f"{len(large_gaps)} gap(s) exceed {gap_days}d tolerance "
                f"({total_missing:.0f}d missing) — vessel remained on location"
            ),
            "colour": "#7c3aed",
        })

    if confidence < 0.65:
        flags.append({
            "type":  "low_confidence",
            "label": f"Low position consistency ({int(confidence*100)}%)",
            "colour": "#dc2626",
        })

    if spread_nm > 0.5:
        flags.append({
            "type":  "spread",
            "label": f"Wide position spread ({spread_nm:.2f} NM radius)",
            "colour": "#dc2626",
        })

    # Boundary flags — well may extend beyond analysis range
    if analysis_from:
        a_from = datetime.strptime(analysis_from, "%Y-%m-%d")
        if (well_start - a_from).days <= 3:
            flags.append({
                "type":  "boundary_start",
                "label": "May start before analysis window",
                "colour": "#0284c7",
            })

    if analysis_to:
        a_to = datetime.strptime(analysis_to, "%Y-%m-%d")
        if (a_to - well_end).days <= 3:
            flags.append({
                "type":  "boundary_end",
                "label": "May extend beyond analysis window",
                "colour": "#0284c7",
            })

    if (today - well_end).days <= 14:
        flags.append({
            "type":  "ongoing",
            "label": "Vessel may still be on location",
            "colour": "#16a34a",
        })

    if len(cluster) < 15:
        flags.append({
            "type":  "sparse",
            "label": f"Sparse AIS data ({len(cluster)} positions)",
            "colour": "#6b7280",
        })

    return {
        "lat":            round(lat, 5),
        "lon":            round(lon, 5),
        "detected_start": well_start.strftime("%Y-%m-%d"),
        "detected_end":   well_end.strftime("%Y-%m-%d"),
        "duration_days":  duration_days,
        "confidence":     confidence,
        "position_count": len(cluster),
        "spread_nm":      round(spread_nm, 3),
        "flags":          flags,
        "gap_count":      len(all_gaps),
        "large_gap_count": len(large_gaps),
    }


# ------------------------------------------------------------------ #
# Scoring
# ------------------------------------------------------------------ #

def _confidence_score(positions, centroid_lat, centroid_lon) -> float:
    if not positions:
        return 0.0
    avg = sum(haversine_nm(p["lat"], p["lon"], centroid_lat, centroid_lon) for p in positions) / len(positions)
    return round(max(0.0, 1.0 - avg / 0.5), 2)


def _max_spread(positions, centroid_lat, centroid_lon) -> float:
    if not positions:
        return 0.0
    return max(haversine_nm(p["lat"], p["lon"], centroid_lat, centroid_lon) for p in positions)


# ------------------------------------------------------------------ #
# Duplicate filtering
# ------------------------------------------------------------------ #

def _filter_existing(vessel_id, candidates, radius_nm=0.3) -> list[dict]:
    """Filter candidates against existing wells.

    Decisions per candidate, against each existing well at the same location:

    1. Both ongoing → it's the same ongoing well being re-detected.
       Skip the candidate; the existing row is authoritative.

    2. Candidate ongoing, existing closed → keep the candidate. This is
       a real new well at the same location after the previous one
       closed (rare but valid).

    3. Existing ongoing, candidate closed → keep the candidate. The
       existing was marked ongoing but a new closure proposal is now
       coming in (e.g. backdate caught a closure date the live mode
       missed). Surface as a separate pending proposal.

    4. Both closed: original logic — entirely-within → duplicate; sticks
       out past existing → keep (extension candidate).

    NULL end-dates on existing rows are treated as "today" for date math.
    """
    conn     = get_connection()
    existing = conn.execute("""
        SELECT
            id,
            COALESCE(confirmed_start, detected_start) AS start_date,
            COALESCE(confirmed_end, detected_end) AS end_date,
            lat, lon, status, is_ongoing
        FROM wells
        WHERE vessel_id=? AND status!='rejected'
    """, (vessel_id,)).fetchall()
    conn.close()
    if not existing:
        return candidates

    proximity_nm = radius_nm * 3
    today_str    = datetime.utcnow().strftime("%Y-%m-%d")

    result = []
    for cand in candidates:
        cs = datetime.strptime(cand["detected_start"], "%Y-%m-%d")
        # Candidate end for date math:
        # - Closed candidate: use detected_end directly
        # - Ongoing candidate: use original_detected_end (the real last
        #   on-station day) NOT "today" — we want to know whether the
        #   cluster has positions newer than the existing well's end,
        #   not whether the calendar has advanced.
        cand_ongoing = bool(cand.get("is_ongoing"))
        if cand_ongoing:
            cand_end_str = cand.get("original_detected_end") or today_str
        else:
            cand_end_str = cand.get("detected_end") or today_str
        ce = datetime.strptime(cand_end_str, "%Y-%m-%d")
        clat, clon = cand["lat"], cand["lon"]

        is_duplicate = False
        for ex in existing:
            ex_ongoing = bool(ex["is_ongoing"])

            location_close = haversine_nm(
                clat, clon, ex["lat"], ex["lon"]
            ) < proximity_nm
            if not location_close:
                continue

            es = datetime.strptime(ex["start_date"], "%Y-%m-%d")
            # Existing end: real date if closed, today if ongoing or NULL
            ex_end_str = ex["end_date"] or today_str
            ee = datetime.strptime(ex_end_str, "%Y-%m-%d")

            # Case 1: both ongoing at the same location → same well
            # being re-detected, no-op. The existing ongoing well's
            # is_ongoing flag is authoritative; we don't need a new
            # pending row to express "still ongoing."
            if cand_ongoing and ex_ongoing:
                logger.info(
                    "  Candidate matches existing ongoing well #%d — skipping",
                    ex["id"],
                )
                is_duplicate = True
                break

            # Case 2: candidate ongoing, existing closed. Two scenarios:
            #
            #   (a) The closed well's end was correct and the candidate
            #       is a separate later well at the same location.
            #       Recognised by: cs > ee (candidate starts after
            #       existing ended). Keep as new well.
            #
            #   (b) The closed well was prematurely closed — its end
            #       date was wrong, the vessel is actually still on
            #       station. Detection's new positions prove this.
            #       Recognised by: candidate's last on-station day
            #       (ce, == original_detected_end) is AFTER the
            #       existing's end. Keep as a "reopen" / extension
            #       proposal.
            #
            #   (c) Candidate is fully within existing's date range AND
            #       cluster's last day is at or before existing's end.
            #       Same well, no new evidence. Skip.
            if cand_ongoing and not ex_ongoing:
                if cs > ee:
                    continue  # (a) — different well, keep
                if ce > ee:
                    continue  # (b) — new evidence, keep for proposal
                # (c) — no new evidence, skip
                is_duplicate = True
                break

            # Case 3: existing ongoing, candidate closed. Keep candidate;
            # it's a closure proposal for the existing ongoing well, or
            # a duplicate detection of the same well period. The
            # extension/closure flow on /review handles it as a proposal.
            if ex_ongoing and not cand_ongoing:
                continue  # keep candidate as a pending proposal

            # Case 4: both closed — original logic.
            # Candidate entirely within existing → true duplicate, skip
            if cs >= es and ce <= ee:
                is_duplicate = True
                break

            # Candidate extends beyond a confirmed well → keep as extension
            if ex["status"] == "confirmed" and ce > ee:
                continue

            # Candidate overlaps a pending well significantly → duplicate
            date_overlap = _overlap_days(cs, ce, es, ee) > 3
            if date_overlap:
                is_duplicate = True
                break

        if not is_duplicate:
            result.append(cand)
    return result


def _overlap_days(s1, e1, s2, e2) -> int:
    return max(0, (min(e1,e2) - max(s1,s2)).days)


# ------------------------------------------------------------------ #
# Ongoing detection
# ------------------------------------------------------------------ #

def _mark_latest_ongoing(candidates: list[dict], gap_days: int) -> None:
    """Mark the latest candidate as ongoing.

    Rule: the most recent cluster for a vessel is ALWAYS treated as
    ongoing — because if the vessel had genuinely moved away, the
    clustering algorithm would have produced a NEW cluster at the new
    location, meaning some other candidate would be the latest. Since
    "latest cluster" wins by definition of clustering, the vessel
    hasn't been observed elsewhere → still on station → ongoing.

    AIS silence is not departure evidence. A vessel that hasn't
    transmitted in 10 days might be in a coverage gap, transponder-off,
    or simply quiet. Until we see positions ELSEWHERE, the well is
    still ongoing.

    The gap_days parameter is currently unused here — it remains a
    detection-time signal for data-quality flagging in _build_candidate,
    not a departure rule. We keep the parameter so the contract for
    future tweaks (e.g. backstop for ancient ongoing wells) is clear.

    When marked ongoing, the candidate is mutated in place:
        is_ongoing               = True
        original_detected_end    = previous detected_end (for diagnostics)
        detected_end             = None       (NULL semantics)
        duration_days            = None       (computed on read)

    Older candidates are explicitly marked is_ongoing=False — those
    are closed because we have departure evidence (the later cluster).
    """
    if not candidates:
        return

    # Default: every candidate is closed unless we mark it
    for c in candidates:
        c.setdefault("is_ongoing", False)

    # Find the candidate with the latest detected_end. We need a real
    # date to do this comparison; candidates with no detected_end are
    # treated as already-ongoing (or malformed) and skipped from the
    # comparison.
    def _end_date(c):
        s = c.get("detected_end")
        if not s:
            return None
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    candidates_with_end = [(c, _end_date(c)) for c in candidates]
    candidates_with_end = [(c, e) for c, e in candidates_with_end if e is not None]
    if not candidates_with_end:
        return

    latest_candidate, latest_end = max(candidates_with_end, key=lambda x: x[1])

    # Mark the latest as ongoing.
    latest_candidate["is_ongoing"]            = True
    latest_candidate["original_detected_end"] = latest_candidate["detected_end"]
    latest_candidate["detected_end"]          = None
    latest_candidate["duration_days"]         = None

    today = datetime.utcnow().date()
    days_since_last_position = (today - latest_end).days
    logger.info(
        "ONGOING: latest cluster last position %s (%dd ago) — well ONGOING",
        latest_end, days_since_last_position,
    )
    if days_since_last_position > 30:
        # Soft warning — well is ongoing but AIS has been very quiet.
        # User may want to investigate (transponder off? vessel laid up?).
        logger.warning(
            "ONGOING: well at (%.4f, %.4f) has been AIS-silent for %dd "
            "but no departure observed",
            latest_candidate.get("lat", 0),
            latest_candidate.get("lon", 0),
            days_since_last_position,
        )


# ------------------------------------------------------------------ #
# Extension detection
# ------------------------------------------------------------------ #

# Maximum seam (in days) between two date ranges that still counts as
# ONE continuous well rather than two separate visits to the same spot.
#
# The intent: a rig that drops off station and returns within a couple
# of days is almost certainly still on the same job — weather standby,
# a brief crew change, or an AIS dropout. Beyond that, treat it as a
# genuine departure and a separate well.
#
# This is deliberately NOT the user-facing `gap_days` setting. That one
# controls data-quality flagging and how gap markers are drawn on the
# ribbon/timeline; it has no effect on detection results. Wiring the
# two together would silently change extension behaviour on every
# vessel (gap_days commonly resolves to 5-6, nearly double this), so
# they stay separate until that's a deliberate product decision.
#
# All three extension directions (forward / reopen / backward) measure
# the seam BETWEEN THE TWO RANGES and compare it against this value.
_ADJACENCY_TOLERANCE_DAYS = 3


def find_extensions(vessel_id: int, radius_nm: float = 0.3) -> list[dict]:
    """Find pending wells that are continuations of confirmed wells.

    Two directions of extension are supported:

      direction='forward'   pending well's END extends beyond confirmed's end
                            (live mode discovers the well grew longer)

      direction='backward'  pending well's START is earlier than confirmed's
                            start (backdate discovers the well actually
                            started before live mode started watching).

    Match criteria for either direction:
      - Same location (within radius × 3)
      - Pending and confirmed overlap, or pending is adjacent (≤ 3 days)
      - The pending well meaningfully extends the confirmed one's date
        range — by at least 1 day.

    Ongoing-aware:
      - A confirmed ongoing well (confirmed_end IS NULL) can't be extended
        in the forward direction — there's no end to push out. But it
        CAN be extended backward (earlier start).
      - A pending ongoing well never proposes a forward extension (its
        end is conceptually NULL); it CAN propose a backward extension.

    Returns list of dicts. Common fields:
        confirmed_id, confirmed_name, pending_id, direction, extra_days,
        extra_positions

    Forward-only fields:  confirmed_end, new_end
    Backward-only fields: confirmed_start, new_start
    """
    conn = get_connection()
    confirmed = conn.execute("""
        SELECT id, well_name,
            COALESCE(confirmed_start, detected_start) AS start_date,
            COALESCE(confirmed_end, detected_end) AS end_date,
            lat, lon, is_ongoing
        FROM wells
        WHERE vessel_id=? AND status='confirmed'
        ORDER BY COALESCE(confirmed_start, detected_start), id
    """, (vessel_id,)).fetchall()
    pending = conn.execute("""
        SELECT id, detected_start, detected_end,
            lat, lon, duration_days, is_ongoing, notes
        FROM wells
        WHERE vessel_id=? AND status='pending'
    """, (vessel_id,)).fetchall()
    conn.close()

    if not confirmed or not pending:
        return []

    proximity = radius_nm * 3
    today     = datetime.utcnow().date()
    extensions = []

    def _safe_dt(s, default=None):
        if not s:
            return default
        try:
            return datetime.strptime(s, "%Y-%m-%d")
        except (TypeError, ValueError):
            return default

    for p in pending:
        p_start = _safe_dt(p["detected_start"])
        if p_start is None:
            continue
        # For ongoing pending wells, treat end as "today"
        p_end = (
            _safe_dt(p["detected_end"])
            if p["detected_end"]
            else datetime.combine(today, datetime.min.time())
        )
        p_lat, p_lon = p["lat"], p["lon"]
        p_ongoing = bool(p["is_ongoing"])

        # A pending well belongs to AT MOST ONE confirmed well, but
        # several confirmed wells at the same location can all satisfy
        # the match criteria — that's exactly the case where a rig
        # returns to a site it drilled before. We used to take the
        # first confirmed row SQLite happened to return and break,
        # which attached a candidate to (say) W1 when the adjacent
        # W3 was obviously the real parent.
        #
        # Now we evaluate every confirmed well, keep the proposals
        # each would produce, and commit only to the CLOSEST one:
        #   1. smallest temporal gap between the two date intervals
        #   2. then smallest spatial distance
        #   3. then lowest confirmed id (pure determinism tiebreak)
        best_key = None
        best_props: list = []

        for c in confirmed:
            c_start = _safe_dt(c["start_date"])
            if c_start is None:
                continue
            # For ongoing confirmed wells, treat end as "today"
            c_end = (
                _safe_dt(c["end_date"])
                if c["end_date"]
                else datetime.combine(today, datetime.min.time())
            )
            c_lat, c_lon = c["lat"], c["lon"]
            c_ongoing = bool(c["is_ongoing"])

            # Location proximity
            dist = haversine_nm(p_lat, p_lon, c_lat, c_lon)
            if dist > proximity:
                continue

            # Load pending notes once for all directions
            import json
            meta = {}
            try:
                meta = json.loads(p["notes"]) if p["notes"] else {}
            except Exception:
                pass
            extra_positions = meta.get("position_count", 0)
            # For ongoing pending wells, the diagnostic last-day-on-station
            # is stored in notes — use it for date math instead of "today"
            # so we measure real evidence, not calendar drift.
            p_real_end_str = (
                meta.get("original_detected_end") or p["detected_end"]
            )
            p_real_end = (
                _safe_dt(p_real_end_str)
                if p_real_end_str
                else p_end
            )

            # A single pending candidate can legitimately extend the
            # SAME confirmed well in more than one direction at once —
            # e.g. a re-detected cluster that grew both an earlier start
            # AND a later end. We evaluate every direction independently
            # and emit a proposal for each that applies. A pending well
            # still attaches to only ONE confirmed well overall — the
            # closest one, chosen after this loop has scored them all.
            #
            # `cand_props` collects the proposals THIS confirmed well
            # would produce. They are only committed to `extensions`
            # if this confirmed well wins the closest-match contest
            # below.
            cand_props: list = []

            # ── Forward extension: pending end > confirmed end ──
            # Only meaningful if the confirmed well is closed — an ongoing
            # confirmed well has no end to push.
            if not c_ongoing and not p_ongoing:
                extra_days = (p_end - c_end).days
                # Must extend beyond AND be adjacent / overlapping
                if extra_days > 0:
                    gap_after = (p_start - c_end).days
                    if gap_after <= _ADJACENCY_TOLERANCE_DAYS:
                        cand_props.append({
                            "confirmed_id":     c["id"],
                            "confirmed_name":   c["well_name"],
                            "direction":        "forward",
                            "confirmed_end":    c["end_date"],
                            "new_end":          p["detected_end"],
                            "extra_days":       extra_days,
                            "extra_positions":  extra_positions,
                            "pending_id":       p["id"],
                        })

            # ── Reopen: pending ongoing, confirmed closed, evidence
            # extends beyond confirmed's end ──
            # The confirmed well was closed, but detection found new
            # on-station positions after that close date. Propose
            # re-opening as ongoing.
            if p_ongoing and not c_ongoing:
                # Compare the pending's actual last on-station day
                # (p_real_end), not "today", to the confirmed's end.
                extra_days_reopen = (p_real_end - c_end).days
                if extra_days_reopen > 0:
                    # Must be plausibly the SAME well, not a return
                    # visit months later.
                    #
                    # This previously compared start-to-start:
                    #     gap_before = (c_start - p_start).days
                    #     if gap_before <= 3 or p_start <= c_end:
                    # which is not a gap at all. In a reopen the pending
                    # well always starts after the confirmed one started,
                    # so that expression was always negative and the
                    # `<= 3` test was always true — the guard bounded
                    # nothing. A pending cluster starting five months
                    # later (after the rig had drilled two other wells
                    # elsewhere and come back) passed identically to one
                    # starting the next day.
                    #
                    # Now we measure the actual seam, exactly as the
                    # forward direction does: how long after the
                    # confirmed well closed did the new evidence begin?
                    # `p_start <= c_end` still short-circuits the
                    # overlapping case, where there is no seam at all.
                    gap_after = (p_start - c_end).days
                    if (p_start <= c_end
                            or gap_after <= _ADJACENCY_TOLERANCE_DAYS):
                        cand_props.append({
                            "confirmed_id":    c["id"],
                            "confirmed_name":  c["well_name"],
                            "direction":       "reopen",
                            "confirmed_end":   c["end_date"],
                            # The "new_end" for reopen is the last
                            # on-station day — but the well's actual
                            # end after the user confirms will be NULL
                            # (ongoing). We surface the last-seen date
                            # so the user knows what evidence triggered it.
                            "new_end":         p_real_end_str,
                            "extra_days":      extra_days_reopen,
                            "extra_positions": extra_positions,
                            "pending_id":      p["id"],
                        })

            # ── Backward extension: pending start < confirmed start ──
            # Works for ongoing-or-closed confirmed wells. The pending
            # extension may itself be closed or ongoing. Evaluated
            # INDEPENDENTLY of forward/reopen — a candidate that extends
            # both ways yields both proposals.
            extra_days_back = (c_start - p_start).days
            if extra_days_back > 0:
                # Must overlap or be adjacent on the *front* side
                # (pending ends before confirmed starts by ≤ 3 days, OR
                # pending end is within confirmed range — common when
                # detection on backdate positions sees both before and
                # during the existing well's range).
                gap_before = (c_start - p_end).days
                # Negative gap_before means pending overlaps into confirmed.
                if gap_before <= _ADJACENCY_TOLERANCE_DAYS:
                    cand_props.append({
                        "confirmed_id":      c["id"],
                        "confirmed_name":    c["well_name"],
                        "direction":         "backward",
                        "confirmed_start":   c["start_date"],
                        "new_start":         p["detected_start"],
                        "extra_days":        extra_days_back,
                        "extra_positions":   extra_positions,
                        "pending_id":        p["id"],
                    })

            # This confirmed well is a viable parent if it produced at
            # least one proposal. Score it and keep the best so far;
            # we do NOT break, because a later confirmed well may be a
            # closer (and therefore more correct) parent.
            if not cand_props:
                continue

            # Temporal gap between the two date intervals, in days.
            # 0 when they overlap or touch. This is what makes an
            # adjacent well win over a same-location well from months
            # earlier.
            temporal_gap = max(
                0,
                (c_start - p_end).days,
                (p_start - c_end).days,
            )
            key = (temporal_gap, dist, c["id"])
            if best_key is None or key < best_key:
                best_key = key
                best_props = cand_props

        # Commit only the winning confirmed well's proposals. Same
        # invariant as before — one pending well never attaches to two
        # different confirmed wells — but now the winner is the
        # closest one rather than whichever row came back first.
        if best_props:
            extensions.extend(best_props)

    if extensions:
        logger.info(
            "EXTENSIONS: %d pending well(s) can extend confirmed wells",
            len(extensions),
        )
        for ext in extensions:
            d = ext["direction"]
            if d == "forward":
                logger.info(
                    "  Well #%d → extend #%d end from %s to %s (+%dd)",
                    ext["pending_id"], ext["confirmed_id"],
                    ext["confirmed_end"], ext["new_end"], ext["extra_days"],
                )
            elif d == "reopen":
                logger.info(
                    "  Well #%d → REOPEN #%d (was closed %s; new last-seen %s, +%dd)",
                    ext["pending_id"], ext["confirmed_id"],
                    ext["confirmed_end"], ext["new_end"], ext["extra_days"],
                )
            else:  # backward
                logger.info(
                    "  Well #%d → extend #%d start back from %s to %s (-%dd)",
                    ext["pending_id"], ext["confirmed_id"],
                    ext["confirmed_start"], ext["new_start"], ext["extra_days"],
                )

    return extensions


# ------------------------------------------------------------------ #
# Persistence
# ------------------------------------------------------------------ #

def _save_wells(vessel_id: int, candidates: list[dict], analysis_job_id: int = None) -> int:
    import json
    if not candidates:
        return 0
    conn = get_connection()
    inserted = 0
    for w in candidates:
        try:
            is_ongoing = 1 if w.get("is_ongoing") else 0
            conn.execute("""
                INSERT INTO wells
                    (vessel_id, analysis_job_id, lat, lon,
                     detected_start, detected_end, duration_days,
                     confidence, status, is_ongoing, notes)
                VALUES (?,?,?,?,?,?,?,?,'pending',?,?)
            """, (
                vessel_id, analysis_job_id,
                w["lat"], w["lon"],
                w["detected_start"], w.get("detected_end"),
                w.get("duration_days"), w["confidence"],
                is_ongoing,
                json.dumps({
                    "flags":                w.get("flags", []),
                    "position_count":       w.get("position_count", 0),
                    "spread_nm":            w.get("spread_nm", 0),
                    "large_gap_count":      w.get("large_gap_count", 0),
                    # When the well is ongoing, preserve the last day on
                    # station for diagnostics — useful for support and
                    # for the UI to show "last seen on station X days ago"
                    "original_detected_end": w.get("original_detected_end"),
                }),
            ))
            inserted += 1
        except Exception:
            logger.exception("Failed to insert well candidate")
    conn.commit()
    conn.close()
    return inserted


# ------------------------------------------------------------------ #
# Utilities
# ------------------------------------------------------------------ #

def _parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(_normalise_ts(ts))

def _normalise_ts(ts: str) -> str:
    return ts.replace("Z", "").replace("+00:00", "")