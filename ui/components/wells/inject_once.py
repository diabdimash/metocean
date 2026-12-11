"""
ui/components/wells/inject_once.py — deduplicated head HTML injection.

NiceGUI's `ui.add_head_html` APPENDS the given HTML to the page head
every time it's called, AND when there's an active socket connection
it also runs JavaScript to insert the same `<style>` block into the
live DOM. There is NO server-side deduplication.

The wells page is renderered per-vessel, and several components inject
the same scoped CSS (`.wells-pill-select`, `.mt-collapsed`, etc.) on
every render. On a 9-vessel page that means the same `<style>` block
gets shipped 9+ times per navigation.

This helper provides a `key` parameter that lets us inject a given
chunk of HTML only ONCE per page render. The key is stored in a per-
client set so:
  - Two different keys both inject (different content, both needed).
  - Same key twice → second call is a no-op.
  - Each new page render starts with an empty set (per-client), so
    a navigation away and back still injects on first call of the new
    page (correct -- the prior client may have been a different one).

The dedup is per-CLIENT, not global, because NiceGUI's per-client
head HTML is what gets sent on connection setup. We don't want to
permanently dedup across clients (would break clients connecting
after the dedup state was poisoned by a different client).
"""

from nicegui import ui, context


_SENTINEL_KEY = "__nicegui_wells_inject_once_keys__"


def inject_once(key: str, html: str) -> None:
    """Inject `html` into the page head, but only the FIRST time `key`
    is seen for the current client.

    Args:
        key:  unique identifier for this snippet, e.g. "wells-pill-select".
              Choose stable, descriptive keys -- same key = same CSS.
        html: the HTML to inject (typically a <style>...</style> block).

    Example:
        inject_once("wells-pill-select", \"\"\"
            <style>.wells-pill-select { ... }</style>
        \"\"\")

    Implementation note: we stash the seen-keys set on the client
    object itself rather than a module-level dict. This avoids
    inter-client state leakage if NiceGUI ever reuses module state
    across requests, and it auto-cleans when the client disconnects.
    """
    try:
        client = context.client
    except RuntimeError:
        # No client context (called outside a page render, e.g. at
        # module import time). Fall back to a normal add_head_html;
        # this path shouldn't be hit in practice but the alternative
        # is an exception that breaks the page.
        ui.add_head_html(html)
        return

    seen = getattr(client, _SENTINEL_KEY, None)
    if seen is None:
        seen = set()
        setattr(client, _SENTINEL_KEY, seen)

    if key in seen:
        return
    seen.add(key)
    ui.add_head_html(html)