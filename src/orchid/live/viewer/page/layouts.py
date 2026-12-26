"""The layout picker, and where the cards go in the chosen layout."""

from __future__ import annotations

from ..arrangements import DEFAULT as DEFAULT_LAYOUT, LAYOUTS, ORDER as LAYOUT_ORDER, UNITS, arrange
from ..state import ViewerState
from .icons import _icon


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
    """The layout picker, a card beside the Now strip (a tile: "Layout" over the current layout's icon and name, and a
    chevron), and its popover from the tile's bottom right: the nine layouts in a 3 × 3 grid (Alt+1…9 pick them too),
    the current one's name and slot count, and Reset layout."""
    from dash import html

    return html.Details(id="lp-layout-menu", className="lp-layout-menu ov-layout-tile", children=[
        html.Summary(id="lp-layout-button", className="ov-layout-tile-btn", **{"aria-haspopup": "menu"}, children=[
            html.Span("Layout", className="ov-layout-tile-label"),
            html.Span(className="ov-layout-tile-row", children=[
                html.Span(id="lp-layout-current", children=[_layout_icon(LAYOUTS[DEFAULT_LAYOUT], small=True)]),
                html.Span(LAYOUTS[DEFAULT_LAYOUT].name, id="lp-layout-name", className="ov-layout-tile-name"),
                _icon("chevron"),
            ]),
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
