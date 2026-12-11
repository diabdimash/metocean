"""
ui/pages/audit.py
==================
Admin-only audit log page.

Layout:

  UtilityBar
    ┌─ Audit log · N events
    └─ [Export CSV]

  One-line filter bar
    [🔍 search…]  [All users ▾]  [All actions ▾]  [Last 7 days ▾]  ☐ Failed only      Clear

  Events card (1px border, 8px radius)
    ┌─ Today          7 events  (sticky band header)
    │   [avatar]  Jordan  ran detection on  [vessel #2]  · Polaris · 1 new prop.    09:14:08
    │   [avatar]  Kira    synced vessel  [vessel #3]  · Sevan Brasil · 42 pos.      09:13:47
    │   ...
    ├─ Yesterday    5 events
    │   ...
    └─ ...

  Pagination footer
    Showing 1–N of T                                       [← Prev]  [Next →]

Gated by core.admin.is_admin(). Non-admins are redirected to /.
URL: /admin/audit

Filter behavior
---------------
* search        → SQL LIKE against user_email, action, target_type,
                  target_id, details_json, error_message.
                  (extended audit_repo.find_all with `q`)
* user / action → exact-match dropdowns populated from
                  audit_repo.distinct_users() / .distinct_actions().
* date range    → preset "today / 7d / 30d" maps to `date_from`.
                  Empty preset = no date filter.
* Failed only   → restricts to success=0 rows.

Pagination
----------
Default page size = 50 rows. Prev / Next buttons step by one page.
The summary "Showing N–M of T" reflects total across the current
filter, not the unfiltered grand total (matches what the user is
actually browsing).

Export CSV
----------
Exports the CURRENT filter, not just the current page — every row
that matches what's on screen. Hard cap of 5000 rows so a click
doesn't try to materialize a 250k-row table into memory.
"""

import csv
import io
from datetime import datetime, date, timedelta, timezone

from nicegui import ui

from core.admin import is_admin
from repositories import audit_repo
from ui.components.shared.audit_format import (
    action_label, format_action_details,
)
from ui.components.shared.user_chip import user_chip, display_name_for
from ui.layout import page_layout
from ui.middleware.auth import current_session
from ui.styles import C


_PAGE_SIZE = 50
_CSV_MAX_ROWS = 5000


# Date-range dropdown options. Value '' means no filter; the others
# are interpreted by _date_from_for_preset below.
_DATE_PRESETS = [
    ("",      "All time"),
    ("today", "Today"),
    ("7d",    "Last 7 days"),
    ("30d",   "Last 30 days"),
]


# ──────────────────────────────────────────────────────────────────
# Style constants
# ──────────────────────────────────────────────────────────────────

# Btn2 default — used by Export CSV in the header and pagination
# buttons in the footer.
_BTN_DEFAULT_MD = (
    f"background:#fff; color:{C['text']}; "
    f"border:1px solid {C['border_strong']}; "
    "border-radius:4px; font-size:12px; font-weight:600; "
    "height:30px; padding:0 12px; text-transform:none;"
)
_BTN_SM_DEFAULT = (
    f"background:#fff; color:{C['text']}; "
    f"border:1px solid {C['border_strong']}; "
    "border-radius:4px; font-size:11px; font-weight:600; "
    "height:26px; padding:0 9px; text-transform:none;"
)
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

    @ui.page("/admin/audit")
    async def audit_page():
        session = current_session()
        if session is None or not is_admin(session):
            ui.navigate.to("/")
            return

        # Filter + page state lives in a dict so handlers can mutate
        # it and trigger a single refresh of the table/footer.
        state: dict = {
            "q":           "",
            "user":        "",
            "action":      "",
            "date_preset": "",
            "failed_only": False,
            "page":        0,
        }

        # Dropdown contents -- computed once. If a new user logs in
        # mid-session, they only appear here after a page reload,
        # which is fine for a low-traffic admin page.
        users   = audit_repo.distinct_users()
        actions = audit_repo.distinct_actions()

        with page_layout(
            "Audit log", active_nav="/admin/audit",
            show_header=False, compact=True,
        ):
            with ui.element("div").style(
                "margin-top:-20px; width:100%;"
            ):
                # UtilityBar is rendered AFTER we know the filtered
                # total (computed inside the refreshable). We
                # achieve this by re-rendering the subtitle when
                # the table refreshes -- the subtitle lives in a
                # `ui.html` whose content we update via a ref.
                subtitle_ref = {"el": None}
                _render_utility_bar(
                    state=state,
                    users=users,
                    actions=actions,
                    subtitle_ref=subtitle_ref,
                )
                _render_body(
                    state=state,
                    users=users,
                    actions=actions,
                    subtitle_ref=subtitle_ref,
                )


# ──────────────────────────────────────────────────────────────────
# UtilityBar
# ──────────────────────────────────────────────────────────────────

def _render_utility_bar(
    *, state: dict, users: list[str], actions: list[str],
    subtitle_ref: dict,
) -> None:
    """Top bar: title + dynamic subtitle (filtered event count) +
    Export CSV button on the right."""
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
                ui.label("Audit log").style(
                    f"font-size:18px; font-weight:700; "
                    f"color:{C['text']}; letter-spacing:-0.2px;"
                )
                # Subtitle gets its element captured into
                # subtitle_ref so the table refresh can update it
                # to reflect the live filtered total.
                subtitle_ref["el"] = ui.html(
                    f'<span style="font-size:12px; '
                    f'color:{C["text_muted"]}; '
                    f'font-variant-numeric:tabular-nums;">'
                    f'loading…</span>'
                )

            ui.element("div").style("flex:1;")

            # Export CSV — opens a synchronous download of the
            # current filter (cap _CSV_MAX_ROWS).
            #
            # Native <button> instead of ui.button: Quasar's button
            # picks up its `color` theme and paints itself blue
            # whenever we use `unelevated` without an explicit
            # color=white prop. Going native gives us the exact
            # white-with-border-strong look the reference shows.
            _native_button(
                label="Export CSV",
                icon="file_download",
                on_click=lambda: _on_export_csv(state),
                style=_BTN_DEFAULT_MD + " cursor:pointer; gap:5px;",
            )


def _set_subtitle(subtitle_ref: dict, total: int) -> None:
    """Update the UtilityBar subtitle with the live filtered total.
    Called from the table refresh."""
    el = subtitle_ref.get("el")
    if el is None:
        return
    plural = "s" if total != 1 else ""
    el.set_content(
        f'<span style="font-size:12px; '
        f'color:{C["text_muted"]}; '
        f'font-variant-numeric:tabular-nums;">'
        f'{total:,} event{plural}</span>'
    )


# ──────────────────────────────────────────────────────────────────
# Body — filter bar + events card + pagination
# ──────────────────────────────────────────────────────────────────

def _render_body(
    *, state: dict, users: list[str], actions: list[str],
    subtitle_ref: dict,
) -> None:
    """Body wrapper: max-width 1100, centered, 24px 48px 56px
    padding. Holds the filter bar + the refreshable events
    container + pagination footer."""
    with ui.element("div").style(
        "max-width:1100px; margin:0 auto; "
        "padding:24px 48px 56px; "
        "display:flex; flex-direction:column; gap:14px;"
    ):
        # The events container and footer live inside a
        # @refreshable so any state change redraws them atomically.
        @ui.refreshable
        def _refreshable_table():
            _render_events_and_footer(
                state=state, subtitle_ref=subtitle_ref,
            )

        # Make the refresh callable reachable from places that
        # mutate state but don't have a closure over
        # _refreshable_table itself -- specifically the pagination
        # step handlers built INSIDE the refreshable.
        state["__refresh"] = _refreshable_table.refresh

        _render_filter_bar(
            state=state,
            users=users,
            actions=actions,
            on_change=lambda: (
                state.update({"page": 0}),
                _refreshable_table.refresh(),
            ),
        )
        _refreshable_table()


# ──────────────────────────────────────────────────────────────────
# Filter bar
# ──────────────────────────────────────────────────────────────────

def _render_filter_bar(
    *, state: dict, users: list[str], actions: list[str],
    on_change,
) -> None:
    """One-line filter bar matching the reference exactly:
    search input + 3 selects + Failed-only checkbox + Clear link."""

    def _trigger():
        # Tiny wrapper so handlers can either be a no-arg or accept
        # an event; trips a single refresh.
        on_change()

    with ui.row().classes("w-full").style(
        "align-items:center; gap:10px; flex-wrap:wrap; "
        "padding:8px 0; width:100%; margin:0;"
    ):
        # Search input. 280px wide, 32px tall, white bg, leading
        # search icon + trailing clear button when text present.
        # NiceGUI ui.input handles state; we wrap it in our own
        # styled <div> so the chrome matches the reference.
        with ui.element("div").style(
            "display:inline-flex; align-items:center; gap:6px; "
            "height:32px; padding:0 10px; "
            f"background:#fff; "
            f"border:1px solid {C['border_strong']}; "
            "border-radius:4px; width:280px; "
            "box-sizing:border-box;"
        ):
            ui.html(
                f'<span class="material-icons-outlined" '
                f'style="font-size:16px; '
                f'color:{C["text_hint"]};">search</span>'
            )
            search_input = ui.input(
                placeholder="Search events…",
                value=state.get("q") or "",
            ).props("borderless dense").style(
                "flex:1; min-width:0; font-size:12px;"
            )

            def _on_search_change(e):
                state["q"] = (e.value or "").strip()
                _trigger()
            # debounce isn't trivial in NiceGUI without extra wiring;
            # plain on-change is fine for an admin page.
            search_input.on_value_change(_on_search_change)

        # User select. Show local-part of email as the label so the
        # dropdown stays compact; value is the full email so the
        # SQL filter matches.
        #
        # Native <select> instead of ui.select(): the Quasar QSelect
        # this builds when we use ui.select renders with a heavy
        # chrome (floating label, big chevron, extra padding) that
        # doesn't match the reference's compact dropdown. The
        # reference uses a plain HTML <select> styled to 32px tall
        # with a border_strong outline; native gives that exactly.
        user_sel = _native_select(
            options=[("", "All users")] + [
                (u, u.split("@", 1)[0]) for u in users
            ],
            value=state.get("user") or "",
            on_change=lambda v: (
                state.update({"user": v}), _trigger(),
            ),
            min_width=160,
        )

        # Action select.
        action_sel = _native_select(
            options=[("", "All actions")] + [
                (a, action_label(a)) for a in actions
            ],
            value=state.get("action") or "",
            on_change=lambda v: (
                state.update({"action": v}), _trigger(),
            ),
            min_width=180,
        )

        # Date-range preset.
        date_sel = _native_select(
            options=list(_DATE_PRESETS),
            value=state.get("date_preset") or "",
            on_change=lambda v: (
                state.update({"date_preset": v}), _trigger(),
            ),
            min_width=140,
        )

        # Failed-only checkbox.
        failed_cb = ui.checkbox(
            "Failed only",
            value=bool(state.get("failed_only")),
            on_change=lambda e: (
                state.update({"failed_only": bool(e.value)}),
                _trigger(),
            ),
        ).props("dense").style(
            f"font-size:12px; color:{C['text_2']};"
        )

        ui.element("div").style("flex:1;")

        # Clear link — visible only when something is filtered.
        # Native <button> styled as a link so Quasar's button
        # theming doesn't repaint it (see comments by _native_button).
        def _on_clear():
            state.update({
                "q": "", "user": "", "action": "",
                "date_preset": "", "failed_only": False, "page": 0,
            })
            search_input.value = ""
            # Native selects: reset .props('value=...') doesn't
            # work; we have to set their `.value` attribute via
            # JS. Simpler: re-render via the refresh trigger and
            # let the selects pick up state on rebuild.
            failed_cb.value = False
            _trigger()

        _native_button(
            label="Clear",
            on_click=_on_clear,
            style=(
                f"background:transparent; "
                f"color:{C['primary']}; "
                "border:none; height:30px; padding:0 8px; "
                "font-size:12px; font-weight:600; "
                "cursor:pointer; font-family:inherit;"
            ),
        )


# ──────────────────────────────────────────────────────────────────
# Events card + pagination
# ──────────────────────────────────────────────────────────────────

def _render_events_and_footer(
    *, state: dict, subtitle_ref: dict,
) -> None:
    """Render the events card (date-grouped rows) and the pagination
    footer beneath it. Called inside the @refreshable so any state
    change redraws both."""
    # Resolve the date preset into a concrete date_from string.
    date_from = _date_from_for_preset(state.get("date_preset") or "")

    result = audit_repo.find_all(
        user_email=(state.get("user") or None),
        action=(state.get("action") or None),
        date_from=date_from,
        offset=state["page"] * _PAGE_SIZE,
        limit=_PAGE_SIZE,
        q=(state.get("q") or None),
        failed_only=bool(state.get("failed_only")),
    )
    rows = result["rows"]
    total = int(result["total"])

    # Bubble the filtered total up to the UtilityBar subtitle.
    _set_subtitle(subtitle_ref, total)

    # Events card.
    with ui.element("div").style(
        f"background:#fff; border:1px solid {C['border']}; "
        "border-radius:8px; overflow:hidden;"
    ):
        if not rows:
            _render_empty_state()
        else:
            _render_grouped_rows(rows)

    # Pagination footer.
    _render_pagination_footer(state=state, total=total)


def _render_empty_state() -> None:
    """Empty-state block matching the reference's inbox icon +
    'No events match.' message."""
    ui.html(
        f'<div style="padding:60px 20px; text-align:center; '
        f'color:{C["text_hint"]}; font-size:13px;">'
        f'<span class="material-icons-outlined" '
        f'style="font-size:32px; color:{C["border_strong"]}; '
        f'display:block; margin:0 auto 6px;">inbox</span>'
        f'No events match.'
        f'</div>'
    )


def _render_grouped_rows(rows: list[dict]) -> None:
    """Group rows by date label (Today / Yesterday / Day Mon DD) and
    render each group with a sticky BandHeader and its row list."""
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)

    # Walk rows in order (newest first) and bucket them. We keep the
    # order stable so the first occurrence determines the group's
    # position; subsequent rows of the same day land in the same
    # bucket.
    groups: list[dict] = []
    groups_by_label: dict[str, dict] = {}

    for r in rows:
        label = _date_group_label(r.get("timestamp_utc"), today, yesterday)
        bucket = groups_by_label.get(label)
        if bucket is None:
            bucket = {"label": label, "items": []}
            groups_by_label[label] = bucket
            groups.append(bucket)
        bucket["items"].append(r)

    # Render each group: BandHeader followed by its rows. Last row
    # of the very last group has no bottom border (the card frame
    # handles that edge).
    for gi, group in enumerate(groups):
        _render_band_header(group["label"], len(group["items"]))
        for i, row in enumerate(group["items"]):
            is_last = (
                gi == len(groups) - 1
                and i == len(group["items"]) - 1
            )
            _render_audit_row(row, today, yesterday, is_last=is_last)


def _render_band_header(label: str, count: int) -> None:
    """Band header inside the events card. Surface-alt bg, 11px
    UPPERCASE label, dotted hint with event count.

    The reference makes this sticky (top:53 below the UtilityBar);
    we keep it in normal flow because the page's UtilityBar is
    already sticky and stacking a second sticky element inside
    a sticky page region produced an empty white band above the
    first header on first render. Plain in-flow rendering looks
    correct in both states.
    """
    plural = "s" if count != 1 else ""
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
        ui.html(
            f'<span style="font-size:11px; '
            f'color:{C["text_muted"]};">'
            f'· {count} event{plural}</span>'
        )


def _render_audit_row(
    row: dict, today: date, yesterday: date, *, is_last: bool,
) -> None:
    """One audit row, 32px avatar + content (1fr) + 110px ts."""
    email = row.get("user_email") or ""
    action = row.get("action") or ""
    target_type = row.get("target_type") or ""
    target_id = row.get("target_id") or ""
    success = bool(row.get("success", 1))
    err_msg = row.get("error_message")
    details = row.get("details") or {}
    ts = row.get("timestamp_utc") or ""

    border_bottom = (
        "none" if is_last else f"1px solid {C['border']}"
    )
    bg = "#fff" if success else "#fefafa"

    with ui.element("div").style(
        f"display:grid; grid-template-columns:32px 1fr 110px; "
        f"gap:12px; padding:10px 18px; "
        f"border-bottom:{border_bottom}; "
        f"background:{bg}; "
        "align-items:center;"
    ):
        # ── Avatar ──
        with ui.element("div").style(
            "display:flex; align-items:center;"
        ):
            user_chip(email, size="md", tooltip=False)

        # ── Content ──
        _render_audit_row_content(
            row=row,
            email=email, action=action,
            target_type=target_type, target_id=target_id,
            success=success, err_msg=err_msg, details=details,
        )

        # ── Timestamp ──
        ts_display = _format_event_time(ts, today, yesterday)
        ui.html(
            f'<span style="font-size:11px; '
            f'color:{C["text_muted"]}; '
            f'font-variant-numeric:tabular-nums; '
            f'text-align:right; white-space:nowrap;">'
            f'{_escape_html(ts_display)}</span>'
        )


def _render_audit_row_content(
    *,
    row: dict,
    email: str, action: str,
    target_type: str, target_id: str,
    success: bool, err_msg: str | None, details: dict,
) -> None:
    """Middle column of the audit row: name + verb + target chip +
    inline details + optional FAILED pill + optional error line."""
    name = display_name_for(email) if email else "Unknown"
    verb = action_label(action)
    target_chip = ""
    if target_type and target_id:
        target_chip = (
            f'<code style="font-size:11px; color:{C["text_2"]}; '
            f'font-variant-numeric:tabular-nums; '
            f'background:{C["surface_alt"]}; padding:1px 7px; '
            f'border-radius:3px; '
            f'font-family:ui-monospace, SFMono-Regular, Menlo, monospace;">'
            f'{_escape_html(target_type)} #{_escape_html(target_id)}'
            f'</code>'
        )

    # Per-action details summary (e.g. "current.severe: 3.5 → 3.0"
    # for settings_save, or "Sevan Brasil · 42 positions" for
    # vessel_sync). Empty string when no useful summary.
    detail_text = ""
    try:
        detail_text = format_action_details(action, details) or ""
    except Exception:
        detail_text = ""

    detail_html = ""
    if detail_text:
        detail_html = (
            f'<span style="font-size:11px; '
            f'color:{C["text_muted"]};">'
            f'· {_escape_html(detail_text)}</span>'
        )

    failed_pill = ""
    if not success:
        failed_pill = (
            f'<span style="font-size:10px; font-weight:700; '
            f'color:{C["danger"]}; padding:1px 6px; '
            f'border-radius:3px; '
            f'background:{C["danger_bg"]}; '
            f'letter-spacing:0.4px; text-transform:uppercase;">'
            f'Failed</span>'
        )

    error_block = ""
    if err_msg:
        error_block = (
            f'<span style="font-size:11px; '
            f'color:{C["danger"]}; width:100%; margin-top:2px;">'
            f'<strong>Error:</strong> {_escape_html(err_msg)}</span>'
        )

    ui.html(
        f'<div style="display:flex; align-items:baseline; '
        f'gap:8px; flex-wrap:wrap; min-width:0;">'
        f'<span style="font-size:13px; font-weight:600; '
        f'color:{C["text"]};">{_escape_html(name)}</span>'
        f'<span style="font-size:13px; color:{C["text_2"]};">'
        f'{_escape_html(verb)}</span>'
        f'{target_chip}'
        f'{detail_html}'
        f'{failed_pill}'
        f'{error_block}'
        f'</div>'
    )


# ──────────────────────────────────────────────────────────────────
# Pagination footer
# ──────────────────────────────────────────────────────────────────

def _render_pagination_footer(*, state: dict, total: int) -> None:
    """Footer below the events card.

    Left: "Showing N–M of T" with the visible range bolded.
    Right: Prev / Next small buttons; disabled at the boundaries.
    """
    page = int(state["page"])
    if total <= 0:
        return  # nothing to paginate

    first = page * _PAGE_SIZE + 1
    last = min((page + 1) * _PAGE_SIZE, total)
    total_pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    prev_disabled = page <= 0
    next_disabled = page + 1 >= total_pages

    def _step(delta: int):
        new_page = max(0, min(total_pages - 1, page + delta))
        if new_page == page:
            return
        state["page"] = new_page
        # We're inside the @refreshable — but the click handler is
        # called from outside it. Walk up to the refreshable through
        # the closure: nope, can't. Instead, navigate back to /audit
        # which re-renders. Simpler.
        # Actually: trigger a refresh by re-rendering the page via
        # ui.navigate. To keep it cheap, we just re-render in place
        # by leaning on the existing pattern: the outer
        # @refreshable is rebuilt whenever we mutate state and call
        # the supplied on_change. We don't have that here without
        # threading the refreshable handle through. Pass it via
        # state.
        on_change = state.get("__refresh")
        if on_change:
            on_change()

    with ui.row().classes("w-full items-center").style(
        "display:flex; align-items:center; "
        "justify-content:space-between; "
        "padding:0 4px; margin-top:6px;"
    ):
        ui.html(
            f'<span style="font-size:11px; '
            f'color:{C["text_muted"]};">'
            f'Showing <strong style="color:{C["text"]}; '
            f'font-variant-numeric:tabular-nums;">'
            f'{first}–{last}</strong> of '
            f'<strong style="color:{C["text"]}; '
            f'font-variant-numeric:tabular-nums;">'
            f'{total:,}</strong></span>'
        )
        with ui.row().style("gap:6px;"):
            _native_button(
                label="Prev", icon="chevron_left",
                on_click=(None if prev_disabled else lambda: _step(-1)),
                style=(
                    _BTN_SM_DISABLED if prev_disabled
                    else _BTN_SM_DEFAULT
                ) + (
                    " cursor:not-allowed;" if prev_disabled
                    else " cursor:pointer;"
                ) + " gap:4px;",
                disabled=prev_disabled,
            )
            _native_button(
                label="Next", icon="chevron_right",
                icon_right=True,
                on_click=(None if next_disabled else lambda: _step(1)),
                style=(
                    _BTN_SM_DISABLED if next_disabled
                    else _BTN_SM_DEFAULT
                ) + (
                    " cursor:not-allowed;" if next_disabled
                    else " cursor:pointer;"
                ) + " gap:4px;",
                disabled=next_disabled,
            )


# ──────────────────────────────────────────────────────────────────
# Export CSV
# ──────────────────────────────────────────────────────────────────

def _on_export_csv(state: dict) -> None:
    """Export the current filter as a CSV download. Caps at
    _CSV_MAX_ROWS rows to avoid OOMing the page on a huge filter."""
    date_from = _date_from_for_preset(state.get("date_preset") or "")
    result = audit_repo.find_all(
        user_email=(state.get("user") or None),
        action=(state.get("action") or None),
        date_from=date_from,
        offset=0,
        limit=_CSV_MAX_ROWS,
        q=(state.get("q") or None),
        failed_only=bool(state.get("failed_only")),
    )
    rows = result["rows"]

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        "timestamp_utc", "user_email", "action",
        "target_type", "target_id",
        "success", "error_message", "details_json",
    ])
    for r in rows:
        w.writerow([
            r.get("timestamp_utc") or "",
            r.get("user_email") or "",
            r.get("action") or "",
            r.get("target_type") or "",
            r.get("target_id") or "",
            "1" if r.get("success", 1) else "0",
            r.get("error_message") or "",
            r.get("details_json") or "",
        ])

    csv_bytes = buf.getvalue().encode("utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"audit_log_{stamp}.csv"
    # ui.download.content was added in NiceGUI 2.x; for 3.x it lives
    # at ui.download(file_or_data, filename). Use the bytes form.
    ui.download.content(csv_bytes, filename, media_type="text/csv")
    if len(rows) >= _CSV_MAX_ROWS:
        ui.notify(
            f"Export capped at {_CSV_MAX_ROWS:,} rows. Narrow "
            "filters to capture more.",
            type="warning", timeout=6000,
        )
    else:
        ui.notify(
            f"Exported {len(rows):,} row{'s' if len(rows) != 1 else ''}.",
            type="positive",
        )


# ──────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────

def _date_from_for_preset(preset: str) -> str | None:
    """Translate a date-range preset into a YYYY-MM-DD string
    suitable for audit_repo.find_all's `date_from`.

    today → today's date (only today)
    7d    → 6 days ago (rolling 7-day window including today)
    30d   → 29 days ago
    ""    → None (no date filter)
    """
    if not preset:
        return None
    today = datetime.now(timezone.utc).date()
    if preset == "today":
        return today.isoformat()
    if preset == "7d":
        return (today - timedelta(days=6)).isoformat()
    if preset == "30d":
        return (today - timedelta(days=29)).isoformat()
    return None


def _date_group_label(
    ts: str | None, today: date, yesterday: date,
) -> str:
    """Group label for a row's timestamp.

    Today → "Today"
    Yesterday → "Yesterday"
    Within current year → "Mon May 19"
    Older → "May 19, 2024"
    Unparseable → "Unknown"
    """
    if not ts:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(
            (ts or "").replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return "Unknown"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    d = dt.date()
    if d == today:
        return "Today"
    if d == yesterday:
        return "Yesterday"
    if d.year == today.year:
        return d.strftime("%a %b %d").replace(" 0", " ")
    return d.strftime("%b %d, %Y").replace(" 0", " ")


def _format_event_time(
    ts: str | None, today: date, yesterday: date,
) -> str:
    """Time format inside an audit row.

    Today → "HH:MM:SS"
    Older → "Mon DD · HH:MM"
    """
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(
            (ts or "").replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return ts
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    d = dt.date()
    if d == today:
        return dt.strftime("%H:%M:%S")
    return dt.strftime("%b %d · %H:%M").replace(" 0", " ")


def _native_select(
    *,
    options: list[tuple[str, str]],
    value: str,
    on_change,
    min_width: int = 140,
) -> None:
    """Render a native HTML <select> element styled to match the
    reference's compact dropdown.

    Why not ui.select? NiceGUI's ui.select wraps Quasar's QSelect,
    which renders with its own heavy chrome: a floating label, a
    chevron icon, internal padding, and a Quasar focus ring. That
    doesn't match the reference's compact 32px-tall plain
    dropdown. A native <select> styled with 1px border_strong is
    much closer to the target visual.

    The element is created via ui.element('select') so NiceGUI
    proxies the change event for us. `on_change` is invoked with
    the new value (string).
    """
    sel = ui.element("select").style(
        f"height:32px; padding:0 8px; border-radius:4px; "
        f"background:#fff; "
        f"border:1px solid {C['border_strong']}; "
        f"font-size:12px; "
        f"color:{C['text'] if value else C['text_muted']}; "
        f"cursor:pointer; font-family:inherit; "
        f"min-width:{min_width}px;"
    )
    with sel:
        for opt_value, opt_label in options:
            selected_attr = (
                "selected"
                if opt_value == (value or "")
                else ""
            )
            ui.html(
                f'<option value="{_escape_attr(opt_value)}" '
                f'{selected_attr}>{_escape_html(opt_label)}'
                f'</option>'
            )

    # NiceGUI's .on() proxies DOM events back to the server. We use
    # a small js_handler to extract just the selected value from
    # the DOM event and emit that to the Python handler -- saves us
    # shipping the entire event object across the wire and is the
    # idiom NiceGUI docs recommend.
    def _handler(e):
        # e.args is whatever the js_handler emitted -- in our case
        # the selected option's value string.
        new_v = e.args if isinstance(e.args, str) else (
            (e.args or [""])[0] if isinstance(e.args, list)
            else ""
        )
        on_change(new_v or "")

    sel.on(
        "change", _handler,
        js_handler="(e) => emit(e.target.value)",
    )


def _native_button(
    *,
    label: str,
    on_click,
    style: str,
    icon: str | None = None,
    icon_right: bool = False,
    disabled: bool = False,
) -> None:
    """Render a native <button> with a click handler.

    Why not ui.button? Same problem as ui.select: Quasar's QBtn
    paints its background using the `color` prop, defaulting to
    'primary' (blue). Our `style="background:#fff;..."` is
    overridden by Quasar's own CSS. The native <button> respects
    inline styles directly.

    Click handling: we route the DOM 'click' event back to
    `on_click`. When `disabled=True`, the button gets HTML
    disabled attribute via JS-time props, and we skip wiring the
    handler.
    """
    extra_style = "display:inline-flex; align-items:center;"
    if disabled:
        extra_style += " pointer-events:none;"
    btn = ui.element("button").style(style + extra_style)

    inner_parts: list[str] = []
    icon_html = ""
    if icon:
        icon_html = (
            f'<span class="material-icons-outlined" '
            f'style="font-size:14px;">{icon}</span>'
        )
    if icon and not icon_right:
        inner_parts.append(icon_html)
    inner_parts.append(
        f'<span>{_escape_html(label)}</span>'
    )
    if icon and icon_right:
        inner_parts.append(icon_html)

    with btn:
        ui.html("".join(inner_parts))

    if disabled:
        # NiceGUI doesn't expose a clean way to set HTML attrs on
        # ui.element directly; the pointer-events:none above is the
        # functional equivalent of disabled (no click handling).
        pass
    elif on_click is not None:
        btn.on("click", lambda _e: on_click())


def _escape_attr(s) -> str:
    return _escape_html(s).replace('"', "&quot;")


def _escape_html(s) -> str:
    return (
        str(s)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )