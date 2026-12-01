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
import time

from ..plotting._themes import THEMES, build_theme_picker
from . import builder, events_ui
from .events import (
    EventsView, Selection, compare_rows, event_records, palette_for, select, selected_ids, visible_ids,
)
from .figures import empty_figure, failed_figure, figure_for, payload_estimate
from .model import (
    TIME, data_dir_parts, data_key, display_time, is_time_series, panel_summary, plot_data, shown_elapsed, slice_notes, summarize,
)
from .rail import left_rail_open, position_rows, progress, readout_rows, recent_events, schema_sections, stop_button
from .state import ViewerState

__all__ = ["create_app"]

POLL_MS = 500
BIG_FIGURE_BYTES = 2_000_000       # figures this large are refreshed at most every BIG_FIGURE_INTERVAL s while a run goes
BIG_FIGURE_INTERVAL = 2.0


def refresh_plan(run, panels: list, seen, page: list, now: float) -> tuple[set, dict]:
    """Which panels need a new figure, and what the browser should remember.

    ``page`` is what changes every figure at once (the run object, the structure, the theme, slider pins, the event
    selection, the plot width): when it differs from the last time, every panel is redrawn. Otherwise a panel is
    redrawn when its :func:`~orchid.viewer.model.data_key` changed, except that while the run is going a figure of
    more than BIG_FIGURE_BYTES waits until BIG_FIGURE_INTERVAL seconds after its last redraw (it stays due until then).
    ``seen`` is what this returned last time (``{"page": ..., "panels": {id: {"key": ..., "at": ...}}}``).
    """
    known = seen if isinstance(seen, dict) and seen.get("page") == page else {}
    before = known.get("panels") or {}
    running = run is not None and run.status is None
    redraw, panels_seen = set(), {}
    for panel in panels:
        key = data_key(run, panel) if run is not None else None
        last = before.get(panel.id)
        if last is not None and last.get("key") == key:
            panels_seen[panel.id] = last
            continue
        if (last is not None and running and now - float(last.get("at", 0)) < BIG_FIGURE_INTERVAL
                and payload_estimate(run, panel) > BIG_FIGURE_BYTES):
            panels_seen[panel.id] = last                 # still due: redrawn on a later poll
            continue
        redraw.add(panel.id)
        panels_seen[panel.id] = {"key": key, "at": now}
    return redraw, {"page": page, "panels": panels_seen}
_FIELD_LABELS = {"kind": "Plot type", "readout": "Readout", "component": "Component", "x": "X axis", "y": "Y axis",
                 "window": "Show", "colormap": "Colours"}


def _icon(name: str):
    """One of the SVG icons in viewer.css (x, plus, collapse, expand, stop, check), coloured by the text colour."""
    from dash import html

    return html.Span(className=f"lp-icon lp-icon-{name}")


def _stop_children(label: str, done: bool):
    """The Stop button's content: a stop square (or a check once stopped) before the label; none while stopping."""
    icon = "check" if done else "stop" if label == "Stop" else None
    return [_icon(icon), label] if icon else label


def _toggle_children(is_open: bool):
    return _icon("collapse" if is_open else "expand")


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
        html.Button(_stop_children("Stop", False), id="lp-stop-btn", className="lp-btn lp-btn-stop", n_clicks=0, disabled=True),
        html.Details(className="lp-appearance", children=[
            html.Summary([
                html.Span("Appearance", className="lp-appearance-current"),
                html.Span(swatches, className="lp-appearance-swatches", style={"marginLeft": "8px"}),
                html.Span(className="lp-chev"),
            ]),
            html.Div(className="lp-appearance-panel", children=[
                html.Div("Theme", className="lp-appearance-heading"),
                dcc.RadioItems(id="lp-theme-radio", options=options, value=theme_name,
                               labelClassName="lp-theme-option-label", inputClassName="lp-sr-radio"),
            ]),
        ]),
    ])


def _plot_list(client, state: ViewerState):
    """The plots on screen, one line each with Edit and remove (the same actions as on the plots' own headers)."""
    from dash import html

    panels = state.panels
    if not panels:
        return [html.Div("No plots yet." if client.run is not None else "Waiting for a run…", className="lp-rail-note")]
    return [
        html.Div(className="lp-plotlist-item", children=[
            html.Div(className="lp-plotlist-text", children=[
                html.Div(p.title, className="lp-plotlist-title", title=p.title),
                html.Div(panel_summary(p), className="lp-plotlist-sub"),
            ]),
            html.Button("Edit", id={"type": "lp-edit-l", "index": p.id}, n_clicks=0, className="lp-btn lp-btn-sm lp-btn-ghost"),
            html.Button(_icon("x"), id={"type": "lp-remove-l", "index": p.id}, n_clicks=0, title="Remove this plot",
                        **{"aria-label": "Remove this plot"},
                        className="lp-btn lp-btn-sm lp-btn-ghost"),
        ])
        for p in panels
    ]


def _left_rail(client, state: ViewerState, is_open: bool):
    """The left rail: what is on screen (the plot list and the form that adds or edits a plot) and how it is laid out.
    Collapsed it is a narrow strip with a button that opens it and one that adds a plot."""
    from dash import dcc, html

    def head(title):
        return html.Div(className="lp-group-head", children=[html.Span(title, className="lp-group-title")])

    return html.Div(id="lp-left", className="lp-left" + ("" if is_open else " lp-left-collapsed"), children=[
        html.Button(_toggle_children(is_open), id="lp-left-toggle", className="lp-left-toggle", n_clicks=0,
                    **{"aria-label": "Show or hide the plot controls"},
                    title="Show or hide the plot controls"),
        html.Button(_icon("plus"), id="lp-add-mini", className="lp-left-mini", n_clicks=0, title="Add a plot",
                    **{"aria-label": "Add a plot"}),
        html.Div(className="lp-left-body", children=[
            html.Div(className="lp-left-section", children=[
                head("Plots"),
                html.Button([_icon("plus"), "Add plot"], id="lp-add", className="lp-btn lp-btn-primary lp-left-add", n_clicks=0),
                html.Div(id="lp-plot-list", className="lp-plot-list", children=_plot_list(client, state)),
            ]),
            html.Div(id="lp-builder", className="lp-builder", children=[]),
            html.Div(className="lp-left-section", children=[
                head("Layout"),
                dcc.RadioItems(
                    id="lp-columns", value=state.columns, inline=True, className="lp-columns",
                    options=[{"label": "1 column", "value": 1}, {"label": "2 columns", "value": 2}],
                    labelClassName="lp-columns-label", inputClassName="lp-sr-radio",
                ),
                html.Button("Reset layout", id="lp-reset", className="lp-btn lp-btn-ghost lp-left-reset", n_clicks=0),
            ]),
        ]),
    ])


def _slice_controls(run, panel):
    from dash import dcc, html

    rows = []
    for dim, index, follows in slice_notes(run, panel):
        key = {"panel": panel.id, "axis": dim.id}
        follow = (dcc.Checklist(id={"type": "lp-follow", **key}, options=[{"label": "latest", "value": "latest"}],
                                value=["latest"] if follows else [], className="lp-slice-follow",
                                labelClassName="lp-slice-follow-label")
                  if dim.can_follow else html.Span(className="lp-slice-follow"))
        rows.append(html.Div(className="lp-slice", children=[
            html.Span(dim.label, className="lp-slice-name"),
            follow,
            html.Div(id={"type": "lp-sliderbox", **key}, className="lp-slice-slider" + (" lp-following" if follows else ""),
                     children=[dcc.Slider(id={"type": "lp-slider", **key}, min=0, max=max(dim.size - 1, 0), step=1,
                                          value=index, marks=None, updatemode="mouseup")]),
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
                    html.Button(_icon("x"), id={"type": "lp-remove", "index": p.id}, n_clicks=0, title="Remove this plot",
                                **{"aria-label": "Remove this plot"},
                                className="lp-btn lp-btn-sm lp-btn-ghost"),
                ]),
            ]),
            html.Div(className="lp-graph", children=[dcc.Graph(
                id={"type": "lp-graph", "index": p.id}, figure={}, style={"height": "100%"},
                config={"responsive": True, "displaylogo": False, **({"displayModeBar": False} if is_time_series(p) else {})},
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
    fields = []
    for name in builder.form_fields(run, draft):
        if name == "kind":
            control = dcc.RadioItems(id={"type": "lp-field", "name": "kind"}, options=choices["kind"], value=draft["kind"],
                                     inline=True, className="lp-columns lp-kind", labelClassName="lp-columns-label",
                                     inputClassName="lp-sr-radio")
        else:
            control = dcc.Dropdown(id={"type": "lp-field", "name": name}, options=choices[name], value=draft[name],
                                   clearable=False, searchable=False)
        if name in ("x", "y"):
            control = html.Div(className="lp-axis-row", children=[control, dcc.Checklist(
                id={"type": "lp-field", "name": f"index_{name}"}, options=[{"label": "index", "value": "on",
                                                                            "disabled": draft[name] == TIME or str(draft[name]).startswith("stack:")}],
                value=["on"] if name in draft["index"] else [], className="lp-index", inputClassName="lp-index-box",
            )])
        if name == "colormap":
            toggles = [dcc.Checklist(id={"type": "lp-field", "name": flag}, options=[{"label": text, "value": "on"}],
                                     value=["on"] if draft[flag] else [], className="lp-index", inputClassName="lp-index-box")
                       for flag, text in (("reverse", "reverse"), ("centre", "centre on 0"))]
            control = html.Div(className="lp-axis-row lp-colour-row", children=[control, *toggles])
        fields.append(html.Div(className="lp-builder-field", children=[html.Div(_FIELD_LABELS[name], className="lp-label"),
                                                                        control]))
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


def _rail_views(run, tab: str) -> tuple[str, str, str]:
    """Class names for the rail's tab switch, Info part and Events part: sweeps show Info only; monitors have both."""
    if run is None or run.kind != "monitor":
        return "lp-rail-tabs vev-hidden", "lp-rail-info", "vev-panel vev-hidden"
    return ("lp-rail-tabs", "lp-rail-info" + (" vev-hidden" if tab == "events" else ""),
            "vev-panel" + ("" if tab == "events" else " vev-hidden"))


def _default_tab(run) -> str:
    return "events" if run is not None and run.kind == "monitor" else "info"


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
                html.Div(id="lp-toast", className="lp-toast vev-hidden", role="status", **{"aria-live": "polite"}, children=[
                    html.Span(id="lp-toast-text", className="lp-toast-text"),
                    html.Button("Undo", id="lp-undo-btn", n_clicks=0, className="lp-btn lp-btn-sm"),
                ]),
                html.Div(className="lp-body", children=[
                    _left_rail(client, state, left_rail_open(None, None, False)),
                    html.Div(id="lp-plots", className=f"lp-plots-grid lp-cols-{state.columns}",
                             children=_panel_divs(client, state)),
                    html.Div(id="lp-rail", className="lp-rail" if client.run is not None else "", children=[
                        html.Div(id="lp-rail-tabs", className=_rail_views(client.run, _default_tab(client.run))[0], children=[
                            dcc.RadioItems(
                                id="lp-rail-tab", value=_default_tab(client.run), className="lp-columns",
                                options=[{"label": "Info", "value": "info"}, {"label": "Events", "value": "events"}],
                                labelClassName="lp-columns-label", inputClassName="lp-sr-radio",
                            ),
                        ]),
                        html.Div(id="lp-rail-info", className=_rail_views(client.run, _default_tab(client.run))[1], children=[
                            html.Div(id="lp-rail-live", className="lp-rail-live", children=_rail_live(client, state)),
                            html.Div(id="lp-rail-static", className="lp-rail-static", children=_rail_static(client, state)),
                        ]),
                        events_ui.events_panel(_rail_views(client.run, _default_tab(client.run))[2]),
                    ]),
                ]),
            ]),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client, state)),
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
            dcc.Store(id="lp-left-pref", data=None, storage_type="local"),        # "open" / "collapsed": the user's choice
            dcc.Store(id="lp-win-width", data=None),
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
            prog.text if prog is not None else "—", {"transform": f"scaleX({fraction:.4f})"}, fill_class,
            _stop_children(stop_label, stop_done), stop_disabled, _stop_class(stop_done),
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
        return _stop_children(label, done), disabled, _stop_class(done)

    # ── the panels ────────────────────────────────────────────────────

    @app.callback(
        Output("lp-plots", "children"), Output("lp-plots", "className"), Output("lp-structure", "data"),
        Output("lp-columns", "value"), Output("lp-rail", "className"), Output("lp-rail-static", "children"),
        Output("lp-rail-tab", "value"), Output("lp-plot-list", "children"),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-structure", "data"),
    )
    def refresh_structure(_, __, shown):
        state.sync()
        signature = _signature(client, state)
        if signature == shown:
            return (no_update,) * 8
        return (_panel_divs(client, state), f"lp-plots-grid lp-cols-{state.columns}", signature, state.columns,
                "lp-rail" if client.run is not None else "", _rail_static(client, state), _default_tab(client.run),
                _plot_list(client, state))

    @app.callback(
        Output("lp-left", "className"), Output("lp-left-toggle", "children"),
        Input("lp-left-pref", "data"), Input("lp-win-width", "data"), Input("lp-draft", "data"),
    )
    def show_left_rail(preference, width, draft):
        is_open = left_rail_open(preference, width, draft is not None)
        return "lp-left" + ("" if is_open else " lp-left-collapsed"), _toggle_children(is_open)

    @app.callback(
        Output("lp-left-pref", "data"), Input("lp-left-toggle", "n_clicks"),
        State("lp-left-pref", "data"), State("lp-win-width", "data"), State("lp-draft", "data"),
        prevent_initial_call=True,
    )
    def toggle_left_rail(clicks, preference, width, draft):
        if not clicks:
            return no_update
        return "collapsed" if left_rail_open(preference, width, False) else "open"

    @app.callback(
        Output("lp-rail-tabs", "className"), Output("lp-rail-info", "className"), Output("lp-rail-events", "className"),
        Input("lp-rail-tab", "value"), Input("lp-structure", "data"),
    )
    def show_rail_tab(tab, _):
        return _rail_views(client.run, tab)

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
        Input("vev-selection", "data"), Input("lp-plot-width", "data"),
        State("lp-seen", "data"),
    )
    def refresh_figures(_, structure, theme_name, selection, width, seen):
        state.sync()
        run = client.run
        chosen = selected_ids(Selection.from_dict(selection), run.run_id if run is not None else None)
        graphs = ctx.outputs_list[0]
        if not graphs:                    # panels are not on the page yet; the structure change calls us again
            return [], no_update
        page = [id(run) if run is not None else None, structure, theme_name, state.version, chosen, width]
        panels = {p.id: p for p in state.panels}
        shown = [panels[g["id"]["index"]] for g in graphs if g["id"]["index"] in panels]
        redraw, remembered = refresh_plan(run, shown, seen, page, time.time())
        missing = [g for g in graphs if g["id"]["index"] not in panels]
        if not redraw and not missing and remembered == seen:
            return [no_update] * len(graphs), no_update
        colours = THEMES.get(theme_name, THEMES[theme])
        top = next((p.id for p in state.panels if is_time_series(p)), None)      # only this plot carries the chips
        figures = []
        for graph in graphs:
            panel = panels.get(graph["id"]["index"])
            if panel is None or run is None:
                figures.append(empty_figure("", colours))
            elif panel.id not in redraw:
                figures.append(no_update)
            else:
                view = EventsView(tuple(chosen), panel.id == top, width) if is_time_series(panel) else None
                try:
                    figures.append(figure_for(run, panel, colours, view))
                except Exception as exc:                   # one plot failing never stops the others
                    logging.getLogger("orchid.viewer").warning("could not draw %s: %s", panel.id, exc, exc_info=True)
                    figures.append(failed_figure(exc, colours))
        return figures, remembered

    # ── events: selection and the log ─────────────────────────────────

    @app.callback(
        Output("vev-selection", "data"),
        Input({"type": "lp-graph", "index": ALL}, "clickData"), Input({"type": "vev-row", "id": ALL}, "n_clicks"),
        Input("vev-clear", "n_clicks"),
        State("vev-selection", "data"), State("vev-mods", "data"), State("vev-filter", "value"),
        prevent_initial_call=True,
    )
    def update_selection(_clicks, _rows, _clear, selection, mods, filter_key):
        trigger = ctx.triggered_id
        run = client.run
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
    )
    def refresh_events(_, selection, filter_key, mode, theme_name, seen, paused):
        state.sync()
        run = client.run
        run_id = run.run_id if run is not None else None
        colours = THEMES.get(theme_name, THEMES[theme])
        records = event_records(run, palette_for(colours))
        by_id = {e.id: e for e in records}
        chosen = [i for i in selected_ids(Selection.from_dict(selection), run_id) if i in by_id]
        top = next((p for p in state.panels if is_time_series(p)), None)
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

    # ── the builder and the toolbar ───────────────────────────────────

    @app.callback(Output("lp-builder", "children"), Input("lp-draft", "data"))
    def show_builder(draft):
        return _builder_children(client.run, draft)

    @app.callback(
        Output("lp-draft", "data"), Output("lp-tick", "data"),
        Input("lp-add", "n_clicks"), Input({"type": "lp-edit", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove", "index": ALL}, "n_clicks"), Input({"type": "lp-field", "name": ALL}, "value"),
        Input({"type": "lp-bbtn", "name": ALL}, "n_clicks"), Input("lp-columns", "value"), Input("lp-reset", "n_clicks"),
        Input("lp-add-mini", "n_clicks"), Input({"type": "lp-edit-l", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove-l", "index": ALL}, "n_clicks"),
        State("lp-draft", "data"), State("lp-tick", "data"),
        prevent_initial_call=True,
    )
    def edit_layout(_add, _edits, _removes, _fields, _buttons, _columns, _reset, _mini, _edits_l, _removes_l, draft, tick):
        trigger = ctx.triggered_id
        if trigger is None:
            return no_update, no_update
        value = ctx.triggered[0]["value"]
        state.sync()
        run, tick = client.run, (tick or 0) + 1
        try:
            if trigger in ("lp-add", "lp-add-mini"):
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
            if kind in ("lp-edit", "lp-edit-l"):
                if not value:
                    return no_update, no_update
                return builder.draft_for(run, state.panel(trigger["index"])), no_update
            if kind in ("lp-remove", "lp-remove-l"):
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
                if draft["target"] == "new":
                    state.add(**builder.draft_args(draft))
                else:
                    state.update(draft["target"], **builder.draft_args(draft))
                return None, tick
        except (ValueError, KeyError) as exc:
            if draft is not None and draft.get("target") != "none":
                return {**draft, "error": str(exc.args[0]) if isinstance(exc, KeyError) else str(exc)}, no_update
            return no_update, tick
        return no_update, no_update

    # ── undo after removing a plot ────────────────────────────────────

    @app.callback(
        Output("lp-toast", "className"), Output("lp-toast-text", "children"),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-toast", "className"),
    )
    def show_undo(_, __, shown):
        panel = state.recently_removed()
        cls = "lp-toast" if panel is not None else "lp-toast vev-hidden"
        if cls == shown and panel is None:
            return no_update, no_update
        return cls, f"Removed {panel.title}" if panel is not None else no_update

    @app.callback(
        Output("lp-tick", "data", allow_duplicate=True), Output("lp-toast", "className", allow_duplicate=True),
        Input("lp-undo-btn", "n_clicks"), State("lp-tick", "data"), prevent_initial_call=True,
    )
    def undo_clicked(clicks, tick):
        if not clicks or state.undo_remove() is None:
            return no_update, "lp-toast vev-hidden"
        return (tick or 0) + 1, "lp-toast vev-hidden"

    # ── sliders ───────────────────────────────────────────────────────

    @app.callback(
        Output({"type": "lp-sliderbox", "panel": MATCH, "axis": MATCH}, "className"),
        Output({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        Output({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "max"),
        Input({"type": "lp-follow", "panel": MATCH, "axis": MATCH}, "value"),
        prevent_initial_call=True,
    )
    def follow_toggled(follow):
        key = ctx.triggered_id
        try:
            if follow:
                state.set_slice(key["panel"], key["axis"], None)
                return "lp-slice-slider lp-following", no_update, no_update     # hidden: its position would be stale
            panel = state.panel(key["panel"])
            dim, current = next((d, i) for d, i, _ in slice_notes(client.run, panel) if d.id == key["axis"])
            state.set_slice(key["panel"], key["axis"], current)       # pin where the latest point (or sample) is now
            return "lp-slice-slider", current, max(dim.size - 1, 0)   # a monitor has more samples than when drawn
        except (KeyError, ValueError, StopIteration):
            return no_update, no_update, no_update

    @app.callback(
        Output({"type": "lp-sink", "panel": MATCH, "axis": MATCH}, "children"),
        Input({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        prevent_initial_call=True,
    )
    def slider_moved(index):
        key = ctx.triggered_id
        try:
            panel = state.panel(key["panel"])
            dim = next(d for d, _, _ in slice_notes(client.run, panel) if d.id == key["axis"])
            if index is not None and (key["axis"] in panel.slices or not dim.can_follow):
                state.set_slice(key["panel"], key["axis"], index)        # a following slider is disabled
        except (KeyError, ValueError, StopIteration):
            pass
        return no_update

    # ── clientside: Shift (written to vev-mods by the script), Esc, plot width, hover links (assets/viewer.js) ──
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.init() : ''; }",
        Output("vev-init", "data"), Input("vev-init", "data"),
    )
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.plotWidth() : window.dash_clientside.no_update; }",
        Output("lp-plot-width", "data"), Input("lp-poll", "n_intervals"),
    )
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.windowWidth() : window.dash_clientside.no_update; }",
        Output("lp-win-width", "data"), Input("lp-poll", "n_intervals"),
    )
    app.clientside_callback(
        "function(_) { return window.orchidViewer ? window.orchidViewer.paused() : window.dash_clientside.no_update; }",
        Output("vev-paused", "data"), Input("lp-poll", "n_intervals"),
    )
    app.clientside_callback(
        "function(_) { if (window.orchidViewer) window.orchidViewer.bind(); return window.dash_clientside.no_update; }",
        Output("vev-bind", "data"), Input("lp-poll", "n_intervals"),
    )

    return app
