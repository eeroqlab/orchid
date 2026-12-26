"""The sidebar: Runs, Plots, Run info and Events."""

from __future__ import annotations

from .. import events_ui
from ..rail import run_summary, schema_sections
from ..state import ViewerState
from ..viewing import _Viewing
from .icons import _icon
from .plots import _plot_list
from .runs import _runs_list


def _left_rail(client, state: ViewerState):
    """The sidebar, always open: Runs (which run this tab shows; hidden without earlier runs), Plots (the list, Add
    plot and the form), Run info (the schema, folded at first) and, for a monitor, Events."""
    from dash import html

    run = client.run
    return html.Div(id="lp-left", className="lp-left", children=[
        html.Div(className="lp-left-body", children=[
            html.Section(className="ov-card ov-runs-card", children=[
                html.Div(id="lp-runs", className="ov-runs", children=_runs_list(client, _Viewing(client, run), state)),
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


def _group(title: str, rows):
    """A titled group of rows (a section of the schema)."""
    from dash import html

    return html.Div(className="ov-kv-group", children=[html.Div(title, className="ov-label"), *[_kv(k, v) for k, v in rows]])


def _rail_static(run, state: ViewerState):
    """The Run info card's body, which only changes with the run: the measurement schema."""
    if run is None:
        return []
    return [_group(title, rows) for title, rows in schema_sections(run)]
