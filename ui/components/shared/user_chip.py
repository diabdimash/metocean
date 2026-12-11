"""
ui/components/shared/user_chip.py
==================================
Visual identity chip for a user, derived from their email.

The app delegates auth to Merit and doesn't have a users table.
Every action is attributed by the user's email. To make the audit
trail scannable we render a small circular chip showing the user's
initials, deterministically coloured.

PUBLIC API
==========

    user_chip(email, size='sm', show_email=False, tooltip=True)
        Render an inline chip. Used wherever a user is surfaced
        in the UI.

    initials_for(email) -> str
        Pure helper. 'jane.doe@x.com' -> 'JD'.

    colour_for(email) -> str
        Pure helper. Deterministic hex colour from an 8-colour
        palette. Same email always gets the same colour.

    display_name_for(email) -> str
        Pure helper. 'jane.doe@x.com' -> 'Jane Doe'.
        Used in tooltips and as the human-readable form.

INITIALS RULE
=============

  * Take the local part (before '@').
  * Split on '.', '_', '-'.
  * 2+ tokens: first letter of first + first letter of last.
  * 1 token, len >= 2: first two letters.
  * 1 token, len 1: that single letter.
  * Empty / no '@' / no usable chars: '?'.
  * Always uppercased.

COLOUR PALETTE
==============

Eight colours, chosen to be visually distinct and to read clearly
on both light and dark backgrounds. The palette is intentionally
small — with 8 colours, collisions are common, and that's fine:
the *initials* deduplicate further. Two people with the same
initials are very rare in practice; two with the same initials AND
the same colour are vanishingly rare.

Colour is chosen by hashing the lowercased email and taking the
hash modulo 8. Deterministic, no DB lookup.
"""

from __future__ import annotations

import hashlib

from nicegui import ui


# 8-colour palette — Tailwind 600s, each tested against white +
# dark sidebar backgrounds for legibility of white text.
_PALETTE: tuple[str, ...] = (
    "#4f46e5",  # indigo-600
    "#059669",  # emerald-600
    "#d97706",  # amber-600
    "#e11d48",  # rose-600
    "#0284c7",  # sky-600
    "#7c3aed",  # violet-600
    "#0d9488",  # teal-600
    "#c026d3",  # fuchsia-600
)

# Size variants — (diameter_px, font_size_px). Mapping kept here so
# every call site sees the same sizes. 'sm' (22px) matches the
# pre-existing sidebar chip so the upgrade is visually seamless.
_SIZES: dict[str, tuple[int, int]] = {
    "xs": (16, 9),
    "sm": (22, 11),
    "md": (28, 13),
    "lg": (40, 16),
}


# ── Pure helpers (also exported for unit-testing) ─────────────────

def _local_part(email: str) -> str:
    """The bit before '@', or the whole string if there's no '@'."""
    return email.split("@", 1)[0] if "@" in email else email


def _tokens(local: str) -> list[str]:
    """Split a local-part on '.', '_', '-'. Drop empty tokens (handles
    consecutive separators)."""
    cur = []
    out = []
    for ch in local:
        if ch in (".", "_", "-"):
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def initials_for(email: str | None) -> str:
    """Two-character initials for an email. Always uppercased.

    Examples:
        'jane.doe@x.com' -> 'JD'
        'smith@x.com'        -> 'SM'
        'admin@x.com'        -> 'AD'
        'a@x.com'            -> 'A'
        'system@scheduler'   -> 'SY'   (special-cased, see below)
        ''                   -> '?'
        None                 -> '?'

    The 'system@scheduler' actor is reserved for background jobs
    (the daily auto-sync + detection). We render it with a fixed
    'SY' label so the chip reads as a clearly non-human actor on
    activity surfaces.
    """
    if not email:
        return "?"
    if _is_system_actor(email):
        return "SY"
    local = _local_part(email).strip()
    if not local:
        return "?"
    parts = _tokens(local)
    # Filter empty tokens that survived (shouldn't happen with above
    # logic, but defensive against future regex tweaks).
    parts = [p for p in parts if p]
    if len(parts) >= 2:
        return (parts[0][:1] + parts[-1][:1]).upper()
    # Single token — take first two letters.
    one = parts[0] if parts else local
    if len(one) >= 2:
        return one[:2].upper()
    if len(one) == 1:
        return one.upper()
    return "?"


def _is_system_actor(email: str | None) -> bool:
    """True if the email is one of the reserved system actor strings
    used by background jobs (scheduler, future cron-like tasks)."""
    if not email:
        return False
    return email.strip().lower().startswith("system@")


def colour_for(email: str | None) -> str:
    """Hex colour for an email — deterministic, 8-colour palette.

    SHA-256 of the lowercased email, first byte modulo 8 picks the
    palette slot. Stable across processes (unlike Python's hash()).

    System actors get a fixed slate-grey colour so they're visually
    distinct from real users (whose colours come from the SHA-256
    rotation).
    """
    if _is_system_actor(email):
        return "#64748b"  # slate-500 — neutral grey, no palette hit
    if not email:
        return _PALETTE[0]
    h = hashlib.sha256(email.strip().lower().encode("utf-8")).digest()
    return _PALETTE[h[0] % len(_PALETTE)]


def display_name_for(email: str | None) -> str:
    """Prettified human-readable name from an email.

    'jane.doe@example.com'       -> 'Jane Doe'
    'smith@x.com'                -> 'Smith'
    'admin@x.com'                -> 'Admin'
    'a@x.com'                    -> 'A'
    'system@scheduler'           -> 'System'
    ''                           -> 'Unknown'
    None                         -> 'Unknown'

    Used in tooltips and inline activity-footer copy. The full email
    remains the source of truth (passed to the chip itself); this
    is purely for human display.
    """
    if _is_system_actor(email):
        return "System"
    if not email:
        return "Unknown"
    local = _local_part(email).strip()
    if not local:
        return "Unknown"
    parts = _tokens(local)
    parts = [p for p in parts if p]
    if not parts:
        return local
    return " ".join(p.capitalize() for p in parts)


# ── The chip itself ────────────────────────────────────────────────

def user_chip(
    email: str | None,
    size: str = "sm",
    show_email: bool = False,
    tooltip: bool = True,
    inline_label: str | None = None,
) -> None:
    """Render a circular chip with a user's initials.

    Args:
        email: the user's email. None or empty renders a '?' chip in
            a neutral colour, which is fine for legacy rows that
            predate audit attribution.
        size: 'xs' | 'sm' (default) | 'md' | 'lg'.
        show_email: if True, render the email's local part next to
            the chip as a small label. The sidebar uses this; activity
            footers usually don't (they render their own label).
        tooltip: if True, hover shows the display name and the full
            email.
        inline_label: optional custom label to render next to the
            chip, replacing the email. Used by activity footers
            ('Jane Doe edited well').

    The chip sits inline-block so it composes naturally inside
    sentences or rows.
    """
    if size not in _SIZES:
        size = "sm"
    diameter, font_px = _SIZES[size]

    if email:
        initials = initials_for(email)
        bg = colour_for(email)
        display = display_name_for(email)
    else:
        initials = "?"
        bg = "#9ca3af"  # neutral grey for unknown
        display = "Unknown"

    # The chip is a span (inline-flex) so it composes with surrounding
    # text. White initials on the coloured background.
    with ui.element("span").style(
        "display:inline-flex; align-items:center; gap:6px; "
        "vertical-align:middle;"
    ):
        with ui.element("span").style(
            f"display:inline-flex; align-items:center; "
            f"justify-content:center; "
            f"width:{diameter}px; height:{diameter}px; "
            f"border-radius:50%; flex-shrink:0; "
            f"background:{bg}; color:#fff; "
            f"font-size:{font_px}px; font-weight:600; "
            f"font-family:'Inter', system-ui, sans-serif; "
            f"letter-spacing:0.2px; line-height:1; user-select:none;"
        ):
            ui.label(initials)
            if tooltip:
                tip = (
                    f"{display}\n{email}" if email
                    else "Unknown user"
                )
                ui.tooltip(tip).style(
                    "background:#1e2a3a; color:#fff; "
                    "font-size:11px; white-space:pre-line;"
                )

        # Optional label next to the chip.
        if inline_label is not None:
            ui.label(inline_label).style(
                "font-size:11px; color:#374151; line-height:1;"
            )
        elif show_email and email:
            short = _local_part(email)
            ui.label(short).style(
                "font-size:11px; color:#374151; line-height:1; "
                "overflow:hidden; text-overflow:ellipsis;"
            )