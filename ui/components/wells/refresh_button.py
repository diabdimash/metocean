"""
ui/components/wells/refresh_button.py
-------------------------------------
Per-vessel refresh button for Merit sync state.

Renders:
    "Last checked: 3 minutes ago"    ·    [Refresh] button

On click:
    1. Calls services.merit_sync.refresh_sync_for_vessel(vid, cookies)
       via run.io_bound so the UI stays responsive
    2. Catches Merit exceptions and surfaces them as ui.notify
    3. Writes an audit_log row: action='merit_sync_refresh'
    4. Triggers the parent's on_refreshed callback so the page
       re-renders with the fresh data
"""

import logging
from datetime import datetime, timezone
from typing import Callable

from nicegui import run, ui

from services import merit_sync
from services.merit import MeritAuthError, MeritBadResponse, MeritUnavailable
from ui.middleware.auth import audit_action, current_session
from ui.styles import C

logger = logging.getLogger(__name__)


def refresh_button(
    *,
    vessel_id: int,
    last_checked_utc: str | None,
    on_refreshed: Callable[[], None],
) -> None:
    """Render a compact "↻ Nh ago" clickable chip.

    Styling: the refresh affordance reads as text
    rather than a heavy button. The whole chip is clickable; the
    tooltip explains the action and shows the absolute last-check
    timestamp.

    Args:
        vessel_id: the vessel being refreshed.
        last_checked_utc: ISO-8601 UTC timestamp of the last sync check,
                          or None if never checked.
        on_refreshed: called after a successful refresh, so the page
                      can re-render.
    """
    rel_text = _format_relative(last_checked_utc)
    tooltip_text = (
        f"Refresh Merit sync · "
        + (f"last checked {last_checked_utc} UTC"
           if last_checked_utc else "never checked")
    )

    async def do_refresh():
        session = current_session()
        if session is None or not session.merit_cookies:
            ui.notify(
                "Not signed in — please refresh the page and log in again.",
                type="negative",
            )
            return

        ui.notify("Refreshing from Merit…", type="info", timeout=1500)

        try:
            summary = await run.io_bound(
                merit_sync.refresh_sync_for_vessel,
                vessel_id,
                dict(session.merit_cookies),
            )

        except MeritAuthError:
            audit_action(
                "merit_sync_refresh",
                target_type="vessel",
                target_id=vessel_id,
                success=False,
                error_message="auth_expired",
            )
            # Open the relogin dialog instead of just showing an error.
            # On success, retry the refresh from scratch -- including
            # re-reading the (now-refreshed) session cookies. Note the
            # async call needs ui.timer scheduling since on_success is
            # sync.
            from ui.components.shared.relogin_dialog import open_relogin_dialog
            open_relogin_dialog(
                message="Your Merit session expired while refreshing this vessel.",
                on_success=lambda: ui.timer(
                    0.05, do_refresh, once=True,
                ),
            )
            return
        except MeritUnavailable as e:
            audit_action(
                "merit_sync_refresh",
                target_type="vessel",
                target_id=vessel_id,
                success=False,
                error_message=f"unavailable: {e}",
            )
            ui.notify(
                "Merit is unreachable. Try again in a moment.",
                type="negative",
            )
            return
        except MeritBadResponse as e:
            audit_action(
                "merit_sync_refresh",
                target_type="vessel",
                target_id=vessel_id,
                success=False,
                error_message=f"bad_response: {e}",
            )
            ui.notify(f"Unexpected response from Merit: {e}",
                      type="negative")
            return
        except ValueError as e:
            logger.warning("Refresh called on unlinked vessel: %s", e)
            ui.notify(str(e), type="negative")
            return
        except Exception as e:
            logger.exception("Unexpected error during sync refresh")
            audit_action(
                "merit_sync_refresh",
                target_type="vessel",
                target_id=vessel_id,
                success=False,
                error_message=f"unexpected: {e}",
            )
            ui.notify(f"Something went wrong: {e}", type="negative")
            return

        audit_action(
            "merit_sync_refresh",
            target_type="vessel",
            target_id=vessel_id,
            details={
                "merit_total_operations": summary.merit_total_operations,
                "counts": dict(summary.counts),
            },
        )
        ui.notify("Sync state refreshed.", type="positive")
        on_refreshed()

    # Compact chip: icon + "1h ago" text, hoverable, click triggers
    # refresh. No background — reads as a quiet link. Hover state
    # provided by a subtle background tint via Quasar's hover utility
    # styles wouldn't work with inline CSS, so we keep it plain.
    chip = ui.element("span").style(
        f"display:inline-flex; align-items:center; gap:4px; "
        f"padding:3px 8px; border-radius:4px; cursor:pointer; "
        f"font-size:11px; color:{C['text_muted']}; "
        f"user-select:none; flex-shrink:0;"
    )
    with chip:
        ui.icon("sync").style(
            f"font-size:13px; color:{C['text_muted']};"
        )
        ui.label(rel_text)
    chip.tooltip(tooltip_text)
    chip.on("click", lambda _: do_refresh())


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _format_relative(iso: str | None) -> str:
    """Short relative time string for the compact refresh chip.

    Returns "just now" / "5m ago" / "3h ago" / "2d ago" / "never".
    The full timestamp is shown in the chip's tooltip, so this can
    stay terse without losing accessibility.
    """
    if not iso:
        return "never"
    try:
        dt = datetime.strptime(iso, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return iso

    now = datetime.now(timezone.utc)
    sec = int((now - dt).total_seconds())
    if sec < 60:
        return "just now"
    if sec < 3600:
        return f"{sec // 60}m ago"
    if sec < 86400:
        return f"{sec // 3600}h ago"
    return f"{sec // 86400}d ago"


# Keep the old name as an alias for any internal caller — there
# shouldn't be any but be defensive.
def _format_last_checked(iso: str | None) -> str:
    rel = _format_relative(iso)
    return "Never checked" if rel == "never" else f"Last checked: {rel}"