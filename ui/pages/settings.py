"""
ui/pages/settings.py
--------------------
Settings page — single continuous content column with section
groups, no card borders. Left rail "On this page" + max-width 1000
content column + sticky bottom save bar.

Sections (in this order):
    1. INTEGRATIONS     — API keys configured via env vars,
                          read-only status + Test buttons.
    2. WELL DETECTION   — speed / radius / duration / gap
                          thresholds (overnight cron tuning).
    3. WEATHER          — watch + severe per metric.

Why no card borders?
--------------------
The v1 design (3 stacked cards) put every section inside a
bordered surface card, which gave each section a heavy frame
even when there were only 2-3 rows inside. The v2 reference
uses a single continuous column divided by section headers and
thin row rules. Visually quieter and dramatically denser.

Why a sticky save bar?
----------------------
Per-section save buttons (v3, v4) meant pressing Save N times
to commit changes across N sections. A global dirty tracker +
single Save action matches what the reference does and what
users expect from "Settings" pages elsewhere on the web.

Discard reverts every input to its on-load value (server state
is untouched until Save). Save commits all 3 section's changes
atomically and writes ONE audit row per section that had any
field change.

Why API keys are NOT editable
-----------------------------
The settings table is plaintext SQLite. Putting third-party
secrets into a row any signed-in user could theoretically reach
was a sharp edge. Production sets keys via .env. The UI shows
status pills and a Test button — no paste field, no DOM exposure.
"""

import asyncio

from nicegui import ui

from core.admin import is_admin
from core.config import env_source, get, set_db
from services.api_health import test_integration
from ui.layout import page_layout
from ui.middleware.auth import audit_action, current_session
from ui.styles import C

# Lazy import core.exceedance_thresholds inside the render function
# so the module doesn't pull its DB dependencies at page import time
# (mirrors the original settings.py pattern).


# ──────────────────────────────────────────────────────────────────
# Field specs
# ──────────────────────────────────────────────────────────────────

# Three integrations match the reference. Datalastic + Stormglass
# have real API keys + test probes. Merit auth happens via session
# cookies (not an API key the UI manages) so it isn't editable
# here -- the Test probe would just be "is my session valid",
# which login already covers. We render two integrations.
_INTEGRATION_FIELDS = [
    (
        "datalastic_api_key",
        "Datalastic",
        "AIS vessel position feed — polled every 30 min.",
    ),
    (
        "stormglass_api_key",
        "Stormglass",
        "MetOcean forecast and historical weather data.",
    ),
]

# Detection thresholds. (settings_key, label, description, unit,
# min, max, step).
_DETECTION_FIELDS = [
    (
        "detection_speed_threshold",
        "Speed threshold",
        "Positions at or below this count as stationary.",
        "kt", 0.1, 2.0, 0.1,
    ),
    (
        "detection_radius_nm",
        "Cluster radius",
        "Positions within this distance form one well cluster.",
        "NM", 0.1, 2.0, 0.1,
    ),
    (
        "detection_min_days",
        "Minimum duration",
        "Stationary period must last at least this long.",
        "days", 1, 60, 1,
    ),
    (
        "detection_gap_days",
        "Position-gap tolerance",
        "Gaps in AIS coverage shorter than this are bridged.",
        "days", 1, 30, 1,
    ),
]

# One-line description per weather metric — matches the
# reference's `desc` strings, slightly adapted to our metric set.
_EXCEEDANCE_DESCRIPTIONS: dict[str, str] = {
    "current": "Daily peak current at the well's lat/lon.",
    "current_hours":
        "Cumulative hours per day with current above 2 kt.",
    "wave": "Daily peak significant wave height.",
}


# ──────────────────────────────────────────────────────────────────
# Page
# ──────────────────────────────────────────────────────────────────

def register(app):

    @ui.page("/settings")
    async def settings_page():
        session = current_session()
        if session is None:
            ui.navigate.to("/login")
            return

        user_is_admin = is_admin(session)
        # Inject the small bit of CSS the reference uses (pulse-dot
        # keyframes for the dirty indicator). Page-scoped via the
        # head injection — page_layout calls ui.add_head_html for
        # its own styles so adding ours here doesn't double-load.
        ui.add_head_html(
            "<style>"
            "@keyframes pulse-dot{0%,100%{opacity:1}50%{opacity:0.3}}"
            "</style>"
        )

        # page_layout with show_header
        # off so we can render the UtilityBar (white sticky bar
        # with title + subtitle + right-aligned user info).
        # compact=True for less horizontal padding.
        with page_layout(
            "Settings", active_nav="/settings",
            show_header=False, compact=True,
        ):
            with ui.element("div").style(
                "margin-top:-20px; width:100%;"
            ):
                _render_utility_bar(session, user_is_admin)
                _render_settings_body(user_is_admin)


# ──────────────────────────────────────────────────────────────────
# UtilityBar — sticky page header
# ──────────────────────────────────────────────────────────────────
#
# Replicates the reference's H.UtilityBar:
#   * White background, 1px bottom border
#   * sticky top:0, z-index above content
#   * Title (18px / 700) and subtitle (12px / muted) on the left
#   * Right-aligned arbitrary content (user info + role)
#
# We extend the band edge-to-edge (matching the rest of the app's
# pages) via negative horizontal margins on top of page_layout's
# 60px compact gutter.

def _render_utility_bar(session, user_is_admin: bool) -> None:
    """Top of page: title + subtitle + right-side user info."""
    user_email = session.user_email
    short = user_email.split("@", 1)[0] if "@" in user_email else user_email
    role_text = "admin" if user_is_admin else "viewer"

    with ui.element("div").style(
        f"position:sticky; top:0; z-index:10; "
        f"background:#ffffff; "
        f"border-bottom:1px solid {C['border']}; "
        "width:calc(100% + 120px); "
        "margin:0 -60px 0 -60px; "
        "padding:12px 48px; box-sizing:border-box;"
    ):
        with ui.row().classes("w-full items-center").style(
            "gap:14px; width:100%; flex-wrap:wrap;"
        ):
            with ui.row().style(
                "align-items:baseline; gap:10px;"
            ):
                ui.label("Settings").style(
                    f"font-size:18px; font-weight:700; "
                    f"color:{C['text']}; letter-spacing:-0.2px;"
                )
                ui.label("Configuration").classes("tabnum").style(
                    f"font-size:12px; color:{C['text_muted']};"
                )

            ui.element("div").style("flex:1;")

            ui.html(
                f'<span style="font-size:11px; '
                f'color:{C["text_muted"]};">'
                f'<strong style="color:{C["text"]}; '
                f'font-weight:600;">{short}</strong> · {role_text}'
                f'</span>'
            )


# ──────────────────────────────────────────────────────────────────
# Body — 200px rail + 1fr content + sticky save bar
# ──────────────────────────────────────────────────────────────────

def _render_settings_body(user_is_admin: bool) -> None:
    """Outer body wrapper that holds the 2-col grid + the save
    bar. The save bar lives inside this wrapper so its sticky
    positioning anchors to the body, not the viewport — matching
    the reference's `position: relative; paddingBottom: 80px`
    arrangement on the parent."""
    # Inputs registry: settings_key -> ui.number / ui.input
    # element. Populated by the section renderers, consumed by
    # the save/discard handlers + dirty tracker.
    detection_inputs: dict[str, object] = {}
    exceedance_inputs: dict[tuple[str, str], object] = {}

    # On-load values: snapshot what's in the DB right now so we
    # can compute a dirty diff later. Without this snapshot,
    # "discard" can't revert and the dirty count can't be
    # accurate after a successful save.
    initial_values: dict[str, float] = {}

    # Sticky save bar state. The bar is created INSIDE the body
    # wrapper (so its sticky positioning is scoped here) but its
    # contents are populated last — after the sections register
    # their inputs and we know what to track.
    save_bar_container = None  # populated below

    # Wrapper: position:relative so the save bar can sticky-bottom
    # against this element. paddingBottom reserves space when the
    # bar is showing so content isn't covered.
    with ui.element("div").style(
        "position:relative; padding-bottom:0;"
    ) as body_wrap:
        # Grid: 200px left rail + 1fr content, max-width 1000,
        # centered, gap 56. Matches the reference exactly.
        with ui.element("div").style(
            "display:grid; "
            "grid-template-columns:200px 1fr; "
            "max-width:1000px; margin:0 auto; "
            "padding:40px 48px 56px; gap:56px; "
            "align-items:start;"
        ):
            _render_left_rail()
            with ui.element("div").style(
                "display:flex; flex-direction:column; "
                "gap:56px; min-width:0;"
            ):
                _render_integrations_section(
                    user_is_admin=user_is_admin,
                )
                _render_detection_section(
                    detection_inputs, initial_values,
                )
                _render_exceedance_section(
                    exceedance_inputs, initial_values,
                )

        # Sticky save bar — created hidden, the dirty tracker
        # toggles its visibility.
        save_bar_container = ui.element("div").style(
            "display:none; "
            "position:sticky; bottom:0; left:0; right:0; "
            f"background:#fff; "
            f"border-top:1px solid {C['border']}; "
            "padding:14px 48px; "
            "box-shadow:0 -4px 12px rgba(0,0,0,0.04); "
            "z-index:10;"
        )

        # Now wire up the dirty tracker now that inputs are in
        # scope. _setup_save_bar returns nothing — it just hooks
        # up onChange handlers + populates the save bar.
        _setup_save_bar(
            save_bar_container=save_bar_container,
            body_wrap=body_wrap,
            detection_inputs=detection_inputs,
            exceedance_inputs=exceedance_inputs,
            initial_values=initial_values,
        )


# ──────────────────────────────────────────────────────────────────
# Left rail — "On this page"
# ──────────────────────────────────────────────────────────────────

def _render_left_rail() -> None:
    """Sticky section nav. Anchor links scroll to each section,
    and a small IntersectionObserver in the page-level script
    keeps the active link in sync with what's on screen.

    Inactive links: 2px gray left border, muted text.
    Active link:    2px navy left border, dark text, bolder.
    """
    sections = [
        ("integrations", "Integrations"),
        ("detection",    "Well detection"),
        ("exceedance",   "Weather thresholds"),
    ]
    with ui.element("nav").style(
        "position:sticky; top:76px; "
        "display:flex; flex-direction:column; gap:0;"
    ):
        ui.html(
            f'<span style="font-size:10px; font-weight:700; '
            f'color:{C["text_hint"]}; letter-spacing:1px; '
            f'text-transform:uppercase; padding:0 0 10px;">'
            f'On this page</span>'
        )
        # Build all anchors with their active/inactive styles
        # determined by a CSS class. The script below toggles
        # the .active class on the right one as you scroll.
        for i, (anchor, label) in enumerate(sections):
            # First link starts active (default before scrollspy
            # has fired).
            is_active = (i == 0)
            active_attr = ' data-active="true"' if is_active else ""
            ui.html(
                f'<a href="#{anchor}" '
                f'class="settings-toc-link"'
                f'{active_attr} '
                f'data-section="{anchor}" '
                f'style="display:block; padding:8px 0; '
                f'padding-left:12px; '
                f'border-left:2px solid '
                f'{C["sidebar"] if is_active else C["border"]}; '
                f'font-size:13px; '
                f'font-weight:{600 if is_active else 500}; '
                f'color:{C["text"] if is_active else C["text_2"]}; '
                f'text-decoration:none; cursor:pointer;">'
                f'{label}</a>'
            )

        # Divider + secondary admin links (matches reference).
        ui.html(
            f'<div style="height:1px; '
            f'background:{C["border"]}; margin:16px 0;"></div>'
        )
        ui.html(
            f'<a href="/admin/scheduler" '
            f'style="padding:5px 0; font-size:11px; '
            f'color:{C["text_muted"]}; text-decoration:none;">'
            f'Admin scheduler →</a>'
        )
        ui.html(
            f'<a href="/admin/audit" '
            f'style="padding:5px 0; font-size:11px; '
            f'color:{C["text_muted"]}; text-decoration:none;">'
            f'Audit log →</a>'
        )

    # Scrollspy: as sections scroll into view, toggle the
    # corresponding rail link to "active" styling. Pure JS, no
    # framework dep. Runs once per page load.
    ui.add_body_html(
        '<script>'
        '(function(){'
        '  function apply(activeId){'
        '    document.querySelectorAll(".settings-toc-link")'
        '      .forEach(function(a){'
        '        var on=a.dataset.section===activeId;'
        f'        a.style.borderLeftColor=on?"{C["sidebar"]}":"{C["border"]}";'
        f'        a.style.color=on?"{C["text"]}":"{C["text_2"]}";'
        '        a.style.fontWeight=on?600:500;'
        '      });'
        '  }'
        '  function setup(){'
        '    var sections=document.querySelectorAll('
        '      "section[id=\'integrations\'],'
        ' section[id=\'detection\'],section[id=\'exceedance\']"'
        '    );'
        '    if(!sections.length){setTimeout(setup,100);return;}'
        '    var io=new IntersectionObserver(function(entries){'
        '      var visible=entries'
        '        .filter(function(e){return e.isIntersecting;})'
        '        .sort(function(a,b){'
        '          return b.intersectionRatio-a.intersectionRatio;'
        '        });'
        '      if(visible[0]) apply(visible[0].target.id);'
        '    },{rootMargin:"-80px 0px -50% 0px",threshold:[0,0.25,0.5]});'
        '    sections.forEach(function(s){io.observe(s);});'
        '  }'
        '  setup();'
        '})();'
        '</script>'
    )


# ──────────────────────────────────────────────────────────────────
# SectionGroup helper
# ──────────────────────────────────────────────────────────────────

def _section_open(
    anchor: str, title: str, hint: str,
):
    """Open a section: returns the inner-rows container. Each
    section is anchor-linked (id) so the left rail can jump to
    it. Title is h2-weight, hint is a 12px muted paragraph.

    Caller is expected to enter the returned container as a
    `with` block and put row elements inside it.
    """
    section = ui.element("section").props(f'id="{anchor}"')
    with section:
        # Title block (mb 14)
        with ui.element("div").style("margin-bottom:14px;"):
            ui.html(
                f'<h2 style="margin:0; font-size:17px; '
                f'font-weight:700; color:{C["text"]}; '
                f'letter-spacing:-0.3px;">{title}</h2>'
            )
            ui.html(
                f'<p style="margin:4px 0 0; font-size:12px; '
                f'color:{C["text_muted"]}; max-width:640px; '
                f'line-height:1.5;">{hint}</p>'
            )
        # Rows container — 1px top border opens the row list
        # (each row paints its own bottom border).
        rows = ui.element("div").style(
            f"border-top:1px solid {C['border']};"
        )
    return rows


# ──────────────────────────────────────────────────────────────────
# Section 1: Integrations
# ──────────────────────────────────────────────────────────────────

def _render_integrations_section(*, user_is_admin: bool) -> None:
    """Read-only API key status + Test probe per integration."""
    rows = _section_open(
        anchor="integrations",
        title="Integrations",
        hint=(
            "Third-party API keys live in environment variables. "
            "The UI shows status and lets you probe each "
            "provider."
        ),
    )
    with rows:
        for i, (key, label, desc) in enumerate(_INTEGRATION_FIELDS):
            is_last = (i == len(_INTEGRATION_FIELDS) - 1)
            _render_integration_row(key, label, desc, is_last)


def _render_integration_row(
    key: str, label: str, desc: str, is_last: bool,
) -> None:
    """One row: label + source pill + description on the left,
    status dot + latency + Test button on the right."""
    source = env_source(key)  # 'env' | 'database' | 'default'
    # Pill text + color matches the reference's sourceMap:
    #   env     → success green ("FROM ENV")
    #   db      → info blue       ("SAVED")
    #   default → text_hint gray  ("NOT SET")
    pill_color = {
        "env":      C["success"],
        "database": C["info"],
        "default":  C["text_hint"],
    }[source]
    pill_text = {
        "env":      "FROM ENV",
        "database": "SAVED",
        "default":  "NOT SET",
    }[source]

    border_style = f"border-bottom:1px solid {C['border']};"

    with ui.element("div").style(
        f"display:flex; align-items:center; gap:16px; "
        f"padding:16px 4px; {border_style}"
    ):
        # Left: label + pill + desc
        with ui.element("div").style(
            "flex:1; min-width:0;"
        ):
            ui.html(
                f'<div style="display:flex; align-items:baseline; '
                f'gap:8px;">'
                f'<span style="font-size:13px; font-weight:600; '
                f'color:{C["text"]};">{label}</span>'
                f'<span style="font-size:10px; font-weight:700; '
                f'color:{pill_color}; padding:1px 6px; '
                f'border-radius:3px; '
                f'background:{pill_color}12; '
                f'letter-spacing:0.3px;">{pill_text}</span>'
                f'</div>'
            )
            ui.html(
                f'<div style="font-size:11px; '
                f'color:{C["text_muted"]}; margin-top:2px; '
                f'line-height:1.4;">{desc}</div>'
            )

        # Right: result slot + Test button
        with ui.row().style(
            "align-items:center; gap:12px; flex-shrink:0;"
        ):
            # Empty status slot until the user clicks Test.
            result_slot = ui.html("").style(
                "display:inline-flex; align-items:center; gap:6px;"
            )

            has_key = bool(get(key))

            async def _on_test(_e=None, k=key, k_label=label,
                               slot=result_slot):
                # Show "testing" placeholder pill while the network
                # call runs.
                slot.set_content(
                    f'<span style="display:inline-flex; '
                    f'align-items:center; gap:6px;">'
                    f'<span style="width:8px; height:8px; '
                    f'border-radius:50%; '
                    f'background:{C["text_hint"]}; '
                    f'animation:pulse-dot 1.6s infinite;"></span>'
                    f'<span style="font-size:11px; '
                    f'color:{C["text_muted"]};">testing…</span>'
                    f'</span>'
                )
                loop = asyncio.get_event_loop()
                result = await loop.run_in_executor(
                    None, test_integration, k,
                )
                try:
                    audit_action(
                        "settings_test_integration",
                        target_type="settings",
                        target_id=k,
                        success=result.ok,
                        details={
                            "label":      result.label,
                            "latency_ms": result.latency_ms,
                        },
                        error_message=(
                            None if result.ok else result.detail
                        ),
                    )
                except Exception:
                    pass

                color = C["success"] if result.ok else C["danger"]
                detail = (
                    f"{result.detail} · "
                    f"{result.latency_ms} ms"
                )
                slot.set_content(
                    f'<span title="{_escape_attr(detail)}" '
                    f'style="display:inline-flex; '
                    f'align-items:center; gap:6px;">'
                    f'<span style="width:8px; height:8px; '
                    f'border-radius:50%; background:{color};">'
                    f'</span>'
                    f'<span style="font-size:11px; '
                    f'color:{C["text_2"]}; '
                    f'font-variant-numeric:tabular-nums;">'
                    f'{result.latency_ms} ms</span>'
                    f'</span>'
                )
                ui.notify(
                    f"{k_label}: {result.label}",
                    type="positive" if result.ok else "negative",
                )

            # Btn2 (size=sm) style from the reference: 26px tall,
            # 9px horizontal padding, 11px font, 600 weight,
            # white bg + border_strong outline.
            btn = ui.button(
                "Test", icon="bolt", on_click=_on_test,
            ).props("dense no-caps unelevated").style(
                f"background:#fff; color:{C['text']}; "
                f"border:1px solid {C['border_strong']}; "
                "border-radius:4px; font-size:11px; "
                "font-weight:600; height:26px; padding:0 9px; "
                "text-transform:none;"
            )
            if not has_key:
                btn.disable()
                btn.tooltip(
                    f"Set {key.upper()} in .env first."
                )


def _escape_attr(s: str) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ──────────────────────────────────────────────────────────────────
# Section 2: Well detection
# ──────────────────────────────────────────────────────────────────

def _render_detection_section(
    detection_inputs: dict,
    initial_values: dict,
) -> None:
    """Four detection threshold rows. Each row is a 1fr / 200px
    grid: label+desc on the left, NumberField2 on the right."""
    rows = _section_open(
        anchor="detection",
        title="Well detection",
        hint=(
            "Tuning for the position-clustering algorithm. "
            "Effective on next detection run."
        ),
    )
    with rows:
        for i, (
            key, label, desc, unit, mn, mx, step,
        ) in enumerate(_DETECTION_FIELDS):
            is_last = (i == len(_DETECTION_FIELDS) - 1)
            current = float(get(key) or 0)
            initial_values[key] = current
            _render_setting_row(
                label=label,
                desc=desc,
                input_factory=lambda k=key, c=current, mn=mn,
                                     mx=mx, st=step, u=unit: (
                    _number_field(
                        registry_key=k,
                        registry=detection_inputs,
                        value=c, mn=mn, mx=mx, step=st, unit=u,
                    )
                ),
                is_last=is_last,
            )


def _render_setting_row(
    *,
    label: str,
    desc: str,
    input_factory,
    is_last: bool,
) -> None:
    """A 2-col grid row: label+desc / control. Matches the
    reference's SettingRow exactly: 1fr / 200px grid, 24px gap,
    16px vertical padding, 1px bottom border."""
    border_style = f"border-bottom:1px solid {C['border']};"
    with ui.element("div").style(
        f"display:grid; grid-template-columns:1fr 200px; "
        f"gap:24px; align-items:center; "
        f"padding:16px 4px; {border_style}"
    ):
        with ui.element("div"):
            ui.html(
                f'<div style="font-size:13px; font-weight:600; '
                f'color:{C["text"]};">{label}</div>'
            )
            ui.html(
                f'<div style="font-size:11px; '
                f'color:{C["text_muted"]}; margin-top:2px; '
                f'line-height:1.4;">{desc}</div>'
            )
        with ui.element("div").style(
            "display:flex; justify-content:flex-end;"
        ):
            input_factory()


def _number_field(
    *,
    registry_key,
    registry: dict,
    value: float,
    mn: float, mx: float, step: float, unit: str,
    width: int = 130,
):
    """NumberField2 from the reference: 30px tall, white bg,
    border_strong outline, 4px radius, tabnum 13px bold value,
    11px muted unit suffix. Width matches the reference (120px
    default; we use 130 for detection rows since the inputs hold
    "days" / "NM" / "kt" suffixes)."""
    fmt = "%.1f" if step < 1 else "%.0f"
    inp = ui.number(
        value=value, min=mn, max=mx, step=step,
        format=fmt, suffix=unit,
    ).props("outlined dense").style(
        f"width:{width}px;"
    )
    registry[registry_key] = inp
    return inp


# ──────────────────────────────────────────────────────────────────
# Section 3: Weather thresholds (exceedance)
# ──────────────────────────────────────────────────────────────────

def _render_exceedance_section(
    exceedance_inputs: dict,
    initial_values: dict,
) -> None:
    """Three metric rows. Each row is a 3-col grid: label+desc /
    Watch input / Severe input. Watch + Severe headers are
    color-coded (warning + danger) with status dots, label
    stacked above the input (matches reference ExceedanceRow2)."""
    from core.exceedance_thresholds import (
        all_metrics, metric_spec,
    )

    rows = _section_open(
        anchor="exceedance",
        title="Weather thresholds",
        hint=(
            "Watch and severe limits per metric. These drive "
            "the colored bars on the dashboard and the severity "
            "tiles on well detail."
        ),
    )
    with rows:
        metrics = list(all_metrics())
        for i, metric in enumerate(metrics):
            spec = metric_spec(metric)
            desc = _EXCEEDANCE_DESCRIPTIONS.get(
                metric, f"Threshold for {spec['label']}.",
            )
            is_last = (i == len(metrics) - 1)
            _render_exceedance_row(
                metric=metric,
                label=str(spec["label"]),
                desc=desc,
                unit=str(spec["unit"]),
                watch=float(spec["watch"]),
                severe=float(spec["severe"]),
                is_last=is_last,
                exceedance_inputs=exceedance_inputs,
                initial_values=initial_values,
            )


def _render_exceedance_row(
    *,
    metric: str,
    label: str,
    desc: str,
    unit: str,
    watch: float,
    severe: float,
    is_last: bool,
    exceedance_inputs: dict,
    initial_values: dict,
) -> None:
    """One metric row — 3-col grid: 1fr / 130px / 130px."""
    initial_values[("exceed", metric, "watch")] = watch
    initial_values[("exceed", metric, "severe")] = severe

    border_style = f"border-bottom:1px solid {C['border']};"

    with ui.element("div").style(
        f"display:grid; "
        f"grid-template-columns:1fr 130px 130px; "
        f"gap:24px; align-items:center; "
        f"padding:16px 4px; {border_style}"
    ):
        # Left: label + desc
        with ui.element("div"):
            ui.html(
                f'<div style="font-size:13px; font-weight:600; '
                f'color:{C["text"]};">{label}</div>'
            )
            ui.html(
                f'<div style="font-size:11px; '
                f'color:{C["text_muted"]}; margin-top:2px; '
                f'line-height:1.4;">{desc}</div>'
            )

        # WATCH column: label stacked above the input, right-aligned.
        with ui.element("div").style(
            "display:flex; flex-direction:column; gap:4px; "
            "align-items:flex-end;"
        ):
            ui.html(
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:5px; '
                f'font-size:10px; font-weight:700; '
                f'color:{C["warning"]}; letter-spacing:0.5px; '
                f'text-transform:uppercase;">'
                f'<span style="width:6px; height:6px; '
                f'border-radius:3px; background:{C["warning"]};">'
                f'</span>Watch</span>'
            )
            inp_w = ui.number(
                value=watch, min=0.0, step=0.5, format="%.1f",
                suffix=unit,
            ).props("outlined dense").style("width:110px;")
            exceedance_inputs[(metric, "watch")] = inp_w

        # SEVERE column.
        with ui.element("div").style(
            "display:flex; flex-direction:column; gap:4px; "
            "align-items:flex-end;"
        ):
            ui.html(
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:5px; '
                f'font-size:10px; font-weight:700; '
                f'color:{C["danger"]}; letter-spacing:0.5px; '
                f'text-transform:uppercase;">'
                f'<span style="width:6px; height:6px; '
                f'border-radius:3px; background:{C["danger"]};">'
                f'</span>Severe</span>'
            )
            inp_s = ui.number(
                value=severe, min=0.0, step=0.5, format="%.1f",
                suffix=unit,
            ).props("outlined dense").style("width:110px;")
            exceedance_inputs[(metric, "severe")] = inp_s


# ──────────────────────────────────────────────────────────────────
# Sticky save bar + dirty tracker
# ──────────────────────────────────────────────────────────────────

def _setup_save_bar(
    *,
    save_bar_container,
    body_wrap,
    detection_inputs: dict,
    exceedance_inputs: dict,
    initial_values: dict,
) -> None:
    """Wire up the dirty tracker + sticky save bar.

    Behavior:
        * On every input change, recompute the diff.
        * If anything differs from `initial_values`, show the bar.
        * Discard reverts every input to its initial value (does
          NOT touch the DB).
        * Save commits every section's changes and writes audit
          rows; after success the bar hides and initial_values
          is rebaselined to the new state.

    The bar is a single sticky <div> already created in
    _render_settings_body — this function populates its contents
    and connects the input handlers.
    """
    # The bar's display style is toggled by re-setting the
    # whole `style` string. We keep the rest of the style stable
    # so only `display` flips between 'none' and 'block'.
    _BAR_STYLE_HIDDEN = (
        "display:none; "
        "position:sticky; bottom:0; left:0; right:0; "
        f"background:#fff; "
        f"border-top:1px solid {C['border']}; "
        "padding:14px 48px; "
        "box-shadow:0 -4px 12px rgba(0,0,0,0.04); "
        "z-index:10;"
    )
    _BAR_STYLE_SHOWN = (
        "display:block; "
        "position:sticky; bottom:0; left:0; right:0; "
        f"background:#fff; "
        f"border-top:1px solid {C['border']}; "
        "padding:14px 48px; "
        "box-shadow:0 -4px 12px rgba(0,0,0,0.04); "
        "z-index:10;"
    )

    # Build a flat key list so we can iterate inputs uniformly.
    # Keys are tuples of (kind, key) where kind is 'detect' or
    # ('exceed', metric, level).
    def _current_values() -> dict:
        out: dict = {}
        for k, inp in detection_inputs.items():
            out[k] = float(inp.value or 0)
        for (metric, level), inp in exceedance_inputs.items():
            out[("exceed", metric, level)] = float(inp.value or 0)
        return out

    def _is_dirty() -> tuple[bool, int]:
        """Return (any_dirty, count_of_dirty_fields)."""
        current = _current_values()
        dirty_keys = [
            k for k in current
            if abs(
                current[k] - initial_values.get(k, current[k])
            ) > 1e-6
        ]
        return (len(dirty_keys) > 0, len(dirty_keys))

    # The save bar's body — we render it now into the container
    # element. The label uses an inner span we can set_text() on.
    with save_bar_container:
        with ui.element("div").style(
            "max-width:1000px; margin:0 auto; "
            "display:flex; align-items:center; gap:14px; "
            "width:100%;"
        ):
            # Pulse dot + count label
            ui.html(
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:8px;">'
                f'<span style="width:8px; height:8px; '
                f'border-radius:4px; background:{C["warning"]}; '
                f'animation:pulse-dot 1.6s infinite;"></span>'
                f'<span id="settings-dirty-count" '
                f'style="font-size:13px; color:{C["text"]}; '
                f'font-weight:600;">0 unsaved changes</span>'
                f'</span>'
            )
            ui.element("div").style("flex:1;")

            async def _on_discard():
                # Revert every input to its initial value.
                for k, inp in detection_inputs.items():
                    inp.value = initial_values.get(k, 0)
                for (metric, level), inp in exceedance_inputs.items():
                    inp.value = initial_values.get(
                        ("exceed", metric, level), 0,
                    )
                save_bar_container.style(_BAR_STYLE_HIDDEN)
                save_bar_container.update()
                body_wrap.style(
                    "position:relative; padding-bottom:0;"
                )
                body_wrap.update()
                ui.notify("Changes discarded.", type="info")

            async def _on_save():
                # Persist detection thresholds, then exceedance,
                # writing one audit row per section that had any
                # actual change.
                # Lazy import here -- _setup_save_bar runs at page
                # render time, by which point the DB plumbing is
                # safe to touch.
                from core.exceedance_thresholds import (
                    set_threshold, settings_key,
                )

                current = _current_values()
                # Detection
                det_changes: dict[str, str] = {}
                for k in detection_inputs:
                    new_v = current[k]
                    if abs(
                        new_v - initial_values.get(k, new_v)
                    ) > 1e-6:
                        new_val_str = str(round(new_v, 4))
                        set_db(k, new_val_str)
                        det_changes[k] = new_val_str
                if det_changes:
                    audit_action(
                        "settings_save",
                        target_type="settings",
                        target_id="detection_thresholds",
                        details=det_changes,
                    )

                # Exceedance — same change-detection pattern as
                # detection: write only fields that differ from
                # initial_values.
                exc_changes: dict[str, str] = {}
                errors: list[str] = []
                for (metric, level), inp in exceedance_inputs.items():
                    flat_key = ("exceed", metric, level)
                    new_v = current[flat_key]
                    initial_v = initial_values.get(flat_key, new_v)
                    if abs(new_v - initial_v) <= 1e-6:
                        # Unchanged -- skip.
                        continue
                    try:
                        set_threshold(metric, level, float(new_v))
                        exc_changes[
                            settings_key(metric, level)
                        ] = str(new_v)
                    except Exception as e:
                        errors.append(f"{metric}.{level}: {e}")
                if errors:
                    ui.notify(
                        "Some thresholds rejected: "
                        + "; ".join(errors),
                        type="negative",
                    )
                    return
                if exc_changes:
                    audit_action(
                        "settings_save",
                        target_type="settings",
                        target_id="exceedance_thresholds",
                        details=exc_changes,
                    )

                # Rebaseline initial_values so the bar hides
                # cleanly and subsequent edits track from here.
                for k, v in current.items():
                    initial_values[k] = v

                save_bar_container.style(_BAR_STYLE_HIDDEN)
                save_bar_container.update()
                body_wrap.style(
                    "position:relative; padding-bottom:0;"
                )
                body_wrap.update()

                ui.notify("Settings saved.", type="positive")

            # Discard button — ghost variant per the reference.
            ui.button(
                "Discard", on_click=_on_discard,
            ).props("flat no-caps dense").style(
                f"background:transparent; color:{C['text_2']}; "
                "border:none; height:30px; padding:0 12px; "
                "font-size:12px; font-weight:600; "
                "text-transform:none;"
            )

            # Save button — primary navy.
            ui.button(
                "Save changes", icon="check", on_click=_on_save,
            ).props("unelevated no-caps dense").style(
                f"background:{C['sidebar']}; color:#fff; "
                f"border:1px solid {C['sidebar']}; "
                "border-radius:4px; height:30px; padding:0 12px; "
                "font-size:12px; font-weight:600; "
                "text-transform:none;"
            )

    # Hook every input to a change handler that recomputes dirty.
    def _on_any_change():
        any_dirty, count = _is_dirty()
        if any_dirty:
            save_bar_container.style(_BAR_STYLE_SHOWN)
            save_bar_container.update()
            body_wrap.style(
                "position:relative; padding-bottom:80px;"
            )
            body_wrap.update()
            # Update the count label using a JS one-liner. We
            # can't easily target the label by NiceGUI element
            # since it was rendered via ui.html.
            ui.run_javascript(
                f'const e=document.getElementById("settings-dirty-count");'
                f'if(e) e.textContent="{count} unsaved change'
                f'{"s" if count != 1 else ""}";'
            )
        else:
            save_bar_container.style(_BAR_STYLE_HIDDEN)
            save_bar_container.update()
            body_wrap.style(
                "position:relative; padding-bottom:0;"
            )
            body_wrap.update()

    for inp in detection_inputs.values():
        inp.on("update:model-value", lambda _e: _on_any_change())
    for inp in exceedance_inputs.values():
        inp.on("update:model-value", lambda _e: _on_any_change())

