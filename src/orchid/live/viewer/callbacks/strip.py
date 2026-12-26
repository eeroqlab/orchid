"""The Now strip: latest readings, the activity line, and hiding or showing readouts."""

from __future__ import annotations

import time
import weakref

from ..page.strip import SHOW_ALL, _rail_live
from ..rail import activity_text
from ..viewing import _viewed

_ACTIVITY: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # run -> when its data last grew, and how fast


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

    @app.callback(
        Output("lp-rail-live", "children"), Output("lp-rail-seen", "data"),
        Input("lp-poll", "n_intervals"), State("lp-rail-seen", "data"), State("lp-view", "data"),
    )
    def refresh_rail(_, seen, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        stamp = [client.version, state.version, run.run_id if run is not None else None]
        if stamp == seen:
            return no_update, no_update
        return _rail_live(run, state), stamp

    @app.callback(Output("lp-now-status", "children"), Output("lp-now-status", "className"),
                  Input("lp-poll", "n_intervals"), State("lp-view", "data"))
    def refresh_activity(_, view=None):
        """The Now strip's activity line: "updated 0.4 s ago · 8 pts/s", or "no new data for 12 s" in the warning
        colour when the run is going but nothing arrives (a stalled measurement, not a frozen viewer)."""
        viewing = _viewed(client, state, view)
        if viewing.live and getattr(client, "connection", "connected") != "connected":
            return "", "lp-now-status lp-num"          # the header's gold "Not connected" says it: one warning, not two
        text, stalled = activity_text(_ACTIVITY, viewing.run, viewing.live, time.time(), getattr(client, "last_update", None))
        return text, "lp-now-status lp-num" + (" lp-now-stalled" if stalled else "")

    @app.callback(
        Output("lp-rail-live", "children", allow_duplicate=True),
        Input({"type": "lp-hide-readout", "name": ALL}, "n_clicks"), Input({"type": "lp-show-readout", "name": ALL}, "n_clicks"),
        Input({"type": "lp-spark-readout", "name": ALL}, "n_clicks"), State("lp-view", "data"), prevent_initial_call=True,
    )
    def readout_hidden_or_shown(_hide, _show, _spark, view=None):
        """A readout's × hides it; an item of the "+N hidden" menu shows it again (Show all: every one); a click on a
        readout's value makes the sparkline follow it. Kept per procedure name; the strip is redrawn at once."""
        trigger = ctx.triggered_id
        if not isinstance(trigger, dict) or not ctx.triggered[0]["value"]:
            return no_update
        run = _viewed(client, state, view).run
        if run is None:
            return no_update
        if trigger["type"] == "lp-spark-readout":
            try:
                changed = state.set_spark(trigger["name"], run=run)
            except ValueError:
                return no_update
            return _rail_live(run, state) if changed else no_update
        hidden = set(state.hidden_for(run))
        if trigger["type"] == "lp-hide-readout":
            hidden.add(trigger["name"])
        elif trigger["name"] == SHOW_ALL:
            hidden.clear()
        else:
            hidden.discard(trigger["name"])
        try:
            state.set_rail_hidden([n for n, info in run.readouts.items() if info.kind == "scalar" and n in hidden], run=run)
        except ValueError:
            return no_update
        return _rail_live(run, state)
