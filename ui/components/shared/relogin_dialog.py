"""
ui/components/shared/relogin_dialog.py — Session-expired re-login modal.

Background
----------
The Merit API returns 401 when our stored cookies expire (typically
~24h after sign-in, sometimes shorter if Merit rotates them). The old
UX was a flat error message in each dialog telling the user to "sign
out and sign back in" — which broke their flow.

This module replaces that pattern with a modal that:
  - Pre-fills the user's email (we know it from the still-stored
    session, even though the cookies are dead)
  - Asks for just the password
  - On success, re-installs the session in-place AND (optionally)
    re-runs the action they were attempting

Usage
-----
At the call site that catches MeritAuthError:

    from ui.components.shared.relogin_dialog import open_relogin_dialog

    try:
        await run.io_bound(client.list_rigs)
    except MeritAuthError:
        open_relogin_dialog(
            on_success=lambda: retry_action(),
            message="Your Merit session expired while loading rigs.",
        )
        return

When `on_success` is provided, the user can re-authenticate and pick
up exactly where they left off. If `on_success` is None, the dialog
just re-installs the session and closes — useful when the caller
just wants to refresh credentials without retrying anything.

Security
--------
Same model as the main login page: password lives in memory only
during the merit_login() call, never persisted. The audit log
records each re-login attempt (success + failure) so brute-force
attempts are visible.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from nicegui import ui

from repositories.audit_repo import record as audit_record
from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritUnavailable,
    login as merit_login,
)
from ui.middleware.auth import current_session, set_session

logger = logging.getLogger(__name__)


# Inject the dialog CSS only once per client.
_DIALOG_CSS = """
<style>
  .relogin-card {
    background: #fff;
    border-radius: 12px;
    padding: 28px 30px 24px;
    width: 380px;
    max-width: 100%;
    box-sizing: border-box;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                 system-ui, sans-serif;
  }
  .relogin-icon {
    width: 44px;
    height: 44px;
    border-radius: 10px;
    background: linear-gradient(135deg, #fbbf24 0%, #f59e0b 100%);
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 0 auto 14px;
    color: #fff;
  }
  .relogin-icon .material-icons-outlined {
    font-size: 24px;
  }
  .relogin-title {
    font-size: 16px;
    font-weight: 600;
    color: #111827;
    text-align: center;
    margin-bottom: 4px;
  }
  .relogin-sub {
    font-size: 13px;
    color: #6b7280;
    text-align: center;
    margin-bottom: 18px;
    line-height: 1.5;
  }
  .relogin-email {
    background: #f1f5f9;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 10px 12px;
    font-size: 13px;
    color: #475569;
    margin-bottom: 14px;
    display: flex;
    align-items: center;
    gap: 8px;
    font-family: "SF Mono", Monaco, Consolas, monospace;
  }
  .relogin-email .material-icons-outlined {
    font-size: 16px;
    color: #94a3b8;
  }
  .relogin-err {
    background: #fef2f2;
    border: 1px solid #fecaca;
    color: #b91c1c;
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 12px;
    margin-bottom: 12px;
    line-height: 1.4;
  }
  .relogin-actions {
    display: flex;
    gap: 8px;
    margin-top: 6px;
  }
  .relogin-actions .relogin-cancel {
    flex: 0 0 auto;
    height: 38px;
    border-radius: 8px;
    color: #64748b;
    background: transparent;
    border: 1px solid #e2e8f0;
    font-size: 13px;
    text-transform: none !important;
  }
  .relogin-actions .relogin-submit {
    flex: 1;
    height: 38px;
    border-radius: 8px;
    background: linear-gradient(180deg, #2563eb 0%, #1d4ed8 100%);
    color: #fff;
    font-weight: 600;
    text-transform: none !important;
  }
</style>
"""
_css_injected_clients: set = set()


def _inject_css_once():
    """Inject the dialog CSS at most once per client. NiceGUI's
    add_head_html doesn't dedupe, so we track per-client to keep
    the head clean."""
    try:
        from nicegui import context
        client = context.client
        key = id(client)
        if key in _css_injected_clients:
            return
        _css_injected_clients.add(key)
    except Exception:
        # No client context (rare); just inject -- worst case the
        # CSS appears multiple times in a dev session.
        pass
    ui.add_head_html(_DIALOG_CSS)


def open_relogin_dialog(
    *,
    on_success: Optional[Callable[[], None]] = None,
    on_cancel: Optional[Callable[[], None]] = None,
    message: str = "Your Merit session has expired.",
) -> None:
    """Open a modal asking the user to re-enter their Merit password.

    Args:
        on_success: called after the session is refreshed. Typical use
                    is to retry the action that originally raised
                    MeritAuthError. If None, the dialog just closes
                    after success.
        on_cancel:  called when the user dismisses without re-authing.
                    If None, the dialog just closes.
        message:    optional context line shown under the title (e.g.
                    "while loading rigs" — helps the user understand
                    which action will resume).

    The dialog reads the current_session() to pre-fill the email. If
    no session exists at all (cleared by some other path), we redirect
    to /login because there's nothing to "re-authenticate" — it'd be a
    cold sign-in.
    """
    session = current_session()
    if session is None:
        # Edge case: session was cleared entirely. Fall back to the
        # main login page rather than asking for credentials in the
        # dark.
        ui.navigate.to("/login")
        return

    _inject_css_once()
    email = session.user_email

    dialog = ui.dialog().props("persistent")
    with dialog:
        with ui.element("div").classes("relogin-card"):
            # Icon + title cluster
            ui.html(
                '<div class="relogin-icon">'
                '<span class="material-icons-outlined">lock_clock</span>'
                '</div>'
            )
            ui.html(
                '<div class="relogin-title">Session expired</div>'
            )
            ui.html(
                f'<div class="relogin-sub">{_html_escape(message)} '
                f'Sign in again to continue.</div>'
            )

            # Email row -- read-only, just the visual reminder.
            ui.html(
                f'<div class="relogin-email">'
                f'<span class="material-icons-outlined">person</span>'
                f'<span>{_html_escape(email)}</span>'
                f'</div>'
            )

            err_slot = ui.html("").style("min-height:0")

            password_input = (
                ui.input(
                    label="Password",
                    password=True,
                    password_toggle_button=True,
                )
                .props("outlined dense autocomplete=current-password autofocus")
                .classes("w-full")
            )

            with ui.element("div").classes("relogin-actions"):
                cancel_btn = (
                    ui.button("Cancel")
                    .props("flat no-caps")
                    .classes("relogin-cancel")
                )
                submit_btn = (
                    ui.button("Sign in")
                    .props("unelevated no-caps")
                    .classes("relogin-submit")
                )

            def _cancel():
                dialog.close()
                if on_cancel:
                    try:
                        on_cancel()
                    except Exception:
                        logger.exception(
                            "relogin on_cancel callback raised"
                        )

            async def _submit():
                password = password_input.value or ""
                err_slot.set_content("")
                if not password:
                    _show_err(err_slot, "Please enter your password.")
                    return

                submit_btn.props("loading")
                success = False
                error_reason = "unknown"
                try:
                    try:
                        cookies = merit_login(email, password)
                    except MeritAuthError:
                        error_reason = "invalid"
                        _show_err(
                            err_slot, "Incorrect password.",
                        )
                        return
                    except MeritUnavailable:
                        error_reason = "unavailable"
                        _show_err(
                            err_slot,
                            "Merit is unreachable right now. Please try again.",
                        )
                        return
                    except MeritBadResponse:
                        error_reason = "bad_response"
                        logger.exception(
                            "Merit re-login returned unexpected shape"
                        )
                        _show_err(
                            err_slot,
                            "Sign-in is temporarily unavailable. "
                            "Please use the full sign-in page.",
                        )
                        return
                    except Exception:
                        error_reason = "server"
                        logger.exception(
                            "Unexpected error during Merit re-login"
                        )
                        _show_err(
                            err_slot,
                            "Something went wrong. Please try again.",
                        )
                        return
                    finally:
                        password = None  # noqa: F841

                    # Refresh permissions too -- best-effort, same
                    # logic as login.py. If this fails we still
                    # install the session (the user can re-auth
                    # successfully but admin surfaces won't update
                    # until a full sign-in).
                    role_ids: frozenset[int] = frozenset()
                    merit_name: str | None = None
                    try:
                        from services.merit import MeritClient
                        client = MeritClient(cookies)
                        perms = client.get_permissions()
                        role_ids = perms.role_ids
                        merit_name = perms.merit_name
                    except Exception:
                        logger.exception(
                            "Failed to refresh permissions for %s "
                            "(non-fatal)",
                            email,
                        )

                    try:
                        set_session(
                            email, cookies,
                            role_ids=role_ids,
                            merit_name=merit_name,
                        )
                    except Exception:
                        error_reason = "session_store"
                        logger.exception(
                            "Failed to store refreshed session"
                        )
                        _show_err(
                            err_slot,
                            "Could not refresh your session. "
                            "Please try again.",
                        )
                        return

                    success = True
                    dialog.close()
                    if on_success:
                        try:
                            on_success()
                        except Exception:
                            logger.exception(
                                "relogin on_success callback raised"
                            )
                            ui.notify(
                                "Signed in, but the previous action "
                                "couldn't be resumed automatically. "
                                "Please try it again.",
                                type="warning",
                            )
                finally:
                    submit_btn.props(remove="loading")
                    try:
                        audit_record(
                            "relogin",
                            user_email=email,
                            success=success,
                            error_message=None if success else error_reason,
                        )
                    except Exception:
                        logger.exception(
                            "relogin audit failed (non-fatal)"
                        )

            cancel_btn.on("click", _cancel)
            submit_btn.on("click", _submit)
            password_input.on("keydown.enter", _submit)

    dialog.open()


def _show_err(slot, msg: str):
    slot.set_content(
        f'<div class="relogin-err">{_html_escape(msg)}</div>'
    )


def _html_escape(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )