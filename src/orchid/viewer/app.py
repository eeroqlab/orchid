"""The viewer's Dash app: a header, a toolbar, a plot builder and a grid of live panels, fed by a
:class:`LiveClient` and arranged by a :class:`ViewerState`.

The page polls twice a second. A poll only costs something when something changed since the page last
looked: the panels are rebuilt when the run or the layout changed (``structure``), the figures are rebuilt
and sent when data, layout, slices or theme changed, and the header texts are cheap. Edits (add, edit,
remove, columns, reset, sliders) change the :class:`ViewerState`, which saves them per procedure name.

Each tab looks at one run: the live one, or an earlier one the client still holds (the Runs list at the top of
the left rail). The choice is the tab's ``lp-view`` store; every callback reads it as its last ``State`` and finds
the run with :func:`_viewed`.
"""

from __future__ import annotations

import json
import logging
import os
import time
import weakref
from dataclasses import replace

from ..plotting._themes import THEMES, build_theme_picker
from . import builder, events_ui
from .events import (
    EventsView, Selection, compare_rows, event_records, palette_for, select, selected_ids, visible_ids,
)
from .figures import empty_figure, failed_figure, figure_for, payload_estimate
from .model import (
    _FINISHED, TIME, data_dir_parts, data_key, display_time, elapsed_clock, is_time_series, panel_summary, plot_data, slice_notes, summarize,
)
from .rail import Reading, left_rail_open, position_rows, right_rail_open, progress, readout_rows, schema_sections, stop_button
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


def _right_toggle_children(is_open: bool):
    """The right rail's toggle points the other way: » folds it to the right edge, « brings it back."""
    return _icon("expand" if is_open else "collapse")


class _Viewing:
    """The client as one tab sees it: ``run`` is the run the tab looks at; everything else is the client's."""

    def __init__(self, client, run):
        self._client, self.run = client, run

    def __getattr__(self, name):
        return getattr(self._client, name)

    @property
    def live(self) -> bool:
        return self.run is self._client.run


def _viewed(client, state: ViewerState, view) -> _Viewing:
    """The run a tab chose (``view`` is its ``lp-view`` store), or the live run: for no choice, and for a run that is
    no longer in memory (one let go stays reachable while Undo can still bring it back)."""
    run_id = view.get("run_id") if isinstance(view, dict) else None
    run = None
    if run_id is not None:
        find = getattr(client, "find", None)
        run = find(run_id) if find is not None else None
        if run is None:
            run = next((r for r in state.recently_released() if r.run_id == run_id), None)
    return _Viewing(client, run if run is not None else client.run)


def _size(nbytes: int) -> str:
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if nbytes >= scale:
            return f"{nbytes / scale:.1f} {unit}"
    return f"{nbytes} B"


def _run_status(run, live: bool) -> str:
    if run.status is None:
        return "running" if live else "ended"
    return _FINISHED[run.status][0].lower()


def _run_row(client, run, section: str, selected: bool, can_keep: bool):
    """One run in the Runs list: a button that shows it (the whole row: name, start time and status) and, at its end,
    the row's action over the memory the run takes. ``section`` is "live", "recent" or "kept": the live row follows
    the live run (``lp-run-pick`` id "live") and offers a Keep toggle; a recent row offers Keep; a kept row offers ×."""
    from dash import html

    live = section == "live"
    going = live and run.status is None
    when = time.strftime("%H:%M", time.localtime(run.started)) if run.started else "—"
    size = "" if going and run.kind == "monitor" else _size(run.nbytes)      # a monitor grows while it runs
    dot = [html.Span(className="lp-dot lp-dot-pulse lp-run-dot")] if going else []
    key = {"type": "lp-run-keep", "run": run.run_id}
    if section == "kept":
        action = html.Button(_icon("x"), id=key, n_clicks=0, title="Stop keeping this run in memory",
                             **{"aria-label": f"Stop keeping {run.name} in memory"},
                             className="lp-btn lp-btn-sm lp-btn-ghost lp-run-keep lp-run-remove")
    else:
        kept = client.is_kept(run.run_id)                    # only the live run can be kept and still be in its section
        action = html.Button([_icon("check"), "Kept"] if kept else "Keep", id=key, n_clicks=0,
                             title="Stop keeping this run in memory" if kept else "Keep this run in memory" if can_keep
                             else "Remove a kept run first", disabled=not kept and not can_keep,
                             **{"aria-pressed": "true" if kept else "false"},
                             className="lp-btn lp-btn-sm lp-btn-ghost lp-run-keep" + (" lp-run-kept" if kept else ""))
    return html.Div(className="lp-run", children=[
        html.Button(id={"type": "lp-run-pick", "run": "live" if live else run.run_id}, n_clicks=0,
                    className="lp-run-pick", title="Follow the live run" if live else "Show this run",
                    **{"aria-pressed": "true" if selected else "false"},
                    children=[html.Span(className="lp-run-line", children=[*dot, html.Span(run.name, className="lp-run-title")]),
                              html.Span(f"{when} · {_run_status(run, going)}", className="lp-run-sub")]),
        html.Div(className="lp-run-side", children=[action, html.Span(size, className="lp-run-size")]),
    ])


def _run_sections(client) -> list[tuple[str, list]]:
    """The runs in memory by section, each once: Live (the run going now; a kept one stays here until it ends),
    Recent (finished, not kept: the latest and the one before it, which drop off by themselves) and Kept."""
    current, previous = client.run, client.previous
    going = current is not None and current.status is None
    kept_ids = {r.run_id for r in client.kept}
    finished = [previous] if going else [current, previous]
    recent = [r for r in finished if r is not None and r.run_id not in kept_ids]
    kept = [r for r in client.kept if not (going and r is current)]
    return [("live", [current] if going else []), ("recent", recent), ("kept", kept)]


def _runs_list(client, viewing: _Viewing):
    """The Runs list under the Runs card's title: Live, Recent and Kept (empty sections are left out), the run this
    tab shows marked; Clear all under the kept runs; at the bottom how many runs are kept and the memory all the runs
    take. Empty when the client keeps no earlier runs (the card is then hidden)."""
    from dash import html

    limit = getattr(client, "keep_runs", 0)
    if not limit or client.run is None:
        return []
    can_keep = len(client.kept) < limit
    body = []
    for section, runs in _run_sections(client):
        if not runs:
            continue
        group = [html.Div(section.capitalize(), className="lp-label lp-runs-label"),
                 *[_run_row(client, r, section, r is viewing.run, can_keep) for r in runs]]
        if section == "kept":
            group.append(html.Div(className="lp-runs-clear", children=[html.Button(
                "Clear all", id={"type": "lp-runs-clear", "index": 0}, n_clicks=0, className="lp-link-btn",
                title="Stop keeping every kept run")]))
        body.append(html.Div(className="lp-runs-group", children=group))
    if not can_keep:
        body.append(html.Div("All kept places are used. Remove a kept run to keep another.", className="lp-rail-note"))
    body.append(html.Div(className="lp-runs-total", children=[
        html.Span(f"{len(client.kept)} of {limit} kept"),
        html.Span(f"{_size(sum(r.nbytes for r in client.held_runs()))} total"),
    ]))
    return body


def _runs_stamp(client, viewing: _Viewing) -> list:
    """What the Runs list shows, without the live run's growing numbers (so rows are not rebuilt under the pointer
    or the keyboard focus while a run goes)."""
    return [[r.run_id, r.status, client.is_kept(r.run_id), r is viewing.run, r is client.run]
            for r in client.held_runs()] if getattr(client, "keep_runs", 0) else []


def _plots_for(client, run) -> str:
    """The Plots card's note on whose plots these are (plots belong to the procedure name); only with earlier runs."""
    return f"for ‘{run.name}’" if run is not None and getattr(client, "keep_runs", 0) else ""


FLASH_SECONDS = 6.0     # how long a one-off message (a run let go while this tab showed it) stays at the bottom


def _view_state(client, viewing: _Viewing, view) -> dict:
    """What the header says about the run this tab shows: ``tag`` next to the run's name ("earlier run · 10:41"),
    ``button`` in Stop's place ("Back to live", or "New run: <name>" once one started), and ``gone``, the name of a
    chosen run that is no longer in memory (the tab then goes back to the live run and says so at the bottom)."""
    quiet = {"tag": None, "button": None, "title": None, "gone": None}
    if not isinstance(view, dict) or view.get("run_id") is None:
        return quiet
    if viewing.run is None or viewing.run.run_id != view["run_id"]:
        return {**quiet, "gone": view.get("name", "That run")}
    if viewing.live:                     # the latest run, chosen from its row: no newer run to go back to yet
        return quiet
    run = viewing.run
    tag = "earlier run" + (time.strftime(" · %H:%M", time.localtime(run.started)) if run.started else "")
    live = client.run
    if live is not None and live.run_id != view.get("live"):
        return {**quiet, "tag": tag, "button": f"New run: {live.name}", "title": f"A new run started: ‘{live.name}’. Show it"}
    return {**quiet, "tag": tag, "button": "Back to live", "title": "Show the live run"}


def _status_detail(client, summary) -> str:
    """The text of the panel under the header's status: why it is what it is and what to do; else where it connects."""
    if summary.detail:
        return summary.detail
    url = getattr(client, "url", None)
    if url is None:
        return summary.label
    return f"Connected to {url}." if client.connection == "connected" else f"Connecting to {url}…"


def _assets_dir() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def _signature(run, state: ViewerState) -> str:
    """What the panels on the page are made of: the run and the layout version."""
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
            html.Div(className="lp-exp-line", children=[
                html.Span("—", id="lp-run-name", className="lp-exp-name"),
                html.Span(id="lp-run-tag", className="lp-run-tag vev-hidden"),          # "earlier run · 10:41"
            ]),
            html.Div(id="lp-data-info", className="lp-data-info"),
        ]),
        html.Div(className="lp-spacer"),
        html.Div(className="lp-meta", children=[
            html.Div([html.Div("Progress", className="lp-label"), html.Span("—", id="lp-progress-text", className="lp-mono")]),
            html.Div([html.Div("Elapsed", className="lp-label"), html.Span("--:--", id="lp-elapsed", className="lp-mono", **{"data-clock": ""})]),
            # the status opens a small panel with the why and what to do (instead of a banner above the plots)
            html.Details(id="lp-status-box", className="lp-status lp-status-details", children=[
                html.Summary(className="lp-status-summary", title="Connection details", children=[
                    html.Span(id="lp-dot", className="lp-dot lp-dot-mute"),
                    html.Span("Connecting…", id="lp-status-text", className="lp-status-text"),
                    html.Span(className="lp-icon lp-icon-info lp-status-info"),
                ]),
                html.Div(id="lp-status-panel", className="lp-status-panel", role="status"),
            ]),
        ]),
        html.Button(_stop_children("Stop", False), id="lp-stop-btn", className="lp-btn lp-btn-stop", n_clicks=0, disabled=True),
        html.Button("Back to live", id="lp-back-live", n_clicks=0, className="lp-btn lp-btn-back vev-hidden"),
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


def _plot_list(run, state: ViewerState):
    """The plots on screen, one line each with Edit and remove (the same actions as on the plots' own headers)."""
    from dash import html

    panels = state.panels_for(run)
    if not panels:
        return [html.Div("No plots yet." if run is not None else "Waiting for a run…", className="lp-rail-note")]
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
    """The left rail, two cards: Runs (which run this tab shows; hidden without earlier runs) and Plots (the plot list,
    the form that adds or edits a plot, and the layout). Collapsed it is a narrow strip with a button that opens it
    and one that adds a plot."""
    from dash import dcc, html

    def head(title, right=None):
        return html.Div(className="lp-group-head", children=[html.Span(title, className="lp-group-title"), *([right] if right else [])])

    return html.Div(id="lp-left", className="lp-left" + ("" if is_open else " lp-left-collapsed"), children=[
        html.Button(_toggle_children(is_open), id="lp-left-toggle", className="lp-left-toggle", n_clicks=0,
                    **{"aria-label": "Show or hide the plot controls"},
                    title="Show or hide the plot controls"),
        html.Button(_icon("plus"), id="lp-add-mini", className="lp-left-mini", n_clicks=0, title="Add a plot",
                    **{"aria-label": "Add a plot"}),
        html.Div(className="lp-left-body", children=[
            html.Div(className="lp-left-card lp-runs-card", children=[
                head("Runs"),
                html.Div(id="lp-runs", className="lp-runs", children=_runs_list(client, _Viewing(client, client.run))),
                html.Div(id="lp-runs-error", className="lp-rail-note lp-runs-error", role="status", **{"aria-live": "polite"}),
            ]),
            html.Div(className="lp-left-card lp-plots-card", **{"data-card": "plots"}, children=[
                _fold_head("plots", "Plots", "lp-plots-body", folded=False,
                           right=html.Span(_plots_for(client, client.run), id="lp-plots-for", className="lp-group-right lp-plots-for")),
                html.Div(id="lp-plots-body", className="lp-card-body lp-plots-body", children=[
                    html.Div(id="lp-plot-notes", className="lp-plot-notes", role="status"),     # saved plots left out, saving failed
                    html.Div(className="lp-left-section", children=[
                        html.Button([_icon("plus"), "Add plot"], id="lp-add", className="lp-btn lp-btn-primary lp-left-add", n_clicks=0),
                        html.Div(id="lp-plot-list", className="lp-plot-list", children=_plot_list(client.run, state)),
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


def _panel_divs(run, state: ViewerState):
    from dash import dcc, html

    panels = state.panels_for(run)
    if not panels:
        text = ("Waiting for a run… The status at the top right says whether the viewer is connected." if run is None else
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
            html.Button([_icon("check"), "Applied"] if draft.get("applied") else "Apply" if editing else "Add",
                        id={"type": "lp-bbtn", "name": "apply"}, n_clicks=0, className="lp-btn lp-btn-primary"),
            # editing applies each change at once, so leaving the form discards nothing: Close
            html.Button("Close" if editing else "Cancel", id={"type": "lp-bbtn", "name": "cancel"}, n_clicks=0,
                        className="lp-btn lp-btn-ghost"),
        ]),
    ])]


def _stop_class(done: bool) -> str:
    return "lp-btn lp-btn-stop" + (" lp-btn-stop-done" if done else "")


def _events_class(run) -> str:
    """The Events card is for monitors only (sweeps have no events)."""
    return "lp-rail-card lp-events-card" + ("" if run is not None and run.kind == "monitor" else " vev-hidden")


def _fold_head(key: str, title: str, body_id: str, folded: bool, right=None):
    """The title row of a card that folds: one button (title, an optional note on the right, a chevron). The page
    script folds the card and remembers it in the browser (assets/viewer.js, data-card)."""
    from dash import html

    return html.Button(className="lp-group-head lp-card-fold", n_clicks=0, title=f"Show or hide {title}",
                       **{"aria-expanded": "false" if folded else "true", "aria-controls": body_id}, children=[
                           html.Span(title, className="lp-group-title"),
                           html.Span(className="lp-card-fold-right", children=[*([right] if right is not None else []),
                                                                                  _icon("chevron")]),
                       ])


def _kv(key: str, value):
    """A row of the rail: a name and a value. A :class:`Reading` gets its number, unit and count in separate columns
    that keep their width, so the digits stay put as the value changes."""
    from dash import html

    if isinstance(value, Reading):
        number = value.number
        signed = number[:1] in (" ", "-")                    # the sign has its own 1ch slot
        parts = [html.Span(number[0] if signed else "", className="lp-reading-sign"),
                 html.Span(number[1:] if signed else number, className="lp-reading-num"),
                 html.Span(value.unit, className="lp-reading-unit"),
                 html.Span(value.count, className="lp-reading-count")]          # always four: they are grid columns
        shown = html.Span(parts, className="lp-kv-v lp-reading", title=str(value))
    else:
        shown = html.Span(value, className="lp-kv-v")
    return html.Div(className="lp-kv", children=[html.Span(key, className="lp-kv-k", title=key), shown])


_RANGES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()     # run -> {readout: range}; goes with the run


def _group(title: str, rows, right: str | None = None, sub: bool = False, action=None, note=None):
    """A titled group of rows. ``sub``: a small label inside a card (Controllers, Readouts) instead of a ruled title,
    with an optional ``action`` (a button) at its end and a ``note`` under it. A group of readings is one grid (name |
    sign | number | unit | count), so its rows share column widths and their numbers line up, whatever the units and
    counts of the other rows."""
    from dash import html

    if sub:
        head = html.Div(className="lp-label lp-rail-sub", children=[html.Span(title), *([action] if action is not None else [])])
    else:
        head = html.Div([html.Span(title, className="lp-group-title")] + ([html.Span(right, className="lp-group-right")] if right else []),
                        className="lp-group-head")
    readings = any(isinstance(v, Reading) for _, v in rows)
    body = [html.Div(note, className="lp-rail-note")] if note else []
    return html.Div([head, *body, *[_kv(k, v) for k, v in rows]], className="lp-readings" if readings else None)


def _rail_live(run, state: ViewerState):
    """The Now card's values, which change with the data: where a sweep's controllers are, and the latest value of
    each scalar readout (with Choose, which opens the readout choice under them)."""
    from dash import html

    if run is None:
        return []
    groups = []
    position = position_rows(run)
    if position:
        groups.append(_group("Controllers", position, sub=True))
    if any(info.kind == "scalar" for info in run.readouts.values()):
        choose = html.Button("Choose", id="lp-readouts-choose", n_clicks=0, className="lp-link-btn",
                             title="Choose the readouts shown", **{"aria-controls": "lp-rail-choose"})
        rows = readout_rows(run, state.hidden_for(run), _RANGES.setdefault(run, {}))
        groups.append(_group("Readouts", rows, sub=True, action=choose,
                             note=None if rows else "All scalar readouts are hidden."))
    return groups


def _rail_static(run, state: ViewerState):
    """The Schema card's body, which only changes with the run: the measurement schema."""
    if run is None:
        return []
    return [_group(title, rows) for title, rows in schema_sections(run)]


def _readout_chooser(run, state: ViewerState):
    """The readout choice in the Now card (opened by Choose): a checkbox per scalar readout."""
    from dash import dcc, html

    scalars = [info.name for info in run.readouts.values() if info.kind == "scalar"] if run is not None else []
    if not scalars:
        return []
    hidden = set(state.hidden_for(run))
    return [
        dcc.Checklist(id="lp-rail-show", options=[{"label": n, "value": n} for n in scalars],
                      value=[n for n in scalars if n not in hidden], className="lp-rail-show",
                      labelClassName="lp-rail-show-label"),
        html.Div(id="lp-rail-sink", style={"display": "none"}),
    ]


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
                html.Div(id="lp-flash", className="lp-toast lp-flash vev-hidden", role="status", **{"aria-live": "polite"}),
                html.Div(id="lp-toast", className="lp-toast vev-hidden", role="status", **{"aria-live": "polite"}, children=[
                    html.Span(id="lp-toast-text", className="lp-toast-text"),
                    html.Button("Undo", id="lp-undo-btn", n_clicks=0, className="lp-btn lp-btn-sm"),
                ]),
                html.Div(id="lp-body", className="lp-body", children=[
                    _left_rail(client, state, left_rail_open(None, None, False)),
                    html.Div(id="lp-plots", className=f"lp-plots-grid lp-cols-{state.columns}",
                             children=_panel_divs(client.run, state)),
                    html.Div(id="lp-rail", className="lp-rail" if client.run is not None else "", children=[
                        html.Button(_right_toggle_children(True), id="lp-right-toggle", className="lp-left-toggle lp-right-toggle",
                                    n_clicks=0, title="Show or hide the run details",
                                    **{"aria-label": "Show or hide the run details"}),
                        html.Div(className="lp-rail-card lp-now-card", children=[
                            html.Div(className="lp-group-head", children=[html.Span("Now", className="lp-group-title")]),
                            html.Div(id="lp-rail-live", className="lp-rail-live", children=_rail_live(client.run, state)),
                            html.Div(id="lp-rail-choose", className="lp-rail-choose", **{"data-open": "false"},
                                     children=_readout_chooser(client.run, state)),
                        ]),
                        html.Div(className="lp-rail-card lp-schema-card", **{"data-card": "schema", "data-folded": "true"}, children=[
                            _fold_head("schema", "Schema", "lp-rail-static", folded=True),
                            html.Div(id="lp-rail-static", className="lp-card-body lp-rail-static", children=_rail_static(client.run, state)),
                        ]),
                        events_ui.events_card(_events_class(client.run), _fold_head(
                            "events", "Events", "lp-events-body", folded=False,
                            right=html.Span("0 entries", id="vev-count", className="vev-count"))),
                    ]),
                ]),
            ]),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client.run, state)),
            dcc.Store(id="lp-view", data=None),               # the run this tab shows: None for the live run
            dcc.Store(id="lp-flash-data", data=None),         # {"text", "until"}: a one-off message for this tab
            dcc.Store(id="lp-runs-seen", data=None),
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
            dcc.Store(id="lp-right-pref", data=None, storage_type="local"),       # the same for the right rail
            dcc.Store(id="lp-win-width", data=None),
            dcc.Store(id="lp-tick", data=0),
        ])

    app.layout = layout

    @app.callback(Output("lp-root", "className"), Input("lp-theme-radio", "value"), prevent_initial_call=True)
    def set_theme_class(name):
        return f"theme-{name}"

    # ── header and notices ────────────────────────────────────────────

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
        status_class = "lp-status lp-status-details" + (" lp-status-alert" if summary.detail else "")
        prog = progress(run, display_time(viewing))
        fraction = prog.fraction if prog is not None and prog.fraction is not None else 0.0
        fill_class = "lp-progress-fill" + (" lp-progress-err" if run is not None and run.status in ("error", "interrupted") else "")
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
        Output("lp-rail-choose", "children"), Output("lp-plot-list", "children"), Output("lp-plots-for", "children"),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-structure", "data"), State("lp-view", "data"),
    )
    def refresh_structure(_, __, shown, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        signature = _signature(run, state)
        if signature == shown:
            return (no_update,) * 9
        columns = state.columns_for(run)
        return (_panel_divs(run, state), f"lp-plots-grid lp-cols-{columns}", signature, columns,
                "lp-rail" if run is not None else "", _rail_static(run, state), _readout_chooser(run, state),
                _plot_list(run, state), _plots_for(client, run))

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
        Output("lp-body", "className"), Output("lp-right-toggle", "children"),
        Input("lp-right-pref", "data"), Input("lp-win-width", "data"),
    )
    def show_right_rail(preference, width):
        is_open = right_rail_open(preference, width)
        return "lp-body" + ("" if is_open else " lp-right-collapsed"), _right_toggle_children(is_open)

    @app.callback(
        Output("lp-right-pref", "data"), Input("lp-right-toggle", "n_clicks"),
        State("lp-right-pref", "data"), State("lp-win-width", "data"),
        prevent_initial_call=True,
    )
    def toggle_right_rail(clicks, preference, width):
        if not clicks:
            return no_update
        return "collapsed" if right_rail_open(preference, width) else "open"

    @app.callback(Output("lp-rail-events", "className"), Input("lp-structure", "data"), State("lp-view", "data"))
    def show_events_card(_, view=None):
        return _events_class(_viewed(client, state, view).run)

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

    @app.callback(
        Output("lp-rail-sink", "children"), Input("lp-rail-show", "value"), State("lp-view", "data"), prevent_initial_call=True,
    )
    def readouts_chosen(shown, view=None):
        run = _viewed(client, state, view).run
        if run is not None and shown is not None:
            try:
                state.set_rail_hidden([n for n, info in run.readouts.items() if info.kind == "scalar" and n not in shown], run=run)
            except ValueError:
                pass
        return no_update

    @app.callback(
        Output({"type": "lp-graph", "index": ALL}, "figure"), Output("lp-seen", "data"),
        Input("lp-poll", "n_intervals"), Input("lp-structure", "data"), Input("lp-theme-radio", "value"),
        Input("vev-selection", "data"), Input("lp-plot-width", "data"),
        State("lp-seen", "data"), State("lp-view", "data"),
    )
    def refresh_figures(_, structure, theme_name, selection, width, seen, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        chosen = selected_ids(Selection.from_dict(selection), run.run_id if run is not None else None)
        graphs = ctx.outputs_list[0]
        if not graphs:                    # panels are not on the page yet; the structure change calls us again
            return [], no_update
        page = [id(run) if run is not None else None, structure, theme_name, state.version, chosen, width]
        all_panels = state.panels_for(run)
        panels = {p.id: p for p in all_panels}
        shown = [panels[g["id"]["index"]] for g in graphs if g["id"]["index"] in panels]
        redraw, remembered = refresh_plan(run, shown, seen, page, time.time())
        missing = [g for g in graphs if g["id"]["index"] not in panels]
        if not redraw and not missing and remembered == seen:
            return [no_update] * len(graphs), no_update
        colours = THEMES.get(theme_name, THEMES[theme])
        top = next((p.id for p in all_panels if is_time_series(p)), None)      # only this plot carries the chips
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

    # ── the builder and the toolbar ───────────────────────────────────

    @app.callback(Output("lp-builder", "children"), Input("lp-draft", "data"), State("lp-view", "data"))
    def show_builder(draft, view=None):
        return _builder_children(_viewed(client, state, view).run, draft)

    @app.callback(
        Output("lp-draft", "data"), Output("lp-tick", "data"),
        Input("lp-add", "n_clicks"), Input({"type": "lp-edit", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove", "index": ALL}, "n_clicks"), Input({"type": "lp-field", "name": ALL}, "value"),
        Input({"type": "lp-bbtn", "name": ALL}, "n_clicks"), Input("lp-columns", "value"), Input("lp-reset", "n_clicks"),
        Input("lp-add-mini", "n_clicks"), Input({"type": "lp-edit-l", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove-l", "index": ALL}, "n_clicks"),
        State("lp-draft", "data"), State("lp-tick", "data"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def edit_layout(_add, _edits, _removes, _fields, _buttons, _columns, _reset, _mini, _edits_l, _removes_l, draft, tick,
                    view=None):
        trigger = ctx.triggered_id
        if trigger is None:
            return no_update, no_update
        value = ctx.triggered[0]["value"]
        state.sync()
        run, tick = _viewed(client, state, view).run, (tick or 0) + 1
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
                state.reset(run=run)
                return None, tick
            if trigger == "lp-columns":
                if value == state.columns_for(run):
                    return no_update, no_update
                state.set_columns(value, run=run)
                return no_update, tick
            kind = trigger["type"]
            if kind in ("lp-edit", "lp-edit-l"):
                if not value:
                    return no_update, no_update
                return builder.draft_for(run, state.panel(trigger["index"], run=run)), no_update
            if kind in ("lp-remove", "lp-remove-l"):
                if not value:
                    return no_update, no_update
                state.remove(trigger["index"], run=run)
                return no_update, tick
            if kind == "lp-field":
                if draft is None or draft.get("kind") is None or value is None:
                    return no_update, no_update
                new = builder.change_field(run, draft, trigger["name"], value)
                same = {k: v for k, v in draft.items() if k not in ("error", "applied")}
                return (no_update if new == same and draft.get("applied") else new), no_update   # a rebuilt form re-sends its values
            if kind == "lp-bbtn":
                if not value:
                    return no_update, no_update
                if trigger["name"] == "cancel" or draft is None or draft.get("target") == "none":
                    return None, no_update
                if draft["target"] == "new":
                    state.add(**builder.draft_args(draft), run=run)
                    return None, tick
                panel = state.update(draft["target"], **builder.draft_args(draft), run=run)
                return {**builder.draft_for(run, panel), "applied": True}, tick     # the form stays for the next change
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
        panel, runs = state.recently_removed(), state.recently_released()
        text = (f"Removed {panel.title}" if panel is not None else
                f"Stopped keeping ‘{runs[0].name}’" if len(runs) == 1 else f"Cleared {len(runs)} kept runs" if runs else None)
        cls = "lp-toast" if text is not None else "lp-toast vev-hidden"
        if cls == shown and text is None:
            return no_update, no_update
        return cls, text if text is not None else no_update

    @app.callback(
        Output("lp-tick", "data", allow_duplicate=True), Output("lp-toast", "className", allow_duplicate=True),
        Input("lp-undo-btn", "n_clicks"), State("lp-tick", "data"), prevent_initial_call=True,
    )
    def undo_clicked(clicks, tick):
        if not clicks or (not state.undo_release() and state.undo_remove() is None):
            return no_update, "lp-toast vev-hidden"
        return (tick or 0) + 1, "lp-toast vev-hidden"

    # ── earlier runs: the Runs list, choosing one, keeping them ───────

    @app.callback(
        Output("lp-runs", "children"), Output("lp-runs-seen", "data"),
        Output("lp-runs-error", "children", allow_duplicate=True),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-runs-seen", "data"), State("lp-view", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def refresh_runs(_, __, seen, view=None):
        state.sync()
        viewing = _viewed(client, state, view)
        stamp = _runs_stamp(client, viewing)
        if stamp == seen:
            return no_update, no_update, no_update
        error = no_update if ctx.triggered_id == "lp-tick" else ""     # a refusal stays until the list changes again
        return _runs_list(client, viewing), stamp, error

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
        Input({"type": "lp-runs-clear", "index": ALL}, "n_clicks"),     # a pattern: the button exists only with kept runs
        State("lp-tick", "data"),
        prevent_initial_call=True,
    )
    def keep_runs(_keeps, _clear, tick):
        trigger = ctx.triggered_id
        if trigger is None or not ctx.triggered[0]["value"]:
            return no_update, no_update
        try:
            if trigger["type"] == "lp-runs-clear":
                state.release_runs()
            elif client.is_kept(trigger["run"]):
                state.release_runs([trigger["run"]])
            else:
                state.keep_run(trigger["run"])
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

    # ── sliders ───────────────────────────────────────────────────────

    @app.callback(
        Output({"type": "lp-sliderbox", "panel": MATCH, "axis": MATCH}, "className"),
        Output({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"),
        Output({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "max"),
        Input({"type": "lp-follow", "panel": MATCH, "axis": MATCH}, "value"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def follow_toggled(follow, view=None):
        key = ctx.triggered_id
        run = _viewed(client, state, view).run
        try:
            if follow:
                state.set_slice(key["panel"], key["axis"], None, run=run)
                return "lp-slice-slider lp-following", no_update, no_update     # hidden: its position would be stale
            panel = state.panel(key["panel"], run=run)
            dim, current = next((d, i) for d, i, _ in slice_notes(run, panel) if d.id == key["axis"])
            state.set_slice(key["panel"], key["axis"], current, run=run)  # pin where the latest point (or sample) is now
            return "lp-slice-slider", current, max(dim.size - 1, 0)   # a monitor has more samples than when drawn
        except (KeyError, ValueError, StopIteration):
            return no_update, no_update, no_update

    @app.callback(
        Output({"type": "lp-sink", "panel": MATCH, "axis": MATCH}, "children"),
        Input({"type": "lp-slider", "panel": MATCH, "axis": MATCH}, "value"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def slider_moved(index, view=None):
        key = ctx.triggered_id
        run = _viewed(client, state, view).run
        try:
            panel = state.panel(key["panel"], run=run)
            dim = next(d for d, _, _ in slice_notes(run, panel) if d.id == key["axis"])
            if index is not None and (key["axis"] in panel.slices or not dim.can_follow):
                state.set_slice(key["panel"], key["axis"], index, run=run)   # a following slider is disabled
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
