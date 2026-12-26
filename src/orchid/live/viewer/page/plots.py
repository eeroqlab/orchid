"""The plots: their list in the sidebar, and the cards with their menu, line-cut sliders, chips and legends."""

from __future__ import annotations

import json

from ..arrangements import arrange
from ..figures import HIDDEN_MARK, cut_max, cut_value, line_legend, run_tag, sweep_legend
from ..model import is_time_series, is_versus, panel_summary, plot_titles, slice_notes
from ..state import ViewerState
from .icons import _icon
from .layouts import card_placement


def _signature(run, state: ViewerState) -> str:
    """What the panels on the page are made of: the run and the layout version."""
    return "idle" if run is None else f"{run.run_id}|{state.structure_version}"


def _glyph(panel):
    """The small picture of a plot's type in the plot list: a gradient square (heatmap), a line, or three stacked lines
    in the sweep ramp's colours (one trace per outer value)."""
    from dash import html

    if panel.kind == "heatmap":
        return html.Span(className="ov-plotlist-glyph", **{"data-kind": "heatmap"})
    if panel.kind == "multiline":
        return html.Span(className="ov-plotlist-glyph", **{"data-kind": "sweeps"},
                         children=[html.Span(className="ov-glyph-wave") for _ in range(3)])
    return html.Span(className="ov-plotlist-glyph", **{"data-kind": "line"}, children=[_icon("trace")])


def _card_dom_id(panel_id: str) -> dict:
    return {"type": "lp-card", "index": panel_id}


def _plot_list(run, state: ViewerState):
    """The plots, one row each: a button (type glyph, title, what it is) that scrolls to its card, and the plot's ⋯ menu
    (Edit…, Duplicate, Remove), next to the form it opens."""
    from dash import html

    panels = state.panels_for(run)
    if not panels:
        return [html.P("No plots yet." if run is not None else "Waiting for a run…", className="ov-note")]
    titles = plot_titles(run, panels)
    return [
        html.Div(className="ov-plotlist-row", **{"data-panel": p.id}, children=[
            html.Button(className="ov-plotlist-item", n_clicks=0, title=f"Show {titles[p.id][0]}",
                        **{"data-target": json.dumps(_card_dom_id(p.id), sort_keys=True, separators=(",", ":"))}, children=[
                            _glyph(p),
                            html.Span(className="ov-plotlist-text", children=[
                                html.Span(titles[p.id][0], className="ov-plotlist-name"),
                                html.Span(panel_summary(p), className="ov-plotlist-sub"),
                            ]),
                        ]),
            _panel_menu(p.id, titles[p.id][0]),
        ])
        for p in panels
    ]


def _cut_follow_label(dim) -> str:
    """What the slider's Latest checkbox does, as its tooltip (the box itself says only "Latest", so a row fits on one
    line in a small card)."""
    return "Follow the latest sample" if dim.source == "time" else "Follow the latest row"


def _control_bar(run, panel):
    """The line-cut selector at the top of a card, one line per slider: the dimension, a slider over the positions that
    have data, the value it selects, and Latest, which follows the row being measured (moving the slider unticks it;
    ticking it goes back to that row). Empty for a plot that shows all its dimensions."""
    from dash import dcc, html

    rows = []
    for dim, index, follows in slice_notes(run, panel):
        key = {"panel": panel.id, "axis": dim.id}
        # always in the page (a callback writes it); hidden for a readout's own dimension, which has no latest row
        follow = html.Span(title=_cut_follow_label(dim), className="ov-follow-wrap",
                           style=None if dim.can_follow else {"display": "none"}, children=[
                               dcc.Checklist(id={"type": "lp-follow", **key}, options=[{"label": "Latest", "value": "latest"}],
                                             value=["latest"] if follows else [], className="ov-follow",
                                             labelClassName="ov-check", inputClassName="ov-check-box")])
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
    """A plot's ⋯ menu in the Plots list: Edit…, Duplicate, Remove."""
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
        # the card: its title (what it is: the readout, the axes and the slices are on the plot and the sliders; the whole
        # description is the title's tooltip), a chip (binning) or a sweep plot's legend (the chip slot is display:
        # contents, so a legend wraps under the head; viewer.css), the slider bar, the figure. Its ⋯ menu is on its row
        # in the Plots list.
        cards.append(html.Section(id=_card_dom_id(p.id), className="ov-card ov-plot", style=styles.get(p.id, {"display": "none"}), children=[
            html.Div(className="ov-plot-head", children=[
                html.Div(className="ov-plot-titles", children=[
                    # the title finds the plot in the Plots list, where its ⋯ menu is (assets/viewer.js)
                    html.H3(html.Button(title, id={"type": "lp-title", "index": p.id}, className="ov-plot-title-btn",
                                        title=_title_tooltip(title, sub, None)), className="ov-plot-title"),
                ]),
                html.Div(id={"type": "lp-chip", "index": p.id}, className="ov-plot-chip"),
            ]),
            *_control_bar(run, p),
            html.Div(className="ov-figure", children=[dcc.Graph(
                id={"type": "lp-graph", "index": p.id}, figure={}, style={"height": "100%"},
                config={"responsive": True, "displaylogo": False, **({"displayModeBar": False} if is_time_series(p) else {})},
            )]),
        ]))
    return [*cards, html.Div(id="lp-slots", className="lp-slots", children=slots)]


def _title_tooltip(title: str, sub: str, note: str | None) -> str:
    """A card title's tooltip: what the plot shows, where its sliders are, and what a click does."""
    return f"{title} — {sub}" + (f" at {note}" if note else "") + "\nClick to show it in the Plots list"


def _line_legend(run, theme: dict, refs, ways):
    """A line plot's legend while it draws both directions of a sweep (``ways``) or kept runs behind it (``refs``): the
    shown run in its colour (or colours), then each reference."""
    from dash import html

    def item(colour, text, cls=""):
        return html.Span([html.Span(className="ov-ref-line" + cls, style={"background": colour}), text])

    shown = [(f"{run_tag(run)} {way}" if refs else way, colour) for way, colour in ways] or [(run_tag(run), theme["traces"][0])]
    return html.Div([item(colour, text, " is-main") for text, colour in shown] + [item(colour, tag) for tag, colour in refs],
                    className="ov-sweep-legend ov-ref-legend")


def _panel_chip(run, panel, theme: dict, binned: str | None = None, refs=()):
    """What sits next to (a chip) or under (a legend) a card's title: "freq binned ×3" when a heatmap was binned to
    keep it small, "every 4th Vgt" when a multi-line plot draws only some of its lines (nothing else on the card says
    so), a plot's legend when it draws one line per value (the values measured so far on the ramp, and the live
    row in the live colour), and a line plot's legend while it draws both directions of a sweep or kept runs behind it
    (``refs``: their tags and colours). Nothing for other plots."""
    from dash import html

    chip = None
    if binned:
        why = []
        if not binned.endswith(HIDDEN_MARK) or " · " in binned:
            why.append("Only these lines are drawn, to keep the plot light (and the latest and live ones)" if panel.kind == "multiline"
                       else "Only these samples are drawn, to keep the plot light (and the newest one)" if is_versus(panel)
                       else "Neighbouring points are averaged to keep the plot small")
        if binned.endswith(HIDDEN_MARK):
            why.append("A log scale cannot show zero or negative values")
        chip = html.Span(binned, className="ov-chip", title=". ".join(why))
    ways = line_legend(run, panel, theme) if run is not None else []
    if refs or ways:
        legend_div = _line_legend(run, theme, refs, ways)
        return [chip, legend_div] if chip is not None else legend_div
    legend = sweep_legend(run, panel, theme)
    if legend is None:
        return chip
    parts = []
    if legend["first"] is not None:
        parts.append(html.Span([f"{legend['name']} {legend['first']}",
                                html.Span(className="ov-sweep-ramp", style={"background": legend["gradient"]}),
                                legend["last"]]))
    if legend["live"] is not None:
        parts.append(html.Span([html.Span(className="ov-sweep-live"), f"live · {legend['live']}"]))
    legend_div = html.Div(parts, className="ov-sweep-legend")
    return [chip, legend_div] if chip is not None else legend_div
