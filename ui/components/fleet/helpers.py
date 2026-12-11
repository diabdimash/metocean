"""
ui/components/fleet/helpers.py — Tiny shared utilities for the fleet UI.

Two things live here:

  raw_html(markup) -- ui.html() variant that doesn't leak the NiceGUI
    wrapper div into flex/grid layouts. Solves the recurring problem
    where ui.html('<a>...</a>') inside a flex container would render
    the wrapper div as the flex child instead of the <a>, breaking
    layout. Use this whenever you're injecting raw HTML into a flex
    or grid container.

  esc(value) -- minimal HTML escape for f-string-built markup. Forget
    one of these on a user-controlled value and you have a stored
    XSS. Strongly prefer ui.label(...) / ui.element('div').text(...)
    for dynamic content -- NiceGUI escapes those automatically -- and
    reserve esc() for the cases where raw HTML is genuinely needed.
"""

from nicegui import ui


def raw_html(markup: str):
    """ui.html() variant that neutralizes NiceGUI's wrapper div.

    NiceGUI wraps every ui.html(...) call in <div class="nicegui-element">.
    Inside a flex or grid container, that wrapper becomes the flex/grid
    child instead of the markup you actually wrote -- so CSS selectors
    that target the inner element miss (the wrapper is one level in
    between), and the wrapper's default block behavior distorts the
    layout. Setting display:contents on the wrapper removes it from
    the box tree so the inner markup becomes the direct flex/grid child.

    This used to be solved ad-hoc with `.container > * { display: contents }`
    rules sprinkled across fleet_styles.py. This helper makes the fix
    discoverable from code rather than buried in a 1000-line stylesheet.
    """
    el = ui.html(markup)
    el.style("display: contents")
    return el


def esc(s) -> str:
    """Minimal HTML escape.

    Use whenever a user-controlled value is being interpolated into a
    raw HTML string. Rule of thumb: if you typed an f-string with
    `{value}` inside a `<...>` tag and `value` is not a hardcoded
    literal, it must go through esc().

    Better still, avoid raw HTML for dynamic content -- ui.label(value)
    and ui.element('div').text(value) escape automatically and don't
    need this.
    """
    if s is None:
        return ""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))