"""The Now strip above the plots: position, latest readings and the sparkline."""

from __future__ import annotations

import weakref

from ..rail import FIGURE_SPACE, MINUS, Reading, position_rows, readout_rows, scan_direction
from ..state import ViewerState
from .icons import _icon

_RANGES: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()     # run -> {readout: range}; goes with the run
SPARK_POINTS, SPARK_W, SPARK_H = 40, 160, 28
SHOW_ALL = "*all*"      # the "Show all" item of the hidden readouts' menu (no readout can have this name)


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


def _sparkline(values, label: str = "the last readings"):
    """The last readings in the order they were measured, as a small inline SVG line (nothing to draw: None); ``label``
    is its tooltip and accessible name."""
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
    return html.Span(className="lp-spark", role="img", title=label, **{"aria-label": label},
                     style={"--lp-spark": f'url("{url}")'})          # a mask, coloured by the theme (viewer.css)


def _rail_live(run, state: ViewerState):
    """The Now strip's values, which change with the data: where a sweep's controllers are (the fastest one with its
    direction in a snake scan), the latest value of each shown scalar readout (a × on hover hides it), a sparkline of
    one readout's last readings right after it (the first one shown, or the one whose value was clicked; its name has
    an accent dot), and a "+N hidden" chip whose menu brings hidden readouts back."""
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
        hidden_names = state.hidden_for(run)
        rows = readout_rows(run, hidden_names, _RANGES.setdefault(run, {}))
        shown = [name for name, _ in rows]
        followed = state.spark_for(run) if state.spark_for(run) in shown else (shown[0] if shown else None)
        group = []
        for name, value in rows:
            here = name == followed
            # the value is a button: clicking it makes the sparkline follow this readout (it sits right after it,
            # and the followed readout's name has a dot in the accent colour, like the line)
            group.append(html.Div(className="lp-now-item" + (" ov-now-followed" if here else ""), children=[
                html.Div(className="lp-now-label", children=[
                    name, html.Button(_icon("x"), id={"type": "lp-hide-readout", "name": name}, n_clicks=0, className="ov-now-hide",
                                      title=f"Hide {name}", **{"aria-label": f"Hide {name}"})]),
                html.Button(id={"type": "lp-spark-readout", "name": name}, n_clicks=0, className="lp-now-value lp-reading ov-now-pick",
                            title=f"The sparkline shows {name}" if here else f"Show {name} in the sparkline",
                            **{"aria-pressed": "true" if here else "false"}, children=_reading_spans(value)),
            ]))
            if here:
                spark = _sparkline(run.recent(name, SPARK_POINTS).tolist(), f"{name}: the last {SPARK_POINTS} readings")
                if spark is not None:
                    group.append(html.Div(className="lp-now-item lp-now-spark", children=[spark]))
        hidden = [info.name for info in scalars if info.name in hidden_names]
        if hidden:
            group.append(_hidden_readouts(hidden))
        items.append(html.Div(className="lp-now-group", children=group))
    return items


def _hidden_readouts(names):
    """The Now strip's "+N hidden" chip: a menu with each hidden readout (click to show it again) and Show all."""
    from dash import html

    def item(label, name):
        return html.Button(label, id={"type": "lp-show-readout", "name": name}, n_clicks=0, role="menuitem",
                           className="lp-menu-item")

    return html.Details(className="lp-menu ov-now-more", children=[
        html.Summary(f"+{len(names)} hidden", className="ov-now-more-btn", title="Show a hidden readout again"),
        html.Div(className="lp-menu-panel", role="menu", children=[
            *[item(name, name) for name in names], *([item("Show all", SHOW_ALL)] if len(names) > 1 else []),
        ]),
    ])
