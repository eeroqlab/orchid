"""The Events card of the rail, as Dash components: the static frame (filter, selection bar, compare panel,
log, help) and the parts that are rebuilt as events and the selection change (the rows and the compare rows).

The frame keeps its ids for the lifetime of the page, so the filter and the Clear button can be callback inputs;
only their contents are updated.
"""

from __future__ import annotations

from .events import CompareRow, Event, fmt_set, fmt_t, fmt_value, kind_label

__all__ = ["compare_children", "events_card", "rows_children"]


def events_card(class_name: str, head):
    """The Events card as it first appears (empty); callbacks fill in the counts, the compare rows and the log.
    ``head`` is its title row (a fold button with the entry count); ``class_name`` its initial class, so that a page
    for a sweep does not flash it before a callback hides it."""
    from dash import dcc, html

    return html.Div(id="lp-rail-events", className=class_name, **{"data-card": "events"}, children=[
        head,
        html.Div(id="lp-events-body", className="lp-card-body vev-panel", children=[
            dcc.RadioItems(
                id="vev-filter", value="all", className="vev-seg", labelClassName="vev-seg-opt", inputClassName="vev-seg-radio",
                options=[{"label": "All", "value": "all"}, {"label": "Setpoints", "value": "num"}, {"label": "Toggles", "value": "toggle"}],
            ),
            # always in the layout (Dash needs a callback input's id to exist); hidden while nothing is selected
            html.Div(id="vev-selbar", className="vev-selbar vev-hidden", children=[
                html.Div(className="vev-selbar-count", children=[
                    html.Span("0", id="vev-selnum", className="vev-selnum"), html.Span("selected", className="vev-sellabel"),
                ]),
                html.Button("Clear · Esc", id="vev-clear", className="vev-clear", n_clicks=0),
            ]),
            html.Div(id="vev-compare", className="vev-cmp vev-hidden", children=[
                html.Div(className="vev-cmp-head", children=[
                    html.Span("Reading at selection", id="vev-cmp-title", className="vev-cmp-title"),
                    dcc.RadioItems(
                        id="vev-mode", value="settled", className="vev-seg vev-seg-small", labelClassName="vev-seg-opt",
                        inputClassName="vev-seg-radio",
                        options=[{"label": "Settled", "value": "settled"}, {"label": "At event", "value": "event"}],
                    ),
                ]),
                html.Div(id="vev-cmp-rows"),
            ]),
            html.Div(id="vev-rows", className="vev-rows", children=[]),
            html.Div(className="vev-help", children=[html.Span("click · ⇧ range"), html.Span("esc · clear")]),
        ]),
    ])


def rows_children(records: list[Event], selected: set[int], visible: list[int]) -> list:
    """The log, newest first, for the events the filter lets through."""
    from dash import html

    by_id = {e.id: e for e in records}
    rows = []
    for position, event_id in enumerate(reversed(visible)):
        event = by_id[event_id]
        chosen = event_id in selected
        cls = "vev-row" + (" vev-row-selected" if chosen else " vev-row-latest" if position == 0 else "")
        value_cls = "vev-row-val " + ("vev-row-val-on" if event.toggle and event.on else "vev-row-val-off" if event.toggle else "vev-row-val-num")
        rows.append(html.Div(
            id={"type": "vev-row", "id": event_id}, className=cls, n_clicks=0, style={"--row-color": event.color},
            children=[
                html.Span(className="vev-row-bar"),
                html.Span(className="vev-row-check", children=[html.Span(className="vev-row-check-mark")] if chosen else []),
                html.Span(fmt_t(event.t), className="vev-row-t"),
                html.Div(className="vev-row-meta", children=[
                    html.Div(event.param, className="vev-row-name", title="\n".join([event.param, *fmt_set(event)])),
                    html.Div(kind_label(event), className="vev-row-kind"),
                ]),
                html.Span(fmt_value(event), className=value_cls),
            ],
        ))
    rows.append(html.Div("— start of the run —" if rows else "No events yet. Set a controller while the monitor runs.",
                         className="vev-row-end"))
    return rows


def compare_children(rows: list[CompareRow]) -> list:
    """One line per selected event, in time order: colour, time, the reading and the change from the line before."""
    from dash import html

    out = []
    for row in rows:
        if row.delta is None:
            delta, delta_cls = "—", "vev-cmp-dy vev-cmp-dy-none"
        else:
            delta = f"{'+' if row.delta >= 0 else '-'}{abs(row.delta):.4g}"
            delta_cls = "vev-cmp-dy " + ("vev-cmp-dy-pos" if row.delta >= 0 else "vev-cmp-dy-neg")
        out.append(html.Div(className="vev-cmp-row", children=[
            html.Span(className="vev-cmp-color", style={"background": row.event.color}),
            html.Span(f"{row.event.t:.1f}s", className="vev-cmp-t", title=f"{row.event.param}: {fmt_value(row.event)}"),
            html.Span("—" if row.value is None else f"{row.value:.4g}", className="vev-cmp-y"),
            html.Span(delta, className=delta_cls, title="change from the line above"),
        ]))
    return out
