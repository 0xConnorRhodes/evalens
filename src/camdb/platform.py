"""The one module allowed to make OS calls such as opening a file in a viewer.

Lint rules (TID251) ban ``webbrowser`` and ``os.startfile`` everywhere else.
Front ends call into this module; services never do.
"""

import webbrowser


def open_url(url: str) -> bool:
    """Open ``url`` in the user's browser. Returns whether a browser was launched."""
    return webbrowser.open(url)
