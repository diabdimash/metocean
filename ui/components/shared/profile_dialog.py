"""
ui/components/shared/profile_dialog.py
--------------------------------------
"My profile" modal opened from the sidebar's user chip.

What it shows:
  * Big avatar (deterministic colour, initials) + display name +
    email
  * Merit roles the user holds, rendered as pills. Roles that
    grant MetOcean admin access are highlighted.
  * Session info: logged-in-at, last-seen timestamps
  * "Sign out" button that navigates to /logout

What it does NOT do:
  * Editing user info (Merit is the source of truth -- we can't
    write back to it)
  * Editing roles (same -- driven by Merit's permission system)
  * Password change (Merit handles that on its own UI)

This is intentionally a read-only modal -- it surfaces information
the user might want at-a-glance without trying to be a full
account-management page. The "Edit your profile in Merit" link at
the bottom points users to Merit's own UI for anything else.

Usage:
    from ui.components.shared.profile_dialog import open_profile_dialog
    open_profile_dialog()
"""

from __future__ import annotations

import logging

from nicegui import ui

from services.merit import ROLE_NAMES, ADMIN_ROLE_IDS
from ui.middleware.auth import current_session

logger = logging.getLogger(__name__)


# Inject the profile-modal CSS at most once per client. NiceGUI's
# add_head_html doesn't dedupe; we track per-client to keep the
# head clean across navigations.
_PROFILE_CSS = """
<style>
  .profile-card {
    background: #fff;
    border-radius: 12px;
    padding: 0;
    width: 460px;
    max-width: 100%;
    box-sizing: border-box;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                 system-ui, sans-serif;
  }
  .profile-header {
    background: linear-gradient(180deg, #1e2a3a 0%, #243245 100%);
    padding: 28px 28px 24px;
    color: #fff;
    display: flex;
    align-items: center;
    gap: 16px;
  }
  .profile-avatar {
    width: 56px;
    height: 56px;
    border-radius: 28px;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #fff;
    font-size: 20px;
    font-weight: 700;
    letter-spacing: 0.4px;
    box-shadow: 0 0 0 3px rgba(255,255,255,0.12);
  }
  .profile-identity {
    min-width: 0;
    flex: 1;
  }
  .profile-name {
    font-size: 17px;
    font-weight: 600;
    color: #fff;
    letter-spacing: -0.2px;
    margin-bottom: 2px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .profile-email {
    font-size: 12px;
    color: rgba(255,255,255,0.55);
    font-family: "SF Mono", Monaco, Consolas, monospace;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .profile-body {
    padding: 20px 28px 20px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }
  .profile-section-label {
    font-size: 10px;
    font-weight: 700;
    color: #6b7280;
    letter-spacing: 0.5px;
    text-transform: uppercase;
    margin-bottom: 8px;
  }

  /* Role pill cluster */
  .profile-roles {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .profile-role {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border-radius: 14px;
    font-size: 12px;
    font-weight: 500;
    background: #f1f5f9;
    color: #334155;
    border: 1px solid #e2e8f0;
  }
  /* Admin-granting roles get a navy outline + filled dot so the
     user can see at a glance which of their roles unlock admin. */
  .profile-role.admin {
    background: #1e2a3a;
    color: #fff;
    border-color: #1e2a3a;
  }
  .profile-role-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #94a3b8;
    flex-shrink: 0;
  }
  .profile-role.admin .profile-role-dot {
    background: #fbbf24;
  }
  .profile-roles-empty {
    font-size: 12px;
    color: #9ca3af;
    font-style: italic;
  }
  .profile-admin-callout {
    margin-top: 8px;
    padding: 8px 12px;
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    border-radius: 6px;
    font-size: 11px;
    color: #047857;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .profile-admin-callout .material-icons-outlined {
    font-size: 14px;
  }

  /* Session info: definition list */
  .profile-meta-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 0;
    border-top: 1px solid #f1f5f9;
    font-size: 12px;
  }
  .profile-meta-row:first-of-type { border-top: none; }
  .profile-meta-key {
    color: #6b7280;
  }
  .profile-meta-val {
    color: #1a1a2e;
    font-variant-numeric: tabular-nums;
    font-family: "SF Mono", Monaco, Consolas, monospace;
    font-size: 11px;
  }

  /* Footer with actions */
  .profile-footer {
    padding: 14px 28px 20px;
    border-top: 1px solid #e3e6ea;
    background: #f8f9fa;
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .profile-merit-link {
    flex: 1;
    font-size: 11px;
    color: #6b7280;
  }
  .profile-merit-link a {
    color: #2563eb;
    text-decoration: none;
    font-weight: 500;
  }
  .profile-merit-link a:hover {
    text-decoration: underline;
  }
  .profile-actions {
    display: flex;
    gap: 8px;
  }
  .profile-actions .profile-btn-close {
    background: transparent;
    color: #475569;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    height: 34px;
    padding: 0 14px;
    font-size: 12px;
    font-weight: 500;
    text-transform: none !important;
  }
  .profile-actions .profile-btn-logout {
    background: #1e2a3a;
    color: #fff;
    border-radius: 6px;
    height: 34px;
    padding: 0 14px;
    font-size: 12px;
    font-weight: 600;
    text-transform: none !important;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .profile-actions .profile-btn-logout:hover {
    background: #2563eb;
  }
</style>
"""


def _inject_css_once() -> None:
    """Inject the modal CSS at most once per client."""
    try:
        from nicegui import context
        client = context.client
        if getattr(client, "_profile_css_injected", False):
            return
        setattr(client, "_profile_css_injected", True)
    except Exception:
        pass
    ui.add_head_html(_PROFILE_CSS)


def open_profile_dialog() -> None:
    """Open the profile modal for the currently signed-in user.

    Renders nothing useful if there's no session -- this is meant to
    be called from page handlers, where the auth middleware
    guarantees a session exists. Still guarded defensively.
    """
    session = current_session()
    if session is None:
        # Belt-and-suspenders: shouldn't happen because the user
        # chip that opens this dialog only renders when signed in.
        # If it somehow fires anyway, bounce to login.
        ui.navigate.to("/login")
        return

    _inject_css_once()

    # Lazy import keeps the user_chip helpers available even from
    # contexts where nicegui isn't available (tests).
    from ui.components.shared.user_chip import (
        colour_for, display_name_for, initials_for,
    )
    from ui.components.shared.audit_format import (
        format_absolute_time, format_relative_time,
    )

    email = session.user_email
    avatar_bg = colour_for(email)
    avatar_initials = initials_for(email)
    # Prefer Merit's real name (e.g. "María Pérez") over a name
    # derived from the email (which would be lossy: "maria.perez").
    # Falls back to the email-derived name for sessions that
    # predate the merit-name capture (or where Merit didn't
    # return a name).
    display = session.merit_name or display_name_for(email)

    role_ids = sorted(session.role_ids)
    is_admin_user = bool(session.role_ids & ADMIN_ROLE_IDS)

    dialog = ui.dialog()
    with dialog:
        with ui.element("div").classes("profile-card"):
            # ── Header: avatar + name + email ──
            ui.html(
                f'<div class="profile-header">'
                f'<div class="profile-avatar" '
                f'style="background:{avatar_bg};">'
                f'{_html_escape(avatar_initials)}</div>'
                f'<div class="profile-identity">'
                f'<div class="profile-name">{_html_escape(display)}</div>'
                f'<div class="profile-email">{_html_escape(email)}</div>'
                f'</div>'
                f'</div>'
            )

            # ── Body ──
            with ui.element("div").classes("profile-body"):
                # Roles section
                with ui.element("div"):
                    ui.html(
                        '<div class="profile-section-label">Merit roles</div>'
                    )
                    if not role_ids:
                        ui.html(
                            '<div class="profile-roles-empty">'
                            'No roles assigned. Some MetOcean features '
                            'may be unavailable.'
                            '</div>'
                        )
                    else:
                        pills_html = []
                        for rid in role_ids:
                            name = ROLE_NAMES.get(rid, f"Role {rid}")
                            is_admin_role = rid in ADMIN_ROLE_IDS
                            cls = (
                                "profile-role admin" if is_admin_role
                                else "profile-role"
                            )
                            pills_html.append(
                                f'<span class="{cls}">'
                                f'<span class="profile-role-dot"></span>'
                                f'{_html_escape(name)}'
                                f'</span>'
                            )
                        ui.html(
                            f'<div class="profile-roles">'
                            f'{"".join(pills_html)}'
                            f'</div>'
                        )
                    # Admin callout if applicable -- visible
                    # confirmation that admin surfaces are
                    # available to this user.
                    if is_admin_user:
                        ui.html(
                            '<div class="profile-admin-callout">'
                            '<span class="material-icons-outlined">'
                            'verified_user</span>'
                            '<span>You have access to MetOcean '
                            'admin pages (Audit log, Scheduler)'
                            '.</span>'
                            '</div>'
                        )

                # Session info section
                with ui.element("div"):
                    ui.html(
                        '<div class="profile-section-label">Session</div>'
                    )
                    logged_in_abs = format_absolute_time(
                        session.logged_in_at
                    )
                    logged_in_rel = format_relative_time(
                        session.logged_in_at
                    )
                    last_seen_rel = format_relative_time(
                        session.last_seen_at
                    )
                    ui.html(
                        f'<div class="profile-meta-row">'
                        f'<span class="profile-meta-key">'
                        f'Signed in</span>'
                        f'<span class="profile-meta-val">'
                        f'{_html_escape(logged_in_rel)} · '
                        f'{_html_escape(logged_in_abs)}</span>'
                        f'</div>'
                        f'<div class="profile-meta-row">'
                        f'<span class="profile-meta-key">'
                        f'Last activity</span>'
                        f'<span class="profile-meta-val">'
                        f'{_html_escape(last_seen_rel)}</span>'
                        f'</div>'
                    )

            # ── Footer: Merit link + close + logout ──
            with ui.element("div").classes("profile-footer"):
                ui.html(
                    '<div class="profile-merit-link">'
                    'Edit your profile in '
                    '<a href="https://merit.mertonriser.com" '
                    'target="_blank" rel="noopener">Merit</a>'
                    '</div>'
                )
                with ui.element("div").classes("profile-actions"):
                    ui.button(
                        "Close", on_click=dialog.close,
                    ).props("flat no-caps").classes(
                        "profile-btn-close"
                    )
                    # Logout is a plain anchor so it triggers the
                    # /logout route's audit + clear_session flow
                    # exactly the same as the sidebar trailing icon.
                    # Wrapping it inside the button styling keeps it
                    # visually consistent.
                    ui.html(
                        '<a href="/logout" '
                        'class="profile-btn-logout">'
                        '<span class="material-icons-outlined" '
                        'style="font-size:14px;">logout</span>'
                        '<span>Sign out</span>'
                        '</a>'
                    )

    dialog.open()


def _html_escape(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )