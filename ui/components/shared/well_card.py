"""
ui/components/shared/well_card.py — Well-metadata helpers.

Historically this file held the large well_card() render function used
by the detection-review flow, which has since been retired along with
ui/pages/analysis.py. What remains is the tiny shared helper
`parse_meta`, which decodes the JSON blob stored in wells.notes.

Name kept for continuity — existing importers still refer to this
module.
"""

import json


def parse_meta(notes):
    """Parse the JSON blob in well.notes into a dict.

    Returns an empty dict for None/empty/malformed input so callers
    can use meta.get(...) without defensive checks.
    """
    if not notes:
        return {}
    try:
        return json.loads(notes)
    except Exception:
        return {}