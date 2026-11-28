"""The viewer's Dash app: a header, a notice line and a grid of live panels, fed by a :class:`LiveClient`.

The page polls the client twice a second. Each poll only costs something when the client's
``version`` has changed since the page last looked (then the figures are rebuilt and sent) or for the
header texts (cheap). The panels themselves are rebuilt only when a different run, or a different set
of panels, is on screen.
"""

from __future__ import annotations

import logging
import os

from ..plotting._themes import THEMES, build_theme_picker
from .figures import empty_figure, figure_for
from .model import data_dir_parts, default_panels, shown_elapsed, summarize

__all__ = ["create_app"]

POLL_MS = 500


def _assets_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def _signature(client) -> str:
    """Identifies what the panels are made of: the run on screen and its panel ids."""
    run = client.run
    return "idle" if run is None else run.run_id + "|" + ",".join(p.id for p in default_panels(run))


def _header(theme_name: str):
    from dash import dcc, html

    options, swatches = build_theme_picker(theme_name)
    return html.Div(className="lp-header", children=[
        html.Div(className="lp-brand", children=[
            html.Div(className="lp-mark"),
            html.Div([html.Div("orchid", className="lp-brand-name"), html.Div("Viewer", className="lp-brand-sub")]),
        ]),
        html.Div(className="lp-divider"),
        html.Div(className="lp-exp-block", children=[
            html.Span("—", id="lp-run-name", className="lp-exp-name"),
            html.Div(id="lp-data-info", className="lp-data-info"),
        ]),
        html.Div(className="lp-spacer"),
        html.Div(className="lp-meta", children=[
            html.Div([html.Div("Elapsed", className="lp-label"), html.Span("--:--", id="lp-elapsed", className="lp-mono")]),
            html.Div(className="lp-status", children=[
                html.Span(id="lp-dot", className="lp-dot lp-dot-mute"),
                html.Span("Connecting…", id="lp-status-text", className="lp-status-text"),
            ]),
        ]),
        html.Details(className="lp-appearance", children=[
            html.Summary([
                html.Span("Appearance", className="lp-appearance-current"),
                html.Span(swatches, className="lp-appearance-swatches", style={"marginLeft": "8px"}),
                html.Span(className="lp-chev"),
            ]),
            html.Div(className="lp-appearance-panel", children=[
                html.Div("Theme", className="lp-appearance-heading"),
                dcc.RadioItems(id="lp-theme-radio", options=options, value=theme_name,
                               labelClassName="lp-theme-option-label", inputStyle={"display": "none"}),
            ]),
        ]),
    ])


def _panel_divs(client):
    from dash import dcc, html

    panels = default_panels(client.run)
    if not panels:
        text = "Waiting for a run…" if client.run is None else "This run has nothing the viewer can plot yet."
        return [html.Div(text, className="lp-empty")]
    return [
        html.Div(className="lp-panel", children=[
            html.Div(className="lp-panel-head", children=[html.Span(p.title, className="lp-panel-title")]),
            html.Div(className="lp-graph", children=[dcc.Graph(
                id={"type": "lp-graph", "index": p.id}, figure={}, config={"responsive": True, "displaylogo": False},
                style={"height": "100%"},
            )]),
        ])
        for p in panels
    ]


def create_app(client, theme: str = "orchid"):
    """The Dash app for ``client`` (a started :class:`~orchid.endpoint.client.LiveClient`)."""
    from dash import ALL, Dash, Input, Output, State, ctx, dcc, html, no_update

    if theme not in THEMES:
        raise ValueError(f"unknown theme {theme!r}; choose one of {list(THEMES)}")
    for name in ("werkzeug", "dash", "flask"):
        logging.getLogger(name).setLevel(logging.ERROR)

    app = Dash(__name__, update_title=None, assets_folder=_assets_dir(), suppress_callback_exceptions=True)
    app.title = "orchid viewer"

    def layout():
        return html.Div(id="lp-root", className=f"theme-{theme}", children=[
            _header(theme),
            html.Div(className="lp-main", children=[
                html.Div(id="lp-notice-slot"),
                html.Div(className="lp-body", children=[
                    html.Div(id="lp-plots", className="lp-plots-grid", children=_panel_divs(client)),
                ]),
            ]),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client)),
            dcc.Store(id="lp-seen", data=None),
        ])

    app.layout = layout

    @app.callback(Output("lp-root", "className"), Input("lp-theme-radio", "value"), prevent_initial_call=True)
    def set_theme_class(name):
        return f"theme-{name}"

    @app.callback(
        Output("lp-run-name", "children"), Output("lp-data-info", "children"), Output("lp-elapsed", "children"),
        Output("lp-dot", "className"), Output("lp-status-text", "children"), Output("lp-notice-slot", "children"),
        Input("lp-poll", "n_intervals"),
    )
    def refresh_header(_):
        run, summary = client.run, summarize(client)
        parts = data_dir_parts(run.data_dir) if run is not None else None
        if parts is None:
            info = []
        elif parts == "not saving":
            info = [html.Span("not saving", className="lp-data-nosave")]
        else:
            info = [html.Span(parts[0], className="lp-data-dir"), html.Span(parts[1], className="lp-data-id")]
        notice = []
        if summary.detail:
            notice = [html.Div(summary.detail, className="lp-notice" + (" lp-notice-err" if summary.dot == "err" else ""))]
        return (
            run.name if run is not None else "—", info, shown_elapsed(client),
            f"lp-dot lp-dot-{summary.dot}", summary.label, notice,
        )

    @app.callback(
        Output("lp-plots", "children"), Output("lp-structure", "data"),
        Input("lp-poll", "n_intervals"), State("lp-structure", "data"),
    )
    def refresh_structure(_, shown):
        signature = _signature(client)
        if signature == shown:
            return no_update, no_update
        return _panel_divs(client), signature

    @app.callback(
        Output({"type": "lp-graph", "index": ALL}, "figure"), Output("lp-seen", "data"),
        Input("lp-poll", "n_intervals"), Input("lp-structure", "data"), Input("lp-theme-radio", "value"),
        State("lp-seen", "data"),
    )
    def refresh_figures(_, structure, theme_name, seen):
        run = client.run
        stamp = [client.version, structure, theme_name, run.version if run is not None else None]
        graphs = ctx.outputs_list[0]
        if stamp == seen:
            return [no_update] * len(graphs), no_update
        if not graphs:                    # panels are not on the page yet; the structure change calls us again
            return [], no_update
        colours = THEMES.get(theme_name, THEMES[theme])
        panels = {p.id: p for p in default_panels(run)}
        figures = []
        for graph in graphs:
            panel = panels.get(graph["id"]["index"])
            figures.append(empty_figure("", colours) if panel is None else figure_for(run, panel, colours))
        return figures, stamp

    return app
