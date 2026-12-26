"""Redraw the figures whose data changed, with their chips and line-cut sliders."""

from __future__ import annotations

import logging
import time

from ..events import EventsView, Selection, selected_ids
from ..figures import cut_max, cut_value, drawn_references, empty_figure, failed_figure, figure_parts, payload_estimate
from ..model import data_key, is_time_series, plot_titles, slice_notes
from ..page.plots import _panel_chip, _title_tooltip
from ..themes import THEMES
from ..viewing import _viewed

BIG_FIGURE_BYTES = 2_000_000       # figures this large are refreshed at most every BIG_FIGURE_INTERVAL s while a run goes
BIG_FIGURE_INTERVAL = 2.0


def refresh_plan(run, panels: list, seen, page: list, now: float) -> tuple[set, dict]:
    """Which panels need a new figure, and what the browser should remember.

    ``page`` is what changes every figure at once (the run object, the structure, the theme, slider pins, the event
    selection, the plot width): when it differs from the last time, every panel is redrawn. Otherwise a panel is
    redrawn when its :func:`~orchid.live.viewer.model.data_key` changed, except that while the run is going a figure of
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


def with_zoom(figure: dict, zoom: dict | None) -> dict:
    """A figure with the user's zoom (``{"xaxis": [a, b], "yaxis": [c, d]}``) as its axes' ranges, so a data update
    keeps it (see viewer.js zoom for why uirevision alone does not). The backward half of a there-and-back axis gets
    the same range, mirrored."""
    if not zoom:
        return figure
    layout = figure["layout"]
    for axis, span in zoom.items():
        if axis in ("xaxis", "yaxis") and isinstance(span, list) and len(span) == 2:
            layout[axis] = {**layout.get(axis, {}), "range": span, "autorange": False}
            if axis[0] in layout.get("meta", {}).get("mirrored", ()):
                layout[f"{axis}2"] = {**layout[f"{axis}2"], "range": span[::-1], "autorange": False}
    return figure


def register(app, client, state, theme) -> None:
    from dash import ALL, Input, Output, State, ctx, no_update

    @app.callback(
        Output({"type": "lp-graph", "index": ALL}, "figure"), Output("lp-seen", "data"),
        Output({"type": "lp-title", "index": ALL}, "title"), Output({"type": "lp-chip", "index": ALL}, "children"),
        Output({"type": "lp-slider", "panel": ALL, "axis": ALL}, "value"),
        Output({"type": "lp-slider", "panel": ALL, "axis": ALL}, "max"),
        Output({"type": "lp-pushed", "panel": ALL, "axis": ALL}, "data"),
        Output({"type": "lp-cut-value", "panel": ALL, "axis": ALL}, "children"),
        Input("lp-poll", "n_intervals"), Input("lp-structure", "data"), Input("lp-theme-radio", "value"),
        Input("vev-selection", "data"), Input("lp-plot-width", "data"),
        State("lp-seen", "data"), State("lp-zoom", "data"), State("lp-view", "data"),
    )
    def refresh_figures(_, structure, theme_name, selection, width, seen, zoom=None, view=None):
        """Redraw the figures whose data changed (see refresh_plan), with their title's tooltip (where the sliders are),
        the binning chip or sweep legend, and the line-cut sliders (a following slider moves with the latest row)."""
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
        figures, notes, binned, refs = [], {}, {}, {}
        overlays = state.overlays(run) if run is not None else []
        for graph in graphs:
            panel = panels.get(graph["id"]["index"])
            if panel is None or run is None:
                figures.append(empty_figure("", colours))
            elif panel.id not in redraw:
                figures.append(no_update)
            else:
                view = EventsView(tuple(chosen), panel.id == top, width) if is_time_series(panel) else None
                try:
                    figure, notes[panel.id], binned[panel.id] = figure_parts(run, panel, colours, view, overlays)
                    refs[panel.id] = drawn_references(figure)
                    figures.append(with_zoom(figure, (zoom or {}).get(figure["layout"].get("uirevision"))))
                except Exception as exc:                   # one plot failing never stops the others
                    logging.getLogger("orchid.live.viewer").warning("could not draw %s: %s", panel.id, exc, exc_info=True)
                    figures.append(failed_figure(exc, colours))
        sub_out, chip_out = [], []
        for item in subs:
            pid = item["id"]["index"]
            if pid in notes:
                title, sub = titles[pid]
                sub_out.append(_title_tooltip(title, sub, notes[pid]))
                chip_out.append(_panel_chip(run, panels[pid], colours, binned.get(pid), refs.get(pid, ())))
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
