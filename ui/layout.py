"""
ui/layout.py — Sidebar with persistent pin, server-side active state.

Active nav determined in Python (no JS timeout flash).
Early background CSS prevents white flash on navigation.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
from nicegui import app, ui
from ui.styles import inject, C, NAV_MAIN, NAV_BOTTOM


@contextmanager
def page_layout(title: str, subtitle: str = "", active_nav: str = None,
                compact: bool = False, show_header: bool = True):
    """
    Page scaffold.

    Args:
        title:      Page title shown in content area.
        subtitle:   Optional breadcrumb text.
        active_nav: Nav path to highlight (e.g. "/vessels").
                    If None, auto-matched from title.
        compact:    Reduce horizontal padding.
        show_header: When False, skip the big title + UTC row entirely
                     (useful for pages that render their own header card,
                     like the vessel-detail page).
    """
    # Early background colors to reduce flash
    ui.add_head_html(
        '<style>'
        'body{background:#f0f2f5!important}'
        '.q-drawer{background:#1e2a3a!important}'
        '</style>'
    )
    inject()

    # Determine which nav item is active
    if active_nav is None:
        active_nav = _match_active(title)

    ui.header(fixed=True, bordered=False).style(
        "height:0; min-height:0; padding:0; overflow:hidden; border:none;"
    )

    # Read persisted pin state
    is_pinned = app.storage.user.get("sidebar_pinned", False)

    drawer = ui.left_drawer(
        value=True, fixed=True, bottom_corner=True, bordered=False,
    ).style(
        f"background:{C['sidebar']}; width:180px; padding:0; border-right:none;"
    )
    if is_pinned:
        drawer.props('width=180 mini-width=54')
    else:
        drawer.props('width=180 mini-width=54 mini')

    def on_enter():
        if not app.storage.user.get("sidebar_pinned", False):
            drawer.props(remove='mini', add='overlay')
            drawer.update()

    def on_leave():
        if not app.storage.user.get("sidebar_pinned", False):
            drawer.props(add='mini', remove='overlay')
            drawer.update()

    def toggle_pin():
        new_state = not app.storage.user.get("sidebar_pinned", False)
        app.storage.user["sidebar_pinned"] = new_state
        if new_state:
            drawer.props(remove='mini overlay')
            pin_icon_el.classes(remove="unpinned")
            pin_btn.style("color:rgba(255,255,255,0.85);")
        else:
            drawer.props(add='mini', remove='overlay')
            pin_icon_el.classes(add="unpinned")
            pin_btn.style("color:rgba(255,255,255,0.3);")
        drawer.update()
        pin_btn.update()

    drawer.on("mouseenter", on_enter)
    drawer.on("mouseleave", on_leave)

    with drawer:
        with ui.column().style(
            "height:100%; width:100%; gap:0; "
            "display:flex; flex-direction:column;"
        ):
            # Brand. Just the mark + "MetOcean" wordmark — no
            # subtitle/tagline. The wordmark is hidden in mini
            # mode via .q-mini-drawer-hide so collapsed view
            # shows only the mark.
            with ui.element("div").classes("sidebar-brand").style(
                "display:flex; align-items:center; gap:8px; "
                "padding:14px 8px 12px 12px; width:100%; flex-shrink:0; "
                "border-bottom:1px solid rgba(255,255,255,0.06); "
                "overflow:hidden; white-space:nowrap;"
            ):
                with ui.element("div").classes("sidebar-brand-mark").style(
                    "width:30px; height:30px; border-radius:7px; flex-shrink:0; "
                    "border:1.5px solid rgba(255,255,255,0.2); "
                    "display:flex; align-items:center; justify-content:center;"
                ):
                    ui.icon("explore").style(
                        "font-size:16px; color:rgba(255,255,255,0.6);"
                    )
                with ui.column().classes("q-mini-drawer-hide").style(
                    "gap:0; flex:1; min-width:0;"
                ):
                    ui.label("MetOcean").style(
                        "color:#fff; font-size:13px; font-weight:700; "
                        "letter-spacing:-0.3px; line-height:1.15;"
                    )
                pin_btn = ui.button(
                    icon="push_pin", on_click=toggle_pin,
                ).props("flat round dense size=xs").classes(
                    "q-mini-drawer-hide"
                ).style("flex-shrink:0;")
                pin_icon_el = pin_btn
                if is_pinned:
                    pin_btn.style("color:rgba(255,255,255,0.85);")
                    pin_icon_el.classes("pin-btn-icon")
                else:
                    pin_btn.style("color:rgba(255,255,255,0.3);")
                    pin_icon_el.classes("pin-btn-icon unpinned")

            # Main nav
            with ui.column().classes("sidebar-group").style(
                "padding:6px 0; gap:2px; width:100%;"
            ):
                for label, path, icon in NAV_MAIN:
                    _nav_item(label, path, icon, active=path == active_nav)

            ui.element("div").style("flex:1;")

            # Signed-in user chip (now styled as a nav-item that
            # links to /logout — sits in the bottom nav group).
            _render_user_chip()

            # No divider here anymore — the user chip is itself a
            # nav-item now, so it groups visually with the bottom
            # nav items (Settings / Audit log / Scheduler) without
            # needing a separator.

            # Bottom nav. The base entries come from NAV_BOTTOM in
            # styles.py. Admins also see an "Audit log" entry — gated
            # here in the layout so non-admins never see the link.
            # The page itself also checks is_admin() so deep-linking
            # can't bypass.
            from core.admin import is_admin
            from ui.middleware.auth import current_session as _cs
            _session_for_nav = _cs()
            _is_admin = (
                _session_for_nav is not None
                and is_admin(_session_for_nav)
            )
            bottom_items = list(NAV_BOTTOM)
            if _is_admin:
                bottom_items.append(
                    ("Audit log", "/admin/audit", "history"),
                )
                bottom_items.append(
                    ("Scheduler", "/admin/scheduler", "schedule"),
                )
            with ui.column().classes("sidebar-group").style(
                "padding:6px 0 14px; gap:2px; width:100%;"
            ):
                for label, path, icon in bottom_items:
                    _nav_item(label, path, icon, active=path == active_nav)


    h_pad = "60px" if compact else "100px"
    with ui.column().classes("w-full").style(
        f"width:100%; min-height:100vh; padding:20px {h_pad}; "
        f"background:{C['bg']}; gap:12px;"
    ):
        if show_header:
            with ui.row().classes("w-full items-center justify-between").style(
                "width:100%; padding-bottom:4px;"
            ):
                with ui.row().style("align-items:baseline; gap:0;"):
                    ui.label(title).style(
                        f"font-size:20px; font-weight:700; color:{C['text']}; "
                        "letter-spacing:-0.3px;"
                    )
                    if subtitle:
                        ui.label(f" / {subtitle}").style(
                            f"font-size:13px; color:{C['text_hint']}; margin-left:10px;"
                        )
                utc = datetime.now(timezone.utc).strftime("%Y-%m-%d  %H:%M UTC")
                ui.label(utc).classes("mono tabnum").style(
                    f"font-size:11px; color:{C['text_hint']};"
                )

        yield


def _nav_item(label: str, path: str, icon: str, active: bool = False):
    """Nav link with server-side active state — no JS needed."""
    cls = "nav-item active" if active else "nav-item"
    with ui.element("a").props(f'href="{path}"').classes(cls):
        ui.icon(icon)
        ui.label(label).classes("q-mini-drawer-hide")


def _match_active(title: str) -> str | None:
    """Auto-match page title to nav path."""
    title_lower = title.lower()
    for label, path, _ in NAV_MAIN + NAV_BOTTOM:
        if label.lower() == title_lower:
            return path
    return None


def _render_user_chip() -> None:
    """Render the 'signed in as X / Sign out' element in the sidebar.

    Styled exactly like a nav-item so it has the same hover/active
    treatment as every other sidebar entry — clicking the whole row
    triggers /logout.

    The whole element is wrapped in an <a href="/logout">. In
    collapsed mode (.q-drawer--mini), nav-item CSS shrinks it to a
    44x44 square, so the user just sees a circular avatar (the
    nav-item's "icon" slot). Hovering shows a tooltip with the
    user's name + email and a hint to sign out.

    In expanded mode the avatar sits next to the user's short name
    + a small "Sign out" icon on the right. Hover lights up the row
    the same way it does for Dashboard / Vessels / Wells.

    Renders nothing if there's no active session — middleware ensures
    authed users on every protected page, but this guard keeps the
    helper safe for any future unprotected page that uses page_layout().
    """
    # Local import — avoids a circular dependency at module load.
    from ui.middleware.auth import current_session

    session = current_session()
    if session is None:
        return

    email = session.user_email
    short = email.split("@", 1)[0] if "@" in email else email

    # Lazy import — keeps user_chip's pure helpers available even
    # from contexts where nicegui isn't available (tests, etc.).
    from ui.components.shared.user_chip import (
        display_name_for, initials_for, colour_for,
    )

    # Pre-compute avatar bits so we can render the chip inline in
    # raw HTML — avoids the surrounding <div> that user_chip()
    # produces (which would break the nav-item's flex layout).
    initials = initials_for(email)
    bg = colour_for(email)
    # Prefer Merit's real name (e.g. "María Pérez") for the
    # tooltip; fall back to the email-derived name for sessions
    # that predate the merit-name capture.
    display = session.merit_name or display_name_for(email)

    # The chip lives in two layered click zones:
    #   * Outer row: opens the profile modal. Rendered as a
    #     button-styled <div> with the .nav-item class so it
    #     inherits the same hover / padding / radius / mini-
    #     sizing as the real nav links above it.
    #   * Trailing <a href="/logout">: visible in expanded mode
    #     only (hidden via q-mini-drawer-hide). Wrapped in
    #     event.stopPropagation so clicking the logout icon
    #     doesn't ALSO open the profile modal underneath.
    #
    # In mini mode the trailing logout vanishes, the row shrinks
    # to 44x44, and the user sees just the circular avatar.
    # Clicking the avatar in mini mode still opens the profile
    # modal (tooltip explains it).
    from ui.components.shared.profile_dialog import open_profile_dialog

    row = ui.element("div").classes("nav-item nav-item-user").style(
        "cursor:pointer;"
    )
    row.on("click", lambda _: open_profile_dialog())
    with row:
        # Avatar — sits where the q-icon normally sits. The
        # .nav-item-avatar class gives a 24x24 circle with white
        # text + the inline background color (deterministic from
        # the user's email, same algorithm as everywhere else the
        # user_chip is rendered).
        ui.html(
            f'<div class="nav-item-avatar" '
            f'style="background:{bg};">'
            f'{initials}</div>'
        )
        # Email label — hidden in mini mode via Quasar's
        # .q-mini-drawer-hide. Sits inline like the Dashboard /
        # Vessels label does.
        ui.label(short).classes("q-mini-drawer-hide")

        # Trailing logout icon. Only visible in expanded mode
        # (Quasar's q-mini-drawer-hide collapses it in mini).
        # It's a real <a href="/logout"> so it works without JS
        # and is reachable via keyboard nav. event.stopPropagation
        # on the click prevents the surrounding row's profile-
        # modal click from ALSO firing -- otherwise clicking the
        # logout icon would briefly flash the profile modal as it
        # navigates away.
        with ui.element("a").props(
            'href="/logout" @click.stop'
        ).classes(
            "q-mini-drawer-hide nav-item-user-trailing"
        ):
            ui.icon("logout")
            # Quasar tooltip on the icon clarifies "Sign out"
            # without depending on the larger row tooltip.
            ui.tooltip("Sign out").style(
                "background:#1e2a3a; color:#fff; font-size:11px;"
            )

        # Outer-row tooltip (the avatar + email area). Lets the
        # user see WHO is signed in + that clicking opens their
        # profile. Different verb from the trailing-icon tooltip
        # so users learn the two affordances are distinct.
        ui.tooltip(
            f"Open profile · {display} ({email})"
        ).style(
            "background:#1e2a3a; color:#fff; font-size:11px;"
        )