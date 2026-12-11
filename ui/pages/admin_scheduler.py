"""
ui/pages/admin_scheduler.py
============================
Admin-only scheduler page.

Layout:

  UtilityBar
    ┌─ Scheduler · Background jobs · vessel sync
    └─ [Run detection]  [Sync all live vessels]

  Stats banner (one horizontal row)
    SCHEDULER · TIMEZONE · JOBS · LAST RUN · FAILURES · 24H ··· Live · refreshed Ns ago

  Background jobs card
    BandHeader: "Background jobs"
    Table: Job / Schedule / Next run / Last run / Result / Action

  Per-vessel sync card
    BandHeader: "Per-vessel sync"        [Refresh statuses]
    Table: Vessel / Live / Last attempt / Result / Inserted / Action

Notes on data:
    * APScheduler doesn't track per-job last_run / last_result in our
      setup, so those columns render as "—" placeholders. Adding a
      tiny in-memory tracker is a separate piece of work; this page
      shows everything we CAN report honestly.
    * Failures · 24h is sourced from vessel_sync_status (failed
      vessel-sync attempts in the last 24 hours) -- a close-enough
      proxy that uses data we already capture.

Gated by core.admin.is_admin(). Non-admins are redirected to /.
URL: /admin/scheduler
"""

from datetime import datetime, timedelta, timezone
import re

from nicegui import ui, run

from core.admin import is_admin
from core.scheduler import (
    scheduler_status, trigger_sync_now, trigger_detection_now,
)
from repositories import vessel_repo, vessel_sync_repo
from ui.layout import page_layout
from ui.middleware.auth import current_session
from ui.styles import C


# ──────────────────────────────────────────────────────────────────
# Style constants (Btn2 / StatusDot patterns from the reference)
# ──────────────────────────────────────────────────────────────────

# Btn2 — primary (navy)
_BTN_PRIMARY_MD = (
    f"background:{C['sidebar']}; color:#fff; "
    f"border:1px solid {C['sidebar']}; "
    "border-radius:4px; font-size:12px; font-weight:600; "
    "height:30px; padding:0 12px; text-transform:none;"
)
# Btn2 — default (white + border_strong)
_BTN_DEFAULT_MD = (
    f"background:#fff; color:{C['text']}; "
    f"border:1px solid {C['border_strong']}; "
    "border-radius:4px; font-size:12px; font-weight:600; "
    "height:30px; padding:0 12px; text-transform:none;"
)
# Btn2 — sm size variant (26px h, 9px pad, 11px font)
_BTN_SM_DEFAULT = (
    f"background:#fff; color:{C['text']}; "
    f"border:1px solid {C['border_strong']}; "
    "border-radius:4px; font-size:11px; font-weight:600; "
    "height:26px; padding:0 9px; text-transform:none;"
)
# Btn2 — sm disabled variant
_BTN_SM_DISABLED = (
    f"background:#fff; color:{C['text_hint']}; "
    f"border:1px solid {C['border']}; "
    "border-radius:4px; font-size:11px; font-weight:600; "
    "height:26px; padding:0 9px; text-transform:none; "
    "cursor:not-allowed; opacity:0.5;"
)


# ──────────────────────────────────────────────────────────────────
# Page entry
# ──────────────────────────────────────────────────────────────────

def register(app):

    @ui.page("/admin/scheduler")
    async def admin_scheduler_page():
        session = current_session()
        if session is None or not is_admin(session):
            ui.navigate.to("/")
            return

        # pulse-dot keyframes for the Running / Monitoring / Failed
        # pulsing indicators. Same animation as the settings page.
        ui.add_head_html(
            "<style>"
            "@keyframes pulse-dot{0%,100%{opacity:1}50%{opacity:0.3}}"
            "</style>"
        )

        with page_layout(
            "Scheduler", active_nav="/admin/scheduler",
            show_header=False, compact=True,
        ):
            with ui.element("div").style(
                "margin-top:-20px; width:100%;"
            ):
                _render_utility_bar()
                _render_body()


# ──────────────────────────────────────────────────────────────────
# UtilityBar
# ──────────────────────────────────────────────────────────────────

def _render_utility_bar() -> None:
    """Sticky title bar with the two run-now actions on the right."""
    with ui.element("div").style(
        f"position:sticky; top:0; z-index:10; "
        f"background:#ffffff; "
        f"border-bottom:1px solid {C['border']}; "
        "width:calc(100% + 120px); "
        "margin:0 -60px 0 -60px; "
        "padding:12px 48px; box-sizing:border-box;"
    ):
        with ui.row().classes("w-full items-center").style(
            "gap:14px; width:100%;"
        ):
            with ui.row().style(
                "align-items:baseline; gap:10px;"
            ):
                ui.label("Scheduler").style(
                    f"font-size:18px; font-weight:700; "
                    f"color:{C['text']}; letter-spacing:-0.2px;"
                )
                ui.label("Background jobs · vessel sync").style(
                    f"font-size:12px; color:{C['text_muted']};"
                )

            ui.element("div").style("flex:1;")

            # Two action buttons. The reference uses Btn2 with the
            # "rule" icon for detection and "sync" icon for the
            # primary fleet sync.
            #
            # Native <button> instead of ui.button: Quasar's QBtn
            # picks up its `color` theme and paints itself blue
            # whenever we use `unelevated` without an explicit
            # color=white prop. Going native gives us the exact
            # white-and-navy split the reference shows.
            with ui.row().style(
                "align-items:center; gap:8px; flex-shrink:0;"
            ):
                _native_button(
                    label="Run detection", icon="rule",
                    on_click=lambda: _run_fleet_detection(),
                    style=_BTN_DEFAULT_MD + " cursor:pointer; gap:5px;",
                )
                _native_button(
                    label="Sync all live vessels", icon="sync",
                    on_click=lambda: _run_fleet_sync(),
                    style=_BTN_PRIMARY_MD + " cursor:pointer; gap:5px;",
                )


# ──────────────────────────────────────────────────────────────────
# Body
# ──────────────────────────────────────────────────────────────────

def _render_body() -> None:
    """Stats banner + two cards in a vertical stack. max-width
    1200, centered, 24px top / 48px sides / 56px bottom padding."""
    status = scheduler_status()
    vessels = vessel_repo.find_all_active()
    vessels_sorted = sorted(vessels, key=lambda v: v["name"] or "")
    sync_rows_by_vid = {
        s["vessel_id"]: s for s in vessel_sync_repo.get_many()
    }
    live_count = sum(1 for v in vessels if v.get("live_monitoring"))
    failed_count = _count_24h_failures(sync_rows_by_vid)

    with ui.element("div").style(
        "max-width:1200px; margin:0 auto; "
        "padding:24px 48px 56px; "
        "display:flex; flex-direction:column; gap:18px;"
    ):
        _render_stats_banner(
            status=status,
            jobs_count=len(status["jobs"]),
            failed_count=failed_count,
        )

        _render_jobs_card(status)

        _render_vessel_sync_card(
            vessels=vessels_sorted,
            sync_rows_by_vid=sync_rows_by_vid,
            live_count=live_count,
            failed_count=failed_count,
        )


def _count_24h_failures(sync_rows_by_vid: dict[int, dict]) -> int:
    """Count vessel-sync rows whose last attempt failed within the
    last 24 hours. Used as the "failures" stat on the banner.

    Treating this as a 24h window matches what the reference's
    "Failures · 24h" stat implies. Sync rows older than 24h with a
    failed status are ignored -- they're stale signals, not active
    problems.
    """
    if not sync_rows_by_vid:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    n = 0
    for row in sync_rows_by_vid.values():
        if row.get("last_status") != "failed":
            continue
        attempt = row.get("last_attempt_utc")
        if not attempt:
            continue
        try:
            dt = datetime.fromisoformat(
                attempt.replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if dt >= cutoff:
            n += 1
    return n


# ──────────────────────────────────────────────────────────────────
# Stats banner
# ──────────────────────────────────────────────────────────────────

def _render_stats_banner(
    *, status: dict, jobs_count: int, failed_count: int,
) -> None:
    """One-row banner of StatPair stats separated by Dividers."""
    running = bool(status["running"])
    tz_name = str(status["timezone"])

    with ui.element("div").style(
        f"background:#fff; border:1px solid {C['border']}; "
        "border-radius:8px; padding:14px 20px; "
        "display:flex; align-items:center; gap:32px; "
        "flex-wrap:wrap;"
    ):
        _stat_pair(
            label="Scheduler",
            value="Running" if running else "Stopped",
            color=C["success"] if running else C["danger"],
            pulse=running,
        )
        _divider()
        _stat_pair(label="Timezone", value=tz_name, mono=True)
        _divider()
        _stat_pair(
            label="Jobs",
            value=(
                f"{jobs_count} registered"
                if jobs_count != 1 else "1 registered"
            ),
        )
        _divider()
        # No per-job last-run tracking yet, so we render a global
        # placeholder rather than a fake number.
        _stat_pair(label="Last run", value="—", mono=True)
        _divider()
        _stat_pair(
            label="Failures · 24h",
            value=str(failed_count),
            color=(C["danger"] if failed_count else C["success"]),
        )

        ui.element("div").style("flex:1;")

        ui.html(
            f'<span style="font-size:11px; '
            f'color:{C["text_muted"]}; font-style:italic;">'
            f'Live · refreshed just now</span>'
        )


def _stat_pair(
    *,
    label: str, value: str,
    color: str | None = None,
    mono: bool = False,
    pulse: bool = False,
) -> None:
    """One stat = uppercase label above, big value below.

    Optional pulse leaves a small green dot before the value; mono
    swaps the value font to monospace so things like timezone
    names look like data, not prose.
    """
    font_family = (
        "ui-monospace, SFMono-Regular, Menlo, monospace"
        if mono else "inherit"
    )
    color_attr = color or C["text"]

    pulse_html = ""
    if pulse:
        pulse_html = (
            f'<span style="width:8px; height:8px; '
            f'border-radius:50%; background:{C["success"]}; '
            f'display:inline-block; '
            f'animation:pulse-dot 1.6s infinite;"></span>'
        )

    ui.html(
        f'<div style="display:flex; flex-direction:column; '
        f'gap:1px;">'
        f'<span style="font-size:9px; font-weight:700; '
        f'color:{C["text_hint"]}; letter-spacing:0.6px; '
        f'text-transform:uppercase;">{_escape_html(label)}</span>'
        f'<span style="font-size:14px; font-weight:700; '
        f'color:{color_attr}; font-variant-numeric:tabular-nums; '
        f'font-family:{font_family}; display:inline-flex; '
        f'align-items:center; gap:6px;">'
        f'{pulse_html}{_escape_html(value)}</span>'
        f'</div>'
    )


def _divider() -> None:
    """Vertical 1px line between StatPairs."""
    ui.html(
        f'<span style="width:1px; height:32px; '
        f'background:{C["border"]}; display:inline-block; '
        f'flex-shrink:0;"></span>'
    )


# ──────────────────────────────────────────────────────────────────
# Card chrome
# ──────────────────────────────────────────────────────────────────

def _open_card():
    """Open a card container: white bg, 1px border, 8px radius,
    overflow hidden so the BandHeader and table borders meet
    cleanly with the outer card edge."""
    return ui.element("div").style(
        f"background:#fff; border:1px solid {C['border']}; "
        "border-radius:8px; overflow:hidden;"
    )


def _band_header(*, label: str, hint: str = "", right=None) -> None:
    """Section band header inside a card.

    Matches the reference: 10px 18px padding, surface_alt bg,
    1px bottom border. Label is 11px UPPERCASE bold; optional
    hint follows with a "·" separator. Right slot accepts a
    callable that renders an action element when invoked.
    """
    with ui.element("div").style(
        f"display:flex; align-items:center; gap:10px; "
        f"padding:10px 18px; "
        f"background:{C['surface_alt']}; "
        f"border-bottom:1px solid {C['border']};"
    ):
        ui.html(
            f'<span style="font-size:11px; font-weight:700; '
            f'color:{C["text_2"]}; letter-spacing:0.5px; '
            f'text-transform:uppercase;">{_escape_html(label)}</span>'
        )
        if hint:
            ui.html(
                f'<span style="font-size:11px; '
                f'color:{C["text_muted"]};">· {_escape_html(hint)}</span>'
            )
        ui.element("div").style("flex:1;")
        if right is not None:
            right()


# ──────────────────────────────────────────────────────────────────
# Background jobs table
# ──────────────────────────────────────────────────────────────────

# Column widths kept in one place so header and body always agree.
_JOB_COLS = "1.6fr 1fr 130px 130px 110px 90px"


def _render_jobs_card(status: dict) -> None:
    """Background jobs card: BandHeader + JobsTable2.

    Hint counts jobs and surfaces any "attention" job (failed or
    warn) — currently always 0 since we don't track per-job
    results yet, but the slot is wired so adding that later is
    a 1-line change.
    """
    jobs = status.get("jobs") or []
    attention_count = 0  # see module docstring on tracking

    with _open_card():
        _band_header(
            label="Background jobs",
            hint=(
                f"{len(jobs)} registered · "
                f"{attention_count or 'all OK'}"
                if not attention_count
                else f"{len(jobs)} registered · {attention_count} attention"
            ),
        )
        _render_jobs_table_header()
        if not jobs:
            ui.html(
                f'<div style="padding:18px 18px 22px; '
                f'font-size:13px; color:{C["text_muted"]}; '
                f'font-style:italic;">'
                f'No jobs registered.</div>'
            )
            return
        for i, job in enumerate(jobs):
            _render_job_row(job, is_last=(i == len(jobs) - 1))


def _render_jobs_table_header() -> None:
    """Column headers (10px uppercase, light gray)."""
    ui.html(
        f'<div style="display:grid; '
        f'grid-template-columns:{_JOB_COLS}; '
        f'padding:8px 18px; '
        f'border-bottom:1px solid {C["border"]}; '
        f'background:#fff; '
        f'font-size:10px; font-weight:700; '
        f'color:{C["text_hint"]}; '
        f'letter-spacing:0.5px; text-transform:uppercase;">'
        f'<span>Job</span>'
        f'<span>Schedule</span>'
        f'<span>Next run</span>'
        f'<span>Last run</span>'
        f'<span>Result</span>'
        f'<span style="text-align:right;">Action</span>'
        f'</div>'
    )


def _render_job_row(job: dict, *, is_last: bool) -> None:
    """One row in the jobs table."""
    border_bottom = (
        "none" if is_last else f"1px solid {C['border']}"
    )

    job_id = job.get("id") or "?"
    job_name = job.get("name") or job_id
    trigger_type, every_text = _parse_trigger(job.get("trigger") or "")
    next_run = _format_next_run(job.get("next_run"))
    last_run = "—"  # no tracking yet

    with ui.element("div").style(
        f"display:grid; grid-template-columns:{_JOB_COLS}; "
        f"padding:12px 18px; "
        f"border-bottom:{border_bottom}; "
        "align-items:center;"
    ):
        # Job: name + monospace id
        ui.html(
            f'<div style="display:flex; flex-direction:column; '
            f'gap:1px; min-width:0;">'
            f'<span style="font-size:13px; font-weight:600; '
            f'color:{C["text"]};">{_escape_html(job_name)}</span>'
            f'<code style="font-size:10px; '
            f'color:{C["text_hint"]}; '
            f'font-family:ui-monospace, SFMono-Regular, Menlo, monospace;">'
            f'{_escape_html(job_id)}</code>'
            f'</div>'
        )
        # Schedule: tiny UPPERCASE trigger type, then every text
        ui.html(
            f'<span style="font-size:12px; color:{C["text_2"]};">'
            f'<span style="font-size:9px; font-weight:700; '
            f'color:{C["text_hint"]}; letter-spacing:0.4px; '
            f'text-transform:uppercase; margin-right:6px;">'
            f'{_escape_html(trigger_type)}</span>'
            f'{_escape_html(every_text)}</span>'
        )
        # Next run (monospace, dark)
        ui.html(
            f'<span style="font-size:12px; color:{C["text"]}; '
            f'font-variant-numeric:tabular-nums; '
            f'font-weight:600;">{_escape_html(next_run)}</span>'
        )
        # Last run (monospace, muted)
        ui.html(
            f'<span style="font-size:12px; '
            f'color:{C["text_muted"]}; '
            f'font-variant-numeric:tabular-nums;">'
            f'{_escape_html(last_run)}</span>'
        )
        # Result: dot + label. Without per-job tracking we show
        # an idle dot + em-dash so the column structure remains
        # visible.
        ui.html(
            f'<span style="display:inline-flex; '
            f'align-items:center; gap:6px;">'
            f'<span style="width:8px; height:8px; '
            f'border-radius:50%; background:{C["text_hint"]}; '
            f'display:inline-block;"></span>'
            f'<span style="font-size:11px; '
            f'color:{C["text_hint"]};">—</span>'
            f'</span>'
        )
        # Action: small Run button. Disabled if we don't have a
        # manual-run trigger plumbed for this job id.
        with ui.element("div").style(
            "display:flex; justify-content:flex-end;"
        ):
            runnable = job_id in _RUNNABLE_JOB_IDS
            _native_button(
                label="Run", icon="play_arrow",
                on_click=(
                    None if not runnable
                    else (lambda jid=job_id: _run_job_now(jid))
                ),
                style=(
                    _BTN_SM_DEFAULT if runnable
                    else _BTN_SM_DISABLED
                ) + (
                    " cursor:pointer;" if runnable
                    else " cursor:not-allowed;"
                ) + " gap:4px;",
                disabled=not runnable,
                tooltip=(
                    None if runnable
                    else f"No manual run wired for job '{job_id}'."
                ),
            )


# Job ids the "Run" button knows how to trigger ad-hoc. Anything
# else gets a disabled button so we don't claim to support a run
# we haven't built. Keep this list in sync with core.scheduler.
_RUNNABLE_JOB_IDS = {
    "sync_live_vessels",
    "well_detection",
    # Aliased / alt names occasionally used in older code:
    "vessel_sync",
}


async def _run_job_now(job_id: str) -> None:
    """Per-job "Run" button. Dispatches to the right trigger
    function based on the job id. Unknown ids are filtered out
    above (button is disabled) so we should never hit the else."""
    if job_id in ("sync_live_vessels", "vessel_sync"):
        await _run_fleet_sync()
    elif job_id == "well_detection":
        await _run_fleet_detection()
    else:
        ui.notify(f"No runner for '{job_id}'.", type="warning")


# ──────────────────────────────────────────────────────────────────
# Per-vessel sync table
# ──────────────────────────────────────────────────────────────────

_VESSEL_COLS = "1.6fr 110px 140px 130px 90px 90px"


def _render_vessel_sync_card(
    *,
    vessels: list[dict],
    sync_rows_by_vid: dict[int, dict],
    live_count: int,
    failed_count: int,
) -> None:
    """Per-vessel sync card: BandHeader (with Refresh action) +
    VesselSyncTable2."""
    def _right_slot():
        _native_button(
            label="Refresh statuses", icon="autorenew",
            on_click=lambda: ui.navigate.to("/admin/scheduler"),
            style=_BTN_SM_DEFAULT + " cursor:pointer; gap:4px;",
        )

    hint = (
        f"{live_count} live-monitored · "
        + (
            f"{failed_count} failing"
            if failed_count else "all OK"
        )
    )

    with _open_card():
        _band_header(
            label="Per-vessel sync", hint=hint, right=_right_slot,
        )
        _render_vessel_table_header()
        if not vessels:
            ui.html(
                f'<div style="padding:18px 18px 22px; '
                f'font-size:13px; color:{C["text_muted"]}; '
                f'font-style:italic;">'
                f'No active vessels.</div>'
            )
            return
        for i, v in enumerate(vessels):
            s = sync_rows_by_vid.get(v["id"]) or {}
            _render_vessel_row(v, s, is_last=(i == len(vessels) - 1))


def _render_vessel_table_header() -> None:
    ui.html(
        f'<div style="display:grid; '
        f'grid-template-columns:{_VESSEL_COLS}; '
        f'padding:8px 18px; '
        f'border-bottom:1px solid {C["border"]}; '
        f'background:#fff; '
        f'font-size:10px; font-weight:700; '
        f'color:{C["text_hint"]}; '
        f'letter-spacing:0.5px; text-transform:uppercase;">'
        f'<span>Vessel</span>'
        f'<span>Live</span>'
        f'<span>Last attempt</span>'
        f'<span>Result</span>'
        f'<span style="text-align:right;">Inserted</span>'
        f'<span style="text-align:right;">Action</span>'
        f'</div>'
    )


def _render_vessel_row(v: dict, s: dict, *, is_last: bool) -> None:
    """One row in the per-vessel sync table."""
    live = bool(v.get("live_monitoring"))
    status = s.get("last_status")
    attempt = s.get("last_attempt_utc")
    inserted = s.get("last_inserted")
    err = s.get("last_error")
    failed = (status == "failed")

    border_bottom = (
        "none" if is_last else f"1px solid {C['border']}"
    )
    # Failed rows get a slightly tinted background -- matches
    # the reference (#fefafa).
    bg = "#fefafa" if failed else "#fff"

    with ui.element("div").style(
        f"display:grid; grid-template-columns:{_VESSEL_COLS}; "
        f"padding:12px 18px; "
        f"border-bottom:{border_bottom}; "
        f"background:{bg}; "
        "align-items:center;"
    ):
        # Vessel: 28px navy square icon + name + monospace IMO
        name = _escape_html(v.get("name") or f"Vessel #{v['id']}")
        imo = _escape_html(str(v.get("imo") or "—"))
        ui.html(
            f'<div style="display:flex; align-items:center; '
            f'gap:10px; min-width:0;">'
            f'<span style="width:28px; height:28px; '
            f'border-radius:6px; background:{C["sidebar"]}; '
            f'display:inline-flex; align-items:center; '
            f'justify-content:center; flex-shrink:0;">'
            f'<span class="material-icons-outlined" '
            f'style="font-size:14px; '
            f'color:rgba(255,255,255,0.7);">directions_boat</span>'
            f'</span>'
            f'<div style="display:flex; flex-direction:column; '
            f'gap:1px; min-width:0;">'
            f'<span style="font-size:13px; font-weight:600; '
            f'color:{C["text"]}; overflow:hidden; '
            f'text-overflow:ellipsis; '
            f'white-space:nowrap;">{name}</span>'
            f'<code style="font-size:10px; '
            f'color:{C["text_hint"]}; '
            f'font-family:ui-monospace, SFMono-Regular, Menlo, monospace;">'
            f'IMO {imo}</code>'
            f'</div></div>'
        )

        # Live: dot + "Monitoring" or "Off"
        if live:
            ui.html(
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:6px; '
                f'font-size:11px; font-weight:700; '
                f'color:{C["success"]};">'
                f'<span style="width:8px; height:8px; '
                f'border-radius:50%; background:{C["success"]}; '
                f'display:inline-block; '
                f'animation:pulse-dot 1.6s infinite;"></span>'
                f'Monitoring</span>'
            )
        else:
            ui.html(
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:6px; '
                f'font-size:11px; font-weight:700; '
                f'color:{C["text_hint"]};">'
                f'<span style="width:8px; height:8px; '
                f'border-radius:50%; background:{C["text_hint"]}; '
                f'display:inline-block;"></span>'
                f'Off</span>'
            )

        # Last attempt
        attempt_text = _format_attempt_time(attempt)
        attempt_color = (
            C["text_2"] if attempt else C["text_hint"]
        )
        ui.html(
            f'<span style="font-size:12px; '
            f'color:{attempt_color}; '
            f'font-variant-numeric:tabular-nums;">'
            f'{_escape_html(attempt_text)}</span>'
        )

        # Result
        if status == "success":
            result_html = (
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:6px;">'
                f'<span style="width:8px; height:8px; '
                f'border-radius:50%; background:{C["success"]}; '
                f'display:inline-block;"></span>'
                f'<span style="font-size:11px; '
                f'color:{C["success"]}; font-weight:700;">'
                f'Success</span></span>'
            )
        elif failed:
            err_html = ""
            if err:
                err_html = (
                    f'<div title="{_escape_attr(err)}" '
                    f'style="font-size:10px; '
                    f'color:{C["danger"]}; margin-top:2px; '
                    f'line-height:1.3; white-space:nowrap; '
                    f'overflow:hidden; text-overflow:ellipsis; '
                    f'max-width:130px;">{_escape_html(err)}</div>'
                )
            result_html = (
                f'<div>'
                f'<span style="display:inline-flex; '
                f'align-items:center; gap:6px;">'
                f'<span style="width:8px; height:8px; '
                f'border-radius:50%; background:{C["danger"]}; '
                f'display:inline-block; '
                f'animation:pulse-dot 1.6s infinite;"></span>'
                f'<span style="font-size:11px; '
                f'color:{C["danger"]}; font-weight:700;">'
                f'Failed</span></span>'
                f'{err_html}'
                f'</div>'
            )
        else:
            result_html = (
                f'<span style="font-size:12px; '
                f'color:{C["text_hint"]};">—</span>'
            )
        ui.html(result_html)

        # Inserted
        ins_text = "—" if inserted is None else f"+{inserted}"
        ins_color = (
            C["text_hint"] if inserted is None else C["text"]
        )
        ui.html(
            f'<span style="text-align:right; font-size:13px; '
            f'font-weight:700; color:{ins_color}; '
            f'font-variant-numeric:tabular-nums;">'
            f'{ins_text}</span>'
        )

        # Action: Sync button (disabled when vessel isn't live)
        with ui.element("div").style(
            "display:flex; justify-content:flex-end;"
        ):
            _native_button(
                label="Sync", icon="sync",
                on_click=(
                    None if not live
                    else (lambda vid=v["id"]: _run_vessel_sync(vid))
                ),
                style=(
                    _BTN_SM_DEFAULT if live
                    else _BTN_SM_DISABLED
                ) + (
                    " cursor:pointer;" if live
                    else " cursor:not-allowed;"
                ) + " gap:4px;",
                disabled=not live,
                tooltip=(
                    None if live
                    else "Enable live monitoring to sync this vessel."
                ),
            )


# ──────────────────────────────────────────────────────────────────
# Formatting helpers
# ──────────────────────────────────────────────────────────────────

def _parse_trigger(trigger_repr: str) -> tuple[str, str]:
    """Translate APScheduler's `str(trigger)` into a (TYPE, every)
    pair the table can render. Public wrapper around
    `_parse_trigger_inner` that catches any unexpected exception
    and returns a safe fallback rather than letting a parse bug
    take down the whole scheduler page."""
    try:
        return _parse_trigger_inner(trigger_repr)
    except Exception:
        # Don't let an exotic trigger expression crash the page.
        return ("—", str(trigger_repr) if trigger_repr else "")


def _parse_trigger_inner(trigger_repr: str) -> tuple[str, str]:
    """Translate APScheduler's `str(trigger)` into a (TYPE, every)
    pair the table can render.

    Inputs we see in practice:
        "interval[0:30:00]"                 → ("INTERVAL", "30 min")
        "interval[1:00:00]"                 → ("INTERVAL", "1 h")
        "interval[1 day, 0:00:00]"          → ("INTERVAL", "1 day")
        "cron[hour='2', minute='0']"        → ("CRON", "02:00")
        "cron[hour='2,14', minute='0']"     → ("CRON", "02:00, 14:00")
        "cron[hour='*/6', minute='0']"      → ("CRON", "every 6 h")
        "date[2026-05-22 15:30:00 UTC]"     → ("DATE", "2026-05-22 15:30")
        anything unexpected                 → ("—", trigger_repr)

    Returns ("—", "") if the input is empty.

    Robustness note: cron values can be comma-separated lists
    ("2,14"), ranges ("9-17"), steps ("*/6"), or "*". Treat the
    whole expression as opaque text once it contains anything
    other than a plain integer, and just stitch the hour + minute
    expressions together without trying to int() them.
    """
    if not trigger_repr:
        return ("—", "")
    s = trigger_repr.strip()

    # ── Interval triggers ────────────────────────────────────
    m = re.match(r"interval\[(.+?)\]\s*$", s)
    if m:
        body = m.group(1).strip()
        if "," in body:
            # e.g. "1 day, 0:00:00" or "1 day, 1:00:00"
            parts = [p.strip() for p in body.split(",")]
            time_part = parts[-1]
            if time_part == "0:00:00":
                return ("INTERVAL", parts[0])
            return ("INTERVAL", f"{parts[0]} + {time_part}")
        # e.g. "0:30:00" / "1:00:00" / "12:00:00"
        if ":" in body:
            try:
                hh, mm, ss = body.split(":")
                hh, mm, ss = int(hh), int(mm), int(ss)
                if hh == 0 and mm > 0:
                    return ("INTERVAL", f"{mm} min")
                if mm == 0 and hh > 0:
                    return ("INTERVAL", f"{hh} h")
                return ("INTERVAL", f"{hh}h {mm}m")
            except ValueError:
                pass
        return ("INTERVAL", body)

    # ── Cron triggers ────────────────────────────────────────
    m = re.match(r"cron\[(.+?)\]\s*$", s)
    if m:
        body = m.group(1)
        hour_m = re.search(r"hour='([^']+)'", body)
        min_m = re.search(r"minute='([^']+)'", body)
        hour_expr = hour_m.group(1) if hour_m else "*"
        min_expr = min_m.group(1) if min_m else "0"

        # Detect "every N h" pattern via */N.
        step_m = re.fullmatch(r"\*/(\d+)", hour_expr)
        if step_m and min_expr in ("0", "*"):
            return ("CRON", f"every {step_m.group(1)} h")

        # Try to render as one or more HH:MM tuples. If every
        # component is a plain integer we can format cleanly;
        # otherwise fall back to showing the raw expression.
        try:
            mins = [
                int(p.strip()) for p in min_expr.split(",")
            ] if "," in min_expr else (
                [int(min_expr)] if min_expr.strip().isdigit()
                else None
            )
            hours = [
                int(p.strip()) for p in hour_expr.split(",")
            ] if "," in hour_expr else (
                [int(hour_expr)] if hour_expr.strip().isdigit()
                else None
            )
            if mins is not None and hours is not None:
                # Cartesian product would be wrong (cron doesn't
                # multiply the lists like that); cron fires when
                # BOTH match. For display purposes, if minutes is
                # a single value we just enumerate the hours; if
                # both are multi-value we show the raw expression.
                if len(mins) == 1:
                    hh_strs = [
                        f"{h:02d}:{mins[0]:02d}" for h in hours
                    ]
                    return ("CRON", ", ".join(hh_strs))
        except (ValueError, AttributeError):
            pass

        # Anything we couldn't simplify: show raw "hour=X min=Y"
        return ("CRON", f"hour={hour_expr} min={min_expr}")

    # ── Date triggers ────────────────────────────────────────
    m = re.match(r"date\[(.+?)\]\s*$", s)
    if m:
        body = m.group(1).strip()
        # Trim seconds + tz for a tidier table display.
        # e.g. "2026-05-22 15:30:00 UTC" → "2026-05-22 15:30"
        short = re.match(
            r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})", body,
        )
        return ("DATE", short.group(1) if short else body)

    return ("—", s)


def _format_next_run(iso: str | None) -> str:
    """Short relative description of the next run time."""
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso
    now = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = dt - now
    secs = delta.total_seconds()
    if secs < 0:
        return "imminent"
    if secs < 60:
        return f"in {int(secs)}s"
    if secs < 3600:
        return f"in {int(secs // 60)} min"
    if secs < 86400:
        return f"in {secs / 3600:.1f} h"
    return f"in {secs / 86400:.1f} d"


def _format_attempt_time(iso: str | None) -> str:
    """Format a sync-attempt timestamp for the table.

    Returns "never" for null, "Nm ago" / "N.Nh ago" / "N.Nd ago"
    for recent timestamps, or the ISO date+time for old ones.
    """
    if not iso:
        return "never"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return iso
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    delta = (now - dt).total_seconds()
    if delta < 0:
        return dt.strftime("%Y-%m-%d %H:%M")
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{delta / 3600:.1f} h ago"
    if delta < 86400 * 7:
        return f"{delta / 86400:.1f} d ago"
    return dt.strftime("%Y-%m-%d")


def _native_button(
    *,
    label: str,
    on_click,
    style: str,
    icon: str | None = None,
    icon_right: bool = False,
    disabled: bool = False,
    tooltip: str | None = None,
) -> None:
    """Render a native <button> with a click handler.

    Why not ui.button? Quasar's QBtn paints its background using
    the `color` prop, defaulting to 'primary' (blue). Our inline
    `style="background:#fff;..."` is overridden by Quasar's own
    CSS specificity, which is why every "white" button on this
    page was coming out blue. The native <button> respects inline
    styles directly because nothing layered on top of it.

    Click handling: we route the DOM 'click' event back to
    `on_click`. When `disabled=True`, we set the HTML disabled
    attribute via pointer-events:none in the style (functionally
    equivalent for our purposes) and skip wiring the handler.
    `tooltip` becomes a `title` attribute on the button.
    """
    extra_style = " display:inline-flex; align-items:center;"
    if disabled:
        extra_style += " pointer-events:none;"
    btn = ui.element("button").style(style + extra_style)

    if tooltip:
        # ui.element exposes ._props to set HTML attributes that
        # survive the JSON round-trip to the browser.
        btn._props["title"] = tooltip

    icon_html = ""
    if icon:
        icon_html = (
            f'<span class="material-icons-outlined" '
            f'style="font-size:14px;">{icon}</span>'
        )
    parts: list[str] = []
    if icon and not icon_right:
        parts.append(icon_html)
    parts.append(f'<span>{_escape_html(label)}</span>')
    if icon and icon_right:
        parts.append(icon_html)
    with btn:
        ui.html("".join(parts))

    if not disabled and on_click is not None:
        btn.on("click", lambda _e: on_click())


def _escape_html(s) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _escape_attr(s) -> str:
    return _escape_html(s).replace('"', "&quot;")


# ──────────────────────────────────────────────────────────────────
# Action handlers (preserved from previous version, with the
# ui.notification fix already applied)
# ──────────────────────────────────────────────────────────────────

async def _run_vessel_sync(vessel_id: int) -> None:
    """Per-row Sync button."""
    n = ui.notification(
        f"Syncing vessel {vessel_id}…",
        type="ongoing", timeout=None, spinner=True,
    )
    result = await run.io_bound(trigger_sync_now, vessel_id)
    n.dismiss()
    if result.get("success"):
        ui.notify(
            f"Sync complete (vessel {vessel_id}).",
            type="positive",
        )
    else:
        ui.notify(
            f"Sync failed: {result.get('error', 'unknown')}",
            type="negative", timeout=8000,
        )
    ui.navigate.to("/admin/scheduler")


async def _run_fleet_sync() -> None:
    """Top-bar 'Sync all live vessels' + per-job 'Run' for
    vessel_sync."""
    n = ui.notification(
        "Running fleet sync — this may take a moment…",
        type="ongoing", timeout=None, spinner=True,
    )
    result = await run.io_bound(trigger_sync_now, None)
    n.dismiss()
    if result.get("success"):
        ui.notify(
            f"Fleet sync done — {result['synced']} succeeded.",
            type="positive",
        )
    else:
        ui.notify(
            f"Fleet sync: {result['synced']} succeeded, "
            f"{result['failed']} failed.",
            type="warning", timeout=8000,
        )
    ui.navigate.to("/admin/scheduler")


async def _run_fleet_detection() -> None:
    """Top-bar 'Run detection' + per-job 'Run' for well_detection."""
    n = ui.notification(
        "Running detection on all vessels…",
        type="ongoing", timeout=None, spinner=True,
    )
    result = await run.io_bound(trigger_detection_now, None)
    n.dismiss()
    if result.get("success"):
        ui.notify("Detection complete.", type="positive")
    else:
        ui.notify(
            f"Detection: {result.get('error', 'failed')}",
            type="negative", timeout=8000,
        )
    ui.navigate.to("/admin/scheduler")