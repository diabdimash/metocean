"""
scripts/audit_inspect.py
========================
Read-only inspection of the audit_log table.

Run from project root:

    python scripts/audit_inspect.py

Or from inside this folder:

    python audit_inspect.py

Shows:
  * Total row count + DB-size impact
  * Counts by action, by user, by week
  * What the tiered retention policy would prune RIGHT NOW
    (without actually deleting anything — just preview)
  * Projected long-run table size under the policy

Touches the DB only with SELECT and PRAGMA. Safe to run on
production at any time.
"""

from __future__ import annotations

import os
import sys
import sqlite3
from collections import Counter
from datetime import datetime, timezone, timedelta


# ── Discover the DB path the same way the app does ──
# scripts/ sits next to the metocean.db file at project root, so we
# walk up one level from this script's directory.
_HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_DB = os.path.abspath(os.path.join(_HERE, "..", "metocean.db"))
DB_PATH = os.environ.get("METOCEAN_DB_PATH", _DEFAULT_DB)


# ── Retention tiers ──
# Keep this in sync with core/audit_retention.py — if you change the
# policy there, change it here too. We could import it, but keeping
# the inspection script self-contained means you can run it on any
# checkout without worrying about import paths.

TIERS: dict[str, dict] = {
    "EPHEMERAL": {
        "retention_days": 90,
        "actions": {
            "login",
            "logout",
            "merit_sync_refresh",
            "vessel_fetch_positions",
            "detection_rerun",
            "stormglass_fetch_manual",
        },
        "rationale": (
            "Operational telemetry. Logins, button clicks, scheduled "
            "syncs. Useful for 'is the app working' / 'who hit "
            "refresh this week' over the last few months. No "
            "long-term forensic value."
        ),
    },
    "OPERATIONAL": {
        "retention_days": 730,  # 2 years
        "actions": {
            "settings_api_key_set",
            "settings_save",
            "vessel_add",
            "vessel_toggle_monitoring",
            "vessel_parameter_change",
            "rig_link_create",
            "rig_link_update",
            "rig_link_delete",
            "well_extension_ignore",
            "well_extension_unignore",
        },
        "rationale": (
            "Configuration changes and lightweight decisions. Want "
            "to answer 'who changed the threshold last year' but "
            "don't need to keep them for 5+ years."
        ),
    },
    "PERMANENT": {
        "retention_days": None,  # NEVER pruned
        "actions": {
            # Actions that push data INTO Merit (other systems see)
            "merit_push_operation_create",
            "merit_push_operation_update",
            "merit_push_daily_reports",
            "merit_accept_merit_dates",
            # Actions that change well truth in our DB
            "well_confirm",
            "well_reject",
            "well_edit",
            "well_extend",
            "well_extend_start",
            "well_reopen",
        },
        "rationale": (
            "Data-of-record actions. These document WHO confirmed / "
            "rejected / edited a well, and WHO pushed what to Merit. "
            "They're the answer to questions that can come up years "
            "later. NEVER pruned."
        ),
    },
}


def _classify(action: str) -> str:
    """Return the tier name for an action, or 'UNCLASSIFIED'."""
    for tier_name, tier in TIERS.items():
        if action in tier["actions"]:
            return tier_name
    return "UNCLASSIFIED"


def _classified_actions() -> set[str]:
    """Union of all actions across all tiers (for SQL exclusions)."""
    out: set[str] = set()
    for tier in TIERS.values():
        out |= tier["actions"]
    return out


def _open() -> sqlite3.Connection:
    if not os.path.exists(DB_PATH):
        sys.exit(f"DB not found at: {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _hr(title: str = "") -> None:
    if title:
        print()
        print("━" * 70)
        print(title)
        print("━" * 70)
    else:
        print("─" * 70)


def section_overview(conn: sqlite3.Connection) -> None:
    _hr("OVERVIEW")
    total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    if not total:
        print("audit_log is empty.")
        return

    range_row = conn.execute(
        "SELECT MIN(timestamp_utc) AS first, MAX(timestamp_utc) AS last "
        "FROM audit_log"
    ).fetchone()
    first = datetime.fromisoformat(range_row["first"]).replace(tzinfo=timezone.utc)
    last = datetime.fromisoformat(range_row["last"]).replace(tzinfo=timezone.utc)
    span_days = max((last - first).days, 1)

    # Storage cost — approximate. The audit_log row is mostly TEXT
    # fields, so on-disk size is roughly the sum of column lengths
    # plus overhead. We just take the table's `total_changes` mass
    # via dbstat if available, otherwise estimate from row count.
    try:
        # dbstat is available in default SQLite builds, but disabled
        # on some distro builds. Fall back to row-count estimate.
        bytes_used = conn.execute(
            "SELECT SUM(payload + pgsize) FROM dbstat "
            "WHERE name='audit_log'"
        ).fetchone()[0] or 0
        size_known = bytes_used > 0
    except sqlite3.OperationalError:
        bytes_used = total * 280  # rough estimate, ~280B per row
        size_known = False

    print(f"Rows:               {total:,}")
    print(f"Oldest:             {range_row['first']}")
    print(f"Newest:             {range_row['last']}")
    print(f"Span:               {span_days} days")
    print(f"Average rate:       {total / span_days:.2f} rows/day")
    print(f"Storage:            {bytes_used:,} bytes  "
          f"({bytes_used/1024:.1f} KB)"
          f"{'' if size_known else ' (estimated)'}")


def section_by_tier(conn: sqlite3.Connection) -> None:
    _hr("BY RETENTION TIER")
    total = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    if not total:
        return

    for tier_name, tier in TIERS.items():
        actions = sorted(tier["actions"])
        if not actions:
            continue
        placeholders = ",".join("?" * len(actions))
        n = conn.execute(
            f"SELECT COUNT(*) FROM audit_log WHERE action IN ({placeholders})",
            actions,
        ).fetchone()[0]
        pct = (n / total) * 100 if total else 0
        days = tier["retention_days"]
        label = "kept forever" if days is None else f"{days}-day retention"
        print(f"\n  {tier_name:<12s}  ({label})")
        print(f"    rows: {n:>5}  ({pct:>5.1f}%)")
        print(f"    rationale: {tier['rationale']}")

    # Unclassified — actions not yet assigned to a tier.
    classified = _classified_actions()
    if classified:
        placeholders = ",".join("?" * len(classified))
        unclassified_rows = conn.execute(
            f"SELECT action, COUNT(*) as n FROM audit_log "
            f"WHERE action NOT IN ({placeholders}) GROUP BY action "
            f"ORDER BY n DESC",
            list(classified),
        ).fetchall()
        if unclassified_rows:
            print(f"\n  UNCLASSIFIED  (defaults to PERMANENT keep-forever)")
            for r in unclassified_rows:
                print(f"    {r['action']:<35s} {r['n']:>5}")
            print(f"    ↑ add these to a tier in TIERS above")


def section_by_action(conn: sqlite3.Connection) -> None:
    _hr("ALL ACTIONS — FULL BREAKDOWN")
    rows = conn.execute("""
        SELECT action, COUNT(*) as n,
               MIN(timestamp_utc) as oldest,
               MAX(timestamp_utc) as newest
        FROM audit_log GROUP BY action ORDER BY n DESC
    """).fetchall()
    print(f"  {'action':<35s} {'count':>5s}  {'tier':<11s}  range")
    print(f"  {'-'*35} {'-'*5}  {'-'*11}  {'-'*40}")
    for r in rows:
        tier = _classify(r["action"])
        print(f"  {r['action']:<35s} {r['n']:>5}  {tier:<11s}  "
              f"{r['oldest'][:10]} → {r['newest'][:10]}")


def section_by_week(conn: sqlite3.Connection) -> None:
    _hr("RECENT ACTIVITY — last 8 weeks")
    # Group by ISO week (YYYY-Www) — SQLite has no strftime("%V") on
    # all platforms, so do this in Python.
    rows = conn.execute("""
        SELECT timestamp_utc, action FROM audit_log
        ORDER BY timestamp_utc DESC
    """).fetchall()
    if not rows:
        return
    by_week = Counter()
    for r in rows:
        try:
            d = datetime.fromisoformat(r["timestamp_utc"]).date()
            year, week, _ = d.isocalendar()
            by_week[f"{year}-W{week:02d}"] += 1
        except (ValueError, TypeError):
            continue
    if not by_week:
        return

    for wk, n in sorted(by_week.items(), reverse=True)[:8]:
        bar = "█" * min(50, n)
        print(f"  {wk}  {n:>5}  {bar}")


def section_by_user(conn: sqlite3.Connection) -> None:
    _hr("BY USER")
    rows = conn.execute("""
        SELECT user_email, COUNT(*) as n
        FROM audit_log GROUP BY user_email ORDER BY n DESC
    """).fetchall()
    for r in rows:
        print(f"  {r['user_email']:<40s} {r['n']:>5}")


def section_prune_preview(conn: sqlite3.Connection) -> None:
    _hr("DRY RUN — WHAT THE TIERED POLICY WOULD PRUNE RIGHT NOW")
    now = datetime.now(timezone.utc)
    total_would_delete = 0

    for tier_name, tier in TIERS.items():
        days = tier["retention_days"]
        if days is None:
            continue  # never prune this tier
        cutoff = now - timedelta(days=days)
        cutoff_str = cutoff.strftime("%Y-%m-%d %H:%M:%S")
        actions = sorted(tier["actions"])
        if not actions:
            continue
        placeholders = ",".join("?" * len(actions))
        n = conn.execute(
            f"SELECT COUNT(*) FROM audit_log "
            f"WHERE action IN ({placeholders}) AND timestamp_utc < ?",
            actions + [cutoff_str],
        ).fetchone()[0]
        keep = conn.execute(
            f"SELECT COUNT(*) FROM audit_log "
            f"WHERE action IN ({placeholders})",
            actions,
        ).fetchone()[0] - n
        total_would_delete += n
        print(f"  {tier_name:<12s}  cutoff={cutoff_str}  "
              f"would_delete={n:>5}  would_keep={keep:>5}")

    print()
    print(f"  Total rows that would be deleted by a prune now: {total_would_delete:,}")
    if total_would_delete == 0:
        print("  ↑ Your dev DB doesn't have any rows old enough to prune yet.")


def section_projection(conn: sqlite3.Connection) -> None:
    _hr("PROJECTION — table size 1, 3, 10 years from now")
    rows = conn.execute("""
        SELECT MIN(timestamp_utc) AS first,
               MAX(timestamp_utc) AS last,
               COUNT(*) AS n FROM audit_log
    """).fetchone()
    if not rows or not rows["n"]:
        print("  Not enough data to project.")
        return

    first = datetime.fromisoformat(rows["first"]).replace(tzinfo=timezone.utc)
    last = datetime.fromisoformat(rows["last"]).replace(tzinfo=timezone.utc)
    span_days = max((last - first).days, 1)
    total = rows["n"]

    # Per-tier rate per day, scaled up. This assumes the historical
    # mix continues — fine as a first-order estimate.
    print(f"  Based on {span_days} days of dev data ({total} rows, "
          f"{total/span_days:.2f}/day average mix):")
    print()

    per_tier_rate: dict[str, float] = {}
    for tier_name, tier in TIERS.items():
        actions = sorted(tier["actions"])
        if not actions:
            per_tier_rate[tier_name] = 0
            continue
        placeholders = ",".join("?" * len(actions))
        n = conn.execute(
            f"SELECT COUNT(*) FROM audit_log WHERE action IN ({placeholders})",
            actions,
        ).fetchone()[0]
        per_tier_rate[tier_name] = n / span_days

    print(f"  {'tier':<12s} {'rate/day':>10s}  {'@1yr':>8s}  {'@3yr':>8s}  {'@10yr':>8s}  notes")
    print(f"  {'-'*12} {'-'*10}  {'-'*8}  {'-'*8}  {'-'*8}  -----")
    for tier_name, rate in per_tier_rate.items():
        days = TIERS[tier_name]["retention_days"]
        # Steady-state size under retention: min(grew_to, retention_cap)
        def steady(rate: float, retention_days: int | None,
                   project_days: int) -> int:
            grew_to = rate * project_days
            if retention_days is None:
                return int(grew_to)
            cap = rate * retention_days
            return int(min(grew_to, cap))

        at_1y = steady(rate, days, 365)
        at_3y = steady(rate, days, 365 * 3)
        at_10y = steady(rate, days, 365 * 10)
        cap_note = f"capped @ {days}d" if days is not None else "uncapped"
        print(f"  {tier_name:<12s} {rate:>10.2f}  "
              f"{at_1y:>8,}  {at_3y:>8,}  {at_10y:>8,}  {cap_note}")

    # Total
    def total_at(years: int) -> int:
        days = years * 365
        out = 0
        for name, r in per_tier_rate.items():
            cap = TIERS[name]["retention_days"]
            out += int(min(r * days, r * cap) if cap else r * days)
        return out

    print(f"  {'-'*12}")
    print(f"  {'TOTAL':<12s} {sum(per_tier_rate.values()):>10.2f}  "
          f"{total_at(1):>8,}  {total_at(3):>8,}  {total_at(10):>8,}")
    print()
    print("  Without retention, the table would hit:")
    naive_total = sum(per_tier_rate.values())
    print(f"    1 year:   {int(naive_total * 365):>8,} rows")
    print(f"    3 years:  {int(naive_total * 365 * 3):>8,} rows")
    print(f"    10 years: {int(naive_total * 365 * 10):>8,} rows")


def main() -> None:
    print(f"audit_inspect — DB: {DB_PATH}")
    conn = _open()
    try:
        section_overview(conn)
        section_by_tier(conn)
        section_by_action(conn)
        section_by_week(conn)
        section_by_user(conn)
        section_prune_preview(conn)
        section_projection(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()