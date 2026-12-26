"""The header: brand, the run's name and folder, progress, the status pill, Stop and the theme menu."""

from __future__ import annotations

from ..themes import build_theme_picker
from .icons import _icon


def _stop_children(label: str, done: bool):
    """The Stop button's content: a stop square (or a check once stopped) before the label; none while stopping."""
    icon = "check" if done else "stop" if label.startswith("Stop run") else None
    return [_icon(icon), label] if icon else label


def _stop_class(done: bool) -> str:
    return "lp-btn lp-btn-stop" + (" lp-btn-stop-done" if done else "")


def _status_detail(client, summary) -> str:
    """The text of the panel under the header's status: why it is what it is and what to do; else where it connects."""
    if summary.detail:
        return summary.detail
    url = getattr(client, "url", None)
    if url is None:
        return summary.label
    return f"Connected to {url}." if client.connection == "connected" else f"Connecting to {url}…"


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
            html.Summary(title="Theme", **{"aria-label": "Theme"}, children=[             # the swatches say what it is
                html.Span(swatches, id="lp-theme-swatches", className="lp-appearance-swatches"),
                html.Span(className="lp-chev"),
            ]),
            html.Div(className="lp-appearance-panel", children=[
                html.Div("Theme", className="lp-appearance-heading"),
                dcc.RadioItems(id="lp-theme-radio", options=options, value=theme_name,
                               labelClassName="lp-theme-option-label", inputClassName="lp-sr-radio"),
            ]),
        ]),
    ])
