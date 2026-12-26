"""What the page does by itself, without asking the program (assets/viewer.js): zoom, plot width, hover links, Esc, and
Shift (which the script writes to vev-mods)."""

from __future__ import annotations


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State

    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.init() : ''; }",
        Output("vev-init", "data"), Input("vev-init", "data"),
    )
    app.clientside_callback(
        "function(r, z) { return window.orchidViewer ? window.orchidViewer.zoom(r, z) : window.dash_clientside.no_update; }",
        Output("lp-zoom", "data"), Input({"type": "lp-graph", "index": ALL}, "relayoutData"), State("lp-zoom", "data"),
        prevent_initial_call=True,
    )
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.plotWidth() : window.dash_clientside.no_update; }",
        Output("lp-plot-width", "data"), Input("lp-poll", "n_intervals"),
    )
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.paused() : window.dash_clientside.no_update; }",
        Output("vev-paused", "data"), Input("lp-poll", "n_intervals"),
    )
    app.clientside_callback(
        "function(_) { if (window.orchidViewer) window.orchidViewer.bind(); return window.dash_clientside.no_update; }",
        Output("vev-bind", "data"), Input("lp-poll", "n_intervals"),
    )
