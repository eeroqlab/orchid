"""The theme, the header's texts and the Stop button."""

from __future__ import annotations

import json
from dataclasses import replace

from ..model import _FINISHED, data_dir_parts, display_time, elapsed_clock, summarize
from ..page.header import _status_detail, _stop_children, _stop_class
from ..rail import progress, stop_button
from ..themes import THEMES, build_theme_picker
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import Input, Output, State, html, no_update

    @app.callback(Output("lp-root", "className"), Output("lp-theme-swatches", "children"),
                  Input("lp-theme-radio", "value"), prevent_initial_call=True)
    def set_theme_class(name):
        """The page takes the chosen theme, and the closed theme menu shows its swatches."""
        return f"theme-{name}", build_theme_picker(name if name in THEMES else theme)[1]

    @app.callback(
        Output("lp-run-name", "children"), Output("lp-data-info", "children"), Output("lp-elapsed", "data-clock"),
        Output("lp-dot", "className"), Output("lp-status-text", "children"), Output("lp-status-panel", "children"),
        Output("lp-status-box", "className"), Output("lp-plot-notes", "children"),
        Output("lp-progress-text", "children"), Output("lp-progress-fill", "style"), Output("lp-progress-fill", "className"),
        Output("lp-stop-btn", "children"), Output("lp-stop-btn", "disabled"), Output("lp-stop-btn", "className"),
        Input("lp-poll", "n_intervals"), State("lp-view", "data"),
    )
    def refresh_header(_, view=None):
        state.sync()
        viewing = _viewed(client, state, view)
        run, summary = viewing.run, summarize(viewing)
        if run is not None and not viewing.live:              # an earlier run: how it ended, whatever the live run does
            label, dot = _FINISHED[run.status] if run.status is not None else ("Ended", "idle")
            summary = replace(summary, label=label, dot=dot)
        parts = data_dir_parts(run.data_dir) if run is not None else None
        if parts is None:
            info = []
        elif parts == "not saving":
            info = [html.Span("not saving", className="lp-data-nosave")]
        else:
            info = [html.Span(parts[0], className="lp-data-dir"), html.Span(parts[1], className="lp-data-id")]
        notes = [html.Div(note, className="lp-rail-note") for note in state.notes_for(run)]
        if state.error:
            notes.append(html.Div(state.error, className="lp-rail-note lp-plot-note-err"))
        lost = summary.state == "disconnected" and viewing.live              # gold: the one state that needs attention
        pill = ("running" if summary.dot == "pulse" else "error" if summary.dot == "err" else "warn" if lost else
                "stopped" if summary.label == "Stopped" else "neutral")
        status_class = f"lp-status lp-status-details lp-pill-{pill}" + (" lp-status-alert" if summary.detail else "")
        prog = progress(run, display_time(viewing))
        fraction = prog.fraction if prog is not None and prog.fraction is not None else 0.0
        fill_class = "lp-progress-fill" + (" lp-progress-err" if run is not None and run.status in ("error", "interrupted") else
                                           " lp-progress-warn" if lost else "")
        stop_label, stop_disabled, stop_done = stop_button(client, state.stop_requested)
        clock = elapsed_clock(viewing)              # the page counts the seconds itself (assets/viewer.js)
        if run is not None and not viewing.live and run.status is None:
            clock = {**clock, "start": None}        # an earlier run that ended without a word: its length is unknown
        elapsed = json.dumps(clock)
        return (
            run.name if run is not None else "—", info, elapsed,
            f"lp-dot lp-dot-{summary.dot}", summary.label, _status_detail(client, summary), status_class, notes,
            prog.text if prog is not None else "—", {"transform": f"scaleX({fraction:.4f})"}, fill_class,
            _stop_children(stop_label, stop_done), stop_disabled,
            _stop_class(stop_done) + ("" if viewing.live else " vev-hidden"),     # Stop is for the live run only
        )

    @app.callback(Output("lp-confirm-stop", "displayed"), Input("lp-stop-btn", "n_clicks"), prevent_initial_call=True)
    def stop_clicked(clicks):
        """Stop run… asks first (a dialog), so a stray click never ends a measurement."""
        return bool(clicks)

    @app.callback(
        Output("lp-stop-btn", "children", allow_duplicate=True), Output("lp-stop-btn", "disabled", allow_duplicate=True),
        Output("lp-stop-btn", "className", allow_duplicate=True),
        Input("lp-confirm-stop", "submit_n_clicks"), prevent_initial_call=True,
    )
    def stop_confirmed(clicks):
        if not clicks:
            return no_update, no_update, no_update
        state.request_stop()
        label, disabled, done = stop_button(client, state.stop_requested)
        return _stop_children(label, done), disabled, _stop_class(done)
