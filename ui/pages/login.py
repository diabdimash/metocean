"""
ui/pages/login.py
-----------------
Merit-credential login page and logout route.

Pure NiceGUI -- no FastAPI hybrid needed because we use
app.storage.user for sessions, which doesn't require manual
cookie handling.

Visual design:
    Same chrome the rest of the app uses:
      * #f0f2f5 page background (same as /, /wells, /vessels)
      * Single white card centered in the viewport (same
        treatment as the dashboard cards)
      * Navy brand mark (sidebar color) + blue primary button
        (the app's primary color)
      * 380px card width, 36px padding, 12px border radius --
        matches the "card" component used on the dashboard
        and the vessel-detail header card

    Background: an AIS-style radar tracking visualization
    behind the card. Concentric range rings + dot grid + a
    slowly rotating sweep cone, with six "vessel" dots
    drifting slowly and pulsing with ping animations like
    real AIS contacts on a tracking display. This is on-brand
    (the product IS an AIS-driven decision-support tool) and
    feels alive without competing with the form.

    On mobile (<700px): the radar layer is hidden and the
    card sits on the plain #f0f2f5 background -- the
    animation reads as decoration that's nice-to-have rather
    than load-bearing.

    Animation is pure SVG + CSS @keyframes. No JS, no Lottie,
    no external assets. Respects prefers-reduced-motion.

Flow (unchanged from v1/v2):
    1. User visits /login, optionally ?next=<url>
    2. Enters Merit email + password
    3. Click Sign in -> on_submit()
    4. Call services.merit.login(email, password) -- may raise
    5. On success: set_session(), audit record("login"), navigate to next
    6. On failure: show the appropriate error, audit record failed login

Security notes:
    * Password lives in memory only during merit_login() --
      never stored, never logged.
    * ?next= is validated so it can't redirect off-site.
    * Audit records both successful and failed logins,
      including the attempted email (so "someone tried brute-
      forcing alice" is visible).
"""

import logging
import urllib.parse

from nicegui import ui

from database import get_connection
from repositories.audit_repo import record as audit_record
from services.merit import (
    MeritAuthError,
    MeritBadResponse,
    MeritUnavailable,
    login as merit_login,
)
from ui.middleware.auth import clear_session, current_session, set_session

logger = logging.getLogger(__name__)


def register(app_):
    """Register /login and /logout."""

    @ui.page("/login")
    async def login_page(next: str = ""):
        # Already signed-in users get a brief "going back to X"
        # then auto-navigate. Same chrome as the form so the
        # transition feels consistent.
        if current_session() is not None:
            target = next if _is_safe_next(next) else "/"
            _inject_styles()
            _render_shell(
                body_renderer=lambda: _render_redirect_state(
                    title="Already signed in",
                    subtitle=(
                        f"Going back to "
                        f'<code class="login-code">'
                        f"{_html_escape(target)}</code>…"
                    ),
                ),
            )
            ui.timer(0.1, lambda: ui.navigate.to(target), once=True)
            return

        _inject_styles()
        _render_shell(body_renderer=lambda: _render_form(next_url=next))

    @ui.page("/logout")
    async def logout_page():
        session = current_session()
        email = session.user_email if session else "<unknown>"

        clear_session()

        try:
            audit_record(
                "logout",
                user_email=email,
                target_type=None,
                target_id=None,
            )
        except Exception:
            logger.exception("logout audit failed (non-fatal)")

        _inject_styles()
        _render_shell(
            body_renderer=lambda: _render_redirect_state(
                title="Signed out",
                subtitle="Redirecting you back to sign in…",
            ),
        )
        ui.timer(0.1, lambda: ui.navigate.to("/login"), once=True)


# ──────────────────────────────────────────────────────────────────
# Shell -- radar background + centered card
# ──────────────────────────────────────────────────────────────────
#
# The shell is responsible for the visual chrome:
#   - Full-viewport coverage via position:fixed + inset:0
#     (so the parent column layout can't shift the card)
#   - The animated radar SVG layer behind the card
#   - The card itself, with its body delegated to a callback
#
# Splitting the body off as a callback lets us reuse the shell
# for the form, "already signed in", and "signed out" states
# without duplicating the heavy radar SVG markup three times.

def _render_shell(*, body_renderer) -> None:
    """Render the page shell. body_renderer is called inside the
    card to populate it."""
    fleet_size, live_count = _read_fleet_counts()

    with ui.element("div").classes("login-wrap"):
        # Radar layer -- behind everything else.
        ui.html(_RADAR_SVG)

        # Card layer -- foreground.
        with ui.element("div").classes("login-card-wrap"):
            with ui.element("div").classes("login-card"):
                body_renderer()
                # Footer chip with live tracking metaphor. Only
                # rendered for the sign-in form; the redirect
                # states get their own spinner instead.
                # body_renderer wrote the form content above;
                # we tack the chip on the card so it appears
                # for the sign-in state regardless of where the
                # form layout might evolve.
                if body_renderer.__name__ == "_form_body":
                    _render_status_chip(fleet_size, live_count)


def _read_fleet_counts() -> tuple[int, int]:
    """Pull the active vessel + live-monitoring counts for the
    footer chip. Best-effort: returns (0, 0) if anything goes
    wrong so the login page never errors out on a metadata read.

    Why not use the existing vessel_repo helpers? They have more
    plumbing than we need here, and we want the login route to
    have zero risk of failing on a DB hiccup. Two cheap SELECT
    COUNT(*) calls are exactly enough.
    """
    try:
        with get_connection() as c:
            n_all = c.execute(
                "SELECT COUNT(*) FROM vessels WHERE active=1"
            ).fetchone()[0]
            n_live = c.execute(
                "SELECT COUNT(*) FROM vessels "
                "WHERE active=1 AND live_monitoring=1"
            ).fetchone()[0]
            return int(n_all), int(n_live)
    except Exception:
        logger.exception("login fleet count read failed (non-fatal)")
        return 0, 0


def _render_status_chip(fleet_size: int, live_count: int) -> None:
    """Subtle "Fleet tracking · N vessels live" chip at the
    bottom of the card. Reinforces the radar metaphor with a
    real number from the DB so it isn't just decoration."""
    if fleet_size <= 0:
        # First-run / empty DB -- the chip would lie. Skip it.
        return
    if live_count > 0:
        dot_color = "#059669"
        label = f"Fleet tracking · {live_count} of {fleet_size} live"
    else:
        dot_color = "#9ca3af"
        label = f"Fleet tracking · {fleet_size} vessels"
    ui.html(
        '<div class="login-chip">'
        f'<span class="login-chip-dot" '
        f'style="background:{dot_color};'
        f'box-shadow:0 0 0 3px {dot_color}30;"></span>'
        f'<span>{label}</span>'
        '</div>'
    )


# ──────────────────────────────────────────────────────────────────
# Form
# ──────────────────────────────────────────────────────────────────

def _render_form(next_url: str) -> None:
    """Inner body of the sign-in card. Keeps the function name
    `_form_body` (assigned below) so the shell can detect the
    sign-in state and add the footer chip."""

    def _form_body():
        # Brand cluster -- same gradient-square pattern as the
        # sidebar (but in the navy color so it reads as the same
        # mark wherever it appears in the product).
        ui.html(
            '<div class="login-brand">'
            '<div class="login-brand-mark">M</div>'
            '<div class="login-brand-word">MetOcean</div>'
            '</div>'
        )
        ui.html('<div class="login-title">Sign in</div>')
        ui.html('<div class="login-sub">Use your Merit credentials</div>')

        err_slot = ui.html("").style("min-height:0")

        # Top-anchored labels (not Quasar's floating-label inside the
        # input). Each field is wrapped in a div that holds a static
        # <label> + the ui.input below it. The input itself uses
        # `outlined dense` without the `label=` kwarg, so Quasar
        # doesn't draw its own floating label.
        with ui.element("div").classes("login-field"):
            ui.html('<label class="login-label">Email</label>')
            email_input = (
                ui.input(placeholder="you@example.com")
                .props("outlined dense autocomplete=username autofocus")
                .classes("w-full login-field-input")
            )
        with ui.element("div").classes("login-field"):
            ui.html('<label class="login-label">Password</label>')
            password_input = (
                ui.input(
                    password=True,
                    password_toggle_button=True,
                )
                .props("outlined dense autocomplete=current-password")
                .classes("w-full login-field-input")
            )

        # color=dark gives the q-btn Quasar's dark color class (navy)
        # so the inline color from Quasar's `unelevated` doesn't beat
        # our CSS. The CSS below still overrides to our exact navy
        # value for consistency with the brand mark.
        submit_btn = (
            ui.button("Sign in")
            .props("unelevated no-caps color=dark")
            .classes("w-full login-submit")
        )

        async def on_submit():
            email = (email_input.value or "").strip()
            password = password_input.value or ""

            err_slot.set_content("")
            if not email or not password:
                _show_error(
                    err_slot,
                    "Please enter both email and password.",
                )
                return

            submit_btn.props("loading")
            success = False
            error_reason = "unknown"
            try:
                try:
                    cookies = merit_login(email, password)
                except MeritAuthError:
                    error_reason = "invalid"
                    _show_error(err_slot, "Invalid email or password.")
                    return
                except MeritUnavailable:
                    error_reason = "unavailable"
                    _show_error(
                        err_slot,
                        "Merit is currently unreachable. "
                        "Please try again in a moment.",
                    )
                    return
                except MeritBadResponse:
                    error_reason = "bad_response"
                    logger.exception(
                        "Merit login returned unexpected shape"
                    )
                    _show_error(
                        err_slot,
                        "Login is temporarily not working. "
                        "Please contact support.",
                    )
                    return
                except Exception:
                    error_reason = "server"
                    logger.exception(
                        "Unexpected error during Merit login"
                    )
                    _show_error(
                        err_slot,
                        "Something went wrong. Please try again.",
                    )
                    return
                finally:
                    password = None  # noqa: F841

                # Fetch permissions before installing the session.
                # Permission fetch is best-effort: if it fails, we
                # log it and proceed with an empty role set + no
                # display name. The user can still use the app,
                # they just won't see admin surfaces and the
                # profile modal will fall back to deriving a
                # display name from the email. (Blocking login on
                # a permission API hiccup would be hostile to
                # non-admin users.)
                role_ids: frozenset[int] = frozenset()
                merit_name: str | None = None
                try:
                    from services.merit import MeritClient
                    client = MeritClient(cookies)
                    # /hasPermission is "what can this user do on
                    # page X?" -- we just pick a stable page; the
                    # response includes the full role set + identity
                    # regardless. See client.get_permissions for the
                    # payload details.
                    perms = client.get_permissions()
                    role_ids = perms.role_ids
                    merit_name = perms.merit_name
                except Exception:
                    logger.exception(
                        "Failed to fetch permissions for %s "
                        "(non-fatal -- proceeding without roles)",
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
                    logger.exception("Failed to store session")
                    _show_error(
                        err_slot,
                        "Could not start your session. Please try again.",
                    )
                    return

                success = True
                target = next_url if _is_safe_next(next_url) else "/"
                ui.navigate.to(target)
            finally:
                submit_btn.props(remove="loading")
                try:
                    audit_record(
                        "login",
                        user_email=email if email else "<unknown>",
                        success=success,
                        error_message=None if success else error_reason,
                    )
                except Exception:
                    logger.exception("login audit failed (non-fatal)")

        submit_btn.on("click", on_submit)
        password_input.on("keydown.enter", on_submit)
        email_input.on("keydown.enter", on_submit)

    # Important: the shell looks at body_renderer.__name__ to
    # know whether to render the status chip below the form.
    # Don't rename this function without updating the shell too.
    _form_body.__name__ = "_form_body"
    return _form_body()


def _render_redirect_state(*, title: str, subtitle: str) -> None:
    """Body content for the "Already signed in" and "Signed out"
    intermediate states."""
    ui.html(
        '<div class="login-brand">'
        '<div class="login-brand-mark">M</div>'
        '<div class="login-brand-word">MetOcean</div>'
        '</div>'
    )
    ui.html(f'<div class="login-title">{_html_escape(title)}</div>')
    # subtitle is HTML-trusted in this helper since callers
    # control it (callers pass static strings or strings already
    # escaped via _html_escape).
    ui.html(f'<div class="login-sub">{subtitle}</div>')
    ui.html(
        '<div class="login-spinner-wrap">'
        '<div class="login-spinner"></div>'
        '</div>'
    )


def _show_error(err_slot, message: str) -> None:
    err_slot.set_content(
        f'<div class="login-err">'
        f'<div>{_html_escape(message)}</div>'
        f'</div>'
    )


# ──────────────────────────────────────────────────────────────────
# The animated radar background
# ──────────────────────────────────────────────────────────────────
#
# Compound SVG layer rendered behind the card:
#   * Faint dot-grid background (gives a tactical-map feel)
#   * Three concentric range rings centered in the viewport
#   * A rotating sweep cone (8s/rotation) that radiates from
#     the center -- the classic AIS / radar gesture
#   * Six "vessel" dots placed asymmetrically around the rings,
#     each with a ping animation (expanding ring fade-out) and
#     a slow drift loop so the picture feels alive
#
# Colors picked from the app palette so the radar is on-brand
# rather than generic:
#   #2563eb -- app primary (blue dots)
#   #059669 -- success (green dots)
#   #d97706 -- warning (amber dots)
#   #1e2a3a -- sidebar (grid + rings)
#
# Pure SVG + CSS @keyframes. No JS, no external libs.
#
# The SVG uses preserveAspectRatio="xMidYMid slice" so it covers
# the viewport on any aspect ratio without letterboxing -- the
# edges get clipped on very wide or very tall screens, which is
# fine because the visual interest is centered.

_RADAR_SVG = """
<svg class="login-radar" viewBox="0 0 1200 800"
     preserveAspectRatio="xMidYMid slice"
     xmlns="http://www.w3.org/2000/svg" aria-hidden="true">

  <defs>
    <!-- Dot-grid tile. 40x40 keeps the grid subtle without
         looking like graph paper. opacity:0.08 = visible only
         on close inspection. -->
    <pattern id="loginDotGrid" width="40" height="40"
             patternUnits="userSpaceOnUse">
      <circle cx="20" cy="20" r="1" fill="#1e2a3a" opacity="0.10"/>
    </pattern>

    <!-- Radar sweep gradient: leading edge bright, fading to
         transparent at the trailing edge. Anchors at the
         rotation center (50%, 50%) so it appears to fan out
         from the screen center. -->
    <radialGradient id="loginSweepGrad" cx="0" cy="0" r="1"
                    gradientUnits="objectBoundingBox">
      <stop offset="0%"   stop-color="#2563eb" stop-opacity="0.22"/>
      <stop offset="70%"  stop-color="#2563eb" stop-opacity="0.05"/>
      <stop offset="100%" stop-color="#2563eb" stop-opacity="0"/>
    </radialGradient>
  </defs>

  <!-- Grid background covering the whole viewbox -->
  <rect width="1200" height="800" fill="url(#loginDotGrid)"/>

  <!-- Three concentric range rings centered. The biggest is
       larger than the viewport so it bleeds off the edges --
       wraps the eye toward the center where the card sits. -->
  <g class="login-rings">
    <circle cx="600" cy="400" r="420" fill="none"
            stroke="#1e2a3a" stroke-width="0.7" opacity="0.10"/>
    <circle cx="600" cy="400" r="290" fill="none"
            stroke="#1e2a3a" stroke-width="0.7" opacity="0.10"/>
    <circle cx="600" cy="400" r="160" fill="none"
            stroke="#1e2a3a" stroke-width="0.7" opacity="0.10"/>
  </g>

  <!-- Sweep cone. transform-origin = circle center via the
       containing g's CSS. The path is a 90-degree wedge from
       the center to the largest ring's radius (420). -->
  <g class="login-sweep">
    <path d="M 600,400 L 1020,400 A 420,420 0 0,1 897,697 Z"
          fill="url(#loginSweepGrad)"/>
  </g>

  <!-- Vessel contacts. Each one is a tiny solid dot inside a
       group whose CSS animation drifts the WHOLE group around
       a small loop -- so the dot position changes over time,
       like an AIS-tracked vessel moving slowly.
       Inside each group: a solid dot + an outlined "ping" dot
       that expands + fades on its own animation timing for
       the AIS-pulse effect.
       Colors: primary blue, success green, warning amber --
       same palette the dashboard uses for fleet status. -->
  <g class="login-vessel login-v1">
    <circle r="4" fill="#2563eb"/>
    <circle r="4" fill="#2563eb" class="login-ping"/>
  </g>
  <g class="login-vessel login-v2">
    <circle r="4" fill="#059669"/>
    <circle r="4" fill="#059669" class="login-ping"/>
  </g>
  <g class="login-vessel login-v3">
    <circle r="4" fill="#d97706"/>
    <circle r="4" fill="#d97706" class="login-ping"/>
  </g>
  <g class="login-vessel login-v4">
    <circle r="4" fill="#2563eb"/>
    <circle r="4" fill="#2563eb" class="login-ping"/>
  </g>
  <g class="login-vessel login-v5">
    <circle r="4" fill="#2563eb"/>
    <circle r="4" fill="#2563eb" class="login-ping"/>
  </g>
  <g class="login-vessel login-v6">
    <circle r="4" fill="#059669"/>
    <circle r="4" fill="#059669" class="login-ping"/>
  </g>
</svg>
"""


# ──────────────────────────────────────────────────────────────────
# Styles
# ──────────────────────────────────────────────────────────────────
#
# Color palette matches ui/styles.py:
#   sidebar:       #1e2a3a (brand mark)
#   primary:       #2563eb (submit button + blue dots)
#   primary_dk:    #1d4ed8 (submit hover)
#   text:          #1a1a2e
#   text_muted:    #6b7280
#   border:        #e3e6ea
#   bg:            #f0f2f5 (page background)
#
# Animations:
#   .login-sweep         8s linear infinite  (radar rotation)
#   .login-vN            38-60s linear infinite (slow vessel drift)
#   .login-ping          2.4s ease-out infinite (AIS contact pulse)
#   .login-spinner       0.8s linear infinite (redirect spinner)

_LOGIN_STYLE = """
<style>
  body { background: #f0f2f5 !important; margin: 0; }
  .nicegui-content { padding: 0 !important; min-height: 100vh !important; }
  .q-page { padding: 0 !important; }

  /* Full-viewport wrap. position:fixed escapes any parent flex
     layout that would pin the form to the left edge. */
  .login-wrap {
    position: fixed;
    inset: 0;
    background: #f0f2f5;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI",
                 system-ui, sans-serif;
  }

  /* Radar SVG fills the wrap, behind the card. */
  .login-radar {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    z-index: 1;
    pointer-events: none;
  }

  /* Sweep rotation. transform-origin at the radar's center
     (600,400) in viewBox units. */
  .login-sweep {
    transform-origin: 600px 400px;
    animation: login-sweep-rot 8s linear infinite;
  }
  @keyframes login-sweep-rot {
    100% { transform: rotate(360deg); }
  }

  /* Ping rings: each vessel's outlined circle expands 5x and
     fades out. The CSS transform-origin defaults to the circle
     center because we set it on the circle itself. */
  .login-ping {
    transform-origin: center;
    transform-box: fill-box;
    animation: login-ping 2.4s ease-out infinite;
  }
  @keyframes login-ping {
    0%   { transform: scale(1);    opacity: 0.55; }
    100% { transform: scale(5);    opacity: 0; }
  }

  /* Vessel drift loops. Each vessel has its own keyframe set
     because each is at a different x/y origin -- can't share
     keyframes across positions. Durations are intentionally
     irregular so vessels don't tick in sync. */
  .login-v1 { animation: login-drift-1 38s ease-in-out infinite; }
  .login-v2 { animation: login-drift-2 52s ease-in-out infinite; }
  .login-v3 { animation: login-drift-3 44s ease-in-out infinite; }
  .login-v4 { animation: login-drift-4 60s ease-in-out infinite; }
  .login-v5 { animation: login-drift-5 48s ease-in-out infinite; }
  .login-v6 { animation: login-drift-6 56s ease-in-out infinite; }

  /* Drift keyframes: each vessel loops around its anchor point
     through a small detour (typically 40-80px) so the motion
     reads as "barely moving" rather than as a moving target. */
  @keyframes login-drift-1 {
    0%, 100% { transform: translate(180px, 250px); }
    50%      { transform: translate(260px, 220px); }
  }
  @keyframes login-drift-2 {
    0%, 100% { transform: translate(960px, 280px); }
    50%      { transform: translate(900px, 320px); }
  }
  @keyframes login-drift-3 {
    0%, 100% { transform: translate(240px, 580px); }
    50%      { transform: translate(330px, 610px); }
  }
  @keyframes login-drift-4 {
    0%, 100% { transform: translate(900px, 600px); }
    50%      { transform: translate(840px, 560px); }
  }
  @keyframes login-drift-5 {
    0%, 100% { transform: translate(220px, 130px); }
    50%      { transform: translate(280px, 160px); }
  }
  @keyframes login-drift-6 {
    0%, 100% { transform: translate(1040px, 500px); }
    50%      { transform: translate(980px, 540px); }
  }

  /* Ping animation phase offsets so the six contacts don't
     blink in unison. */
  .login-v2 .login-ping { animation-delay: 0.4s; }
  .login-v3 .login-ping { animation-delay: 0.8s; }
  .login-v4 .login-ping { animation-delay: 1.2s; }
  .login-v5 .login-ping { animation-delay: 1.6s; }
  .login-v6 .login-ping { animation-delay: 2.0s; }

  /* Card wrap centers the card in the viewport via flexbox.
     Sits above the radar (z-index:2) so the card is always
     legible against the animation. */
  .login-card-wrap {
    position: relative;
    z-index: 2;
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px;
    box-sizing: border-box;
  }

  /* The card. Sized + styled to match the dashboard's card()
     component: 12px radius, soft border, subtle shadow. The
     shadow is bumped up vs. dashboard cards because here the
     card has to read as foreground against an animated layer
     -- a deeper shadow makes the separation legible. */
  .login-card {
    background: #ffffff;
    border: 1px solid #e3e6ea;
    border-radius: 12px;
    padding: 32px 36px;
    width: 380px;
    max-width: 100%;
    box-shadow: 0 4px 24px rgba(15, 23, 42, 0.06);
    box-sizing: border-box;
  }

  /* Brand cluster -- navy square with the "M" mark + wordmark.
     Echoes the brand presence used in the sidebar header. */
  .login-brand {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 20px;
  }
  .login-brand-mark {
    width: 36px;
    height: 36px;
    border-radius: 8px;
    background: #1e2a3a;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #ffffff;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.5px;
  }
  .login-brand-word {
    font-size: 17px;
    font-weight: 600;
    color: #1a1a2e;
    letter-spacing: -0.3px;
  }

  .login-title {
    font-size: 18px;
    font-weight: 700;
    color: #1a1a2e;
    margin-bottom: 4px;
    letter-spacing: -0.2px;
  }
  .login-sub {
    font-size: 13px;
    color: #6b7280;
    margin-bottom: 20px;
    line-height: 1.5;
  }
  .login-code {
    font-family: "SF Mono", Monaco, Consolas, monospace;
    font-size: 11px;
    background: #f1f5f9;
    padding: 1px 6px;
    border-radius: 4px;
    color: #334155;
  }

  /* Error banner -- attention-grabbing but not jarring. The
     ! badge prefix is a CSS pseudo-element so we don't need a
     real DOM node for it. */
  .login-err {
    background: #fef2f2;
    border: 1px solid #fecaca;
    color: #b91c1c;
    padding: 10px 12px;
    border-radius: 8px;
    font-size: 13px;
    margin-bottom: 14px;
    display: flex;
    align-items: flex-start;
    gap: 8px;
    line-height: 1.4;
  }
  .login-err::before {
    content: "!";
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 18px;
    height: 18px;
    border-radius: 9px;
    background: #b91c1c;
    color: #fff;
    font-weight: 700;
    font-size: 12px;
    flex-shrink: 0;
  }

  /* Top-anchored label above each input. Replaces Quasar's
     default floating-label-inside-the-input pattern, which felt
     cramped against the surrounding card padding and visually
     drifted as the user focused/blurred. */
  .login-field {
    margin-bottom: 12px;
  }
  .login-label {
    display: block;
    font-size: 11px;
    font-weight: 600;
    color: #6b7280;
    margin-bottom: 4px;
    letter-spacing: 0.2px;
  }

  /* Quasar input overrides. Defaults to a dense look that
     feels cramped against the generous card padding; bump the
     height + border-radius to match the dashboard's input
     treatment. The .login-field-input class scopes these so
     they only apply to inputs INSIDE the login card -- not
     other Quasar inputs elsewhere in the app. */
  .login-card .login-field-input .q-field__control {
    height: 40px;
    border-radius: 6px;
  }
  /* Hide Quasar's bottom-padding slot (where validation hints
     would go) so each field row stays a tight 40px-input +
     12px-margin rather than the default ~60px row. */
  .login-card .login-field-input .q-field__bottom {
    display: none;
  }
  .login-card .login-field-input {
    margin: 0;
  }

  /* Submit button: navy bg + white text, matching the
     dashboard's primary CTA pattern. Subtle hover lift for
     feedback.

     IMPORTANT: Quasar's `unelevated color=dark` prop applies
     a background-color via Quasar's own color class
     (`.bg-dark`) with high specificity. Our CSS rule needs
     !important to win that fight; without it the button
     would render with Quasar's primary blue from any inherited
     theme class. (This is the same reason most Quasar custom-
     button styling examples use !important.) */
  .login-card .login-submit {
    height: 40px;
    border-radius: 6px;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.2px;
    margin-top: 6px;
    background: #1e2a3a !important;
    color: #fff !important;
    text-transform: none !important;
    transition: background 120ms;
  }
  .login-card .login-submit:hover {
    background: #2563eb !important;
  }

  /* Status chip below the form: faint divider + live dot +
     "Fleet tracking · N live" label. The dot's box-shadow is
     a halo using the dot's own color (set inline so the chip
     can use whichever color the helper picked). */
  .login-chip {
    margin-top: 18px;
    padding-top: 14px;
    border-top: 1px solid #e3e6ea;
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
    color: #9ca3af;
  }
  .login-chip-dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    border-radius: 50%;
    animation: login-chip-pulse 2s ease-in-out infinite;
  }
  @keyframes login-chip-pulse {
    0%, 100% { opacity: 1; }
    50%      { opacity: 0.6; }
  }

  /* Spinner for the "Already signed in" / "Signed out"
     intermediate states. CSS-only -- no Quasar dependency. */
  .login-spinner-wrap {
    display: flex;
    justify-content: center;
    margin-top: 18px;
  }
  .login-spinner {
    width: 26px;
    height: 26px;
    border: 2.5px solid #e2e8f0;
    border-top-color: #2563eb;
    border-radius: 50%;
    animation: login-spinner-rotate 0.8s linear infinite;
  }
  @keyframes login-spinner-rotate {
    100% { transform: rotate(360deg); }
  }

  /* Mobile: hide the radar layer (it adds visual noise that
     competes with a one-column form on a small screen). The
     card sits on the plain #f0f2f5 background instead. */
  @media (max-width: 700px) {
    .login-radar { display: none; }
    .login-card {
      padding: 28px 24px;
    }
  }

  /* Respect prefers-reduced-motion. The card still renders;
     just no movement. */
  @media (prefers-reduced-motion: reduce) {
    .login-sweep,
    .login-ping,
    .login-v1,
    .login-v2,
    .login-v3,
    .login-v4,
    .login-v5,
    .login-v6,
    .login-spinner,
    .login-chip-dot {
      animation: none !important;
    }
  }
</style>
"""


def _inject_styles():
    """Inject the login stylesheet. Intentionally NOT calling
    ui.styles.inject() -- that loads the full app chrome
    (sidebar overrides, etc.) which doesn't apply to the login
    page."""
    ui.add_head_html(_LOGIN_STYLE)


# ──────────────────────────────────────────────────────────────────
# ?next= handling (open-redirect defense)
# ──────────────────────────────────────────────────────────────────

def _is_safe_next(url: str) -> bool:
    """Only allow same-origin redirects. Refuses anything with a
    scheme/netloc, and anything not starting with / (but not //)."""
    if not url or not isinstance(url, str):
        return False
    if not url.startswith("/"):
        return False
    if url.startswith("//"):  # protocol-relative
        return False
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme or parsed.netloc:
        return False
    return True


def _html_escape(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )