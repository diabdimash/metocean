"""
ui/components/shared/well_numbering.py
--------------------------------------
Single source of truth for how wells are numbered and labeled across
the vessel-detail render surfaces (timeline, ribbon, map).

THE PROBLEM THIS SOLVES

Historically each surface did its own `enumerate(all_wells, 1)` to
assign W1, W2, W3 ... That had two bugs:

  1. The index was positional. Adding ANY row to the wells table —
     including a pending extension candidate produced by detection —
     reshuffled the numbers of unrelated wells.

  2. Pending extension candidates (a pending well that find_extensions
     matched as a forward / backward / reopen extension of a confirmed
     well) were rendered as their own standalone numbered wells. They
     aren't wells — they're proposed changes to an existing well.

THE MODEL

Every well row falls into exactly one of three buckets:

  * NUMBERED  — confirmed wells, and standalone pending wells (pending
    wells that find_extensions did NOT match to any confirmed well).
    These get a stable number: W1, W2, W3 ... assigned by start-date
    order, confirmed wells first, then standalone pending wells.

  * EXTENSION — a pending well that find_extensions matched as an
    extension of a confirmed well. It gets NO number of its own.
    Instead it's labeled relative to its target: W{target}E plus a
    direction arrow (-> forward, <- backward, reopen-cycle for reopen).
    On the timeline / ribbon it should be drawn as a faint dashed
    overlay on the target well's band, not as a separate band.

  * (rejected wells are not passed to these surfaces at all)

USAGE

    from ui.components.shared.well_numbering import number_wells

    info = number_wells(all_wells, extensions)
    # info.label_for(well_id)        -> "W1" | "W4E->" | None
    # info.is_extension(well_id)     -> bool
    # info.target_of(well_id)        -> confirmed well id this extension
    #                                   targets, or None
    # info.numbered_wells            -> list[dict] in display order,
    #                                   each with an injected "_num" int
    #                                   and "_label" str
    # info.extension_wells           -> list[dict] of the matched
    #                                   extension pending wells, each
    #                                   with "_label", "_target_id",
    #                                   "_direction"

The render surfaces should iterate info.numbered_wells for the bands
that get their own row, and consult info.extension_wells (or
info.extensions_for(confirmed_id)) to draw overlays.
"""

from __future__ import annotations

from dataclasses import dataclass, field


# Direction -> small glyph appended to the WnE label.
_DIR_GLYPH = {
    "forward":  "\u2192",   # ->  extends the end forward
    "backward": "\u2190",   # <-  rolls the start backward
    "reopen":   "\u27f3",   # reopen-cycle  closed well reopened ongoing
}


def _well_start(w: dict) -> str:
    """Sort key — the well's effective start date as a string.
    'YYYY-MM-DD' sorts correctly lexicographically. Missing -> '' which
    sorts first; that's fine, malformed rows just lead."""
    return (w.get("confirmed_start") or w.get("detected_start") or "")[:10]


@dataclass
class WellNumbering:
    """Result of number_wells(). See module docstring for the model."""

    # well_id -> "W1" / "W4E->" / etc.
    _labels: dict = field(default_factory=dict)
    # well_id -> int (numbered wells only)
    _numbers: dict = field(default_factory=dict)
    # extension pending well_id -> confirmed target well_id
    _ext_target: dict = field(default_factory=dict)
    # extension pending well_id -> direction str
    _ext_direction: dict = field(default_factory=dict)
    # confirmed well_id -> list of extension pending well dicts
    _ext_by_target: dict = field(default_factory=dict)

    numbered_wells: list = field(default_factory=list)
    extension_wells: list = field(default_factory=list)

    # ── lookups ──────────────────────────────────────────────
    def label_for(self, well_id) -> str | None:
        """Display label for a well id ("W1", "W4E->") or None if the
        well id is unknown."""
        return self._labels.get(well_id)

    def number_for(self, well_id) -> int | None:
        """Stable integer for a NUMBERED well, or None if this well is
        an extension (or unknown)."""
        return self._numbers.get(well_id)

    def is_extension(self, well_id) -> bool:
        """True if this well id is a pending well matched as an
        extension of a confirmed well."""
        return well_id in self._ext_target

    def target_of(self, well_id):
        """For an extension well, the confirmed well id it targets.
        None if this isn't an extension."""
        return self._ext_target.get(well_id)

    def direction_of(self, well_id) -> str | None:
        """For an extension well, its direction
        ('forward'|'backward'|'reopen'). None if not an extension."""
        return self._ext_direction.get(well_id)

    def extensions_for(self, confirmed_id) -> list:
        """List of extension pending well dicts that target the given
        confirmed well id. Empty list if none."""
        return self._ext_by_target.get(confirmed_id, [])


def number_wells(all_wells: list[dict],
                 extensions: list[dict] | None = None) -> WellNumbering:
    """Compute the canonical numbering / labeling for a vessel's wells.

    Args:
        all_wells: every well row for the vessel (confirmed + pending;
            rejected rows may be present and are simply ignored).
        extensions: the list returned by
            services.well_detection.find_extensions — dicts with at
            least 'pending_id', 'confirmed_id', 'direction'. If None or
            empty, no well is treated as an extension.

    Returns:
        WellNumbering — see the dataclass + module docstring.

    Numbering rule:
        1. Confirmed wells, sorted by start date, get W1..Wk.
        2. Standalone pending wells (pending, and NOT a matched
           extension), sorted by start date, continue Wk+1..Wn.
        3. Matched extension pending wells get no number — they're
           labeled W{target_number}E{arrow}.

    Stability:
        The number depends only on the set of confirmed + standalone-
        pending wells and their start dates. Adding a matched extension
        candidate does NOT change anyone's number, because matched
        extensions are pulled out before numbering. This is the whole
        point.
    """
    extensions = extensions or []

    # pending_id -> extension record (the first match wins; a pending
    # well should only ever match one confirmed well anyway, find_-
    # extensions breaks after the first match per pending well)
    ext_by_pending: dict = {}
    for e in extensions:
        pid = e.get("pending_id")
        if pid is not None and pid not in ext_by_pending:
            ext_by_pending[pid] = e

    result = WellNumbering()

    # ── Partition ────────────────────────────────────────────
    confirmed = []
    standalone_pending = []
    extension_pending = []

    for w in all_wells:
        wid = w.get("id")
        status = w.get("status", "pending")
        if status == "rejected":
            continue
        if status == "confirmed":
            confirmed.append(w)
        elif wid in ext_by_pending:
            extension_pending.append(w)
        else:
            standalone_pending.append(w)

    # ── Number: confirmed first (by start), then standalone pending ──
    confirmed.sort(key=_well_start)
    standalone_pending.sort(key=_well_start)

    n = 0
    for w in confirmed:
        n += 1
        wid = w.get("id")
        result._numbers[wid] = n
        result._labels[wid] = f"W{n}"
        w = dict(w)
        w["_num"] = n
        w["_label"] = f"W{n}"
        result.numbered_wells.append(w)

    for w in standalone_pending:
        n += 1
        wid = w.get("id")
        result._numbers[wid] = n
        result._labels[wid] = f"W{n}"
        w = dict(w)
        w["_num"] = n
        w["_label"] = f"W{n}"
        result.numbered_wells.append(w)

    # ── Label extensions relative to their target ────────────
    for w in extension_pending:
        wid = w.get("id")
        e = ext_by_pending[wid]
        target_id = e.get("confirmed_id")
        direction = e.get("direction", "forward")
        target_num = result._numbers.get(target_id)

        # If the target somehow isn't numbered (shouldn't happen — an
        # extension always targets a confirmed well — but be safe),
        # fall back to a bare "E" label rather than crashing.
        if target_num is not None:
            base = f"W{target_num}E"
        else:
            base = "E"
        glyph = _DIR_GLYPH.get(direction, "")
        label = f"{base}{glyph}"

        result._labels[wid] = label
        result._ext_target[wid] = target_id
        result._ext_direction[wid] = direction

        w = dict(w)
        w["_label"] = label
        w["_target_id"] = target_id
        w["_direction"] = direction
        result.extension_wells.append(w)
        result._ext_by_target.setdefault(target_id, []).append(w)

    return result