"""What the page does: the Dash callbacks, one file per part of the page (named like the files in ``page``).

Each file has a ``register(app, client, state, theme)``. :func:`register_all` calls them in a fixed order.
"""

from . import browser, events, form, header, layouts, plots, runs, sliders, strip, structure

_PARTS = (header, structure, strip, plots, events, form, layouts, runs, sliders, browser)


def register_all(app, client, state, theme: str) -> None:
    for part in _PARTS:
        part.register(app, client, state, theme)
