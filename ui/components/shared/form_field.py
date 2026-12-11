"""
ui/components/shared/form_field.py
-----------------------------------
Form-input rendering primitives that match the app's current design
language — static label above, outlined input below, no Quasar
floating-label collision.

Background: Quasar's `outlined` + `dense` combo uses a floating
label that animates from inside the input into a notch in the
border. In dense mode the input is short and the floating label
has little vertical room to settle, so on some browsers it
overlaps the value text or sits half-inside/half-outside the
border — looks broken.

The fix is to drop the `label` prop entirely and render the label
as a plain ui.label above the input. The input then renders cleanly
with no internal label competing for space.

This module exposes:
    form_field(label, *, value, ...) -> ui.input
    form_select(label, *, options, value, ...) -> ui.select
    form_section(eyebrow, subtitle="")
    form_field_inline(label, value)   — static read-only display

Layout convention: each field is a ui.column with gap:4px so the
static label sits directly above its input with consistent vertical
rhythm. Inside a ui.row of width:100% the column expands; for
fixed-width fields the caller sets width on the column.
"""

from nicegui import ui

from ui.styles import C


# Visual constants for the field labels — uppercase eyebrow style,
# similar weight to the "WEATHER COVERAGE" eyebrows elsewhere.
_LABEL_STYLE = (
    f"font-size:11px; font-weight:600; "
    f"color:{C['text_muted']}; letter-spacing:0.2px;"
)
_LABEL_REQUIRED_STYLE = (
    f"font-size:11px; font-weight:600; "
    f"color:{C['text']}; letter-spacing:0.2px;"
)
_HELP_STYLE = (
    f"font-size:10px; color:{C['text_hint']}; "
    "margin-top:-2px;"
)


def form_field(
    label: str,
    *,
    value: str | float | int = "",
    placeholder: str = "",
    required: bool = False,
    help_text: str = "",
    input_type: str | None = None,
    width: str = "100%",
) -> "ui.input":
    """Render a labeled input field. Returns the ui.input instance.

    Args:
        label: text shown above the input (no floating-label tricks).
        value: initial value.
        placeholder: placeholder shown inside the empty input.
        required: if True, the label gets a red asterisk and darker
                  color so the user sees what they MUST fill in.
        help_text: small muted text below the input (e.g.
                   "YYYY-MM-DD", "10–100").
        input_type: passed as `type=` prop. Use "number" for numeric
                    fields so mobile shows the number keypad.
        width: CSS width string applied to the wrapping column.
                Default 100% fills the parent. For a half-width
                field inside a row, pass "calc(50% - 5px)" or use
                flex layout on the parent.

    Returns:
        The underlying ui.input — read .value at submit time.
    """
    with ui.column().style(
        f"gap:4px; width:{width};"
    ):
        # Label row: text + optional required asterisk.
        if required:
            with ui.row().style(
                "align-items:baseline; gap:4px; flex-wrap:nowrap;"
            ):
                ui.label(label).style(_LABEL_REQUIRED_STYLE)
                ui.label("*").style(
                    f"font-size:11px; font-weight:700; "
                    f"color:{C['danger']};"
                )
        else:
            ui.label(label).style(_LABEL_STYLE)

        # Input — no `label` prop, so Quasar doesn't try to render a
        # floating label that collides with the value.
        props = "outlined dense hide-bottom-space"
        if input_type:
            props += f" type={input_type}"
        # Convert numeric defaults to str so ui.input doesn't
        # warn about type mismatch on its `value`.
        if isinstance(value, (int, float)):
            value = str(value)
        inp = ui.input(
            value=value,
            placeholder=placeholder,
        ).props(props).classes("w-full").style(
            "font-size:13px;"
        )

        # Optional help text below the input.
        if help_text:
            ui.label(help_text).style(_HELP_STYLE)

    return inp


def form_select(
    label: str,
    *,
    options: dict,
    value=None,
    required: bool = False,
    help_text: str = "",
    width: str = "100%",
) -> "ui.select":
    """Labeled select dropdown — same label-above pattern as form_field.

    Args same as form_field. options is the {value: visible} dict
    that ui.select expects.
    """
    with ui.column().style(
        f"gap:4px; width:{width};"
    ):
        if required:
            with ui.row().style(
                "align-items:baseline; gap:4px; flex-wrap:nowrap;"
            ):
                ui.label(label).style(_LABEL_REQUIRED_STYLE)
                ui.label("*").style(
                    f"font-size:11px; font-weight:700; "
                    f"color:{C['danger']};"
                )
        else:
            ui.label(label).style(_LABEL_STYLE)

        sel = ui.select(
            options=options,
            value=value,
        ).props(
            "outlined dense options-dense hide-bottom-space"
        ).classes("w-full").style(
            "font-size:13px;"
        )

        if help_text:
            ui.label(help_text).style(_HELP_STYLE)

    return sel


def form_section(eyebrow: str, subtitle: str = "") -> None:
    """Section header within a form — uppercase eyebrow + optional
    muted subtitle below. Used to group related fields visually.

    The caller puts this above a block of form_field calls and lets
    the surrounding ui.column's gap handle the spacing.
    """
    with ui.column().style("gap:2px; width:100%;"):
        ui.label(eyebrow).style(
            f"font-size:10px; font-weight:700; "
            f"color:{C['text']}; letter-spacing:0.6px; "
            "text-transform:uppercase;"
        )
        if subtitle:
            ui.label(subtitle).style(
                f"font-size:11px; color:{C['text_muted']};"
            )


def form_field_inline(label: str, value: str) -> None:
    """Read-only field display — label above a plain text value.

    Used for things we want to SHOW the user but not allow them
    to edit (e.g. the rig name on a push-to-Merit dialog).
    """
    with ui.column().style("gap:4px; width:100%;"):
        ui.label(label).style(_LABEL_STYLE)
        ui.label(value).style(
            f"font-size:13px; color:{C['text']}; "
            "padding:6px 0;"
        )