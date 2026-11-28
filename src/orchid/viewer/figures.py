"""Plotly figures for the viewer's panels, built from a :class:`LiveRun` (the sweep's stored positions
already line up with the axis coordinates, so there is no scan-order logic here).

``figure_for`` returns a plain dict (``data`` / ``layout``) ready for ``dcc.Graph``.
"""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go

from ..endpoint.state import LiveRun
from ..plotting._themes import plotly_template
from .model import PanelSpec, resolve_index, slice_notes, validate
from .rail import format_value

__all__ = ["empty_figure", "figure_for"]


def _label(name: str, unit) -> str:
    return f"{name} ({unit})" if isinstance(unit, str) and unit else name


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


def _axis(run: LiveRun, name: str):
    axis = run.axes.get(name)
    if axis is None:
        raise KeyError(name)
    return axis


def _range(values: np.ndarray):
    lo, hi = float(np.min(values)), float(np.max(values))
    return [lo, hi] if hi > lo else None


def _slice_title(run: LiveRun, panel: PanelSpec) -> str | None:
    """Where the slice is, e.g. ``z = 20 T · y = 4 (latest)``; None when nothing is sliced."""
    parts = []
    for axis, index, follows in slice_notes(run, panel):
        unit = f" {axis.unit}" if axis.unit else ""
        parts.append(f"{axis.name} = {axis.values[index]:.4g}{unit}" + (" (latest)" if follows else ""))
    return " · ".join(parts) or None


def _line(run: LiveRun, panel: PanelSpec, theme: dict) -> go.Figure:
    axis = _axis(run, panel.axes[0])
    info = run.readouts[panel.readout]
    with run.lock:
        y = np.array(run.data(panel.readout)[resolve_index(run, panel)], dtype=np.float64)
        notes = _slice_title(run, panel)
    fig = _base(theme, panel.id, run.run_id)
    fig.add_scatter(x=axis.values, y=y, mode="lines+markers", connectgaps=False,
                    line=dict(color=theme["traces"][0], width=1.5), marker=dict(size=4))
    fig.update_xaxes(title_text=_label(axis.name, axis.unit), range=_range(axis.values))
    fig.update_yaxes(title_text=_label(info.name, info.unit))
    return _titled(fig, notes, theme)


def _heatmap(run: LiveRun, panel: PanelSpec, theme: dict) -> go.Figure:
    x_axis, y_axis = _axis(run, panel.axes[0]), _axis(run, panel.axes[1])
    info = run.readouts[panel.readout]
    with run.lock:
        z = np.array(run.data(panel.readout)[resolve_index(run, panel)], dtype=np.float32)
        notes = _slice_title(run, panel)
    if y_axis.dim > x_axis.dim:           # the array's rows follow the lower dimension: put y on the rows
        z = z.T
    fig = _base(theme, panel.id, run.run_id)
    fig.add_heatmap(x=x_axis.values, y=y_axis.values, z=z, colorscale=theme["colorscale"],
                    colorbar=dict(title=dict(text=_label(info.name, info.unit), font=dict(size=11)), thickness=12),
                    hoverongaps=False)
    fig.update_xaxes(title_text=_label(x_axis.name, x_axis.unit), range=_range(x_axis.values))
    fig.update_yaxes(title_text=_label(y_axis.name, y_axis.unit), range=_range(y_axis.values))
    return _titled(fig, notes, theme)


def _trailing(run: LiveRun, readout: str, size: int):
    """The x values and axis title of a trace's own axis: its values if it has them, else the index."""
    info = run.readouts[readout]
    dim = info.trailing_dims[0] if info.trailing_dims else None
    x, title = np.arange(size, dtype=np.float64), "index"
    if dim is not None:
        title = _label(dim.name, dim.unit)
        if dim.values is not None and not isinstance(dim.values, list) and len(dim.values) == size:
            x = np.asarray(dim.values)
    return x, title


def _trace(run: LiveRun, panel: PanelSpec, theme: dict) -> go.Figure:
    info = run.readouts[panel.readout]
    with run.lock:
        y = np.array(run.data(panel.readout)[resolve_index(run, panel)], dtype=np.float64)
        notes = _slice_title(run, panel)
    x, title = _trailing(run, panel.readout, y.size)
    fig = _base(theme, panel.id, run.run_id)
    fig.add_scatter(x=x, y=y, mode="lines", line=dict(color=theme["traces"][0], width=1.5))
    fig.update_xaxes(title_text=title)
    fig.update_yaxes(title_text=_label(info.name, info.unit))
    return _titled(fig, notes, theme)


def _trace_map(run: LiveRun, panel: PanelSpec, theme: dict) -> go.Figure:
    axis = _axis(run, panel.axes[0])
    info = run.readouts[panel.readout]
    with run.lock:
        z = np.array(run.data(panel.readout)[resolve_index(run, panel)], dtype=np.float32)
        notes = _slice_title(run, panel)
    x, x_title = _trailing(run, panel.readout, z.shape[-1])
    fig = _base(theme, panel.id, run.run_id)
    fig.add_heatmap(x=x, y=axis.values, z=z, colorscale=theme["colorscale"],
                    colorbar=dict(title=dict(text=_label(info.name, info.unit), font=dict(size=11)), thickness=12),
                    hoverongaps=False)
    fig.update_xaxes(title_text=x_title)
    fig.update_yaxes(title_text=_label(axis.name, axis.unit), range=_range(axis.values))
    return _titled(fig, notes, theme)


MAX_EVENT_LABELS = 30            # beyond this the markers stay but their text would only be clutter


def _event_markers(fig: go.Figure, run: LiveRun, origin: float, lowest: float, theme: dict) -> None:
    """A dotted vertical line (and a small label) at every controller change at or after ``lowest`` seconds."""
    with run.lock:
        events = [(e["time"] - origin, e["param"], e["value"]) for e in run.events]
    shown = [e for e in events if e[0] >= lowest]
    for x, _, _ in shown:
        fig.add_shape(type="line", x0=x, x1=x, y0=0, y1=1, xref="x", yref="paper",
                      line=dict(color=theme["ink_faint"], width=1, dash="dot"), layer="below")
    if len(shown) <= MAX_EVENT_LABELS:
        for x, param, value in shown:
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            fig.add_annotation(x=x, y=1, xref="x", yref="paper", showarrow=False, textangle=-90, xanchor="right",
                               yanchor="top", text=f"{param} → {format_value(value) if number else value}",
                               font=dict(size=9, color=theme["ink_mute"]))


def _monitor(run: LiveRun, panel: PanelSpec, theme: dict) -> go.Figure:
    info = run.readouts[panel.readout]
    with run.lock:
        t = np.array(run.time, dtype=np.float64)
        y = np.array(run.data(panel.readout), dtype=np.float64)
    lowest = 0.0
    if t.size:
        origin = t[0]
        t_rel = t - origin
        if panel.window is not None:
            lowest = t_rel[-1] - panel.window
            keep = t_rel >= lowest
            t_rel, y = t_rel[keep], y[keep]
        t = t_rel
    fig = _base(theme, panel.id, run.run_id)
    fig.add_scatter(x=t, y=y, mode="lines", line=dict(color=theme["traces"][0], width=1.5))
    fig.update_xaxes(title_text="time (s)")
    fig.update_yaxes(title_text=_label(info.name, info.unit))
    if t.size:
        _event_markers(fig, run, origin, max(lowest, 0.0), theme)
    return fig


def _titled(fig: go.Figure, notes: str | None, theme: dict) -> go.Figure:
    if notes:
        fig.update_layout(title=dict(text=notes, x=0.01, xanchor="left", font=dict(size=11, color=theme["ink_mute"])))
    return fig


_BUILDERS = {"line": _line, "heatmap": _heatmap, "trace": _trace, "trace_map": _trace_map, "monitor": _monitor}


def figure_for(run: LiveRun, panel: PanelSpec, theme: dict) -> dict:
    """The figure of one panel for the run as it is now (a message instead if the panel cannot show this run)."""
    problem = validate(run, panel)
    if problem:
        return empty_figure(problem, theme)
    return _BUILDERS[panel.kind](run, panel, theme).to_dict()
