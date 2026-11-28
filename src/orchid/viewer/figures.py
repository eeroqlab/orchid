"""Plotly figures for the viewer's panels, built from a :class:`LiveRun` (the sweep's stored positions
already line up with the axis coordinates, so there is no scan-order logic here).

``figure_for`` returns a plain dict (``data`` / ``layout``) ready for ``dcc.Graph``.
"""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..endpoint.state import LiveRun
from ..plotting._themes import plotly_template
from .events import EventsView, chip_layout, event_origin, event_records, fmt_t, fmt_value, palette_for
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


CHIP_WIDTH, CHIP_ROW, MAX_CHIP_ROWS = 96, 26, 3        # pixels: a label chip, the height of one row of them, rows kept


def _chip_text(event, theme: dict) -> str:
    name = event.param if len(event.param) <= 13 else event.param[:12] + "…"
    return (f"<span style='font-size:9px;color:{theme['ink_mute']}'>{name.upper()}</span><br>"
            f"<b>{fmt_value(event, short=True)}</b>  <span style='color:{theme['ink_faint']}'>{event.t:.1f}s</span>")


def _monitor(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None) -> go.Figure:
    """A monitor plot: the reading against time with, above it, a strip with one marker per controller change.
    Selected events get a guide through the reading and, on the plot that ``view.chips`` is set for, a label chip."""
    view = view or EventsView()
    info = run.readouts[panel.readout]
    with run.lock:
        t = np.array(run.time, dtype=np.float64)
        y = np.array(run.data(panel.readout), dtype=np.float64)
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
    fig.update_yaxes(**template["yaxis"], fixedrange=True, exponentformat="SI", title_text=_label(info.name, info.unit), row=2, col=1)
    return fig


def _titled(fig: go.Figure, notes: str | None, theme: dict) -> go.Figure:
    if notes:
        fig.update_layout(title=dict(text=notes, x=0.01, xanchor="left", font=dict(size=11, color=theme["ink_mute"])))
    return fig


_BUILDERS = {"line": _line, "heatmap": _heatmap, "trace": _trace, "trace_map": _trace_map}


def figure_for(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None = None) -> dict:
    """The figure of one panel for the run as it is now (a message instead if the panel cannot show this run).
    ``view`` carries the event selection for monitor plots."""
    problem = validate(run, panel)
    if problem:
        return empty_figure(problem, theme)
    if panel.kind == "monitor":
        return _monitor(run, panel, theme, view).to_dict()
    return _BUILDERS[panel.kind](run, panel, theme).to_dict()
