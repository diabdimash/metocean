"""
ui/tokens.py — Cross-cutting design tokens.

Single source of truth for constants that are shared across multiple
components and pages. Anything that would otherwise get duplicated
(or kept in sync by comment) belongs here.

Guidelines:
  • No imports from ui.* or services/repositories — this module sits at
    the bottom of the dependency graph so anything can import it.
  • Only pure data: lists, dicts, small primitives. No functions that
    construct UI, no NiceGUI imports.
"""

# Eight-color palette used to tint wells consistently across:
#   • Well cards (left panel of vessel detail)
#   • Map markers (disc + label)
#   • Timeline/ribbon bands
#   • Day-timeline badges
#
# Index into this list with (well_idx - 1) % len(WELL_PALETTE) so that
# the Nth well gets the same color everywhere it appears in the UI.
WELL_PALETTE = [
    "#2563eb",  # blue
    "#059669",  # green
    "#7c3aed",  # purple
    "#0284c7",  # sky
    "#b45309",  # amber
    "#be185d",  # pink
    "#0f766e",  # teal
    "#4338ca",  # indigo
]