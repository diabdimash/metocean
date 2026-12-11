"""
ui/components/wells/constants.py — Shared constants for the
wells page + its component modules.

Lives in components/wells/ rather than the page file because
multiple sibling modules (sparklines, filter_toolbar, range_filter,
detail-page rendering) need to share these. Keeping them in one
small file means changes to thresholds or filter options stay
localized and don't trigger churn in larger rendering files.

No internal dependencies — safe to import from anywhere.
"""


# Severity thresholds: (warn, danger). Only metrics that get
# sparklines need thresholds; wave_period is informational and
# gets no color.
THRESHOLDS = {
    "max_current_kts":         (2.0, 3.5),
    "hours_current_over_2kts": (4,    8),
    "max_wave_height_ft":      (10,  20),
}

# Sparkline rows on the wells page + chart panels on the detail
# page. Order = render order. Matches what we push to Merit:
# current, current-duration, wave height, wave period (no wind —
# Merit doesn't accept it, see migration m011).
METRIC_LABELS = {
    "max_current_kts":         ("Current",   "kts"),
    "hours_current_over_2kts": ("Hrs > 2kt", "hrs"),
    "max_wave_height_ft":      ("Wave ht",   "ft"),
    "wave_period_sec":         ("Period",    "s"),
}


# ── Time-range filter ──────────────────────────────────
#
# Per-vessel time-range selection for the wells page. Lets the
# user focus on a recent window (last 6 months, last 1 year),
# see everything (all time), or jump to a specific calendar year.
# Both timelines (the Merit comparison strip and the bottom
# MetOcean-only bar) clamp to the selected range, and the well
# list below filters to wells that overlap it.
#
# Decisions:
#   * Per-vessel state (not page-level) — different rigs have
#     different operation histories, comparing them on independent
#     windows is useful.
#   * Default: "1y" (last 1 year). Empty pages might surprise
#     users less than "all time" once data accumulates over
#     multiple years.
#   * Storage: app.storage.user["wells_range"] = {str(vid): code}.
#     Persists across navigation within the login session, resets
#     on logout. NiceGUI handles this; no DB schema needed.
#   * Overlap semantics: any well that partially intersects the
#     range is included (drawn clipped if it extends past either
#     end).
#   * Empty-vessel handling: vessels with no wells in the selected
#     range still render with a "No wells in this range"
#     placeholder.

RANGE_DEFAULT = "1y"
RANGE_OPTIONS = [
    ("6m",  "6m"),
    ("1y",  "1y"),
    ("all", "All"),
]


# ── Page-level filters: search, vessel, state ──────────
#
# These compose on top of the per-vessel time-range filter. A
# well renders when it matches ALL of:
#   * The vessel's time-range filter
#   * The page-level search box (substring match against well or
#     vessel name)
#   * The page-level vessel filter ("all" or this well's vessel)
#   * The page-level state filter ("all" or this well's sync state)
#
# AND composition is intuitive: "show me recent wells with
# conflicts" should narrow, not expand. OR would be confusing.
#
# State is held on the page handler's stack (transient — resets
# on reload). The time-range filter is the only one persisted.

STATE_FILTER_OPTIONS = [
    ("all",             "All"),
    ("unpushed",        "Unpushed"),
    ("synced_current",  "Synced"),
    ("synced_new_data", "New data"),
    ("conflict",        "Conflict"),
]


# ── Sync-state accent colors ───────────────────────────
#
# Color the well-row's left accent + index circle by sync state
# when the vessel is Merit-linked. Mirrors the design's accent
# rule. Kept in sync with merit_timeline's _STATE_COLORS — when
# those move, this should too.

SYNC_STATE_ACCENT = {
    "unpushed":        "#9ca3af",
    "synced_current":  "#059669",
    "synced_new_data": "#2563eb",
    "conflict":        "#dc2626",
}