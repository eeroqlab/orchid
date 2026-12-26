"""The plot form and the plots' actions: add, edit, duplicate, remove, reset."""

from __future__ import annotations

from .. import builder
from ..page.form import _builder_children
from ..viewing import _viewed


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

    @app.callback(Output("lp-builder", "children"), Input("lp-draft", "data"), State("lp-view", "data"))
    def show_builder(draft, view=None):
        return _builder_children(_viewed(client, state, view).run, draft)

    @app.callback(
        Output("lp-draft", "data"), Output("lp-tick", "data"),
        Input("lp-add", "n_clicks"), Input({"type": "lp-edit", "index": ALL}, "n_clicks"),
        Input({"type": "lp-remove", "index": ALL}, "n_clicks"), Input({"type": "lp-dup", "index": ALL}, "n_clicks"),
        Input({"type": "lp-field", "name": ALL}, "value"), Input({"type": "lp-bbtn", "name": ALL}, "n_clicks"),
        Input("lp-reset", "n_clicks"), Input({"type": "lp-slot-add", "index": ALL}, "n_clicks"),
        Input({"type": "lp-scale-pick", "axis": ALL, "value": ALL}, "n_clicks"),
        State("lp-draft", "data"), State("lp-tick", "data"), State("lp-view", "data"),
        prevent_initial_call=True,
    )
    def edit_layout(_add, _edits, _removes, _dups, _fields, _buttons, _reset, _slots, _scales, draft, tick, view=None):
        """The plot list's actions: Add plot (the Plots card, an empty slot), the ⋯ menu's Edit…, Duplicate
        and Remove (at once: the toast at the bottom offers Undo), the form, and Reset layout."""
        trigger = ctx.triggered_id
        if trigger is None:
            return (no_update, no_update)
        value = ctx.triggered[0]["value"]
        state.sync()
        run, tick = _viewed(client, state, view).run, (tick or 0) + 1
        try:
            if trigger == "lp-add" or (isinstance(trigger, dict) and trigger["type"] == "lp-slot-add"):
                if not value:
                    return (no_update, no_update)
                new = builder.new_draft(run)
                return (new if new is not None else {
                    "target": "none", "error": "Plots are built from a run's readouts and axes. Start a run first.",
                }), no_update
            if trigger == "lp-reset":
                if not value:
                    return (no_update, no_update)
                state.reset(run=run)
                return None, tick
            kind = trigger["type"]
            if kind == "lp-edit":
                if not value:
                    return (no_update, no_update)
                return builder.draft_for(run, state.panel(trigger["index"], run=run)), no_update
            if kind == "lp-dup":
                if not value:
                    return (no_update, no_update)
                state.duplicate(trigger["index"], run=run)
                return no_update, tick
            if kind == "lp-remove":
                if not value:
                    return (no_update, no_update)
                state.remove(trigger["index"], run=run)
                return no_update, tick
            if kind in ("lp-field", "lp-scale-pick"):
                name = trigger["name"] if kind == "lp-field" else f"scale_{trigger['axis']}"
                if kind == "lp-scale-pick":                   # a menu's button; a rebuilt form sends its 0 clicks
                    value = trigger["value"] if value else None
                if draft is None or draft.get("kind") is None or value is None:
                    return (no_update, no_update)
                new = builder.change_field(run, draft, name, value)
                same = {k: v for k, v in draft.items() if k not in ("error", "applied")}
                return (no_update if new == same and draft.get("applied") else new), no_update   # a rebuilt form re-sends its values
            if kind == "lp-bbtn":
                if not value:
                    return (no_update, no_update)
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
        return (no_update, no_update)
