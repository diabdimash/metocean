"""
scripts/merit_probe.py
----------------------
Standalone Merit API probe. Logs in with credentials from environment
variables and prints out the user's rigs / operations / daily reports.

Does NOT touch MetOcean's database or UI. Pure read-only sanity check.

Usage (from project root):

    set MERIT_EMAIL=you@example.com
    set MERIT_PASSWORD=yourpassword
    python -m scripts.merit_probe

Optional:
    set MERIT_RIG_NAME=Deepwater Aquila    # show operations for this rig
    set MERIT_VERBOSE=1                    # also dump daily reports for
                                            # the most recent operation

If anything in the Merit API has changed (field names, payload shapes,
endpoints), this script is where you'll notice first — it calls every
read endpoint in order.
"""

import logging
import os
import sys
from pathlib import Path

# Ensure project root is importable when running as a script
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritClient,
    MeritUnavailable,
    login,
)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )

    email = os.environ.get("MERIT_EMAIL", "").strip()
    password = os.environ.get("MERIT_PASSWORD", "").strip()
    if not email or not password:
        print("error: set MERIT_EMAIL and MERIT_PASSWORD environment variables", file=sys.stderr)
        return 2

    target_rig_name = os.environ.get("MERIT_RIG_NAME", "").strip().lower()
    verbose = bool(os.environ.get("MERIT_VERBOSE", "").strip())

    # ── Login ──────────────────────────────────────────────────
    print(f"Logging into Merit as {email}...")
    try:
        cookies = login(email, password)
    except MeritAuthError as e:
        print(f"error: credentials rejected ({e})", file=sys.stderr)
        return 1
    except MeritUnavailable as e:
        print(f"error: Merit unavailable ({e})", file=sys.stderr)
        return 1
    except MeritBadResponse as e:
        print(f"error: unexpected Merit response during login ({e})", file=sys.stderr)
        return 1

    print(f"Got {len(cookies)} session cookie(s).")
    client = MeritClient(cookies)

    # ── List rigs ─────────────────────────────────────────────
    try:
        rigs = client.list_rigs()
    except Exception as e:
        print(f"error: list_rigs failed: {e.__class__.__name__}: {e}", file=sys.stderr)
        return 1

    print(f"\nFound {len(rigs)} rig(s):")
    for r in rigs:
        marker = "  *" if target_rig_name and target_rig_name in r.name.lower() else "   "
        print(f"{marker} {r.name!r}  (id={r.id}, active_ops={r.active_operation_count})")

    # ── Drill down if a target rig was specified ──────────────
    if target_rig_name:
        matches = [r for r in rigs if target_rig_name in r.name.lower()]
        if not matches:
            print(f"\nNo rig matches {target_rig_name!r}.")
            return 0
        if len(matches) > 1:
            print(f"\nMultiple rigs match {target_rig_name!r}; using the first.")
        target = matches[0]

        print(f"\nListing operations on {target.name!r}...")
        try:
            ops = client.list_operations(target.id)
        except Exception as e:
            print(f"error: list_operations failed: {e.__class__.__name__}: {e}", file=sys.stderr)
            return 1

        print(f"Found {len(ops)} operation(s):")
        for op in ops:
            end = op.unlatch_date.isoformat() if op.unlatch_date else "ongoing"
            print(
                f"   {op.well_name!r}  "
                f"{op.latch_date} → {end}  "
                f"(id={op.id}, water_depth={op.water_depth})"
            )

        if verbose and ops:
            most_recent = ops[0]
            print(f"\nFetching full detail for {most_recent.well_name!r}...")
            try:
                detail = client.get_operation(most_recent.id)
                print(f"   bop_height: {detail.bop_height}")
                print(f"   slip_joint_length: {detail.slip_joint_length}")
                print(f"   slip_joint_stroke: {detail.slip_joint_stroke}")
                print(f"   rkb_to_wellhead: {detail.rkb_to_wellhead}")
                print(f"   rkb_to_flexball: {detail.rkb_to_flexball}")
                print(f"   flexball_to_telescope: {detail.flexball_to_telescope}")
                print(f"   can_edit: {detail.can_edit}")
            except Exception as e:
                print(f"error: get_operation failed: {e.__class__.__name__}: {e}", file=sys.stderr)
                return 1

            print(f"\nFetching daily reports for {most_recent.well_name!r}...")
            try:
                dailies = client.get_daily_reports(most_recent.id, days=365)
            except Exception as e:
                print(f"error: get_daily_reports failed: {e.__class__.__name__}: {e}", file=sys.stderr)
                return 1
            print(f"   {len(dailies)} daily report(s); showing 3 most recent:")
            for d in sorted(dailies, key=lambda x: x.date, reverse=True)[:3]:
                print(
                    f"     {d.date}  "
                    f"wave_ht={d.max_wave_height} "
                    f"current={d.max_surface_current} "
                    f"period={d.wave_period}"
                )

    print("\nAll probe calls succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())