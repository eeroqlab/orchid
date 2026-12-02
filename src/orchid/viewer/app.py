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
from .arrangements import DEFAULT as DEFAULT_LAYOUT, LAYOUTS, ORDER as LAYOUT_ORDER, UNITS, arrange
from .figures import cut_max, cut_value, empty_figure, failed_figure, figure_and_note, payload_estimate, sweep_legend
from .model import (
    _FINISHED, TIME, data_dir_parts, data_key, display_time, elapsed_clock, is_time_series, panel_summary, plot_data,
    plot_titles, slice_notes, summarize,
)
from .rail import (
    FIGURE_SPACE, MINUS, Reading, activity_text, left_rail_open, position_rows, progress, readout_rows, run_summary,
    scan_direction, schema_sections, stop_button,
)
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
    icon = "check" if done else "stop" if label.startswith("Stop run") else None
    return [_icon(icon), label] if icon else label


def _toggle_children(is_open: bool):
    return _icon("collapse" if is_open else "expand")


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
    dot = [html.Span(className="lp-dot lp-dot-pulse ov-dot")] if going else []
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
    meta = " · ".join(part for part in (when, _run_status(run, going), size) if part)
    return html.Div(className="ov-run-item lp-run", children=[
        html.Button(id={"type": "lp-run-pick", "run": "live" if live else run.run_id}, n_clicks=0,
                    className="lp-run-pick", title="Follow the live run" if live else "Show this run",
                    **{"aria-pressed": "true" if selected else "false"},
                    children=[html.Span(className="ov-run-item-top", children=[*dot, html.Span(run.name, className="ov-run-item-name")]),
                              html.Span(meta, className="ov-run-item-meta")]),
        html.Div(className="ov-run-item-action", children=[action]),
    ])


def _run_sections(client) -> list[tuple[str, list]]:
    """The runs in memory by section, each once: the current run ("live": going, or ended and not kept; a run that
    was not kept is let go when the next one starts) and Kept (a kept run joins it when it ends)."""
    current = client.run
    going = current is not None and current.status is None
    kept_ids = {r.run_id for r in client.kept}
    shown = current is not None and (going or current.run_id not in kept_ids)
    kept = [r for r in client.kept if not (going and r is current)]
    return [("live", [current] if shown else []), ("kept", kept)]


def _runs_list(client, viewing: _Viewing):
    """The Runs list under the Runs card's title (with the memory all the runs take): the current run (Live while it
    goes, Latest once it ended) and the kept runs, the run this tab shows marked; Clear all under the kept runs, then
    how many runs are kept. Empty when the client keeps no runs (the card is then hidden)."""
    from dash import html

    limit = getattr(client, "keep_runs", 0)
    if not limit or client.run is None:
        return []
    can_keep = len(client.kept) < limit
    body = [html.Div(className="ov-card-head", children=[
        html.H2("Runs", className="ov-card-title"),
        html.Span(_size(sum(r.nbytes for r in client.held_runs())), className="ov-num ov-label", title="Memory the runs take"),
    ])]
    for section, runs in _run_sections(client):
        if not runs:
            continue
        label = "Kept" if section == "kept" else "Live" if runs[0].status is None else "Latest"
        group = [html.Div(label, className="ov-label ov-runs-label"),
                 *[_run_row(client, r, section, r is viewing.run, can_keep) for r in runs]]
        if section == "kept":
            group.append(html.Div(className="lp-runs-clear", children=[html.Button(
                "Clear all", id={"type": "lp-runs-clear", "index": 0}, n_clicks=0, className="lp-link-btn",
                title="Stop keeping every kept run")]))
        body.append(html.Div(className="lp-runs-group", children=group))
    if not can_keep:
        body.append(html.P("All kept places are used. Remove a kept run to keep another.", className="ov-note"))
    body.append(html.P(f"{len(client.kept)} of {limit} runs kept.", className="ov-note ov-runs-count"))
    return body


def _runs_stamp(client, viewing: _Viewing) -> list:
    """What the Runs list shows, without the live run's growing numbers (so rows are not rebuilt under the pointer
    or the keyboard focus while a run goes)."""
    return [[r.run_id, r.status, client.is_kept(r.run_id), r is viewing.run, r is client.run]
            for r in client.held_runs()] if getattr(client, "keep_runs", 0) else []


def _plot_count(client, run, n: int) -> str:
    """The plot toolbar's note: how many plots, and whose (plots belong to the procedure name) when runs can differ."""
    text = f"{n} plot{'' if n == 1 else 's'}"
    return text + (f" · for ‘{run.name}’" if run is not None and getattr(client, "keep_runs", 0) else "")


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
    """Brand, the run's name and folder, progress, elapsed time, the status pill (click it for the connection's details),
    Stop run… (it asks first) or Back to live, and Appearance."""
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
            html.Div([html.Div("Progress", className="lp-label"), html.Span("—", id="lp-progress-text", className="lp-mono lp-num")]),
            html.Div([html.Div("Elapsed", className="lp-label"),
                      html.Span("--:--", id="lp-elapsed", className="lp-mono lp-num", **{"data-clock": ""})]),
            # the status pill opens a small panel with the why and what to do (instead of a banner above the plots)
            html.Details(id="lp-status-box", className="lp-status lp-status-details", children=[
                html.Summary(className="lp-status-summary", title="Connection details", children=[
                    html.Span(id="lp-dot", className="lp-dot lp-dot-mute"),
                    html.Span("Connecting…", id="lp-status-text", className="lp-status-text"),
                    html.Span(className="lp-icon lp-icon-info lp-status-info"),
                ]),
                html.Div(id="lp-status-panel", className="lp-status-panel", role="status"),
            ]),
        ]),
        html.Button(_stop_children("Stop run…", False), id="lp-stop-btn", className="lp-btn lp-btn-stop", n_clicks=0, disabled=True),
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


def _glyph(panel):
    """The small picture of a plot's type in the plot list: a gradient square (heatmap), a line, or three stacked lines
    in the sweep ramp's colours (one trace per outer value)."""
    from dash import html

    if panel.kind == "heatmap":
        return html.Span(className="ov-plotlist-glyph", **{"data-kind": "heatmap"})
    if panel.x is not None and panel.x.startswith("stack:"):
        return html.Span(className="ov-plotlist-glyph", **{"data-kind": "sweeps"},
                         children=[html.Span(className="ov-glyph-wave") for _ in range(3)])
    return html.Span(className="ov-plotlist-glyph", **{"data-kind": "line"}, children=[_icon("trace")])


def _card_dom_id(panel_id: str) -> dict:
    return {"type": "lp-card", "index": panel_id}


def _plot_list(run, state: ViewerState):
    """The plots, one row each (type glyph, title, what it is): a row scrolls to its card. Editing is on the card."""
    from dash import html

    panels = state.panels_for(run)
    if not panels:
        return [html.P("No plots yet." if run is not None else "Waiting for a run…", className="ov-note")]
    titles = plot_titles(run, panels)
    return [
        html.Button(className="ov-plotlist-item", n_clicks=0, title=f"Show {titles[p.id][0]}",
                    **{"data-target": json.dumps(_card_dom_id(p.id), sort_keys=True, separators=(",", ":"))}, children=[
                        _glyph(p),
                        html.Span(className="ov-plotlist-text", children=[
                            html.Span(titles[p.id][0], className="ov-plotlist-name"),
                            html.Span(panel_summary(p), className="ov-plotlist-sub"),
                        ]),
                    ])
        for p in panels
    ]


def _left_rail(client, state: ViewerState, is_open: bool):
    """The sidebar: Runs (which run this tab shows; hidden without earlier runs), Plots (the list, Add plot and the
    form), Run info (the schema, folded at first) and, for a monitor, Events. Collapsed it is a narrow strip with a
    button that opens it and one that adds a plot."""
    from dash import html

    run = client.run
    return html.Div(id="lp-left", className="lp-left" + ("" if is_open else " lp-left-collapsed"), children=[
        # the sidebar's own row above the cards: « folds it to a strip (+ then adds a plot from the strip)
        html.Div(className="ov-sidebar-bar", children=[
            html.Button(_toggle_children(is_open), id="lp-left-toggle", className="ov-iconbtn lp-left-toggle", n_clicks=0,
                        **{"aria-label": "Show or hide the sidebar"}, title="Show or hide the sidebar"),
        ]),
        html.Button(_icon("plus"), id="lp-add-mini", className="lp-left-mini", n_clicks=0, title="Add a plot",
                    **{"aria-label": "Add a plot"}),
        html.Div(className="lp-left-body", children=[
            html.Section(className="ov-card ov-runs-card", children=[
                html.Div(id="lp-runs", className="ov-runs", children=_runs_list(client, _Viewing(client, run))),
                html.P(id="lp-runs-error", className="ov-note lp-runs-error", role="status", **{"aria-live": "polite"}),
            ]),
            html.Section(className="ov-card ov-plots-card", children=[
                html.Div(className="ov-card-head", children=[
                    html.H2("Plots", className="ov-card-title"),
                    html.Button([_icon("plus"), "Add plot"], id="lp-add", n_clicks=0, className="lp-btn lp-btn-sm lp-btn-add"),
                ]),
                html.Div(id="lp-plot-notes", className="lp-plot-notes", role="status"),     # saved plots left out, saving failed
                html.Div(id="lp-plot-list", className="ov-plotlist", children=_plot_list(run, state)),
                html.Div(id="lp-builder", className="lp-builder", children=[]),
            ]),
            html.Details(className="ov-card ov-runinfo", children=[
                html.Summary(children=[
                    html.Span(className="ov-runinfo-sum", children=[
                        html.Span("Run info", className="ov-card-title"),
                        html.Span(run_summary(run), id="lp-runinfo-sum", className="ov-num"),
                    ]),
                    _icon("chevron"),
                ]),
                html.Div(id="lp-rail-static", className="ov-runinfo-body lp-rail-static", children=_rail_static(run, state)),
            ]),
            events_ui.events_card(_events_class(run), _fold_head(
                "events", "Events", "lp-events-body", folded=False,
                right=html.Span("0 entries", id="vev-count", className="vev-count"))),
        ]),
    ])


def _cut_follow_label(dim) -> str:
    return "Follow latest sample" if dim.source == "time" else "Follow latest row"


def _control_bar(run, panel):
    """The line-cut selector at the top of a card, one row per slider: the dimension, a slider over the positions that
    have data, the value it selects, and Follow latest row (moving the slider unticks it; ticking it goes back to the
    row being measured). Empty for a plot that shows all its dimensions."""
    from dash import dcc, html

    rows = []
    for dim, index, follows in slice_notes(run, panel):
        key = {"panel": panel.id, "axis": dim.id}
        # always in the page (a callback writes it); hidden for a readout's own dimension, which has no latest row
        follow = dcc.Checklist(id={"type": "lp-follow", **key}, options=[{"label": _cut_follow_label(dim), "value": "latest"}],
                               value=["latest"] if follows else [], className="ov-follow",
                               labelClassName="ov-check", inputClassName="ov-check-box",
                               style=None if dim.can_follow else {"display": "none"})
        rows.append(html.Div(className="ov-control", children=[
            html.Span(dim.name, className="ov-control-name"),
            html.Div(className="ov-control-slider", children=[
                dcc.Slider(id={"type": "lp-slider", **key}, min=0, max=max(cut_max(run, dim), 0), step=1, value=index,
                           marks=None, updatemode="mouseup", allow_direct_input=False)]),      # the value is shown next to it
            html.Span(cut_value(run, dim, index), id={"type": "lp-cut-value", **key}, className="ov-num ov-control-value"),
            follow,
            dcc.Store(id={"type": "lp-pushed", **key}, data=index),          # the position the page last set itself
            html.Div(id={"type": "lp-sink", **key}, style={"display": "none"}),
        ]))
    return [html.Div(className="ov-controlbar", children=rows)] if rows else []


def _panel_menu(panel_id: str, title: str):
    """The ⋯ menu of a card: Edit…, Duplicate, Remove."""
    from dash import html

    def item(label, kind, danger=False):
        return html.Button(label, id={"type": kind, "index": panel_id}, n_clicks=0, role="menuitem",
                           className="lp-menu-item" + (" lp-menu-danger" if danger else ""))

    return html.Details(className="lp-menu", children=[
        html.Summary(_icon("dots"), className="ov-iconbtn", title=f"{title} options", **{"aria-label": f"{title} options"}),
        html.Div(className="lp-menu-panel", role="menu", children=[
            item("Edit…", "lp-edit"), item("Duplicate", "lp-dup"), item("Remove", "lp-remove", danger=True),
        ]),
    ])


def _panel_divs(run, state: ViewerState):
    """The plot cards (title, subtitle, a chip or legend, the ⋯ menu, the line-cut selector, the graph) in list order,
    and the container for empty slots and the "more below" divider; where each goes is set by the layout."""
    from dash import dcc, html

    panels = state.panels_for(run)
    if not panels:
        text = ("Waiting for a run… The status at the top right says whether the viewer is connected." if run is None else
                "No plots. Click ＋ Add plot, or Reset layout in the Layout menu for the default plots.")
        return [html.Div(text, className="lp-empty"), html.Div(id="lp-slots", className="lp-slots")]
    titles = plot_titles(run, panels)
    # placed from the start (place_cards does it again on a change of layout): a graph drawn before its card has its
    # place in the grid keeps the wrong size until the next resize
    styles, _, slots = card_placement(arrange(state.layout_for(run), panels), True)
    cards = []
    for p in panels:
        title, sub = titles[p.id]
        # the mockup's card (docs/redesign/mockup.html): head (titles, chip, ⋯), the sweep legend on its own row (the
        # chip slot is display: contents, so a legend wraps under the head; viewer.css), the slider bar, the figure
        cards.append(html.Section(id=_card_dom_id(p.id), className="ov-card ov-plot", style=styles.get(p.id, {"display": "none"}), children=[
            html.Div(className="ov-plot-head", children=[
                html.Div(className="ov-plot-titles", children=[
                    html.H3(title, className="ov-plot-title", title=title),
                    html.Span(sub, id={"type": "lp-sub", "index": p.id}, className="ov-plot-sub"),
                ]),
                html.Div(id={"type": "lp-chip", "index": p.id}, className="ov-plot-chip"),
                _panel_menu(p.id, title),
            ]),
            *_control_bar(run, p),
            html.Div(className="ov-figure", children=[dcc.Graph(
                id={"type": "lp-graph", "index": p.id}, figure={}, style={"height": "100%"},
                config={"responsive": True, "displaylogo": False, **({"displayModeBar": False} if is_time_series(p) else {})},
            )]),
        ]))
    return [*cards, html.Div(id="lp-slots", className="lp-slots", children=slots)]


def _grid_style(run, state: ViewerState) -> dict:
    """The plot grid's style for the run's layout (the first page has it before place_cards runs)."""
    if run is None:
        return {}
    return card_placement(arrange(state.layout_for(run), state.panels_for(run)), True)[1]


def _layout_icon(arrangement, small: bool = False):
    """A layout drawn as a rounded frame with its slots (the main one darker), from the same definition as the grid."""
    from dash import html

    return html.Span(className="lp-layout-icon" + (" lp-layout-icon-sm" if small else ""), style={
        "gridTemplateColumns": " ".join(f"{f}fr" for f in arrangement.cols),
        "gridTemplateAreas": " ".join(f'"{row}"' for row in arrangement.areas),
    }, children=[html.Span(className="lp-layout-slot" + (" lp-layout-main" if arrangement.main and name == "a" else ""),
                           style={"gridArea": name}) for name in arrangement.slots])


def _layout_menu():
    """The plot toolbar's layout picker: a button with the current layout, and a popover with the nine layouts in a
    3 × 3 grid (Alt+1…9 pick them too), the current one's name and slot count, and Reset layout."""
    from dash import html

    return html.Details(id="lp-layout-menu", className="lp-layout-menu", children=[
        html.Summary(id="lp-layout-button", className="lp-btn lp-layout-button", **{"aria-haspopup": "menu"}, children=[
            html.Span(id="lp-layout-current", children=[_layout_icon(LAYOUTS[DEFAULT_LAYOUT], small=True)]),
            html.Span(["Layout: ", html.B(LAYOUTS[DEFAULT_LAYOUT].name, id="lp-layout-name")], className="lp-layout-label"),
            html.Span(className="lp-chev"),
        ]),
        html.Div(className="lp-layout-panel", role="menu", children=[
            html.Div(className="lp-layout-panel-head", children=[html.Span("Layout"), html.Span("Alt+1…9", className="lp-num")]),
            html.Div(className="lp-layout-grid", children=[
                html.Button(_layout_icon(LAYOUTS[lid]), id={"type": "lp-layout", "id": lid}, n_clicks=0, role="menuitemradio",
                            className="lp-layout-item", title=f"{LAYOUTS[lid].name} (Alt+{n})",
                            **{"aria-label": f"{LAYOUTS[lid].name} (Alt+{n})", "aria-checked": "false", "data-key": str(n)})
                for n, lid in enumerate(LAYOUT_ORDER, start=1)
            ]),
            html.Div(className="lp-layout-panel-foot", children=[
                html.Span(id="lp-layout-foot"),
                html.Button("Reset layout", id="lp-reset", n_clicks=0, className="lp-link-btn",
                            title="Go back to the default plots and layout"),
            ]),
        ]),
    ])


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
    """The Events card (in the sidebar) is for monitors only (sweeps have no events)."""
    return "ov-card lp-events-card" + ("" if run is not None and run.kind == "monitor" else " vev-hidden")


def _fold_head(key: str, title: str, body_id: str, folded: bool, right=None):
    """The title row of a card that folds: one button (title, an optional note on the right, a chevron). The page
    script folds the card and remembers it in the browser (assets/viewer.js, data-card)."""
    from dash import html

    return html.Button(className="ov-card-head lp-card-fold", n_clicks=0, title=f"Show or hide {title}",
                       **{"aria-expanded": "false" if folded else "true", "aria-controls": body_id}, children=[
                           html.Span(title, className="ov-card-title"),
                           html.Span(className="lp-card-fold-right", children=[*([right] if right is not None else []),
                                                                                  _icon("chevron")]),
                       ])


def _kv(key: str, value: str):
    """A row of the Run info card: a name and a value."""
    from dash import html

    return html.Div(className="ov-kv", children=[html.Span(key, title=key), html.Span(value)])


_RANGES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()     # run -> {readout: range}; goes with the run


def _group(title: str, rows):
    """A titled group of rows (a section of the schema)."""
    from dash import html

    return html.Div(className="ov-kv-group", children=[html.Div(title, className="ov-label"), *[_kv(k, v) for k, v in rows]])


def _reading_spans(value):
    """A reading's number (its padding, the sign in a 1ch slot attached to the digits), unit and count as spans."""
    from dash import html

    if not isinstance(value, Reading):
        return [html.Span(value, className="lp-reading-num")]
    pad = len(value.number) - len(value.number.lstrip(FIGURE_SPACE))
    rest_ = value.number[pad:]
    signed = rest_[:1] in (" ", MINUS)
    number = [html.Span(value.number[:pad]), *([html.Span(rest_[0], className="lp-reading-sign")] if signed else []),
              html.Span(rest_[1:] if signed else rest_)]
    return [html.Span(number, className="lp-reading-num"), html.Span(value.unit, className="lp-reading-unit"),
            *([html.Span(value.count, className="lp-reading-count")] if value.count else [])]


SPARK_POINTS, SPARK_W, SPARK_H = 40, 160, 28


def _sparkline(values):
    """The last readings in the order they were measured, as a small inline SVG line (nothing to draw: None)."""
    from dash import html

    values = [v for v in values if v == v]                    # NaN out
    if len(values) < 2:
        return None
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    step = SPARK_W / (len(values) - 1)
    points = " ".join(f"{i * step:.1f},{SPARK_H - 2 - (v - lo) / span * (SPARK_H - 4):.1f}" for i, v in enumerate(values))
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {SPARK_W} {SPARK_H}'>"
           f"<polyline points='{points}' fill='none' stroke='black' stroke-width='1.4' stroke-linejoin='round'/></svg>")
    url = "data:image/svg+xml," + svg.replace("<", "%3C").replace(">", "%3E").replace("#", "%23")
    return html.Span(className="lp-spark", role="img", **{"aria-label": f"the last {len(values)} readings"},
                     style={"--lp-spark": f'url("{url}")'})          # a mask, coloured by the theme (viewer.css)


def _rail_live(run, state: ViewerState):
    """The Now strip's values, which change with the data: where a sweep's controllers are (the fastest one with its
    direction in a snake scan), the latest value of each shown scalar readout (Choose picks them), and a sparkline of
    the first one's last readings."""
    from dash import html

    if run is None:
        return []
    items = []
    direction = scan_direction(run)
    fastest = len(run.shape) - 1 if run.kind == "sweep" else None
    for axis in (run.axes.values() if run.kind == "sweep" else []):
        reading = dict(position_rows(run)).get(axis.name)
        chip = ([html.Span(("← reverse" if direction == "reverse" else "→ forward"), className="lp-chip lp-dir-chip",
                           title="Direction of the fastest axis in snake order")]
                if direction and axis.dim == fastest else [])
        items.append(html.Div(className="lp-now-item", children=[
            html.Div(axis.name, className="lp-now-label"),
            html.Div(className="lp-now-value lp-reading", children=[*_reading_spans(reading), *chip]),
        ]))
    scalars = [info for info in run.readouts.values() if info.kind == "scalar"]
    if scalars:
        rows = readout_rows(run, state.hidden_for(run), _RANGES.setdefault(run, {}))
        group = [html.Div(className="lp-now-item", children=[
            html.Div(name, className="lp-now-label"),
            html.Div(className="lp-now-value lp-reading", children=_reading_spans(value)),
        ]) for name, value in rows]
        if rows:
            spark = _sparkline(run.recent(rows[0][0], SPARK_POINTS).tolist())
            if spark is not None:
                group.append(html.Div(className="lp-now-item lp-now-spark", children=[
                    html.Div(f"last {SPARK_POINTS} points", className="lp-now-label"), spark]))
        else:
            group.append(html.Div("All scalar readouts are hidden.", className="lp-rail-note"))
        group.append(html.Button("Choose", id="lp-readouts-choose", n_clicks=0, className="lp-link-btn lp-now-choose",
                                 title="Choose the readouts shown", **{"aria-controls": "lp-rail-choose"}))
        items.append(html.Div(className="lp-now-group", children=group))
    return items


def _rail_static(run, state: ViewerState):
    """The Run info card's body, which only changes with the run: the measurement schema."""
    if run is None:
        return []
    return [_group(title, rows) for title, rows in schema_sections(run)]


def _readout_chooser(run, state: ViewerState):
    """The readout choice in the Now strip (a popover opened by Choose): a checkbox per scalar readout."""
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


def card_placement(placement, has_run: bool):
    """The cards' grid placement for a layout, the plot grid's own style, and the empty slots ("+ Add plot") and the
    "N more below" divider. Slots take the window's height (rows of ``--ov-row``, see viewer.css and viewer.js);
    plots beyond them go two to a row below, where the page may scroll."""
    from dash import html

    arrangement = placement.arrangement
    rows = arrangement.rows
    styles, slots = {}, []
    for n, (name, panel_id) in enumerate(placement.slots):
        row, column = arrangement.grid_area(name)
        if panel_id is not None:
            styles[panel_id] = {"gridRow": row, "gridColumn": column}
        elif has_run:
            slots.append(html.Div(className="ov-slot-empty", style={"gridRow": row, "gridColumn": column}, children=[
                html.Button([_icon("plus"), "Add plot"], id={"type": "lp-slot-add", "index": n}, n_clicks=0,
                            className="lp-btn lp-btn-sm lp-btn-add")]))
    extras = placement.extras
    template = f"repeat({rows}, var(--ov-row))"
    if extras:
        slots.append(html.Div(className="ov-overflow-divider", style={"gridRow": f"{rows + 1}", "gridColumn": "1 / -1"}, children=[
            html.Span(f"{arrangement.name} shows {len(arrangement.slots)} · {len(extras)} more below")]))
        for k, panel_id in enumerate(extras):
            half = UNITS // 2
            start = 1 + (k % 2) * half
            styles[panel_id] = {"gridRow": f"{rows + 2 + k // 2}", "gridColumn": f"{start} / {start + half}"}
        template += f" auto repeat({(len(extras) + 1) // 2}, var(--ov-extra-h))"
    return styles, {"gridTemplateRows": template, "--ov-rows": str(rows), "--ov-more": "1" if extras else "0"}, slots


def _panel_chip(run, panel, theme: dict):
    """What sits next to a card's title: a heatmap's colour map, or a sweep plot's legend (the outer values measured
    so far on the theme's ramp, and the live row in the accent colour)."""
    from dash import html

    if panel.kind == "heatmap":
        name = (panel.colormap or "theme colours").lower() + (" reversed" if panel.reverse else "")
        return html.Span(name + (" · centred on 0" if panel.centre else ""), className="ov-chip")
    legend = sweep_legend(run, panel, theme)
    if legend is None:
        return None
    parts = []
    if legend["first"] is not None:
        parts.append(html.Span([f"{legend['name']} {legend['first']}",
                                html.Span(className="ov-sweep-ramp", style={"background": legend["gradient"]}),
                                legend["last"]]))
    if legend["live"] is not None:
        parts.append(html.Span([html.Span(className="ov-sweep-live"), f"live · {legend['live']}"]))
    return html.Div(parts, className="ov-sweep-legend")


_ACTIVITY: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # run -> when its data last grew, and how fast


def with_zoom(figure: dict, zoom: dict | None) -> dict:
    """A figure with the user's zoom (``{"xaxis": [a, b], "yaxis": [c, d]}``) as its axes' ranges, so a data update
    keeps it (see viewer.js zoom for why uirevision alone does not)."""
    if not zoom:
        return figure
    layout = figure["layout"]
    for axis, span in zoom.items():
        if axis in ("xaxis", "yaxis") and isinstance(span, list) and len(span) == 2:
            layout[axis] = {**layout.get(axis, {}), "range": span, "autorange": False}
    return figure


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
                    html.Div(className="lp-center", children=[
                        # the Now strip: live values above the plots (wraps on narrow windows)
                        html.Div(id="lp-now", className="lp-now" + ("" if client.run is not None else " vev-hidden"), children=[
                            html.Div(id="lp-rail-live", className="lp-now-values", children=_rail_live(client.run, state)),
                            html.Div(id="lp-rail-choose", className="lp-rail-choose", **{"data-open": "false"},
                                     children=_readout_chooser(client.run, state)),
                            html.Div(id="lp-now-status", className="lp-now-status lp-num", role="status"),
                        ]),
                        html.Div(className="lp-plot-toolbar", children=[
                            html.Span(_plot_count(client, client.run, len(state.panels_for(client.run))), id="lp-plot-count",
                                      className="lp-plot-count"),
                            _layout_menu(),
                        ]),
                        html.Div(id="lp-plots", className="lp-plots-grid", style=_grid_style(client.run, state),
                                 children=_panel_divs(client.run, state)),
                    ]),
                ]),
            ]),
            dcc.ConfirmDialog(id="lp-confirm-stop", message="Stop this run? Points measured so far are kept."),
            dcc.ConfirmDialog(id="lp-confirm-remove", message="Remove this plot while the run is going?"),
            dcc.Store(id="lp-remove-pending", data=None),
            dcc.Store(id="lp-layout", data=state.layout_for(client.run) if client.run is not None else DEFAULT_LAYOUT),
            dcc.Interval(id="lp-poll", interval=POLL_MS, n_intervals=0),
            dcc.Store(id="lp-structure", data=_signature(client.run, state)),
            dcc.Store(id="lp-view", data=None),               # the run this tab shows: None for the live run
            dcc.Store(id="lp-flash-data", data=None),         # {"text", "until"}: a one-off message for this tab
            dcc.Store(id="lp-zoom", data={}),                 # the user's zoom per plot (viewer.js zoom), put back into figures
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
        pill = {"pulse": "running", "err": "error"}.get(summary.dot, "neutral")
        status_class = f"lp-status lp-status-details lp-pill-{pill}" + (" lp-status-alert" if summary.detail else "")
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

    # ── the panels ────────────────────────────────────────────────────

    @app.callback(
        Output("lp-plots", "children"), Output("lp-structure", "data"), Output("lp-now", "className"),
        Output("lp-rail-static", "children"), Output("lp-runinfo-sum", "children"), Output("lp-rail-choose", "children"),
        Output("lp-plot-list", "children"), Output("lp-plot-count", "children"), Output("lp-layout", "data", allow_duplicate=True),
        Input("lp-poll", "n_intervals"), Input("lp-tick", "data"), State("lp-structure", "data"), State("lp-view", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def refresh_structure(_, __, shown, view=None):
        state.sync()
        run = _viewed(client, state, view).run
        signature = _signature(run, state)
        if signature == shown:
            return (no_update,) * 9
        return (_panel_divs(run, state), signature, "lp-now" + ("" if run is not None else " vev-hidden"),
                _rail_static(run, state), run_summary(run), _readout_chooser(run, state), _plot_list(run, state),
                _plot_count(client, run, len(state.panels_for(run))),
                state.layout_for(run) if run is not None else DEFAULT_LAYOUT)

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

    @app.callback(Output("lp-now-status", "children"), Output("lp-now-status", "className"),
                  Input("lp-poll", "n_intervals"), State("lp-view", "data"))
    def refresh_activity(_, view=None):
        """The Now strip's activity line: "updated 0.4 s ago · 8 pts/s", or "no new data for 12 s" in the warning
        colour when the run is going but nothing arrives (a stalled measurement, not a frozen viewer)."""
        viewing = _viewed(client, state, view)
        text, stalled = activity_text(_ACTIVITY, viewing.run, viewing.live, time.time(), getattr(client, "last_update", None))
        return text, "lp-now-status lp-num" + (" lp-now-stalled" if stalled else "")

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
        Output({"type": "lp-sub", "index": ALL}, "children"), Output({"type": "lp-chip", "index": ALL}, "children"),
        Output({"type": "lp-slider", "panel": ALL, "axis": ALL}, "value"),
        Output({"type": "lp-slider", "panel": ALL, "axis": ALL}, "max"),
        Output({"type": "lp-pushed", "panel": ALL, "axis": ALL}, "data"),
        Output({"type": "lp-cut-value", "panel": ALL, "axis": ALL}, "children"),
        Input("lp-poll", "n_intervals"), Input("lp-structure", "data"), Input("lp-theme-radio", "value"),
        Input("vev-selection", "data"), Input("lp-plot-width", "data"),
        State("lp-seen", "data"), State("lp-zoom", "data"), State("lp-view", "data"),
    )
    def refresh_figures(_, structure, theme_name, selection, width, seen, zoom=None, view=None):
        """Redraw the figures whose data changed (see refresh_plan), with their subtitle (where the sliders are), the
        chip or sweep legend, and the line-cut sliders (a following slider moves with the latest row)."""
        state.sync()
        run = _viewed(client, state, view).run
        chosen = selected_ids(Selection.from_dict(selection), run.run_id if run is not None else None)
        graphs, _seen, subs, chips, sliders, maxes, pushed, values = ctx.outputs_list
        if not graphs:                    # panels are not on the page yet; the structure change calls us again
            return [], no_update, [], [], [no_update] * len(sliders), [no_update] * len(maxes), [no_update] * len(pushed), \
                [no_update] * len(values)
        page = [id(run) if run is not None else None, structure, theme_name, state.version, chosen, width]
        all_panels = state.panels_for(run)
        panels = {p.id: p for p in all_panels}
        shown = [panels[g["id"]["index"]] for g in graphs if g["id"]["index"] in panels]
        redraw, remembered = refresh_plan(run, shown, seen, page, time.time())
        missing = [g for g in graphs if g["id"]["index"] not in panels]
        def unchanged(outputs):
            return [no_update] * len(outputs)

        if not redraw and not missing and remembered == seen:
            return (unchanged(graphs), no_update, unchanged(subs), unchanged(chips), unchanged(sliders), unchanged(maxes),
                    unchanged(pushed), unchanged(values))
        colours = THEMES.get(theme_name, THEMES[theme])
        top = next((p.id for p in all_panels if is_time_series(p)), None)      # only this plot carries the chips
        titles = plot_titles(run, all_panels) if run is not None else {}
        figures, notes = [], {}
        for graph in graphs:
            panel = panels.get(graph["id"]["index"])
            if panel is None or run is None:
                figures.append(empty_figure("", colours))
            elif panel.id not in redraw:
                figures.append(no_update)
            else:
                view = EventsView(tuple(chosen), panel.id == top, width) if is_time_series(panel) else None
                try:
                    figure, notes[panel.id] = figure_and_note(run, panel, colours, view)
                    figures.append(with_zoom(figure, (zoom or {}).get(figure["layout"].get("uirevision"))))
                except Exception as exc:                   # one plot failing never stops the others
                    logging.getLogger("orchid.viewer").warning("could not draw %s: %s", panel.id, exc, exc_info=True)
                    figures.append(failed_figure(exc, colours))
        sub_out, chip_out = [], []
        for item in subs:
            pid = item["id"]["index"]
            if pid in notes:
                note = notes[pid]
                sub_out.append(titles[pid][1] + (f" at {note}" if note else ""))
                chip_out.append(_panel_chip(run, panels[pid], colours))
            else:
                sub_out.append(no_update)
                chip_out.append(no_update)
        cut = {}                                          # (panel, axis) -> (index, max, value text) for redrawn panels
        for pid in notes:
            for dim, index, _ in slice_notes(run, panels[pid]):
                cut[(pid, dim.id)] = (index, max(cut_max(run, dim), index, 0), cut_value(run, dim, index))
        def per_slider(outputs, k):
            return [cut[(o["id"]["panel"], o["id"]["axis"])][k] if (o["id"]["panel"], o["id"]["axis"]) in cut else no_update
                    for o in outputs]
        return (figures, remembered, sub_out, chip_out, per_slider(sliders, 0), per_slider(maxes, 1),
                per_slider(pushed, 0), per_slider(values, 2))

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
        Output("lp-confirm-remove", "displayed"), Output("lp-confirm-remove", "message"), Output("lp-remove-pending", "data"),
        Input("lp-add", "n_clicks"), Input({"type": "lp-edit", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove", "index": ALL}, "n_clicks"), Input({"type": "lp-dup", "index": ALL}, "n_clicks"),
        Input({"type": "lp-field", "name": ALL}, "value"), Input({"type": "lp-bbtn", "name": ALL}, "n_clicks"),
        Input("lp-reset", "n_clicks"), Input("lp-add-mini", "n_clicks"), Input({"type": "lp-slot-add", "index": ALL}, "n_clicks"),
        State("lp-draft", "data"), State("lp-tick", "data"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def edit_layout(_add, _edits, _removes, _dups, _fields, _buttons, _reset, _mini, _slots, draft, tick, view=None):
        """The plot list's actions: Add plot (the sidebar, the strip, an empty slot), the ⋯ menu's Edit…, Duplicate
        and Remove (asked first while the run is going), the form, and Reset layout."""
        trigger = ctx.triggered_id
        quiet = (no_update, no_update, no_update)
        if trigger is None:
            return (no_update, no_update) + quiet
        value = ctx.triggered[0]["value"]
        state.sync()
        viewing = _viewed(client, state, view)
        run, tick = viewing.run, (tick or 0) + 1
        try:
            if trigger in ("lp-add", "lp-add-mini") or (isinstance(trigger, dict) and trigger["type"] == "lp-slot-add"):
                if not value:
                    return (no_update, no_update) + quiet
                new = builder.new_draft(run)
                return (new if new is not None else {
                    "target": "none", "error": "Plots are built from a run's readouts and axes. Start a run first.",
                }), no_update, *quiet
            if trigger == "lp-reset":
                if not value:
                    return (no_update, no_update) + quiet
                state.reset(run=run)
                return None, tick, *quiet
            kind = trigger["type"]
            if kind == "lp-edit":
                if not value:
                    return (no_update, no_update) + quiet
                return builder.draft_for(run, state.panel(trigger["index"], run=run)), no_update, *quiet
            if kind == "lp-dup":
                if not value:
                    return (no_update, no_update) + quiet
                state.duplicate(trigger["index"], run=run)
                return no_update, tick, *quiet
            if kind == "lp-remove":
                if not value:
                    return (no_update, no_update) + quiet
                if viewing.live and run is not None and run.status is None:       # while the run goes: ask first
                    title = plot_titles(run, state.panels_for(run)).get(trigger["index"], ("this plot",))[0]
                    return no_update, no_update, True, f"Remove ‘{title}’ while the run is going?", trigger["index"]
                state.remove(trigger["index"], run=run)
                return no_update, tick, *quiet
            if kind == "lp-field":
                if draft is None or draft.get("kind") is None or value is None:
                    return (no_update, no_update) + quiet
                new = builder.change_field(run, draft, trigger["name"], value)
                same = {k: v for k, v in draft.items() if k not in ("error", "applied")}
                return (no_update if new == same and draft.get("applied") else new), no_update, *quiet   # a rebuilt form re-sends its values
            if kind == "lp-bbtn":
                if not value:
                    return (no_update, no_update) + quiet
                if trigger["name"] == "cancel" or draft is None or draft.get("target") == "none":
                    return None, no_update, *quiet
                if draft["target"] == "new":
                    state.add(**builder.draft_args(draft), run=run)
                    return None, tick, *quiet
                panel = state.update(draft["target"], **builder.draft_args(draft), run=run)
                return {**builder.draft_for(run, panel), "applied": True}, tick, *quiet     # the form stays for the next change
        except (ValueError, KeyError) as exc:
            if draft is not None and draft.get("target") != "none":
                return {**draft, "error": str(exc.args[0]) if isinstance(exc, KeyError) else str(exc)}, no_update, *quiet
            return no_update, tick, *quiet
        return (no_update, no_update) + quiet

    @app.callback(
        Output("lp-tick", "data", allow_duplicate=True),
        Input("lp-confirm-remove", "submit_n_clicks"), State("lp-remove-pending", "data"), State("lp-tick", "data"),
        State("lp-view", "data"), prevent_initial_call=True,
    )
    def remove_confirmed(clicks, pending, tick, view=None):
        if not clicks or not pending:
            return no_update
        state.remove(pending, run=_viewed(client, state, view).run)
        return (tick or 0) + 1

    # ── the layout picker and where the cards go ──────────────────────

    @app.callback(
        Output("lp-layout", "data"), Input({"type": "lp-layout", "id": ALL}, "n_clicks"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def pick_layout(_clicks, view=None):
        trigger = ctx.triggered_id
        if not isinstance(trigger, dict) or not ctx.triggered[0]["value"]:
            return no_update
        run = _viewed(client, state, view).run
        if run is not None:
            state.set_layout(trigger["id"], run=run)
        return trigger["id"]

    @app.callback(
        Output({"type": "lp-card", "index": ALL}, "style"), Output("lp-plots", "style"), Output("lp-slots", "children"),
        Output("lp-layout-current", "children"), Output("lp-layout-name", "children"), Output("lp-layout-foot", "children"),
        Output({"type": "lp-layout", "id": ALL}, "className"), Output({"type": "lp-layout", "id": ALL}, "aria-checked"),
        Input("lp-layout", "data"), Input("lp-structure", "data"), State("lp-view", "data"),
    )
    def place_cards(arrangement_id, _structure, view=None):
        """Put the cards in the layout's slots: only their grid placement changes, so no figure is rebuilt (and zoom,
        kept by uirevision, survives). Empty slots offer "+ Add plot"; plots beyond the slots go two to a row below."""
        run = _viewed(client, state, view).run
        panels = state.panels_for(run) if run is not None else []
        placement = arrange(arrangement_id or DEFAULT_LAYOUT, panels)
        styles, grid_style, slots = card_placement(placement, run is not None)
        cards = ctx.outputs_list[0]
        items = ctx.outputs_list[6]
        arrangement = placement.arrangement
        foot = f"{arrangement.name} · {len(arrangement.slots)} plot slot{'' if len(arrangement.slots) == 1 else 's'}"
        return ([styles.get(c["id"]["index"], {"display": "none"}) for c in cards], grid_style, slots,
                [_layout_icon(arrangement, small=True)], arrangement.name, foot,
                ["lp-layout-item" + (" lp-layout-on" if i["id"]["id"] == arrangement.id else "") for i in items],
                ["true" if i["id"]["id"] == arrangement.id else "false" for i in items])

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

    # ── clientside: Shift (written to vev-mods by the script), Esc, plot width, hover links (assets/viewer.js) ──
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
