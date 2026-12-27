"""Plotly figures for the viewer's panels, built from a :class:`LiveRun`: a line or a heatmap of what
:func:`~orchid.live.viewer.model.plot_data` cuts out of the readout (the sweep's stored positions already line up
with the axis coordinates, so there is no scan-order logic here). A line against time is drawn with the
events strip above it.

``figure_for`` returns a plain dict (``data`` / ``layout``) ready for ``dcc.Graph``.
"""

from __future__ import annotations

import copy
import functools
import math
import warnings

import numpy as np
import plotly.colors
import plotly.io as pio
from _plotly_utils.utils import to_typed_array_spec

from ..state import LiveRun
from .themes import THEMES, plotly_template
from .events import EventsView, chip_layout, event_origin, event_records, fmt_set, fmt_t, fmt_value, palette_for
from dataclasses import replace

from .model import (
    MAX_TIME_ROWS, Dim, PanelSpec, PlotData, axis_dims, axis_direction, axis_scale, axis_title, coords, data_dir_parts, dims_for, is_time_series, is_versus, log_spaced,
    plot_data, slider_dims, there_and_back, validate, value_label,
)
from .rail import format_value

__all__ = [
    "CANNOT_SHOW_HINT", "HIDDEN_MARK", "MAX_CELLS", "cut_max", "cut_value", "empty_figure", "failed_figure", "figure_and_note", "figure_for", "figure_parts",
    "drawn_references", "line_legend", "num", "payload_estimate", "reference_colour", "reference_data", "run_tag", "sweep_legend",
]

MAX_CELLS = 250_000          # cells a heatmap sends; above this the axis that is not stacked (or time) is binned
MAX_BLOCK_TICKS = 20         # labelled blocks along a stacked axis
MAX_SAMPLES = 5_000          # points a plot of one readout against another draws; longer monitors: every k-th
MAX_SEPARATORS = 60          # blocks of a stacked axis beyond which no separator lines are drawn


class _Figure:
    """A Plotly figure as a plain dict, built with the few ``_Figure`` methods the viewer uses.

    ``_Figure`` validates every property, which costs ~12 ms per figure even when almost empty; the viewer
    builds up to six of them twice a second. This keeps the same calls and produces the same dict (numeric arrays as
    Plotly's typed arrays, the default template included) without the validation. ``title_text`` is the only
    "magic underscore" name the viewer uses and the only one expanded; ``None`` removes a property, as in Plotly.
    """

    def __init__(self, layout: dict | None = None):
        self.data: list[dict] = []
        self.layout: dict = layout if layout is not None else {}
        self.notes: str | None = None          # where the sliders are (figure_parts); not part of the figure
        self.binned: str | None = None         # what was binned to keep it small ("freq binned ×3"), for the card's chip
        self.hidden: int = 0                   # points (or a heatmap's rows and columns) a log scale cannot show

    @staticmethod
    def _props(kwargs: dict) -> dict:
        props = dict(kwargs)
        if "title_text" in props:
            props["title"] = {**(props.get("title") or {}), "text": props.pop("title_text")}
        return props

    def update_layout(self, **kwargs) -> "_Figure":
        _merge(self.layout, self._props(kwargs))
        return self

    def _update_axes(self, letter: str, row, kwargs) -> None:
        if row is None:
            names = [k for k in self.layout if k == f"{letter}axis" or (k.startswith(f"{letter}axis") and k[5:].isdigit())]
            names = names or [f"{letter}axis"]
        else:
            names = [f"{letter}axis" if row == 1 else f"{letter}axis{row}"]
        for name in names:
            _merge(self.layout.setdefault(name, {}), self._props(kwargs))

    def update_xaxes(self, row=None, col=None, **kwargs) -> "_Figure":
        self._update_axes("x", row, kwargs)
        return self

    def update_yaxes(self, row=None, col=None, **kwargs) -> "_Figure":
        self._update_axes("y", row, kwargs)
        return self

    def _add_trace(self, kind: str, row, kwargs) -> None:
        trace = {"type": kind}
        _merge(trace, self._props(kwargs))
        if row is not None:                      # as make_subplots: row 1 is x/y, row 2 x2/y2
            suffix = "" if row == 1 else str(row)
            trace["xaxis"], trace["yaxis"] = f"x{suffix}", f"y{suffix}"
        self.data.append(trace)

    def add_scatter(self, row=None, col=None, **kwargs) -> "_Figure":
        self._add_trace("scatter", row, kwargs)
        return self

    def add_heatmap(self, row=None, col=None, **kwargs) -> "_Figure":
        self._add_trace("heatmap", row, kwargs)
        return self

    def add_shape(self, **kwargs) -> "_Figure":
        self.layout.setdefault("shapes", []).append(self._props(kwargs))
        return self

    def add_annotation(self, **kwargs) -> "_Figure":
        self.layout.setdefault("annotations", []).append(self._props(kwargs))
        return self

    def to_dict(self) -> dict:
        return {"data": [_encoded(trace) for trace in self.data], "layout": self.layout}


def _merge(target: dict, updates: dict) -> None:
    """Plotly's update: nested dicts merge, anything else replaces, None removes."""
    for key, value in updates.items():
        if value is None:
            target.pop(key, None)
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value) if isinstance(value, dict) else value


def _encoded(value):
    """Numeric numpy arrays as Plotly's typed arrays (base64), as ``_Figure.to_dict`` sends them."""
    if isinstance(value, np.ndarray) and value.dtype.kind in "fiu":
        return to_typed_array_spec(value)
    if isinstance(value, dict):
        return {k: _encoded(v) for k, v in value.items()}
    return value


@functools.lru_cache(maxsize=8)
def _default_template(name: str) -> dict:
    """Plotly's default template as JSON (it is part of every figure ``_Figure`` makes)."""
    return pio.templates[name].to_plotly_json() if name else {}


_THEME_LAYOUTS: dict[int, tuple[dict, dict]] = {}       # id(theme) -> (theme, its Plotly layout)


def _theme_layout(theme: dict) -> dict:
    cached = _THEME_LAYOUTS.get(id(theme))
    if cached is None or cached[0] is not theme:
        cached = _THEME_LAYOUTS[id(theme)] = (theme, plotly_template(theme))
    return cached[1]


def _layout(theme: dict, skeleton: dict | None = None) -> dict:
    """A fresh layout: the subplot skeleton (if any), Plotly's default template and the theme."""
    layout = copy.deepcopy(skeleton) if skeleton else {}
    template = _default_template(pio.templates.default or "")
    if template:
        layout["template"] = template                      # shared, never changed
    _merge(layout, copy.deepcopy(_theme_layout(theme)))
    return layout


# The two-row layout of a line against time (event strip above, reading below), as make_subplots builds it.
_MONITOR_SKELETON = {
    "xaxis": {"anchor": "y", "domain": [0.0, 1.0], "matches": "x2", "showticklabels": False},
    "yaxis": {"anchor": "x", "domain": [0.92096, 1.0]},
    "xaxis2": {"anchor": "y2", "domain": [0.0, 1.0]},
    "yaxis2": {"anchor": "x2", "domain": [0.0, 0.90896]},
}


# the same on every card, so axes line up (a heatmap's colorbar takes its room); the top clears Plotly's toolbar
# (24 px high, 4 px down: liveplot.css .modebar), so it never covers the plot. Lines against time have no toolbar
# and set their own top (room for the event chips).
MARGIN = dict(l=48, r=10, t=32, b=40)


def _base(theme: dict, panel_id: str, run_id: str | None) -> _Figure:
    fig = _Figure(_layout(theme))
    fig.update_layout(uirevision=f"{run_id}:{panel_id}", showlegend=False, margin=MARGIN)
    fig.update_xaxes(exponentformat="SI")          # 1.2G, not 1.2B
    fig.update_yaxes(exponentformat="SI")
    return fig


def empty_figure(message: str, theme: dict, hint: str | None = None) -> dict:
    """A blank figure with one line of text (and a quieter hint below it), for a panel that has nothing to show."""
    fig = _base(theme, "empty", None)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.add_annotation(text=message, showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper", name="message",
                       font=dict(color=theme["ink_mute"], size=13))
    if hint:
        fig.add_annotation(text=hint, showarrow=False, x=0.5, y=0.5, yshift=-22, xref="paper", yref="paper", name="hint",
                           font=dict(color=theme["ink_faint"], size=11))
    return fig.to_dict()


CANNOT_SHOW_HINT = "Edit the plot, or remove it."


def failed_figure(error: Exception, theme: dict) -> dict:
    """What a panel shows when building its figure failed: the other plots keep updating."""
    return empty_figure(f"Could not draw this plot: {type(error).__name__}: {error}", theme, CANNOT_SHOW_HINT)


def _missing_note(run: LiveRun, panel: PanelSpec, data: PlotData) -> str | None:
    """Why a plot that can show this run has nothing on it yet (None when it has data)."""
    values = data.values
    if values is not None and np.size(values) and not np.all(np.isnan(values)):
        log = axis_scale(panel, "z" if panel.kind == "heatmap" else "y") == "log"
        return "No values above 0 to show on a log scale" if log and not (values > 0).any() else None
    if run.kind == "monitor":
        return "Waiting for the first sample"
    if not run.done:
        return "Waiting for the first point"
    shown = [axis_direction(panel, a, d) for a, d in (("x", data.x), ("y", data.y))]
    if "backward" in shown or "difference" in shown:
        return "The way back is not measured yet"
    return "Not measured yet in this direction" if "forward" in shown else "Not measured yet at this slice"


def _note(fig: "_Figure", text: str, theme: dict, y: float = 0.5) -> None:
    fig.add_annotation(text=text, showarrow=False, x=0.5, y=y, xref="paper", yref="paper", name="empty-note",
                       font=dict(color=theme["ink_faint"], size=12))


def _range(values, log: bool = False) -> list | None:
    """An axis's range over its coordinates, as Plotly takes it: a log axis's in powers of ten, of the positive ones."""
    if isinstance(values, list) or values is None or not len(values):      # labels: plotly places them itself
        return None
    if log:
        values = np.asarray(values, dtype=np.float64)
        values = np.log10(values[values > 0])
        if not values.size:
            return None
    lo, hi = float(np.nanmin(values)), float(np.nanmax(values))
    return [lo, hi] if hi > lo else None


# ── log scales ────────────────────────────────────────────────────────

LOG_TICKS = 8                # labels on a log colour bar, at most


def _set_log(fig: _Figure, **axes) -> None:
    """Make ``xaxis`` / ``yaxis`` / ``yaxis2`` log where asked. The plot's zoom is kept under its uirevision, and a log axis's
    range is in powers of ten, so another scale is another uirevision: a zoom made on the other scale is not used."""
    for name, log in axes.items():
        if log:
            fig.update_layout(**{name: dict(type="log")}, uirevision=f"{fig.layout['uirevision']}:log-{name}")


def _not_positive(x, y, log_x: bool, log_y: bool) -> int:
    """How many measured points of a line a log scale cannot show."""
    y = np.asarray(y, dtype=np.float64)
    bad = np.zeros(y.shape, bool)
    if log_x and not isinstance(x, list):
        bad |= np.asarray(x, dtype=np.float64) <= 0
    if log_y:
        bad |= y <= 0
    return int((bad & np.isfinite(y)).sum())


def _positive_only(z, x, y, log_x: bool, log_y: bool):
    """A heatmap without the columns and rows whose coordinate a log axis cannot show, and how many were left out."""
    hidden = 0
    if log_x:
        keep = np.asarray(x, dtype=np.float64) > 0
        z, x, hidden = z[:, keep], np.asarray(x)[keep], int((~keep).sum())
    if log_y:
        keep = np.asarray(y, dtype=np.float64) > 0
        z, y, hidden = z[keep], np.asarray(y)[keep], hidden + int((~keep).sum())
    return z, x, y, hidden


def _tick_text(value: float) -> str:
    """A colour bar's label, written as Plotly writes the axes' (0.01, 100µ, 2M)."""
    if 0.9999e-3 <= value < 1e4:
        return f"{value:.3g}"
    for scale, prefix in _SI:
        if value >= scale * 0.9999:
            return f"{value / scale:.3g}{prefix}"
    return f"{value:.0e}"


_SI = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")]


def _log_ticks(lo: float, hi: float) -> dict:
    """The labels of a colour bar that shows log10 of the values from ``lo`` to ``hi``: the decades (every k-th over
    many), 1, 2, 5, 10, … over less than two of them, else both ends."""
    first, last = math.ceil(lo - 1e-9), math.floor(hi + 1e-9)
    ticks = [float(k) for k in range(first, last + 1, max(1, math.ceil((last - first + 1) / LOG_TICKS)))]
    if last - first < 1:
        steps = [k + math.log10(m) for k in range(math.floor(lo), math.ceil(hi) + 1) for m in (1, 2, 5)]
        ticks = [t for t in steps if lo - 1e-9 <= t <= hi + 1e-9]
    if len(ticks) < 2:
        ticks = [lo, hi] if hi > lo else [lo]
    return dict(tickmode="array", tickvals=ticks, ticktext=[_tick_text(10.0 ** t) for t in ticks])


MINUS = "\u2212"


def num(value: float) -> str:
    """A number for text: four significant digits, a real minus sign (U+2212) attached to it."""
    text = f"{abs(value):.4g}"
    return (MINUS if value < 0 and float(text) != 0 else "") + text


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
            parts.append(f"{dim.name} = {num(float(dim.values[index]))}{unit}{latest}")
        else:
            parts.append(f"{dim.name} #{index}{latest}")
    return " · ".join(parts) or None


def _colorbar(text: str, theme: dict) -> dict:
    """A thin colour bar without an outline or tick marks; its labels like the axes' (plotly_template)."""
    return dict(title=dict(text=text, font=dict(family=theme["font"], size=11, color=theme["ink_mute"])), thickness=12,
                outlinewidth=0, ticks="", tickfont=dict(family=theme.get("mono", theme["font"]), size=11, color=theme["ink_mute"]))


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
    return f"{dim.name} = {num(float(values[i]))}{unit}"


def _stacked(fig: _Figure, letter: str, dim: Dim) -> list[str]:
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


def _budget(z: np.ndarray, x, y, data: PlotData, log_x: bool = False, log_y: bool = False, limit: int = MAX_CELLS):
    """Keep a heatmap within ``limit`` cells by binning the longer axis that is neither stacked nor time; returns the new
    values and coordinates (on a log axis the middle of a bin in log) and a note for the title (None when nothing was
    binned)."""
    if z.size <= limit:
        return z, x, y, None
    choices = [(z.shape[a], a, dim) for a, dim in ((1, data.x), (0, data.y)) if dim.source not in ("stack", "time")]
    if not choices:
        return z, x, y, None
    _, axis, dim = max(choices, key=lambda c: c[0])
    factor = math.ceil(z.size / limit)
    old = x if axis == 1 else y
    if isinstance(old, list):
        new = old[::factor]
    elif log_x if axis == 1 else log_y:
        new = 10.0 ** _bin(np.log10(np.asarray(old, dtype=np.float64)), 0, factor)
    else:
        new = _bin(np.asarray(old, dtype=np.float64), 0, factor)
    x, y = (new, y) if axis == 1 else (x, new)
    return _bin(z, axis, factor), x, y, f"{dim.name} binned ×{factor}"


def _signed(panel: PanelSpec, theme: dict, z) -> bool:
    """Whether a heatmap's theme map is centred on 0: no map was chosen, the theme's map is a diverging one, and the
    data has both signs. Decided from the data, since a readout does not say whether it can be negative; a plot whose
    first values are all one sign centres when the other sign comes."""
    if panel.colormap or not theme.get("centre_signed") or z is None or not np.size(z):
        return False
    finite = np.asarray(z)[np.isfinite(z)]
    return bool(finite.size and finite.min() < 0 < finite.max())


def _colorscale(panel: PanelSpec, theme: dict, difference: bool = False) -> list:
    """The heatmap's colour scale: the chosen map, else the theme's, reversed if asked. A ``difference`` gets a
    diverging one."""
    scale = plotly.colors.get_colorscale(panel.colormap) if panel.colormap else theme["colorscale"]
    if difference and not panel.colormap and not theme.get("centre_signed"):
        # the theme's map runs one way, which does not show where a difference changes sign: Orchid's does
        scale = THEMES["orchid-dark" if theme.get("mode") == "dark" else "orchid"]["colorscale"]
    if panel.reverse:
        scale = [[round(1 - float(p), 6), c] for p, c in reversed(scale)]
    return scale


BACKWARD_COLOURS = {"light": "#2563EB", "dark": "#3B9EFF"}   # apart from every theme's line, live colour and kept runs


def line_legend(run: LiveRun, panel: PanelSpec, theme: dict) -> list[tuple[str, str]]:
    """``(what, colour)`` of the two directions a line plot draws of a sweep that goes there and back; empty for any
    other plot."""
    if panel.kind != "line" or validate(run, panel):
        return []
    x = {d.id: d for d in dims_for(run, run.readouts[panel.readout])}.get(panel.x)
    if axis_direction(panel, "x", x) != "both":
        return []
    return [("forward", theme["traces"][0]), ("backward", BACKWARD_COLOURS["dark" if theme.get("mode") == "dark" else "light"])]


def _line(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData, refs=()) -> _Figure:
    info = run.readouts[panel.readout]
    as_index = "x" in panel.index_axes
    fig = _base(theme, panel.id, run.run_id)
    x = _stacked(fig, "x", data.x) if data.x.source == "stack" else data.x_coords
    y = data.values if data.values is not None else np.array([])
    x = x if data.values is not None else []
    log_x, log_y = axis_scale(panel, "x", data.x) == "log", axis_scale(panel, "y") == "log"
    _set_log(fig, xaxis=log_x, yaxis=log_y)
    fig.hidden = _not_positive(x, y, log_x, log_y)
    if data.x.source == "stack" and data.values is not None:
        _sweep_traces(fig, run, data, x, y, theme)
    else:
        _reference_traces(fig, run, panel, data, refs, theme)
        look = dict(mode="lines+markers" if data.x.source == "axis" else "lines", connectgaps=False, marker=dict(size=4))
        ways = line_legend(run, panel, theme) if data.values is not None else []
        for (way, colour), half in zip(ways, there_and_back(data.x.values) if ways else ()):
            fig.add_scatter(x=x[half], y=y[half], name=way, line=dict(color=colour, width=1.5), **look)
        if not ways:
            fig.add_scatter(x=x, y=y, name=run_tag(run), line=dict(color=theme["traces"][0], width=1.5), **look)
        _newest_point(fig, run, panel, data, x, y, theme)
    difference = axis_direction(panel, "x", data.x) == "difference"
    if difference:
        fig.layout["uirevision"] += ":difference"                 # its values have another range: a zoom is not kept
    fig.update_xaxes(title_text=axis_title(data.x, as_index), range=_range(x, log_x) if data.x.source == "axis" else None)
    fig.update_yaxes(title_text=("Δ " if difference else "") + value_label(info, panel.component))
    return _titled(fig, _slice_title(run, data), theme)


REFERENCE_COLOURS = {            # kept runs drawn behind a line: quiet, apart from each other and never the live green
    "light": ["#5B7FA6", "#B5735A", "#8E6A9E", "#A68A3E", "#A0687A"],
    "dark": ["#8FAACB", "#D49A80", "#B79AC8", "#CDB36A", "#C78DA0"],
}


def run_tag(run: LiveRun) -> str:
    """A run as its traces name it: the id of its data folder ("0127"), or its procedure's name if it saves nothing."""
    parts = data_dir_parts(run.data_dir)
    return parts[1] if isinstance(parts, tuple) and parts[1] else run.name


def reference_colour(theme: dict, slot: int) -> str:
    """The colour of the reference in this slot (the same in the plots and on its Runs row)."""
    colours = REFERENCE_COLOURS["dark" if theme.get("mode") == "dark" else "light"]
    return colours[slot % len(colours)]


def _nearest(dim: Dim, index: int, other: Dim) -> int | None:
    """Where ``other`` (the same dimension in another run) is at ``dim``'s point ``index``: the nearest coordinate,
    the same label, or the same index without coordinates; None if the other run never reaches it."""
    values, theirs = dim.values, other.values
    has = lambda d: d.values is not None and len(d.values) == d.size
    if not has(dim) or not has(other):
        return index if not has(dim) and not has(other) and index < other.size else None
    if isinstance(values, list) or isinstance(theirs, list):
        labels = [str(v) for v in theirs]
        return labels.index(str(values[index])) if str(values[index]) in labels else None
    theirs = np.asarray(theirs, dtype=np.float64)
    value = float(np.asarray(values, dtype=np.float64)[index])
    if not np.isfinite(value) or not np.isfinite(theirs).any():
        return None
    step = float(np.nanmedian(np.abs(np.diff(theirs)))) if theirs.size > 1 else 0.0
    if value < np.nanmin(theirs) - step / 2 or value > np.nanmax(theirs) + step / 2:
        return None
    return int(np.nanargmin(np.abs(theirs - value)))


def reference_data(run: LiveRun, panel: PanelSpec, data: PlotData, ref: LiveRun) -> PlotData | None:
    """What a kept run ``ref`` draws behind a line plot of ``run``: the same readout (component, unit) against the
    same x, cut where the live plot's sliders are (nearest coordinate); None when it does not fit or has no data
    there."""
    if data.x.source not in ("axis", "trailing") or ref is run or validate(ref, panel):
        return None
    info, theirs = run.readouts[panel.readout], ref.readouts[panel.readout]
    if value_label(info, panel.component) != value_label(theirs, panel.component):
        return None
    dims = {d.id: d for d in dims_for(ref, theirs)}
    direction = axis_direction(panel, "x", data.x)
    if direction in (None, "both"):
        panel = replace(panel, directions={})
    elif axis_direction(panel, "x", dims[panel.x]) != direction:         # it doesn't come back: nothing to compare
        return None
    if dims[panel.x].label != data.x.label or dims[panel.x].source != data.x.source:
        return None
    sliders = {d.id: d for d in slider_dims(ref, panel)}
    if set(sliders) != {dim.id for dim, _, _ in data.notes}:
        return None
    pins = {}
    for dim, index, _ in data.notes:
        other = sliders[dim.id]
        if other.label != dim.label:
            return None
        pins[dim.id] = _nearest(dim, index, other)
        if pins[dim.id] is None:
            return None
    try:
        theirs_data = plot_data(ref, replace(panel, slices=pins))
    except (IndexError, ValueError):
        return None
    if theirs_data.values is None or not np.isfinite(theirs_data.values).any():
        return None
    return theirs_data


def _reference_traces(fig: _Figure, run: LiveRun, panel: PanelSpec, data: PlotData, refs, theme: dict) -> None:
    """Kept runs drawn behind the live line, thin, each in its slot's colour (``meta: "reference"`` marks them)."""
    if data.values is None:
        return
    for ref, slot in refs:
        theirs = reference_data(run, panel, data, ref)
        if theirs is None:
            continue
        colour = reference_colour(theme, slot)
        fig.add_scatter(x=theirs.x_coords, y=theirs.values, mode="lines", connectgaps=False, name=run_tag(ref),
                        line=dict(color=colour, width=1.2), meta="reference")


def drawn_references(figure: dict) -> list[tuple[str, str]]:
    """``(run tag, colour)`` of the kept runs a figure draws behind its line, in slot order."""
    return [(t["name"], t["line"]["color"]) for t in figure.get("data", ()) if t.get("meta") == "reference"]


def _newest_point(fig: _Figure, run: LiveRun, panel: PanelSpec, data: PlotData, x, y, theme: dict) -> None:
    """While a sweep runs and the line follows the latest row, a dot in the live colour on the point measured last."""
    if run.status is not None or run.last_index is None or data.x.source != "axis" or data.values is None:
        return
    if not all(follows for dim, _, follows in data.notes if dim.source == "axis"):
        return
    k = int(run.last_index[data.x.position])
    if axis_direction(panel, "x", data.x) in ("backward", "difference"):
        k = data.x.size - 1 - k                                  # where the way back is on the way there's coordinates
    if 0 <= k < len(y) and np.isfinite(y[k]):
        fig.add_scatter(x=[x[k]], y=[float(y[k])], mode="markers", name="newest", hoverinfo="skip",
                        marker=dict(color=_live(theme), size=9, line=dict(width=2, color=theme["panel"])))


def _live(theme: dict) -> str:
    """What is happening now in a plot (a sweep's live row, a line's newest point): the theme's live colour, which is
    not the accent (the accent marks what is active or selected in the page, never data)."""
    return theme.get("live") or theme["ok"]


def _sweep_ramp(theme: dict) -> list:
    return theme.get("sweep_colorscale") or theme["colorscale"]


def _sweep_rows(run: LiveRun, data: PlotData):
    """For a line along a stacked axis: the outer dimension, its coordinates, the values as ``(outer, inner)`` rows,
    and the row being measured (None when the run is not going)."""
    outer, inner = data.x.parts
    rows = np.asarray(data.values, dtype=np.float64).reshape(outer.size, inner.size)
    live = None
    if run.status is None and run.last_index is not None and outer.source == "axis":
        live = int(run.last_index[outer.position])
    return outer, coords(outer, False), rows, live


def _ramp_t(values, k: int) -> float:
    """Where an outer value sits on the colour ramp: its place in the whole axis (from the run's schema), so a row's
    colour never changes as the run goes on. Values evenly spaced in log are evenly spaced on the ramp too."""
    if isinstance(values, list):
        return k / max(len(values) - 1, 1)
    if log_spaced(values):
        values = np.log(np.asarray(values, dtype=np.float64))
    lo, hi = float(np.nanmin(values)), float(np.nanmax(values))
    return 0.0 if hi == lo else (float(values[k]) - lo) / (hi - lo)


def _sweep_traces(fig: _Figure, run: LiveRun, data: PlotData, x, y, theme: dict) -> None:
    """One trace per outer value along a stacked axis, coloured by that value on the theme's sweep ramp (lightness
    changes along it); the row being measured last, on top, in the accent colour. No per-trace legend: the card's
    header has a gradient legend instead (sweep_legend)."""
    outer, values, rows, live = _sweep_rows(run, data)
    n = rows.shape[1]
    ramp = _sweep_ramp(theme)
    order = [k for k in range(rows.shape[0]) if k != live and np.isfinite(rows[k]).any()]
    if live is not None and np.isfinite(rows[live]).any():
        order.append(live)
    for k in order:
        here = k == live
        colour = _live(theme) if here else plotly.colors.sample_colorscale(ramp, [_ramp_t(values, k)])[0]
        fig.add_scatter(x=x[k * n:(k + 1) * n], y=rows[k], mode="lines", connectgaps=False, showlegend=False,
                        name=_point_text(outer, values, k), line=dict(color=colour, width=2.2 if here else 1.3))


MAX_LINES = 60               # lines a multi-line plot draws; with more rows, every k-th (the live and latest always)
WATERFALL_OVERLAP = 0.5      # a waterfall's automatic spacing, in typical line heights: peaks reach into the line above


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _multi_rows(run: LiveRun, panel: PanelSpec, data: PlotData):
    """A multi-line plot's rows: ``(rows, x, y, live)``: the values as ``(ny, nx)`` (time kept to the window and thinned
    as for a heatmap), the x and y coordinates, and the row being measured: the latest row of y while the run goes
    and every slider follows the latest point (the latest sample when y is time); None otherwise."""
    rows, x, y = data.values, data.x_coords, data.y_coords
    if rows is not None and "time" in (data.x.source, data.y.source):
        rows, t = _time_axis(run, panel, data)
        x, y = (t, y) if data.x.source == "time" else (x, t)
    if rows is None:
        rows = np.full((len(y), len(x)), np.nan)
    rows = np.asarray(rows, dtype=np.float64).reshape(len(y), len(x))
    live = None
    following = all(follows for dim, _, follows in data.notes if dim.source in ("axis", "time"))
    if run.status is None and following:
        if data.y.source == "axis" and run.last_index is not None:
            live = int(run.last_index[data.y.position])
        elif data.y.source == "time" and len(y):
            live = len(y) - 1
    return rows, x, y, live


def _drawn_rows(rows: np.ndarray, live: int | None) -> tuple[list[int], int]:
    """Which rows a multi-line plot draws, in drawing order (the live row last, on top), and the stride: every row
    measured, or with more than MAX_LINES rows every k-th of them (by position along y, so a row stays drawn or not
    as the run goes on), the latest measured row and the live row."""
    measured = [int(k) for k in np.flatnonzero(np.isfinite(rows).any(axis=1))]
    stride = max(1, math.ceil(rows.shape[0] / MAX_LINES))
    keep = {k for k in measured if k % stride == 0}
    if measured:
        keep.add(measured[-1])
    if live is not None and live in measured:
        keep.add(live)
    order = sorted(k for k in keep if k != live)
    return order + ([live] if live in keep else []), stride


def _spacing(panel: PanelSpec, rows: np.ndarray, drawn: list[int], stride: int) -> float:
    """A waterfall's offset from one row of y to the next: the panel's spacing, or one so that neighbouring drawn
    lines sit half a typical line's height apart (the median of the drawn lines' peak-to-peak, over the stride)."""
    if panel.spacing:
        return float(panel.spacing)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        spans = np.nanmax(rows[drawn], axis=1) - np.nanmin(rows[drawn], axis=1) if drawn else np.array([])
    spans = spans[np.isfinite(spans) & (spans > 0)]
    if spans.size:
        return WATERFALL_OVERLAP * float(np.median(spans)) / stride
    finite = rows[np.isfinite(rows)]
    return float(np.ptp(finite)) / max(rows.shape[0], 1) if finite.size and np.ptp(finite) > 0 else 1.0


def _line_ramp(panel: PanelSpec, theme: dict) -> list:
    """The colours of a multi-line plot's lines: the chosen colour map, else the theme's sweep ramp; reversed if asked."""
    scale = plotly.colors.get_colorscale(panel.colormap) if panel.colormap else _sweep_ramp(theme)
    if panel.reverse:
        scale = [[round(1 - float(p), 6), c] for p, c in reversed(scale)]
    return scale


def _multiline(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData) -> _Figure:
    """One line against x per value of y, coloured by that value along the ramp (its place in y's whole range, so a
    line keeps its colour); the row being measured on top in the live colour, with a dot on its newest point. As a
    waterfall each line is lifted by its position along y times the spacing: the y axis then has no tick labels, its
    title says the spacing, and hovering shows the measured value."""
    info = run.readouts[panel.readout]
    fig = _base(theme, panel.id, run.run_id)
    fig.update_layout(hovermode="closest")
    rows, x, y, live = _multi_rows(run, panel, data)
    drawn, stride = _drawn_rows(rows, live)
    ramp = _line_ramp(panel, theme)
    step = _spacing(panel, rows, drawn, stride) if panel.waterfall else 0.0
    value = value_label(info, panel.component)
    x_name = axis_title(data.x, "x" in panel.index_axes)
    log_x, log_y = axis_scale(panel, "x", data.x) == "log", axis_scale(panel, "y") == "log"
    _set_log(fig, xaxis=log_x, yaxis=log_y)
    fig.hidden = sum(_not_positive(x, rows[k], log_x, log_y) for k in drawn) if log_x or log_y else 0
    for k in drawn:
        here = k == live
        colour = _live(theme) if here else plotly.colors.sample_colorscale(ramp, [_ramp_t(y, k)])[0]
        label = _point_text(data.y, y, k) if data.y.source != "time" else f"t = {fmt_t(float(y[k]))}"
        fig.add_scatter(x=x, y=rows[k] + k * step, customdata=rows[k], mode="lines", connectgaps=False, showlegend=False,
                        name=label, line=dict(color=colour, width=2.2 if here else 1.3),
                        hovertemplate=f"{label}<br>{x_name}: %{{x}}<br>{value}: %{{customdata:.4~g}}<extra></extra>")
    if live is not None and live in drawn and data.x.source == "axis" and run.last_index is not None:
        j = int(run.last_index[data.x.position])
        if 0 <= j < rows.shape[1] and np.isfinite(rows[live, j]):
            fig.add_scatter(x=[x[j]], y=[float(rows[live, j]) + live * step], mode="markers", name="newest",
                            hoverinfo="skip", marker=dict(color=_live(theme), size=9, line=dict(width=2, color=theme["panel"])))
    fig.update_xaxes(title_text=x_name, range=_range(x, log_x) if data.x.source == "axis" else None)
    if panel.waterfall:
        unit = info.unit if isinstance(info.unit, str) else ""
        fig.update_yaxes(title_text=f"{value} · +{format_value(step, unit)} per {data.y.name} step", showticklabels=False)
    else:
        fig.update_yaxes(title_text=value)
    measured = int(np.isfinite(rows).any(axis=1).sum())
    if stride > 1 and measured > len(drawn):
        fig.binned = f"every {_ordinal(stride)} {data.y.name}"
    return _titled(fig, _slice_title(run, data), theme)


def sweep_legend(run: LiveRun, panel: PanelSpec, theme: dict) -> dict | None:
    """The legend of a plot with one line per value (a multi-line plot, a line along a stacked axis), for the card's
    header: the values measured so far (first and latest completed row) with the ramp between them as a CSS gradient,
    and the row being measured. For one readout against another, the times of the first and the newest point. None for any
    other plot."""
    if is_versus(panel) and validate(run, panel) is None:
        data = plot_data(run, panel)
        keep, _ = _versus_samples(run, panel, data)
        if keep.size < 2:
            return None
        first, last = (fmt_t(float(data.times[k]) - event_origin(run)) for k in (keep[0], keep[-1]))
        stops = plotly.colors.sample_colorscale(_sweep_ramp(theme), [i / 4 for i in range(5)])
        return {"name": "t", "first": first, "last": last, "gradient": f"linear-gradient(90deg, {', '.join(stops)})", "live": None}
    stacked = panel.kind == "line" and panel.x is not None and panel.x.startswith("stack:")
    if not (stacked or panel.kind == "multiline") or validate(run, panel):
        return None
    data = plot_data(run, panel)
    if data.values is None:
        return None
    if stacked:
        outer, values, rows, live = _sweep_rows(run, data)
        ramp = _sweep_ramp(theme)
    else:
        rows, _, values, live = _multi_rows(run, panel, data)
        outer, ramp = data.y, _line_ramp(panel, theme)
    done = [k for k in range(rows.shape[0]) if k != live and np.isfinite(rows[k]).any()]

    def text(k):
        if outer.source == "time":
            return fmt_t(float(values[k]))
        return str(values[k]) if isinstance(values, list) else format_value(float(values[k]), outer.unit)

    first, last = (done[0], done[-1]) if done else (None, None)
    gradient = None
    if done:
        t0, t1 = _ramp_t(values, first), _ramp_t(values, last)          # first on the left, as the text says
        stops = plotly.colors.sample_colorscale(ramp, [t0 + (t1 - t0) * i / 4 for i in range(5)])
        gradient = f"linear-gradient(90deg, {', '.join(stops)})"
    return {"name": outer.name, "first": text(first) if done else None, "last": text(last) if done else None,
            "gradient": gradient, "live": text(live) if live is not None and np.isfinite(rows[live]).any() else None}


def cut_max(run: LiveRun, dim: Dim) -> int:
    """The last position of a slider that has data: the last row measured along a sweep axis, the latest sample of a
    monitor, the end of a readout's own dimension."""
    if dim.source == "axis" and run.kind == "sweep":
        with run.lock:
            other = tuple(a for a in range(run.written.ndim) if a != dim.position)
            measured = np.flatnonzero(run.written.any(axis=other) if other else run.written)
        return int(measured[-1]) if measured.size else 0
    return max(dim.size - 1, 0)


def cut_value(run: LiveRun, dim: Dim, index: int) -> str:
    """The value a slider selects, as text next to it (``−1.25 mV``, ``00:23.2``, a label)."""
    if dim.source == "time":
        times = run.time
        return fmt_t(float(times[index]) - event_origin(run)) if 0 <= index < times.size else "—"
    if isinstance(dim.values, list):
        return str(dim.values[index]) if 0 <= index < len(dim.values) else "—"
    if dim.values is not None:
        return format_value(float(dim.values[index]), dim.unit) if 0 <= index < len(dim.values) else "—"
    return f"#{index}"


def _halves(panel: PanelSpec, axis: str, dim: Dim, size: int) -> list[slice]:
    """The parts of an axis drawn next to each other: all of it, or of a sweep that goes there and back (both directions
    shown) the forward half and the backward one, turned to the forward one's order."""
    if axis_direction(panel, axis, dim) != "both":
        return [slice(0, size)]
    forward, _ = there_and_back(dim.values)
    return [forward, slice(size - 1, size - 1 - forward.stop, -1)]


def _half_axes(fig: _Figure, letter: str, name: str, coordinates, log: bool, theme: dict) -> None:
    """Lay out an axis that goes there and back: two axes that meet at the turn, the forward half running to it and the
    backward half mirrored, away from it, so the picture follows the sweep; a line where it turns. ``meta`` says so to
    the page, which keeps the zoom of the two halves the same (viewer.js mirrorZoom, app.with_zoom)."""
    span = _range(coordinates, log)
    if span is not None and coordinates[0] > coordinates[-1]:
        span = span[::-1]
    layout, other = fig.layout, "y" if letter == "x" else "x"
    first = layout[f"{letter}axis"]
    if log:
        first["nticks"] = 4                                      # decades only: 2 and 5 would not fit in half a plot
    second = copy.deepcopy(first)
    _merge(first, dict(domain=[0, 0.5], anchor=other, range=span, title=dict(text=f"{name} · forward")))
    _merge(second, dict(domain=[0.5, 1], anchor=other, range=span and span[::-1], title=dict(text=f"{name} · backward")))
    layout[f"{letter}axis2"] = second
    ends = {f"{letter}0": 0.5, f"{letter}1": 0.5, f"{other}0": 0, f"{other}1": 1}
    for width, colour in ((3, theme["panel"]), (1, theme["ink"])):       # edged, to be seen on dark and light colours
        fig.add_shape(type="line", layer="above", name="turn", xref="paper", yref="paper", line=dict(width=width, color=colour), **ends)
    layout["meta"] = {"mirrored": [*layout.get("meta", {}).get("mirrored", []), letter]}
    layout["uirevision"] += f":both-{letter}"                    # a falling sweep runs the other way here than on its own


def _heatmap(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData) -> _Figure:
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
    log_x, log_y, log_z = (axis_scale(panel, "x", data.x) == "log", axis_scale(panel, "y", data.y) == "log",
                           axis_scale(panel, "z") == "log")
    _set_log(fig, xaxis=log_x, yaxis=log_y)
    columns, rows = _halves(panel, "x", data.x, len(x)), _halves(panel, "y", data.y, len(y))
    x_name, y_name = axis_title(data.x, "x" in panel.index_axes), axis_title(data.y, "y" in panel.index_axes)
    difference = "difference" in (axis_direction(panel, "x", data.x), axis_direction(panel, "y", data.y))
    value_name = ("Δ " if difference else "") + value_label(info, panel.component)
    colours = dict(colorbar=_colorbar(value_name, theme), colorscale=_colorscale(panel, theme, difference))
    if not log_z and (panel.centre or difference or _signed(panel, theme, z)):
        colours["zmid"] = 0
    traces, logs = [], []
    fig.hidden = _positive_only(z, x, y, log_x, log_y)[3]
    for i, row in enumerate(rows):
        for j, column in enumerate(columns):
            zs, xs, ys, _ = _positive_only(z[row, column], x[column], y[row], log_x, log_y)
            zs, xs, ys, fig.binned = _budget(zs, xs, ys, data, log_x, log_y, MAX_CELLS // (len(rows) * len(columns)))
            trace = dict(z=zs, x=xs, y=ys)
            ways = [(dim.name, ("forward", "backward")[k]) for dim, k, parts in ((data.x, j, columns), (data.y, i, rows)) if len(parts) > 1]
            if ways:                                             # the hover text names it
                trace["name"] = ways[0][1] if len(ways) == 1 else ", ".join(" ".join(way) for way in ways)
            if log_z:
                # Plotly has no log colours: they show log10 of the values, with the colour bar's labels and the hover
                # text giving the values themselves
                with np.errstate(divide="ignore", invalid="ignore"):
                    trace["z"] = np.where(zs > 0, np.log10(zs), np.nan).astype(zs.dtype)
                fig.hidden += int((zs <= 0).sum())
                logs.append(trace["z"][np.isfinite(trace["z"])])
                trace.update(customdata=zs, hovertemplate=(
                    f"{x_name}: %{{x}}<br>{y_name}: %{{y}}<br>{value_name}: %{{customdata:.4~g}}<extra>{trace.get('name', '')}</extra>"))
            if j:
                trace["xaxis"] = "x2"
            if i:
                trace["yaxis"] = "y2"
            traces.append(trace)
    finite = np.concatenate(logs) if logs else np.array([])
    if finite.size:
        colours["colorbar"].update(_log_ticks(float(finite.min()), float(finite.max())))
    if len(traces) > 1:                                          # one colour scale for all parts
        colours = {"cmid" if key == "zmid" else key: value for key, value in colours.items()}
        fig.update_layout(coloraxis=colours)
        colours = dict(coloraxis="coloraxis")
    for trace in traces:
        fig.add_heatmap(hoverongaps=False, **trace, **colours)
    for letter, name, dim, log, parts in (("x", x_name, data.x, log_x, columns), ("y", y_name, data.y, log_y, rows)):
        coordinates = traces[0][letter]
        if len(parts) > 1:
            _half_axes(fig, letter, name, coordinates, log, theme)
        else:
            (fig.update_xaxes if letter == "x" else fig.update_yaxes)(
                title_text=name, range=_range(coordinates, log) if dim.source == "axis" else None)
    return _titled(fig, _slice_title(run, data), theme)


def _versus_samples(run: LiveRun, panel: PanelSpec, data: PlotData):
    """The samples a plot of one readout against another draws, as positions, and the stride: those in the window,
    above MAX_SAMPLES every k-th (by position, so a point stays drawn as the run goes on) and the latest."""
    t = data.times
    keep = np.arange(t.size)
    if t.size and panel.window is not None:
        keep = keep[t >= t[-1] - panel.window]
    stride = max(1, math.ceil(keep.size / MAX_SAMPLES))
    if stride > 1:
        keep = keep[(keep % stride == 0) | (keep == t.size - 1)]
    return keep, stride


def _versus(run: LiveRun, panel: PanelSpec, theme: dict, data: PlotData) -> _Figure:
    """One readout of a monitor against another: a point per sample, coloured by its time along the ramp (the card's
    legend says from when to when), a thin line joining them in the order they were measured, and the newest in the
    live colour."""
    info = run.readouts[panel.readout]
    fig = _base(theme, panel.id, run.run_id)
    keep, stride = _versus_samples(run, panel, data)
    x, y, t = data.x_coords[keep], data.values[keep], data.times[keep] - event_origin(run) if keep.size else data.times
    log_x, log_y = axis_scale(panel, "x", data.x) == "log", axis_scale(panel, "y") == "log"
    _set_log(fig, xaxis=log_x, yaxis=log_y)
    fig.hidden = _not_positive(x, y, log_x, log_y)
    fig.update_layout(hovermode="closest")
    x_name, y_name = axis_title(data.x, False), value_label(info, panel.component)
    fig.add_scatter(x=x, y=y, customdata=t, mode="lines+markers", connectgaps=False, name=run_tag(run),
                    line=dict(color=theme["ink_faint"], width=0.6),
                    marker=dict(size=5, color=t, colorscale=_sweep_ramp(theme), showscale=False),
                    hovertemplate=f"{x_name}: %{{x:.4~g}}<br>{y_name}: %{{y:.4~g}}<br>t: %{{customdata:.1f}} s<extra></extra>")
    if keep.size and np.isfinite(x[-1]) and np.isfinite(y[-1]):
        fig.add_scatter(x=x[-1:], y=y[-1:], mode="markers", name="newest", hoverinfo="skip",
                        marker=dict(color=_live(theme), size=9, line=dict(width=2, color=theme["panel"])))
    fig.update_xaxes(title_text=x_name)
    fig.update_yaxes(title_text=y_name)
    if stride > 1:
        fig.binned = f"every {_ordinal(stride)} sample"
    return _titled(fig, _slice_title(run, data), theme)


CHIP_WIDTH, CHIP_ROW, MAX_CHIP_ROWS = 96, 26, 3        # pixels: a label chip, the height of one row of them, rows kept


def _chip_text(event, theme: dict) -> str:
    name = event.param if len(event.param) <= 13 else event.param[:12] + "…"
    return (f"<span style='font-size:9px;color:{theme['ink_mute']}'>{name.upper()}</span><br>"
            f"<b>{fmt_value(event, short=True)}</b>  <span style='color:{theme['ink_faint']}'>{event.t:.1f}s</span>")


def _monitor(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None, data: PlotData) -> _Figure:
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
                                         max_rows=MAX_CHIP_ROWS, left=MARGIN["l"], right=MARGIN["r"])
    rows = max((p.row for p in placements), default=-1) + 1

    fig = _Figure(_layout(theme, _MONITOR_SKELETON))
    template = plotly_template(theme)
    fig.update_layout(uirevision=f"{run.run_id}:{panel.id}", showlegend=False, hovermode="closest", clickmode="event",
                      dragmode=False, margin=dict(MARGIN, t=28 + rows * CHIP_ROW + (6 if hidden else 0)))

    log_y = axis_scale(panel, "y") == "log"
    _set_log(fig, yaxis2=log_y)
    fig.hidden = _not_positive(t[keep], y[keep], False, log_y) if t.size else 0
    fig.add_scatter(x=t[keep], y=y[keep], mode="lines", name="reading", line=dict(color=theme["traces"][0], width=1.5),
                    row=2, col=1)
    fig.add_scatter(
        x=[e.t for e in shown], y=[0.5] * len(shown), mode="markers", name="events",
        marker=dict(
            symbol=["triangle-up" if e.toggle and e.on else "triangle-down" if e.toggle else "square" if e.action else "diamond"
                    for e in shown],
            color=[e.color for e in shown], size=[13 if e.id in selected else 10 for e in shown],
            opacity=[1.0 if e.id in selected else 0.55 for e in shown],
            line=dict(width=[1.2 if e.id in selected else 0 for e in shown], color=theme["ink"]),
        ),
        customdata=[e.id for e in shown],
        text=["<br>".join([f"<b>{e.param}</b>", fmt_value(e), *fmt_set(e), f"t = {fmt_t(e.t)}"]) for e in shown],
        hovertemplate="%{text}<extra></extra>", row=1, col=1,
    )
    if t.size:
        fig.add_scatter(x=[float(t[-1])], y=[float(y[-1])], mode="markers", name="now",
                        marker=dict(color=_live(theme), size=8), hoverinfo="skip", row=2, col=1)
        fig.add_shape(type="line", xref="x", yref="paper", x0=float(t[-1]), x1=float(t[-1]), y0=0, y1=1,
                      line=dict(color=_live(theme), width=1))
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


HIDDEN_MARK = "≤ 0 hidden"


def _chip(fig: _Figure) -> str | None:
    """What the card's chip says about the drawn data: what was binned, how much a log scale leaves out."""
    return " · ".join(t for t in (fig.binned, f"{fig.hidden} {HIDDEN_MARK}" if fig.hidden else None) if t) or None


def _titled(fig: _Figure, notes: str | None, theme: dict) -> _Figure:
    """Keep where the figure's sliders are for the card (its title's tooltip), not in the plot."""
    fig.notes = notes
    return fig


def payload_estimate(run: LiveRun, panel: PanelSpec) -> int:
    """Roughly how many bytes the panel's figure sends: heatmap cells (after the cell budget and time thinning) at
    4 bytes (8 with log colours, which send the values for the hover text too), line points at 16 (x and y). Used to refresh big figures less often while a run is going."""
    info = run.readouts.get(panel.readout)
    if info is None:
        return 0
    dims = {d.id: d for d in axis_dims(run, info, panel.kind, panel.component)}
    x, y = dims.get(panel.x), dims.get(panel.y)
    if x is None:
        return 0

    def size(dim):
        return min(dim.size, MAX_TIME_ROWS) if dim.source == "time" and panel.kind == "heatmap" else dim.size

    if panel.kind == "heatmap" and y is not None:
        return min(size(x) * size(y), MAX_CELLS) * (8 if axis_scale(panel, "z") == "log" else 4)
    return min(size(x), MAX_SAMPLES) * 32 if is_versus(panel) else size(x) * 16


def figure_for(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None = None) -> dict:
    """The figure of one panel for the run as it is now (a message instead if the panel cannot show this run).
    ``view`` carries the event selection for lines against time."""
    return figure_and_note(run, panel, theme, view)[0]


def figure_and_note(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None = None) -> tuple[dict, str | None]:
    """:func:`figure_for` and the figure's note: where its sliders are (``B = 0.5 T (latest)``) and what was binned to
    keep it small; None when there is nothing to say."""
    figure, slices, binned = figure_parts(run, panel, theme, view)
    return figure, " · ".join(t for t in (slices, binned) if t) or None


def figure_parts(run: LiveRun, panel: PanelSpec, theme: dict, view: EventsView | None = None, refs=()) -> tuple[dict, str | None, str | None]:
    """:func:`figure_for`, where its sliders are (``B = 0.5 T (latest)``, for the card title's tooltip) and what was
    binned to keep it small or a log scale cannot show (``freq binned ×3 · 12 ≤ 0 hidden``, the card's chip); each None
    when there is nothing to say. ``refs``:
    kept runs as ``(run, colour slot)`` to draw behind a line plot where they fit (see :func:`reference_data` and
    :func:`drawn_references`)."""
    problem = validate(run, panel)
    if problem:
        return empty_figure(problem, theme, CANNOT_SHOW_HINT), None, None
    data = plot_data(run, panel, np.float32 if panel.kind == "heatmap" else np.float64)
    if is_time_series(panel):
        fig = _monitor(run, panel, theme, view, data)
        missing = _missing_note(run, panel, data)
        if missing:
            _note(fig, missing, theme, y=0.45)              # the middle of the reading, below the event strip
        return fig.to_dict(), fig.notes, _chip(fig)
    if is_versus(panel):
        fig = _versus(run, panel, theme, data)
    elif panel.kind == "line":
        fig = _line(run, panel, theme, data, refs)
    else:
        fig = {"heatmap": _heatmap, "multiline": _multiline}[panel.kind](run, panel, theme, data)
    missing = _missing_note(run, panel, data)
    if missing:
        _note(fig, missing, theme)
    return fig.to_dict(), fig.notes, _chip(fig)
