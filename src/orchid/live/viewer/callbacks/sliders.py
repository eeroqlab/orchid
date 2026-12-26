"""The line-cut sliders and Latest."""

from __future__ import annotations

from ..model import slice_notes
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import MATCH, Input, Output, State, ctx, no_update

    @app.callback(
        Output({"type": "lp-sink", "panel": MATCH, "axis": MATCH}, "children", allow_duplicate=True),
        Input({"type": "lp-follow", "panel": MATCH, "axis": MATCH}, "value"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def follow_toggled(follow, view=None):
        """Follow latest row: ticked, the cut goes back to the row being measured; unticked, it stays where it is."""
        key = ctx.triggered_id
        run = _viewed(client, state, view).run
        try:
            if follow:
                state.set_slice(key["panel"], key["axis"], None, run=run)
            else:
                panel = state.panel(key["panel"], run=run)
                current = next(i for d, i, _ in slice_notes(run, panel) if d.id == key["axis"])
                state.set_slice(key["panel"], key["axis"], current, run=run)       # pin where the latest row is now
        except (KeyError, ValueError, StopIteration):
            pass
        return no_update

    @app.callback(
        Output({"type": "lp-follow", "panel": MATCH, "axis": MATCH}, "value"),
        Output({"type": "lp-sink", "panel": MATCH, "axis": MATCH}, "children"),
        Input({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        State({"type": "lp-pushed", "panel": MATCH, "axis": MATCH}, "data"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def slider_moved(index, pushed, view=None):
        """A slider the user moved selects that row and unticks Follow latest row. The page moves a following slider
        itself (refresh_figures, which also records the position in lp-pushed): that is not a choice."""
        key = ctx.triggered_id
        if index is None or index == pushed:
            return no_update, no_update
        run = _viewed(client, state, view).run
        try:
            state.set_slice(key["panel"], key["axis"], index, run=run)
        except (KeyError, ValueError):
            return no_update, no_update
        return [], no_update
