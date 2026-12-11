"""
services/well_export.py
=======================
Build an Excel (.xlsx) export of the wells currently in focus on a
vessel-detail page.

Purpose
-------
The rig manager needs a single spreadsheet to send to the
offshore rig for date verification. The file should:
    * Be human-readable as a printout
    * Carry enough context that the recipient knows which vessel
      and date range they're verifying
    * Have a small set of empty "rig fills in" columns highlighted
      so the rig knows what to do
    * Round-trip cleanly back to the office once the rig fills it
      in (no fancy formulas the rig might break)

This is a pure builder: it returns the file bytes. The caller is
responsible for triggering the download via NiceGUI.

Data shape
----------
Each well dict is the same shape used everywhere else on the
vessel-detail page:

    {
        "id":               int,
        "well_name":        str | None,
        "status":           "pending" | "confirmed",
        "detected_start":   "YYYY-MM-DD",
        "detected_end":     "YYYY-MM-DD" | None,   # None = ongoing
        "confirmed_start":  "YYYY-MM-DD" | None,   # operator override
        "confirmed_end":    "YYYY-MM-DD" | None,
        "lat":              float,
        "lon":              float,
        "confidence":       float,                  # 0..1
        "is_ongoing":       bool,                   # 1 = still on-site
        "notes":            str (JSON) | dict | None,
    }

The export uses `confirmed_*` when present (operator already
edited the well), falling back to `detected_*`. End date is shown
as "ongoing" when missing or `is_ongoing=True`.

File naming
-----------
build_filename() produces something like:
    DEEPWATER_AQUILA_2025-01-02_to_2026-05-18_wells.xlsx
Suitable for an email attachment — slug-safe, no spaces.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import (
    Alignment, Border, Font, PatternFill, Side,
)
from openpyxl.utils import get_column_letter


# ──────────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────────

def build_wells_excel(
    *,
    vessel: dict,
    wells: list[dict],
    focus_from: str,
    focus_to: str,
) -> bytes:
    """Build the Excel workbook in-memory and return its bytes.

    Args:
        vessel:     Vessel dict — needs at least `name` and `imo`.
        wells:      In-focus wells (already filtered upstream by
                    `focused_wells()`). Order is preserved.
        focus_from: ISO date string for the start of the focus
                    range. Goes in the banner.
        focus_to:   ISO date string for the end of the focus range.

    Returns:
        bytes of a .xlsx file ready to be served to the browser.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Wells"

    # The banner occupies rows 1-4, the table starts at row 6.
    # Row 5 stays blank for visual breathing room.
    _write_banner(ws, vessel, focus_from, focus_to, len(wells))
    _write_table(ws, wells, start_row=6)

    # Save to bytes so the caller can hand the file directly to
    # ui.download.content without touching the disk.
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_filename(vessel: dict, focus_from: str, focus_to: str) -> str:
    """Produce a slug-safe filename for the export.

    Pattern: {VESSEL_NAME}_{FROM}_to_{TO}_wells.xlsx

    Spaces and unsafe characters in the vessel name are squashed
    to underscores so the file works as an email attachment on any
    platform (Windows being the strictest about <>:"/\\|?*).
    """
    name = (vessel.get("name") or f"vessel_{vessel.get('id', '?')}").upper()
    name = re.sub(r"[^A-Z0-9]+", "_", name).strip("_")
    return f"{name}_{focus_from}_to_{focus_to}_wells.xlsx"


# ──────────────────────────────────────────────────────────────────
# Style constants
# ──────────────────────────────────────────────────────────────────

# Sidebar navy from the app palette — matches what the rest of the
# UI uses for primary chrome. The rig will recognise the brand.
_NAVY      = "1E2A3A"
_NAVY_DARK = "243245"
_TEXT      = "1A1A2E"
_TEXT_DIM  = "6B7280"
_BORDER    = "E3E6EA"
_SURFACE_ALT = "F8F9FA"
# Yellow fill for the columns the rig fills in. Matches the
# "needs attention" convention from the xlsx skill.
_FILL_INPUT = "FFF8C5"

_FONT_FAMILY = "Calibri"

_BORDER_THIN = Border(
    left=Side(style="thin", color=_BORDER),
    right=Side(style="thin", color=_BORDER),
    top=Side(style="thin", color=_BORDER),
    bottom=Side(style="thin", color=_BORDER),
)


# ──────────────────────────────────────────────────────────────────
# Banner (rows 1-4)
# ──────────────────────────────────────────────────────────────────

def _write_banner(
    ws, vessel: dict, focus_from: str, focus_to: str, n_wells: int,
) -> None:
    """Write the top-of-sheet context banner.

    Row 1: WELL VERIFICATION (big navy title)
    Row 2: Vessel: NAME  ·  IMO: 12345
    Row 3: Range: 2025-01-02 → 2026-05-18  (501 days)  ·  N wells
    Row 4: blank
    """
    title_cell = ws.cell(row=1, column=1, value="WELL VERIFICATION")
    title_cell.font = Font(
        name=_FONT_FAMILY, size=16, bold=True, color=_NAVY,
    )
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=13)

    # Row 2 — vessel identity
    vessel_name = vessel.get("name") or f"Vessel #{vessel.get('id', '?')}"
    imo = str(vessel.get("imo") or "—")
    vessel_text = f"Vessel: {vessel_name}    ·    IMO: {imo}"
    cell = ws.cell(row=2, column=1, value=vessel_text)
    cell.font = Font(name=_FONT_FAMILY, size=11, color=_TEXT)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=13)

    # Row 3 — range + well count. days_in_range is inclusive on
    # both ends so a 1-day range reads "1 day" not "0 days".
    days_in_range = _days_between(focus_from, focus_to) + 1
    range_text = (
        f"Range: {focus_from} → {focus_to}    "
        f"({days_in_range:,} days)    ·    "
        f"{n_wells} well{'s' if n_wells != 1 else ''} in focus"
    )
    cell = ws.cell(row=3, column=1, value=range_text)
    cell.font = Font(name=_FONT_FAMILY, size=10, color=_TEXT_DIM)
    ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=13)

    # Row 4 stays empty -- visual breathing room between banner and
    # column headers. Set its height small so it doesn't dominate.
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 16
    ws.row_dimensions[4].height = 6


# ──────────────────────────────────────────────────────────────────
# Table (header at start_row, body from start_row+1)
# ──────────────────────────────────────────────────────────────────

# Column spec drives both layout and rendering. Each entry:
#   (header text, width, is_rig_input)
# is_rig_input = True means "yellow fill, expected to be filled by
# the recipient". Header text is the literal cell label.
_COLUMNS: list[tuple[str, int, bool]] = [
    ("#",              5,  False),
    ("Well",           22, False),
    ("Status",         11, False),
    ("Start date",     12, False),
    ("End date",       12, False),
    ("Duration (days)", 9, False),
    ("Latitude",       11, False),
    ("Longitude",      11, False),
    ("Confidence",     11, False),
    ("Correct? (Y/N)", 14, True),   # rig fills
    ("Actual start",   13, True),   # rig fills if different
    ("Actual end",     13, True),   # rig fills if different
    ("Notes",          40, True),   # rig fills
]


def _write_table(ws, wells: list[dict], *, start_row: int) -> None:
    """Header row + body rows. Empty state writes a single italic
    row to make absent data unambiguous (not just a missing table
    that could be confused with a corrupt file)."""
    _write_table_header(ws, start_row)

    if not wells:
        cell = ws.cell(
            row=start_row + 1, column=1,
            value="No wells in the selected focus range.",
        )
        cell.font = Font(
            name=_FONT_FAMILY, size=11, italic=True, color=_TEXT_DIM,
        )
        ws.merge_cells(
            start_row=start_row + 1, start_column=1,
            end_row=start_row + 1, end_column=len(_COLUMNS),
        )
        _apply_column_widths(ws)
        return

    for i, well in enumerate(wells, start=1):
        _write_well_row(ws, well, row=start_row + i, idx=i)

    # Freeze the header + banner so scrolling keeps them visible.
    # The 'A7' coord means: rows 1-6 frozen, columns not frozen.
    ws.freeze_panes = ws.cell(row=start_row + 1, column=1).coordinate

    _apply_column_widths(ws)


def _write_table_header(ws, row: int) -> None:
    """Header row — navy background, white bold text, all 13
    columns. Yellow input headers keep the same navy chrome so
    the section reads as a single header band, not as two
    visually competing zones."""
    for col_idx, (label, _width, _is_input) in enumerate(_COLUMNS, start=1):
        cell = ws.cell(row=row, column=col_idx, value=label)
        cell.font = Font(
            name=_FONT_FAMILY, size=11, bold=True, color="FFFFFF",
        )
        cell.fill = PatternFill("solid", fgColor=_NAVY)
        cell.alignment = Alignment(
            horizontal="center", vertical="center", wrap_text=True,
        )
        cell.border = _BORDER_THIN
    ws.row_dimensions[row].height = 28


def _write_well_row(
    ws, well: dict, *, row: int, idx: int,
) -> None:
    """One body row. Status pill, dates, location, confidence on
    the left; yellow rig-input columns on the right. Alternating
    row striping for readability when printed."""
    # Display values — prefer confirmed dates if present.
    start_iso = well.get("confirmed_start") or well.get("detected_start")
    end_iso_raw = well.get("confirmed_end") or well.get("detected_end")
    ongoing = bool(well.get("is_ongoing")) or end_iso_raw in (None, "")
    end_display = "ongoing" if ongoing else end_iso_raw

    # Duration: prefer the precomputed duration_days column the
    # detection pipeline writes; fall back to computing from the
    # date span. Ongoing wells have no fixed end so duration is
    # left blank (the rig fills in the actual end).
    if ongoing:
        duration = None
    elif well.get("duration_days") is not None:
        duration = int(well["duration_days"])
    elif start_iso and end_iso_raw:
        duration = _days_between(start_iso, end_iso_raw) + 1
    else:
        duration = None
    conf_pct = (
        round(float(well.get("confidence") or 0) * 100)
        if well.get("confidence") is not None
        else None
    )

    # Striping — surface_alt on even rows for visual rhythm.
    stripe = (idx % 2 == 0)
    base_fill = (
        PatternFill("solid", fgColor=_SURFACE_ALT) if stripe else None
    )

    # Build the row values list in column order. None for blanks.
    values: list[Any] = [
        idx,
        _well_label(well),
        _status_label(well, ongoing),
        start_iso or "",
        end_display or "",
        duration if duration is not None else "",
        well.get("lat"),
        well.get("lon"),
        f"{conf_pct}%" if conf_pct is not None else "",
        "",  # Correct? (Y/N)
        "",  # Actual start
        "",  # Actual end
        "",  # Notes
    ]

    for col_idx, value in enumerate(values, start=1):
        cell = ws.cell(row=row, column=col_idx, value=value)
        cell.font = Font(name=_FONT_FAMILY, size=10, color=_TEXT)
        cell.border = _BORDER_THIN
        cell.alignment = Alignment(
            horizontal=_h_align(col_idx),
            vertical="center",
            wrap_text=False,
        )

        # Fill priority: input columns (yellow) win over striping
        # so the "needs your input" hint is visible on every row.
        _, _, is_input = _COLUMNS[col_idx - 1]
        if is_input:
            cell.fill = PatternFill("solid", fgColor=_FILL_INPUT)
        elif base_fill is not None:
            cell.fill = base_fill

        # Coordinate columns: tabular alignment via number format.
        # lat/lon to 4dp matches what's shown in the UI.
        if col_idx in (7, 8) and isinstance(value, (int, float)):
            cell.number_format = "0.0000"

    ws.row_dimensions[row].height = 22


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _well_label(well: dict) -> str:
    """Best-effort human label for a well.

    Preference order:
        1. well_name        — operator-assigned name
        2. merit_well_name  — the official name from Merit (e.g.
                              "7-BR-86DB-RJS"), most meaningful to
                              a rig recipient who knows the field
        3. "Well #<id>"     — stable fallback reference

    Avoids returning None (openpyxl writes that as an empty string,
    which looks like a typo in the spreadsheet).
    """
    name = (well.get("well_name") or "").strip()
    if name:
        return name
    merit_name = (well.get("merit_well_name") or "").strip()
    if merit_name:
        return merit_name
    wid = well.get("id")
    return f"Well #{wid}" if wid is not None else "(unnamed)"


def _status_label(well: dict, ongoing: bool) -> str:
    """Render the status column. Three buckets the rig cares about:
    `Pending` (system proposed, not yet confirmed), `Confirmed`
    (operator approved), and `Ongoing` (well end not yet known —
    vessel may still be on location)."""
    if ongoing:
        return "Ongoing"
    status = (well.get("status") or "").lower()
    if status == "confirmed":
        return "Confirmed"
    return "Pending"


def _h_align(col_idx: int) -> str:
    """Horizontal alignment per column. Numbers right-align,
    labels left-align, the index column centers."""
    # 1: idx (center). 6: duration, 7: lat, 8: lon, 9: confidence
    # (right). Others: left.
    if col_idx == 1:
        return "center"
    if col_idx in (6, 7, 8, 9):
        return "right"
    return "left"


def _apply_column_widths(ws) -> None:
    """Apply the widths declared in _COLUMNS."""
    for col_idx, (_label, width, _is_input) in enumerate(_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _days_between(start_iso: str | None, end_iso: str | None) -> int:
    """Whole-day delta between two ISO date strings. Returns 0
    when either side is missing or unparseable so the caller can
    do arithmetic without guarding for None."""
    if not start_iso or not end_iso:
        return 0
    try:
        s = datetime.strptime(start_iso[:10], "%Y-%m-%d").date()
        e = datetime.strptime(end_iso[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return 0
    return (e - s).days