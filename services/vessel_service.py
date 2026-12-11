"""services/vessel_service.py — Vessel business logic."""

from services.datalastic import lookup_vessel
from repositories import vessel_repo


def add_vessel(imo: str) -> dict:
    """
    Look up a vessel by IMO via Datalastic and add to tracking.
    If previously removed (inactive), reactivates it.
    """
    existing = vessel_repo.find_by_imo(imo)
    if existing:
        if existing["active"]:
            return {"success": False, "error": "Already tracked."}
        # Reactivate previously removed vessel
        vessel_repo.reactivate(existing["id"])
        return {
            "success": True,
            "vessel": existing,
        }

    data = lookup_vessel(imo)
    if not data:
        return {"success": False, "error": "Vessel not found."}

    vid = vessel_repo.create(
        name=data["name"],
        imo=data["imo"],
        mmsi=data["mmsi"],
        vessel_type=data["vessel_type"],
        flag=data["flag"],
    )
    return {
        "success": True,
        "vessel": {**data, "id": vid},
    }


def remove_vessel(vessel_id: int):
    """Soft-delete a vessel (deactivate + stop monitoring)."""
    vessel_repo.deactivate(vessel_id)


def toggle_monitoring(vessel_id: int, on: bool):
    """Enable or disable live AIS monitoring."""
    vessel_repo.set_monitoring(vessel_id, on)