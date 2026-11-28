"""The viewer's Dash app: a header, a toolbar, a plot builder and a grid of live panels, fed by a
:class:`LiveClient` and arranged by a :class:`ViewerState`.

The page polls twice a second. A poll only costs something when something changed since the page last
looked: the panels are rebuilt when the run or the layout changed (``structure``), the figures are rebuilt
and sent when data, layout, slices or theme changed, and the header texts are cheap. Edits (add, edit,
remove, columns, reset, sliders) change the :class:`ViewerState`, which saves them per procedure name.
"""

from __future__ import annotations

import logging
import os

from ..plotting._themes import THEMES, build_theme_picker
from . import builder
from .figures import empty_figure, figure_for
from .model import data_dir_parts, display_time, shown_elapsed, slice_notes, summarize
from .rail import position_rows, progress, readout_rows, recent_events, schema_sections, stop_button
from .state import ViewerState

__all__ = ["create_app"]

POLL_MS = 500
_FIELD_LABELS = {"kind": "Plot type", "readout": "Readout", "x": "X axis", "y": "Y axis", "window": "Show"}


def _assets_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def _signature(client, state: ViewerState) -> str:
    """What the panels on the page are made of: the run and the layout version."""
    run = client.run
    return "idle" if run is None else f"{run.run_id}|{state.structure_version}"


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
            html.Div([html.Div("Progress", className="lp-label"), html.Span("—", id="lp-progress-text", className="lp-mono")]),
            html.Div([html.Div("Elapsed", className="lp-label"), html.Span("--:--", id="lp-elapsed", className="lp-mono")]),
            html.Div(className="lp-status", children=[
                html.Span(id="lp-dot", className="lp-dot lp-dot-mute"),
                html.Span("Connecting…", id="lp-status-text", className="lp-status-text"),
            ]),
        ]),
        html.Button("⏹ Stop", id="lp-stop-btn", className="lp-btn lp-btn-stop", n_clicks=0, disabled=True),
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


def _toolbar(columns: int):
    from dash import dcc, html

    return html.Div(className="lp-toolbar", children=[
        html.Button("＋ Add plot", id="lp-add", className="lp-btn lp-btn-primary", n_clicks=0),
        html.Div(className="lp-spacer"),
        dcc.RadioItems(
            id="lp-columns", value=columns, inline=True, className="lp-columns",
            options=[{"label": "1 column", "value": 1}, {"label": "2 columns", "value": 2}],
            labelClassName="lp-columns-label", inputStyle={"display": "none"},
        ),
        html.Button("Reset layout", id="lp-reset", className="lp-btn lp-btn-ghost", n_clicks=0),
    ])


def _slice_controls(run, panel):
    from dash import dcc, html

    rows = []
    for axis, index, follows in slice_notes(run, panel):
        key = {"panel": panel.id, "axis": axis.name}
        rows.append(html.Div(className="lp-slice", children=[
            html.Span(axis.name + (f" ({axis.unit})" if axis.unit else ""), className="lp-slice-name"),
            dcc.Checklist(id={"type": "lp-follow", **key}, options=[{"label": "latest", "value": "latest"}],
                          value=["latest"] if follows else [], className="lp-slice-follow",
                          labelClassName="lp-slice-follow-label"),
            html.Div(id={"type": "lp-sliderbox", **key}, className="lp-slice-slider" + (" lp-following" if follows else ""),
                     children=[dcc.Slider(id={"type": "lp-slider", **key}, min=0, max=axis.length - 1, step=1, value=index,
                                          marks=None, updatemode="mouseup")]),
            html.Div(id={"type": "lp-sink", **key}, style={"display": "none"}),
        ]))
    return rows


def _panel_divs(client, state: ViewerState):
    from dash import dcc, html

    run, panels = client.run, state.panels
    if not panels:
        text = ("Waiting for a run…" if run is None else
                "No plots. Click ＋ Add plot, or Reset layout for the default plots.")
        return [html.Div(text, className="lp-empty")]
    return [
        html.Div(className="lp-panel", children=[
            html.Div(className="lp-panel-head", children=[
                html.Span(p.title, className="lp-panel-title"),
                html.Div(className="lp-panel-actions", children=[
                    html.Button("Edit", id={"type": "lp-edit", "index": p.id}, n_clicks=0,
                                className="lp-btn lp-btn-sm lp-btn-ghost"),
                    html.Button("✕", id={"type": "lp-remove", "index": p.id}, n_clicks=0, title="Remove this plot",
                                className="lp-btn lp-btn-sm lp-btn-ghost"),
                ]),
            ]),
            html.Div(className="lp-graph", children=[dcc.Graph(
                id={"type": "lp-graph", "index": p.id}, figure={}, config={"responsive": True, "displaylogo": False},
                style={"height": "100%"},
            )]),
            *_slice_controls(run, p),
        ])
        for p in panels
    ]


def _builder_children(run, draft):
    from dash import dcc, html

    if draft is None:
        return []
    if draft.get("target") == "none":
        return [html.Div(className="lp-builder-card", children=[
            html.Div(draft["error"], className="lp-builder-note"),
            html.Div(className="lp-builder-buttons", children=[
                html.Button("Close", id={"type": "lp-bbtn", "name": "cancel"}, n_clicks=0, className="lp-btn lp-btn-ghost"),
            ]),
        ])]
    choices = builder.options(run, draft)
    kind = draft["kind"]
    fields = []
    for name in builder.field_names(kind):
        label = "Sweep axis" if (kind == "trace_map" and name == "x") else _FIELD_LABELS[name]
        fields.append(html.Div(className="lp-builder-field", children=[
            html.Div(label, className="lp-label"),
            dcc.Dropdown(id={"type": "lp-field", "name": name}, options=choices[name], value=draft[name],
                         clearable=False, searchable=False),
        ]))
    editing = draft["target"] != "new"
    return [html.Div(className="lp-builder-card", children=[
        html.Div("Edit plot" if editing else "Add a plot", className="lp-builder-title"),
        html.Div(className="lp-builder-fields", children=fields),
        html.Div(draft["error"], className="lp-builder-error") if draft.get("error") else None,
        html.Div(className="lp-builder-buttons", children=[
            html.Button("Apply" if editing else "Add", id={"type": "lp-bbtn", "name": "apply"}, n_clicks=0,
                        className="lp-btn lp-btn-primary"),
            html.Button("Cancel", id={"type": "lp-bbtn", "name": "cancel"}, n_clicks=0, className="lp-btn lp-btn-ghost"),
        ]),
    ])]


def _stop_class(done: bool) -> str:
    return "lp-btn lp-btn-stop" + (" lp-btn-stop-done" if done else "")


def _kv(key: str, value: str):
    from dash import html

    return html.Div(className="lp-kv", children=[html.Span(key, className="lp-kv-k", title=key), html.Span(value, className="lp-kv-v")])


def _group(title: str, rows, right: str | None = None):
    from dash import html

    head = [html.Span(title, className="lp-group-title")] + ([html.Span(right, className="lp-group-right")] if right else [])
    return html.Div([html.Div(head, className="lp-group-head"), *[_kv(k, v) for k, v in rows]])


def _rail_live(client, state: ViewerState):
    """The part of the rail that changes with the data: where the sweep is, the latest values, recent events."""
    from dash import html

    run = client.run
    if run is None:
        return []
    groups = []
    position = position_rows(run)
    if position:
        groups.append(_group("Now", position))
    rows = readout_rows(run, state.hidden_readouts)
    if rows:
        groups.append(_group("Readouts", rows))
    elif any(info.kind == "scalar" for info in run.readouts.values()):
        groups.append(html.Div("All scalar readouts are hidden.", className="lp-rail-note"))
    events = recent_events(run)
    if events:
        groups.append(_group("Recent events", events))
    return groups


def _rail_static(client, state: ViewerState):
    """The part of the rail that only changes with the run: the measurement schema and the readout choice."""
    from dash import dcc, html

    run = client.run
    if run is None:
        return []
    scalars = [info.name for info in run.readouts.values() if info.kind == "scalar"]
    hidden = set(state.hidden_readouts)
    parts = [html.Details(className="lp-rail-details", open=True, children=[
        html.Summary("Measurement"),
        *[_group(title, rows) for title, rows in schema_sections(run)],
    ])]
    if scalars:
        parts.append(html.Details(className="lp-rail-details", children=[
            html.Summary("Choose readouts shown"),
            dcc.Checklist(id="lp-rail-show", options=[{"label": n, "value": n} for n in scalars],
                          value=[n for n in scalars if n not in hidden], className="lp-rail-show",
                          labelClassName="lp-rail-show-label"),
            html.Div(id="lp-rail-sink", style={"display": "none"}),
        ]))
    return parts


def create_app(client, theme: str = "orchid", *, state: ViewerState | None = None):
    """The Dash app for ``client`` (a started :class:`~orchid.endpoint.client.LiveClient`).

    ``state`` holds the panels and layouts; by default a new :class:`ViewerState` saving under the orchid home.
    It is available afterwards as ``app.orchid_state``.
    """
    from dash import ALL, MATCH, Dash, Input, Output, State, ctx, dcc, html, no_update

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
                html.Div(id="lp-notice-slot"),
                _toolbar(state.columns),
                html.Div(id="lp-builder", className="lp-builder", children=[]),
                html.Div(className="lp-body", children=[
                    html.Div(id="lp-plots", className=f"lp-plots-grid lp-cols-{state.columns}",
                             children=_panel_divs(client, state)),
                    html.Div(id="lp-rail", className="lp-rail" if client.run is not None else "", children=[
                        html.Div(id="lp-rail-live", className="lp-rail-live", children=_rail_live(client, state)),
                        html.Div(id="lp-rail-static", className="lp-rail-static", children=_rail_static(client, state)),
                    ]),
                ]),
            ]),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client, state)),
            dcc.Store(id="lp-seen", data=None),
            dcc.Store(id="lp-rail-seen", data=None),
            dcc.Store(id="lp-draft", data=None),
            dcc.Store(id="lp-tick", data=0),
        ])

    app.layout = layout

    @app.callback(Output("lp-root", "className"), Input("lp-theme-radio", "value"), prevent_initial_call=True)
    def set_theme_class(name):
        return f"theme-{name}"

    # ── header and notices ────────────────────────────────────────────

    @app.callback(
        Output("lp-run-name", "children"), Output("lp-data-info", "children"), Output("lp-elapsed", "children"),
        Output("lp-dot", "className"), Output("lp-status-text", "children"), Output("lp-notice-slot", "children"),
        Output("lp-progress-text", "children"), Output("lp-progress-fill", "style"), Output("lp-progress-fill", "className"),
        Output("lp-stop-btn", "children"), Output("lp-stop-btn", "disabled"), Output("lp-stop-btn", "className"),
        Input("lp-poll", "n_intervals"),
    )
    def refresh_header(_):
        state.sync()
        run, summary = client.run, summarize(client)
        parts = data_dir_parts(run.data_dir) if run is not None else None
        if parts is None:
            info = []
        elif parts == "not saving":
            info = [html.Span("not saving", className="lp-data-nosave")]
        else:
            info = [html.Span(parts[0], className="lp-data-dir"), html.Span(parts[1], className="lp-data-id")]
        notices = []
        if summary.detail:
            notices.append(html.Div(summary.detail, className="lp-notice" + (" lp-notice-err" if summary.dot == "err" else "")))
        notices += [html.Div(note, className="lp-notice") for note in state.notes]
        if state.error:
            notices.append(html.Div(state.error, className="lp-notice lp-notice-err"))
        prog = progress(run, display_time(client))
        fraction = prog.fraction if prog is not None and prog.fraction is not None else 0.0
        fill_class = "lp-progress-fill" + (" lp-progress-err" if run is not None and run.status in ("error", "interrupted") else "")
        stop_label, stop_disabled, stop_done = stop_button(client, state.stop_requested)
        return (
            run.name if run is not None else "—", info, shown_elapsed(client),
            f"lp-dot lp-dot-{summary.dot}", summary.label, notices,
            prog.text if prog is not None else "—", {"width": f"{100 * fraction:.1f}%"}, fill_class,
            stop_label, stop_disabled, _stop_class(stop_done),
        )

    @app.callback(
        Output("lp-stop-btn", "children", allow_duplicate=True), Output("lp-stop-btn", "disabled", allow_duplicate=True),
        Output("lp-stop-btn", "className", allow_duplicate=True),
        Input("lp-stop-btn", "n_clicks"), prevent_initial_call=True,
    )
    def stop_clicked(clicks):
        if not clicks:
            return no_update, no_update, no_update
        state.request_stop()                                   # one click is enough
        label, disabled, done = stop_button(client, state.stop_requested)
        return label, disabled, _stop_class(done)

    # ── the panels ────────────────────────────────────────────────────

    @app.callback(
        Output("lp-plots", "children"), Output("lp-plots", "className"), Output("lp-structure", "data"),
        Output("lp-columns", "value"), Output("lp-rail", "className"), Output("lp-rail-static", "children"),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-structure", "data"),
    )
    def refresh_structure(_, __, shown):
        state.sync()
        signature = _signature(client, state)
        if signature == shown:
            return (no_update,) * 6
        return (_panel_divs(client, state), f"lp-plots-grid lp-cols-{state.columns}", signature, state.columns,
                "lp-rail" if client.run is not None else "", _rail_static(client, state))

    @app.callback(
        Output("lp-rail-live", "children"), Output("lp-rail-seen", "data"),
        Input("lp-poll", "n_intervals"), State("lp-rail-seen", "data"),
    )
    def refresh_rail(_, seen):
        state.sync()
        run = client.run
        stamp = [client.version, state.version, run.run_id if run is not None else None]
        if stamp == seen:
            return no_update, no_update
        return _rail_live(client, state), stamp

    @app.callback(
        Output("lp-rail-sink", "children"), Input("lp-rail-show", "value"), prevent_initial_call=True,
    )
    def readouts_chosen(shown):
        run = client.run
        if run is not None and shown is not None:
            try:
                state.set_rail_hidden([n for n, info in run.readouts.items() if info.kind == "scalar" and n not in shown])
            except ValueError:
                pass
        return no_update

    @app.callback(
        Output({"type": "lp-graph", "index": ALL}, "figure"), Output("lp-seen", "data"),
        Input("lp-poll", "n_intervals"), Input("lp-structure", "data"), Input("lp-theme-radio", "value"),
        State("lp-seen", "data"),
    )
    def refresh_figures(_, structure, theme_name, seen):
        state.sync()
        run = client.run
        stamp = [client.version, structure, theme_name, state.version]
        graphs = ctx.outputs_list[0]
        if stamp == seen:
            return [no_update] * len(graphs), no_update
        if not graphs:                    # panels are not on the page yet; the structure change calls us again
            return [], no_update
        colours = THEMES.get(theme_name, THEMES[theme])
        panels = {p.id: p for p in state.panels}
        figures = []
        for graph in graphs:
            panel = panels.get(graph["id"]["index"])
            figures.append(empty_figure("", colours) if panel is None or run is None else figure_for(run, panel, colours))
        return figures, stamp

    # ── the builder and the toolbar ───────────────────────────────────

    @app.callback(Output("lp-builder", "children"), Input("lp-draft", "data"))
    def show_builder(draft):
        return _builder_children(client.run, draft)

    @app.callback(
        Output("lp-draft", "data"), Output("lp-tick", "data"),
        Input("lp-add", "n_clicks"), Input({"type": "lp-edit", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove", "index": ALL}, "n_clicks"), Input({"type": "lp-field", "name": ALL}, "value"),
        Input({"type": "lp-bbtn", "name": ALL}, "n_clicks"), Input("lp-columns", "value"), Input("lp-reset", "n_clicks"),
        State("lp-draft", "data"), State("lp-tick", "data"),
        prevent_initial_call=True,
    )
    def edit_layout(_add, _edits, _removes, _fields, _buttons, _columns, _reset, draft, tick):
        trigger = ctx.triggered_id
        if trigger is None:
            return no_update, no_update
        value = ctx.triggered[0]["value"]
        state.sync()
        run, tick = client.run, (tick or 0) + 1
        try:
            if trigger == "lp-add":
                if not value:
                    return no_update, no_update
                new = builder.new_draft(run)
                return (new if new is not None else {
                    "target": "none", "error": "Plots are built from a run's readouts and axes. Start a run first.",
                }), no_update
            if trigger == "lp-reset":
                if not value:
                    return no_update, no_update
                state.reset()
                return None, tick
            if trigger == "lp-columns":
                if value == state.columns:
                    return no_update, no_update
                state.set_columns(value)
                return no_update, tick
            kind = trigger["type"]
            if kind == "lp-edit":
                if not value:
                    return no_update, no_update
                return builder.draft_for(run, state.panel(trigger["index"])), no_update
            if kind == "lp-remove":
                if not value:
                    return no_update, no_update
                state.remove(trigger["index"])
                return no_update, tick
            if kind == "lp-field":
                if draft is None or draft.get("kind") is None or value is None:
                    return no_update, no_update
                return builder.change_field(run, draft, trigger["name"], value), no_update
            if kind == "lp-bbtn":
                if not value:
                    return no_update, no_update
                if trigger["name"] == "cancel" or draft is None or draft.get("target") == "none":
                    return None, no_update
                what, readout, axes, window = builder.draft_args(draft)
                if draft["target"] == "new":
                    state.add(what, readout, axes, window)
                else:
                    state.update(draft["target"], what, readout, axes, window)
                return None, tick
        except (ValueError, KeyError) as exc:
            if draft is not None and draft.get("target") != "none":
                return {**draft, "error": str(exc.args[0]) if isinstance(exc, KeyError) else str(exc)}, no_update
            return no_update, tick
        return no_update, no_update

    # ── sliders ───────────────────────────────────────────────────────

    @app.callback(
        Output({"type": "lp-sliderbox", "panel": MATCH, "axis": MATCH}, "className"),
        Output({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        Input({"type": "lp-follow", "panel": MATCH, "axis": MATCH}, "value"),
        prevent_initial_call=True,
    )
    def follow_toggled(follow):
        key = ctx.triggered_id
        try:
            if follow:
                state.set_slice(key["panel"], key["axis"], None)
                return "lp-slice-slider lp-following", no_update          # hidden: its position would be stale
            panel = state.panel(key["panel"])
            current = next(i for axis, i, _ in slice_notes(client.run, panel) if axis.name == key["axis"])
            state.set_slice(key["panel"], key["axis"], current)       # pin where the latest point is now
            return "lp-slice-slider", current
        except (KeyError, ValueError, StopIteration):
            return no_update, no_update

    @app.callback(
        Output({"type": "lp-sink", "panel": MATCH, "axis": MATCH}, "children"),
        Input({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        prevent_initial_call=True,
    )
    def slider_moved(index):
        key = ctx.triggered_id
        try:
            if index is not None and key["axis"] in state.panel(key["panel"]).slices:
                state.set_slice(key["panel"], key["axis"], index)        # only pinned axes: a following slider is disabled
        except (KeyError, ValueError):
            pass
        return no_update

    return app
