"""The Runs card: choosing a run, keeping it, overlaying it; and the way back to the live run."""

from __future__ import annotations

import time

from ..page.runs import _runs_list, _runs_stamp, _view_state
from ..viewing import _viewed

FLASH_SECONDS = 6.0     # how long a one-off message (a run let go while this tab showed it) stays at the bottom


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

    @app.callback(
        Output("lp-runs", "children"), Output("lp-runs-seen", "data"),
        Output("lp-runs-error", "children", allow_duplicate=True),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-runs-seen", "data"), State("lp-view", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def refresh_runs(_, __, seen, view=None):
        state.sync()
        viewing = _viewed(client, state, view)
        stamp = _runs_stamp(client, viewing, state)
        if stamp == seen:
            return no_update, no_update, no_update
        error = no_update if ctx.triggered_id == "lp-tick" else ""     # a refusal stays until the list changes again
        return _runs_list(client, viewing, state), stamp, error

    @app.callback(
        Output("lp-view", "data"), Output("lp-tick", "data", allow_duplicate=True),
        Output("lp-draft", "data", allow_duplicate=True), Output("vev-selection", "data", allow_duplicate=True),
        Input({"type": "lp-run-pick", "run": ALL}, "n_clicks"), Input("lp-back-live", "n_clicks"),
        State("lp-tick", "data"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def choose_run(_picks, _back, tick, view=None):
        trigger = ctx.triggered_id
        if trigger is None or not ctx.triggered[0]["value"]:
            return no_update, no_update, no_update, no_update
        chosen = None                    # the Live row (or Back to live): follow the live run
        if isinstance(trigger, dict) and trigger["run"] != "live":
            run = _viewed(client, state, {"run_id": trigger["run"]}).run   # any other row: stay on that run, even
            if run is not None and run.run_id == trigger["run"]:           # the latest one once a newer run starts
                chosen = {"run_id": run.run_id, "name": run.name, "live": client.run.run_id if client.run else None}
        if chosen == view or (chosen is None and view is None):
            return no_update, no_update, no_update, no_update
        return chosen, (tick or 0) + 1, None, None          # a form or a selection belongs to the run it was made on

    @app.callback(
        Output("lp-tick", "data", allow_duplicate=True), Output("lp-runs-error", "children"),
        Input({"type": "lp-run-keep", "run": ALL}, "n_clicks"),
        State("lp-tick", "data"),
        prevent_initial_call=True,
    )
    def keep_runs(_keeps, tick):
        """A run's keep indicator: keep it, or unkeep it (Undo can keep it again for a few seconds)."""
        trigger = ctx.triggered_id
        if trigger is None or not ctx.triggered[0]["value"]:
            return no_update, no_update
        try:
            if client.is_kept(trigger["run"]):
                state.release_runs([trigger["run"]])
            else:
                state.keep_run(trigger["run"])
        except ValueError as exc:
            return (tick or 0) + 1, str(exc)[:1].upper() + str(exc)[1:] + "."
        return (tick or 0) + 1, ""

    @app.callback(
        Output("lp-tick", "data", allow_duplicate=True), Output("lp-runs-error", "children", allow_duplicate=True),
        Input({"type": "lp-run-overlay", "run": ALL}, "n_clicks"),
        State("lp-tick", "data"),
        prevent_initial_call=True,
    )
    def overlay_runs(_clicks, tick):
        """A kept row's overlay toggle: draw that run behind the line plots it fits, or stop."""
        trigger = ctx.triggered_id
        if trigger is None or not ctx.triggered[0]["value"]:
            return no_update, no_update
        try:
            state.toggle_overlay(trigger["run"])
        except ValueError as exc:
            return (tick or 0) + 1, str(exc)[:1].upper() + str(exc)[1:] + "."
        return (tick or 0) + 1, ""

    @app.callback(
        Output("lp-run-tag", "children"), Output("lp-run-tag", "className"),
        Output("lp-back-live", "children"), Output("lp-back-live", "className"), Output("lp-back-live", "title"),
        Output("lp-flash", "children"), Output("lp-flash", "className"),
        Output("lp-view", "data", allow_duplicate=True), Output("lp-flash-data", "data"),
        Input("lp-poll", "n_intervals"), Input("lp-view", "data"), State("lp-flash-data", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def show_view_state(_, view, flash):
        """The header says which run this tab shows (a tag, and Back to live in Stop's place); a chosen run that
        was let go sends the tab back to live with a short message at the bottom. Nothing above the plots moves."""
        said = _view_state(client, _viewed(client, state, view), view)
        now = time.time()
        new_view, new_flash = no_update, no_update
        if said["gone"]:
            new_view = None
            flash = {"text": f"‘{said['gone']}’ is no longer in memory; showing the live run.", "until": now + FLASH_SECONDS}
            new_flash = flash
        showing = isinstance(flash, dict) and now < float(flash.get("until", 0))
        return (
            said["tag"] or "", "lp-run-tag" + ("" if said["tag"] else " vev-hidden"),
            said["button"] or "Back to live", "lp-btn lp-btn-back" + ("" if said["button"] else " vev-hidden"),
            said["title"] or "",
            flash["text"] if showing else "", "lp-toast lp-flash" + ("" if showing else " vev-hidden"),
            new_view, new_flash,
        )
