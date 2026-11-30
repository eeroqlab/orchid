"""Plotly figures for the viewer's panels, built from a :class:`LiveRun`: a line or a heatmap of what
:func:`~orchid.viewer.model.plot_data` cuts out of the readout (the sweep's stored positions already line up
with the axis coordinates, so there is no scan-order logic here). A line against time is drawn with the
events strip above it.

``figure_for`` returns a plain dict (``data`` / ``layout``) ready for ``dcc.Graph``.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import plotly.colors
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..endpoint.state import LiveRun
from ..plotting._themes import plotly_template
from .events import EventsView, chip_layout, event_origin, event_records, fmt_t, fmt_value, palette_for
from .model import (
    MAX_TIME_ROWS, Dim, PanelSpec, PlotData, axis_title, coords, is_time_series, plot_data, validate, value_label,
)
from .rail import format_value

__all__ = ["MAX_CELLS", "empty_figure", "figure_for"]

MAX_CELLS = 250_000          # cells a heatmap sends; above this the axis that is not stacked (or time) is binned
MAX_BLOCK_TICKS = 20         # labelled blocks along a stacked axis
MAX_SEPARATORS = 60          # blocks of a stacked axis beyond which no separator lines are drawn


def _base(theme: dict, panel_id: str, run_id: str | None) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(**plotly_template(theme))
    fig.update_layout(uirevision=f"{run_id}:{panel_id}", showlegend=False)
    fig.update_xaxes(exponentformat="SI")          # 1.2G, not 1.2B
    fig.update_yaxes(exponentformat="SI")
    return fig


def empty_figure(message: str, theme: dict) -> dict:
    """A blank figure with one line of text, for a panel that has nothing to show."""
    fig = _base(theme, "empty", None)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.add_annotation(text=message, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper",
                       font=dict(color=theme["ink_mute"], size=13))
    return fig.to_dict()


def _range(values) -> list | None:
    if isinstance(values, list) or values is None or not len(values):      # labels: plotly places them itself
        return None
    lo, hi = float(np.nanmin(values)), float(np.nanmax(values))
    return [lo, hi] if hi > lo else None


def _slice_title(run: LiveRun, data: PlotData) -> str | None:
    """Where the sliders are, e.g. ``B = 0.5 T (latest) · freq = 6e+09 Hz · t = 00:23.2 (latest)``."""
    parts = []
    for dim, index, follows in data.notes:
        latest = " (latest)" if follows else ""
        if dim.source == "time":
            parts.append("no samples yet" if data.times is None or not data.times.size
                         else f"t = {fmt_t(float(data.times[index]) - event_origin(run))}{latest}")
        elif isinstance(dim.values, list) and index < len(dim.values):
            parts.append(f"{dim.name} = {dim.values[index]}")
        elif dim.values is not None and index < len(dim.values):
            unit = f" {dim.unit}" if dim.unit else ""
            parts.append(f"{dim.name} = {float(dim.values[index]):.4g}{unit}{latest}")
        else:
            parts.append(f"{dim.name} #{index}{latest}")
    return " · ".join(parts) or None


def _colorbar(text: str) -> dict:
    return dict(title=dict(text=text, font=dict(size=11)), thickness=12)


def _time_axis(run: LiveRun, panel: PanelSpec, data: PlotData):
    """Times from the run's first sample, kept to the window and thinned to MAX_TIME_ROWS for a heatmap; the
    values cut the same way. Returns the new values and coordinates."""
    t = data.times - event_origin(run) if data.times.size else data.times
    keep = np.arange(t.size)
    if t.size and panel.window is not None:
        keep = keep[t >= t[-1] - panel.window]
    if keep.size > MAX_TIME_ROWS:
        keep = keep[np.unique(np.linspace(0, keep.size - 1, MAX_TIME_ROWS).round().astype(int))]
    axis = 0 if data.y is not None and data.y.source == "time" else -1
    return np.take(data.values, keep, axis=axis), t[keep]


def _point_text(dim: Dim, values, i: int) -> str:
    if isinstance(values, list):
        return f"{dim.name} = {values[i]}"
    unit = f" {dim.unit}" if dim.unit else ""
    return f"{dim.name} = {float(values[i]):.4g}{unit}"


def _stacked(fig: go.Figure, letter: str, dim: Dim) -> list[str]:
    """Lay out a stacked axis: one label per point (``#42 · Vsd = -4.5 mV · Vgt = 0.1 V``, shown on hover), ticks
    at the start of blocks naming the outer value, and a faint line between blocks. Returns the labels, which are
    the axis's coordinates."""
    outer, inner = dim.parts
    outer_values, inner_values = coords(outer, False), coords(inner, False)
    n = inner.size
    labels = [f"#{k} · {_point_text(outer, outer_values, k // n)} · {_point_text(inner, inner_values, k % n)}"
              for k in range(dim.size)]
    starts = list(range(0, dim.size, n))
    shown = starts[::max(1, math.ceil(len(starts) / MAX_BLOCK_TICKS))]
    axis = dict(type="category", categoryorder="array", categoryarray=labels, tickmode="array",
                tickvals=[labels[k] for k in shown], ticktext=[_point_text(outer, outer_values, k // n) for k in shown])
    (fig.update_xaxes if letter == "x" else fig.update_yaxes)(**axis)
    if len(starts) <= MAX_SEPARATORS:
        for k in starts[1:]:
            line = dict(type="line", layer="above", name="block-separator", line=dict(width=0.6, color="rgba(127,127,127,0.45)"))
            if letter == "x":
                fig.add_shape(**line, xref="x", yref="y domain", x0=k - 0.5, x1=k - 0.5, y0=0, y1=1)
            else:
                fig.add_shape(**line, xref="x domain", yref="y", x0=0, x1=1, y0=k - 0.5, y1=k - 0.5)
    return labels


def _bin(values: np.ndarray, axis: int, factor: int) -> np.ndarray:
    """The mean of each ``factor`` neighbours along ``axis`` (the last group may be shorter; NaN is skipped)."""
    n = values.shape[axis]
    groups = math.ceil(n / factor)
    pad = [(0, 0)] * values.ndim
    pad[axis] = (0, groups * factor - n)
    padded = np.pad(values.astype(np.float64), pad, constant_values=np.nan)
    shape = list(values.shape)
    shape[axis:axis + 1] = [groups, factor]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)             # a group with no measured point stays NaN
        return np.nanmean(padded.reshape(shape), axis=axis + 1).astype(values.dtype)


def _budget(z: np.ndarray, x, y, data: PlotData):
    """Keep a heatmap within MAX_CELLS by binning the longer axis that is neither stacked nor time; returns the new
    values and coordinates and a note for the title (None when nothing was binned)."""
    if z.size <= MAX_CELLS:
        return z, x, y, None
    choices = [(z.shape[a], a, dim) for a, dim in ((1, data.x), (0, data.y)) if dim.source not in ("stack", "time")]
    if not choices:
        return z, x, y, None
    _, axis, dim = max(choices, key=lambda c: c[0])
    factor = math.ceil(z.size / MAX_CELLS)
    old = x if axis == 1 else y
    new = old[::factor] if isinstance(old, list) else _bin(np.asarray(old, dtype=np.float64), 0, factor)
    x, y = (new, y) if axis == 1 else (x, new)
    return _bin(z, axis, factor), x, y, f"{dim.name} binned ×{factor}"


def _colorscale(panel: PanelSpec, theme: dict) -> list:
    """The heatmap's colour scale: the chosen map or the theme's own, reversed if asked."""
    scale = plotly.colors.get_colorscale(panel.colormap) if panel.colormap else theme["colorscale"]
    if panel.reverse:
        scale = [[round(1 - float(p), 6), c] for p, c in reversed(scale)]
    return scale


def _line(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData) -> go.Figure:
    info = run.readouts[panel.readout]
    as_index = "x" in panel.index_axes
    fig = _base(theme, panel.id, run.run_id)
    x = _stacked(fig, "x", data.x) if data.x.source == "stack" else data.x_coords
    y = data.values if data.values is not None else np.array([])
    x = x if data.values is not None else []
    points = data.x.source in ("axis", "stack")
    fig.add_scatter(x=x, y=y, mode="lines+markers" if points else "lines", connectgaps=False,
                    line=dict(color=theme["traces"][0], width=1.5), marker=dict(size=4 if data.x.source == "axis" else 2))
    fig.update_xaxes(title_text=axis_title(data.x, as_index), range=_range(x) if data.x.source == "axis" else None)
    fig.update_yaxes(title_text=value_label(info, panel.component))
    return _titled(fig, _slice_title(run, data), theme)


def _heatmap(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData) -> go.Figure:
    info = run.readouts[panel.readout]
    fig = _base(theme, panel.id, run.run_id)
    z, x, y = data.values, data.x_coords, data.y_coords
    if data.x.source == "stack":
        x = _stacked(fig, "x", data.x)
    if data.y.source == "stack":
        y = _stacked(fig, "y", data.y)
    if z is not None and "time" in (data.x.source, data.y.source):
        z, t = _time_axis(run, panel, data)
        x, y = (t, y) if data.x.source == "time" else (x, t)
    if z is None:
        z = np.full((len(y), len(x)), np.nan, np.float32)
    z, x, y, binned = _budget(z, x, y, data)
    fig.add_heatmap(x=x, y=y, z=z, colorscale=_colorscale(panel, theme), colorbar=_colorbar(value_label(info, panel.component)),
                    hoverongaps=False, **({"zmid": 0} if panel.centre else {}))
    fig.update_xaxes(title_text=axis_title(data.x, "x" in panel.index_axes), range=_range(x) if data.x.source == "axis" else None)
    fig.update_yaxes(title_text=axis_title(data.y, "y" in panel.index_axes), range=_range(y) if data.y.source == "axis" else None)
    return _titled(fig, " · ".join(t for t in (_slice_title(run, data), binned) if t) or None, theme)


CHIP_WIDTH, CHIP_ROW, MAX_CHIP_ROWS = 96, 26, 3        # pixels: a label chip, the height of one row of them, rows kept


def _chip_text(event, theme: dict) -> str:
    name = event.param if len(event.param) <= 13 else event.param[:12] + "…"
    return (f"<span style='font-size:9px;color:{theme['ink_mute']}'>{name.upper()}</span><br>"
            f"<b>{fmt_value(event, short=True)}</b>  <span style='color:{theme['ink_faint']}'>{event.t:.1f}s</span>")


def _monitor(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None, data: PlotData) -> go.Figure:
    """A line against time: the reading with, above it, a strip with one marker per controller change.
    Selected events get a guide through the reading and, on the plot that ``view.chips`` is set for, a label chip."""
    view = view or EventsView()
    info = run.readouts[panel.readout]
    t, y = data.times, data.values
    origin = event_origin(run)
    t = t - origin if t.size else t
    hi = float(t[-1]) if t.size else 1.0
    lo = max(hi - panel.window, 0.0) if panel.window is not None else 0.0
    if hi <= lo:
        hi = lo + 1.0
    keep = t >= lo
    shown = [e for e in event_records(run, palette_for(theme)) if lo <= e.t <= hi]
    selected = set(view.selected)
    chosen = [e for e in shown if e.id in selected]

    placements, hidden = ([], [])
    if view.chips and chosen:
        placements, hidden = chip_layout([(e.id, e.t) for e in chosen], lo=lo, hi=hi, width=view.width, chip=CHIP_WIDTH,
                                         max_rows=MAX_CHIP_ROWS, left=64, right=24)
    rows = max((p.row for p in placements), default=-1) + 1

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.08, 0.92], vertical_spacing=0.012)
    template = plotly_template(theme)
    fig.update_layout(**template)
    fig.update_layout(uirevision=f"{run.run_id}:{panel.id}", showlegend=False, hovermode="closest", clickmode="event",
                      dragmode=False, margin=dict(l=64, r=24, t=28 + rows * CHIP_ROW + (6 if hidden else 0), b=46))

    fig.add_scatter(x=t[keep], y=y[keep], mode="lines", name="reading", line=dict(color=theme["traces"][0], width=1.5),
                    row=2, col=1)
    fig.add_scatter(
        x=[e.t for e in shown], y=[0.5] * len(shown), mode="markers", name="events",
        marker=dict(
            symbol=["triangle-up" if e.toggle and e.on else "triangle-down" if e.toggle else "diamond" for e in shown],
            color=[e.color for e in shown], size=[13 if e.id in selected else 10 for e in shown],
            opacity=[1.0 if e.id in selected else 0.55 for e in shown],
            line=dict(width=[1.2 if e.id in selected else 0 for e in shown], color=theme["ink"]),
        ),
        customdata=[e.id for e in shown],
        text=[f"<b>{e.param}</b><br>{fmt_value(e)}<br>t = {fmt_t(e.t)}" for e in shown],
        hovertemplate="%{text}<extra></extra>", row=1, col=1,
    )
    if t.size:
        fig.add_scatter(x=[float(t[-1])], y=[float(y[-1])], mode="markers", name="now",
                        marker=dict(color=theme["accent"], size=8), hoverinfo="skip", row=2, col=1)
        fig.add_shape(type="line", xref="x", yref="paper", x0=float(t[-1]), x1=float(t[-1]), y0=0, y1=1,
                      line=dict(color=theme["accent"], width=1))
    fig.add_shape(type="line", xref="x domain", yref="y", x0=0, x1=1, y0=0, y1=0, line=dict(color=theme["hairline"], width=1))
    for e in chosen:
        fig.add_shape(type="line", xref="x", yref="y2 domain", x0=e.t, x1=e.t, y0=0, y1=1, layer="below", name="event-guide",
                      line=dict(color=e.color, width=1), opacity=0.45 if len(chosen) > 1 else 0.8)
    for p in placements:
        e = next(c for c in chosen if c.id == p.id)
        fig.add_annotation(
            x=e.t, y=0.5, xref="x", yref="y", axref="pixel", ayref="pixel", ax=p.dx, ay=-(24 + p.row * CHIP_ROW),
            showarrow=True, arrowhead=0, arrowwidth=1, arrowcolor=e.color, xanchor="center", yanchor="bottom",
            text=_chip_text(e, theme), align="left", width=CHIP_WIDTH - 8, bgcolor=theme["panel"], bordercolor=e.color,
            borderwidth=1.2, borderpad=3, name="event-chip", font=dict(family="ui-monospace, Menlo, monospace", size=10, color=theme["ink"]),
        )
    if hidden:
        fig.add_annotation(x=1, y=1, xref="paper", yref="paper", xanchor="right", yanchor="bottom", showarrow=False,
                           yshift=rows * CHIP_ROW + 2, text=f"+{len(hidden)} more selected", font=dict(size=10, color=theme["ink_faint"]))

    axis = {k: v for k, v in template["xaxis"].items()}
    fig.update_xaxes(visible=False, range=[lo, hi], fixedrange=True, row=1, col=1)
    fig.update_yaxes(visible=False, range=[-0.1, 1.1], fixedrange=True, row=1, col=1)
    fig.update_xaxes(**axis, range=[lo, hi], fixedrange=True, exponentformat="SI", title_text="time (s)", row=2, col=1)
    fig.update_yaxes(**template["yaxis"], fixedrange=True, exponentformat="SI", title_text=value_label(info, panel.component), row=2, col=1)
    return _titled(fig, _slice_title(run, data), theme)


def _titled(fig: go.Figure, notes: str | None, theme: dict) -> go.Figure:
    if notes:
        fig.update_layout(title=dict(text=notes, x=0.01, xanchor="left", font=dict(size=11, color=theme["ink_mute"])))
    return fig


def figure_for(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None = None) -> dict:
    """The figure of one panel for the run as it is now (a message instead if the panel cannot show this run).
    ``view`` carries the event selection for lines against time."""
    problem = validate(run, panel)
    if problem:
        return empty_figure(problem, theme)
    data = plot_data(run, panel, np.float32 if panel.kind == "heatmap" else np.float64)
    if is_time_series(panel):
        return _monitor(run, panel, theme, view, data).to_dict()
    return (_heatmap if panel.kind == "heatmap" else _line)(run, panel, theme, data).to_dict()
