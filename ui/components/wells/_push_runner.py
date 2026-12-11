"""
ui/components/wells/_push_runner.py
-----------------------------------
Shared helper used by the four push dialogs.

Every push dialog has the same post-submit pattern:

    1. Disable the submit button
    2. Show a "pushing..." notification
    3. Call the push function via run.io_bound (keeps UI responsive)
    4. Catch PushError subclasses → user-facing message
    5. Catch unexpected exceptions → safety net error
    6. On success → close the dialog + trigger on_refreshed

Rather than repeat this across four dialogs, factor it here.
"""

import logging
from typing import Awaitable, Callable, TypeVar

from nicegui import run, ui

from services.merit_push import (
    PushAuthError,
    PushError,
    PushMeritRejectError,
    PushUnavailableError,
    PushUnknownError,
    PushValidationError,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def run_push(
    *,
    label: str,
    dialog,
    on_success: Callable[[T], None] | None,
    push_fn: Callable[..., T],
    push_args: tuple = (),
    push_kwargs: dict | None = None,
    success_notify: str | None = None,
) -> None:
    """Run a push function with standardized UX.

    Args:
        label: short label for the in-flight notification (e.g. "Pushing operation…")
        dialog: the ui.dialog to close on success
        on_success: called AFTER the dialog is closed, with the push's
                    return value. Typically triggers a page refresh.
        push_fn: the services.merit_push function to invoke.
        push_args / push_kwargs: arguments forwarded to push_fn.
        success_notify: toast message on success. None → no toast.
    """
    push_kwargs = push_kwargs or {}
    ui.notify(label, type="info", timeout=1500)

    try:
        result = await run.io_bound(push_fn, *push_args, **push_kwargs)
    except PushValidationError as e:
        # Leave the dialog open so the user can fix their input
        ui.notify(e.user_message, type="warning", timeout=6000)
        return
    except PushAuthError as e:
        # Hard case — session is dead. Close the dialog and bounce.
        ui.notify(e.user_message, type="negative", timeout=6000)
        dialog.close()
        # Navigate to login after a beat
        ui.timer(1.0, lambda: ui.navigate.to("/login"), once=True)
        return
    except PushUnavailableError as e:
        ui.notify(e.user_message, type="negative", timeout=6000)
        return   # dialog stays open — user can retry
    except PushMeritRejectError as e:
        ui.notify(e.user_message, type="negative", timeout=8000)
        return   # dialog stays open — user can adjust input and retry
    except PushUnknownError as e:
        logger.error("Push unknown error: %s", e.detail)
        ui.notify(e.user_message, type="negative", timeout=8000)
        return
    except PushError as e:
        # Any other subclass we forgot
        ui.notify(e.user_message, type="negative", timeout=6000)
        return
    except Exception as e:
        # Safety net — should never trigger since the service catches
        # everything and re-raises as PushError. But if something slips,
        # don't crash the page.
        logger.exception("Unexpected push exception")
        ui.notify(f"Something went wrong: {e}", type="negative", timeout=8000)
        return

    # Success path
    dialog.close()
    if success_notify:
        ui.notify(success_notify, type="positive", timeout=3000)
    if on_success is not None:
        try:
            on_success(result)
        except Exception:
            logger.exception("on_success callback raised after successful push")