"""Rebuild the plot cards and the sidebar's parts when the run or its plots changed."""

from __future__ import annotations

from ..arrangements import DEFAULT as DEFAULT_LAYOUT
from ..page.plots import _panel_divs, _plot_list, _signature
from ..page.sidebar import _events_class, _rail_static
from ..rail import run_summary
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import Input, Output, State, no_update

    @app.callback(
        Output("lp-plots", "children"), Output("lp-structure", "data"), Output("lp-now", "className"),
        Output("lp-rail-static", "children"), Output("lp-runinfo-sum", "children"),
        Output("lp-plot-list", "children"), Output("lp-layout", "data", allow_duplicate=True),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-structure", "data"), State("lp-view", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def refresh_structure(_, __, shown, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        signature = _signature(run, state)
        if signature == shown:
            return (no_update,) * 7
        return (_panel_divs(run, state), signature, "lp-now" + ("" if run is not None else " vev-hidden"),
                _rail_static(run, state), run_summary(run), _plot_list(run, state),
                state.layout_for(run) if run is not None else DEFAULT_LAYOUT)

    @app.callback(Output("lp-rail-events", "className"), Input("lp-structure", "data"), State("lp-view", "data"))
    def show_events_card(_, view=None):
        return _events_class(_viewed(client, state, view).run)
