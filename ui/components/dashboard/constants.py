"""
ui/components/dashboard/constants.py
====================================
Visual constants & section labels for the dashboard.

Why a constants module at all?
- Section colors (warning/primary/danger) live in ui.styles.C already
  but the dashboard mixes those with section-specific tone values
  (e.g. a deeper blue for step 3 of pending actions). Centralizing
  the tone palette keeps the section files focused on layout, not
  hex codes.
- The pending-actions bins are numbered & ordered; that ordering is
  meaningful (1: confirm → 2: create → 3: push → 4: resolve) and
  putting the order here lets the section file iterate over a list.
"""

from ui.styles import C


class D:
    """Dashboard design tokens. Use `D.tone_*`, `D.bin_*` for tonal
    distinctions specific to this page; fall through to `C` for any
    color that's already in the global palette."""

    # ── Section-step tones (4-bin pending-actions row) ──
    # Step 1 = confirm new detections → warning (analyst attention)
    # Step 2 = create in Merit          → primary blue
    # Step 3 = push daily reports       → deeper blue (continuation)
    # Step 4 = resolve conflicts        → danger
    tone_step1 = C["warning"]
    tone_step2 = C["primary"]
    tone_step3 = "#1d4ed8"      # deeper blue; matches reference
    tone_step4 = C["danger"]

    # ── System health tone map (matches reference) ──
    sys_ok   = C["success"]
    sys_warn = C["warning"]
    sys_down = C["danger"]

    sys_status_label = {
        "ok":   "Operational",
        "warn": "Degraded",
        "down": "Offline",
    }

    # ── Section layout ──
    section_gap = 36              # vertical px between sections
    bin_grid_gap = 14             # px between the 4 pending-action bins
    bin_min_height = 240          # px; keeps empty bins from collapsing

    # ── Bar scaling for exceedance ──
    # If a vessel has zero exceedance days across the fleet for a given
    # metric, the bar is empty. The bar fill % is calculated against
    # the FLEET-WIDE max (warn + severe days) so the worst-affected
    # vessel reaches 100% and the rest scale below it.

    # ── Section copy ──
    section_hint = {
        "pending":   ("Run in order: confirm new detections, then create in "
                      "Merit, push daily reports, and resolve conflicts."),
        "exceedance": ("Days each vessel operated above watch / severe "
                       "thresholds in the last 365 days. Bars scale to the "
                       "worst vessel in the fleet for each metric."),
        "system":    "Background jobs, APIs, and data feeds.",
    }


# Pending-actions bin definitions. Each entry drives one bin column
# in the order shown. Keys correspond to fields in DashboardData.
BIN_SPECS = [
    {
        "key":   "confirm",
        "step":  1,
        "tone":  D.tone_step1,
        "title": "Confirm detections",
        "cta":   "Open review queue",
        # CTA target -- the /vessels page filtered to vessels with
        # pending. (We don't have a global review queue page; the
        # closest is the vessels page itself with a pending filter,
        # since detections always belong to a vessel.)
        "href":  "/vessels?filter=pending",
        "empty_msg":   "Nothing to review",
    },
    {
        "key":   "create_merit",
        "step":  2,
        "tone":  D.tone_step2,
        "title": "Create in Merit",
        "cta":   "Push to Merit",
        "href":  "/wells?state=unpushed",
        "empty_msg":   "All wells in Merit",
    },
    {
        "key":   "push_dailies",
        "step":  3,
        "tone":  D.tone_step3,
        "title": "Push daily reports",
        "cta":   "Push dailies",
        "href":  "/wells?state=synced_new_data",
        "empty_msg":   "All dailies pushed",
    },
    {
        "key":   "conflicts",
        "step":  4,
        "tone":  D.tone_step4,
        "title": "Resolve conflicts",
        "cta":   "Resolve each",
        "href":  "/wells?state=conflict",
        "empty_msg":   "No conflicts",
    },
]