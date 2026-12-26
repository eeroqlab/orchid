"""The viewer's Dash app: a header, a toolbar, a plot builder and a grid of live panels, fed by a
:class:`LiveClient` and arranged by a :class:`ViewerState`.

The page polls twice a second. A poll only costs something when something changed since the page last
looked: the panels are rebuilt when the run or the layout changed (``structure``), the figures are rebuilt
and sent when data, layout, slices or theme changed, and the header texts are cheap. Edits (add, edit,
remove, columns, reset, sliders) change the :class:`ViewerState`, which saves them per procedure name.

Each tab looks at one run: the live one, or an earlier one the client still holds (the Runs list at the top of
the left rail). The choice is the tab's ``lp-view`` store; every callback reads it as its last ``State`` and finds
the run with :func:`~orchid.live.viewer.viewing._viewed`.

This file makes the app and puts the page together. The parts of the page are built in ``page`` and what they do is in
``callbacks``, one file per part in each.
"""

from __future__ import annotations

import logging
import os

from .arrangements import DEFAULT as DEFAULT_LAYOUT
from .callbacks import register_all
from .page.header import _header
from .page.layouts import _grid_style, _layout_menu
from .page.plots import _panel_divs, _signature
from .page.sidebar import _left_rail
from .page.strip import _rail_live
from .state import ViewerState
from .themes import THEMES

__all__ = ["create_app"]

POLL_MS = 500


def _assets_dir() -> str:
    return os.path.join(os.path.dirname(__file__), "assets")


def create_app(client, theme: str = "orchid", *, state: ViewerState | None = None):
    """The Dash app for ``client`` (a started :class:`~orchid.live.client.LiveClient`).

    ``state`` holds the panels and layouts; by default a new :class:`ViewerState` saving under the orchid home.
    It is available afterwards as ``app.orchid_state``.
    """
    from dash import Dash, dcc, html

    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}; choose one of {list(THEMES)}")
    for name in ("werkzeug", "dash", "flask"):
        logging.getLogger(name).setLevel(logging.ERROR)

    state = state if state is not None else ViewerState(client)
    app = Dash(__name__, update_title=None, assets_folder=_assets_dir(), suppress_callback_exceptions=True)
    app.title = "orchid viewer"
    app.orchid_state = state

    def layout():
        state.sync()
        return html.Div(id="lp-root", className=f"theme-{theme}", children=[
            _header(theme),
            html.Div(className="lp-main", children=[
                html.Div(className="lp-progress", children=[html.Div(id="lp-progress-fill", className="lp-progress-fill")]),
                html.Div(id="lp-flash", className="lp-toast lp-flash vev-hidden", role="status", **{"aria-live": "polite"}),
                html.Div(id="lp-toast", className="lp-toast vev-hidden", role="status", **{"aria-live": "polite"}, children=[
                    html.Span(id="lp-toast-text", className="lp-toast-text"),
                    html.Button("Undo", id="lp-undo-btn", n_clicks=0, className="lp-btn lp-btn-sm"),
                ]),
                html.Div(id="lp-body", className="lp-body", children=[
                    _left_rail(client, state),
                    html.Div(className="lp-center", children=[
                        # the top row: the Now strip (live values; it wraps on narrow windows) and the layout picker
                        html.Div(className="ov-topbar", children=[
                            html.Div(id="lp-now", className="lp-now" + ("" if client.run is not None else " vev-hidden"), children=[
                                html.Div(id="lp-rail-live", className="lp-now-values", children=_rail_live(client.run, state)),
                                html.Div(id="lp-now-status", className="lp-now-status lp-num", role="status"),
                            ]),
                            _layout_menu(),
                        ]),
                        html.Div(id="lp-plots", className="lp-plots-grid", style=_grid_style(client.run, state),
                                 children=_panel_divs(client.run, state)),
                    ]),
                ]),
            ]),
            dcc.ConfirmDialog(id="lp-confirm-stop", message="Stop this run? Points measured so far are kept."),
            dcc.Store(id="lp-layout", data=state.layout_for(client.run) if client.run is not None else DEFAULT_LAYOUT),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client.run, state)),
            dcc.Store(id="lp-view", data=None),               # the run this tab shows: None for the live run
            dcc.Store(id="lp-flash-data", data=None),         # {"text", "until"}: a one-off message for this tab
            dcc.Store(id="lp-zoom", data={}),                 # the user's zoom per plot (viewer.js zoom), put back into figures
            dcc.Store(id="lp-runs-seen", data=None),
            dcc.Store(id="lp-seen", data=None),
            dcc.Store(id="lp-rail-seen", data=None),
            dcc.Store(id="vev-selection", data=None),
            dcc.Store(id="vev-mods", data={"shift": False}),
            dcc.Store(id="vev-seen", data=None),
            dcc.Store(id="vev-paused", data=False),
            dcc.Store(id="lp-plot-width", data=None),
            dcc.Store(id="vev-init", data=""),
            dcc.Store(id="vev-bind", data=""),
            dcc.Store(id="lp-draft", data=None),
            dcc.Store(id="lp-tick", data=0),
        ])

    app.layout = layout
    register_all(app, client, state, theme)
    return app
