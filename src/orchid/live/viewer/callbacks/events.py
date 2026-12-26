"""The events log: selecting changes and comparing readings."""

from __future__ import annotations

from .. import events_ui
from ..events import Selection, compare_rows, event_records, palette_for, select, selected_ids, visible_ids
from ..model import is_time_series, plot_data
from ..themes import THEMES
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

    @app.callback(
        Output("vev-selection", "data"),
        Input({"type": "lp-graph", "index": ALL}, "clickData"), Input({"type": "vev-row", "id": ALL}, "n_clicks"),
        Input("vev-clear", "n_clicks"),
        State("vev-selection", "data"), State("vev-mods", "data"), State("vev-filter", "value"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def update_selection(_clicks, _rows, _clear, selection, mods, filter_key, view=None):
        trigger = ctx.triggered_id
        run = _viewed(client, state, view).run
        if trigger is None or run is None:
            return no_update
        run_id = run.run_id
        if trigger == "vev-clear":
            return Selection(run_id).to_dict()
        value = ctx.triggered[0]["value"]
        clicked = None
        if isinstance(trigger, dict) and trigger.get("type") == "vev-row":
            clicked = trigger["id"] if value else None               # a row that was just created reports no click
        elif isinstance(trigger, dict) and trigger.get("type") == "lp-graph" and isinstance(value, dict):
            for point in value.get("points", []):
                data = point.get("customdata")
                if isinstance(data, int) and not isinstance(data, bool):    # only the strip's markers carry an event id
                    clicked = data
                    break
        if clicked is None:
            return no_update
        records = event_records(run, palette_for({}))
        if clicked not in {e.id for e in records}:
            return no_update
        shift = bool((mods or {}).get("shift"))
        return select(Selection.from_dict(selection, run_id), run_id, clicked, shift=shift,
                      visible=visible_ids(records, filter_key or "all")).to_dict()

    @app.callback(
        Output("vev-count", "children"), Output("vev-selbar", "className"), Output("vev-selnum", "children"),
        Output("vev-compare", "className"), Output("vev-cmp-title", "children"), Output("vev-cmp-rows", "children"),
        Output("vev-rows", "children"), Output("vev-seen", "data"),
        Input("lp-poll", "n_intervals"), Input("vev-selection", "data"), Input("vev-filter", "value"),
        Input("vev-mode", "value"), Input("lp-theme-radio", "value"), State("vev-seen", "data"), State("vev-paused", "data"),
        State("lp-view", "data"),
    )
    def refresh_events(_, selection, filter_key, mode, theme_name, seen, paused, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        run_id = run.run_id if run is not None else None
        colours = THEMES.get(theme_name, THEMES[theme])
        records = event_records(run, palette_for(colours))
        by_id = {e.id: e for e in records}
        chosen = [i for i in selected_ids(Selection.from_dict(selection), run_id) if i in by_id]
        top = next((p for p in state.panels_for(run) if is_time_series(p)), None)
        readout = top.readout if top is not None else next(
            (n for n, info in run.readouts.items() if info.kind == "scalar"), None) if run is not None else None
        user = [run_id, chosen, filter_key, mode, theme_name, readout, repr(top)]                       # what the user changed
        live = [len(records), run.version if run is not None and len(chosen) >= 2 else 0]    # what the run changed
        stamp = {"user": user, "live": live}
        if stamp == seen:
            return (no_update,) * 8
        if paused and isinstance(seen, dict) and seen.get("user") == user:
            return (no_update,) * 8          # the pointer is on the log: do not move the rows under it
        visible = visible_ids(records, filter_key or "all")
        compare = []
        if len(chosen) >= 2 and readout is not None:
            values = plot_data(run, top).values if top is not None else None
            compare = events_ui.compare_children(compare_rows(run, readout, [by_id[i] for i in chosen], mode or "settled", values))
        shown = len(visible)
        return (
            f"{shown} {'entry' if shown == 1 else 'entries'}",
            "vev-selbar" + ("" if chosen else " vev-hidden"), str(len(chosen)),
            "vev-cmp" + ("" if compare else " vev-hidden"), f"Reading · {readout}" + (f" · {top.component}" if top is not None and top.component else "") if readout else "Reading at selection",
            compare, events_ui.rows_children(records, set(chosen), visible), stamp,
        )
