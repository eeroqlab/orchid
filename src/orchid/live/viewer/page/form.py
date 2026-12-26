"""The plot form (Add plot, Edit…)."""

from __future__ import annotations

from .. import builder
from .icons import _icon

_FIELD_LABELS = {"kind": "Plot type", "readout": "Readout", "component": "Component", "x": "X axis", "y": "Y axis",
                 "direction_x": "Direction", "direction_y": "Direction",
                 "window": "Show", "colormap": "Colours", "waterfall": "Lines"}


def _waterfall_control(run, draft):
    """A multi-line plot's waterfall: the toggle, then (when on) the spacing from one line to the next in the
    readout's unit, empty for automatic (typed, applied on Enter or when the field is left)."""
    from dash import dcc, html

    toggle = _checkbox("waterfall", "waterfall", draft["waterfall"])
    if not draft["waterfall"]:
        return html.Div(className="lp-axis-row", children=[toggle])
    info = run.readouts.get(draft.get("readout")) if run is not None else None
    unit = info.unit if info is not None and isinstance(info.unit, str) else ""
    spacing = draft.get("spacing")
    field = dcc.Input(id={"type": "lp-field", "name": "spacing"}, type="text", inputMode="decimal", debounce=True,
                      value="" if spacing is None else f"{spacing:g}", placeholder="auto", className="lp-spacing")
    # a label around the field names it ("spacing … nA"); the tooltip says what empty means
    return html.Div(className="lp-axis-row lp-waterfall-row", children=[
        toggle,
        html.Label(className="lp-spacing-field", title="From one line to the next; empty: chosen from the data", children=[
            html.Span("spacing", className="lp-spacing-label"), field,
            *([html.Span(unit, className="lp-spacing-unit")] if unit else []),
        ]),
    ])


def _checkbox(name: str, label: str, ticked: bool):
    """A checkbox of the plot form."""
    from dash import dcc

    return dcc.Checklist(id={"type": "lp-field", "name": name}, options=[{"label": label, "value": "on"}],
                         value=["on"] if ticked else [], className="lp-index", inputClassName="lp-index-box")


def _scale_menu(label: str, field: dict):
    """The button at the end of a form field that shows its scale (``Log auto``) and opens a menu: the scales, then the
    field's checkboxes. The scales are buttons, not radio buttons, which would choose as soon as an arrow key moves; the
    page script (assets/viewer.js) moves between them and keeps the menu over the form's rebuild."""
    from dash import html

    ticked = [text for name, text, on in field["checks"] if on and not name.startswith("index_")]
    title = f"{label} scale: {field['scale']}" + (" (auto)" if field["auto"] else "") + "".join(f", {t}" for t in ticked)
    scales = [html.Button(
        id={"type": "lp-scale-pick", "axis": field["axis"], "value": o["value"]}, n_clicks=0, disabled=field["indexed"],
        className="lp-menu-item lp-scale-pick", role="menuitemradio",
        title="Log when the values are evenly spaced in log, else linear" if o["value"] == "auto" else None,
        **{"aria-checked": "true" if o["value"] == field["chosen"] else "false"},
        children=[_icon("check"), html.Span(o["label"]), *([html.Span(o["hint"], className="lp-scale-hint")] if "hint" in o else [])],
    ) for o in field["options"]]
    short = "" if field["checks"] or field["options"][0]["value"] == "auto" else " lp-scale-short"      # just Linear or Log
    return html.Details(id={"type": "lp-scale-menu", "axis": field["axis"]}, className="lp-menu lp-scale-menu" + short, children=[
        html.Summary(className="lp-scale-btn", title=title, **{"aria-label": title}, children=[
            html.Span(field["scale"], className="lp-scale-name"),
            *([html.Span("auto", className="lp-scale-auto")] if field["auto"] else []),
            *([html.Span(className="lp-scale-dot")] if ticked else []),
            _icon("chevron"),
        ]),
        html.Div(className="lp-menu-panel", children=[
            *([html.Div(scales, className="lp-scale-list", role="menu", **{"aria-label": f"{label} scale"})] if scales else []),
            *([html.Div([_checkbox(*check) for check in field["checks"]], className="lp-scale-checks")] if field["checks"] else []),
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
                                     inline=True, className="lp-kind", labelClassName="lp-kind-label",
                                     inputClassName="lp-sr-radio")
        elif name == "waterfall":
            control = _waterfall_control(run, draft)
        else:
            value = draft["directions"].get(name[-1], "both") if name.startswith("direction_") else draft[name]
            control = dcc.Dropdown(id={"type": "lp-field", "name": name}, options=choices[name], value=value,
                                   clearable=False, searchable=False)
        label = "One line per" if name == "y" and draft["kind"] == "multiline" else _FIELD_LABELS[name]
        scale = builder.scale_field(run, draft, name)
        if scale is not None:
            control = html.Div(className="lp-joined", children=[control, _scale_menu(label, scale)])
        elif name == "colormap":                                # a multi-line plot's colours
            control = html.Div(className="lp-axis-row", children=[control, _checkbox("reverse", "reverse", draft["reverse"])])
        fields.append(html.Div(className="lp-builder-field", children=[html.Div(label, className="lp-label"), control]))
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
