"""The layout picker, where the cards go, and Undo."""

from __future__ import annotations

from ..arrangements import DEFAULT as DEFAULT_LAYOUT, arrange
from ..page.layouts import card_placement, _layout_icon
from ..page.runs import _run_label
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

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
                f"Stopped keeping ‘{_run_label(runs[0])}’" if len(runs) == 1 else f"Cleared {len(runs)} kept runs" if runs else None)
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
