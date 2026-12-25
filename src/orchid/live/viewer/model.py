"""What the viewer shows, decided without any web code: the connection summary, header texts and
the default panels for a run. Everything here is a plain function of a client / a :class:`LiveRun`.
"""

from __future__ import annotations

import math
import os
import time
from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np

from ..state import LiveRun

__all__ = [
    "COLORMAPS", "DIRECTED", "DIRECTIONS", "KIND_LABELS", "SCALES", "MAX_DEFAULT_PANELS", "MAX_TIME_ROWS", "TIME", "TWO_DIM_KINDS", "Dim", "PanelSpec", "PlotData", "Summary", "axis_title",
    "STACK_MARK", "axis_dims", "axis_direction", "axis_scale", "component_dim", "coords", "data_dir_parts", "data_key", "default_panels", "default_xy", "dim_name", "dims_for", "display_time",
    "elapsed_text", "grid_axes", "index_axes_for", "is_time_series", "is_versus", "kinds_for", "legacy_panel", "log_spaced", "make_spec", "own_dims",
    "panel_summary", "panel_title", "plot_data", "plot_title", "plot_titles", "readout_dims", "readouts_for", "resolve_own", "shown_elapsed", "shows_time", "slice_notes",
    "scale_choices", "slider_dims", "stacked_dims", "summarize", "there_and_back", "validate", "value_label",
]

MAX_DEFAULT_PANELS = 6

_FINISHED = {                        # status -> (label, dot)
    "completed": ("Done", "ok"),
    "stopped": ("Stopped", "idle"),
    "error": ("Failed", "err"),
    "interrupted": ("Interrupted", "err"),
}


@dataclass(frozen=True)
class Summary:
    """The connection and run state in words: ``state`` for logic, ``label``/``dot``/``detail`` for display."""

    state: str                 # disconnected | connecting | refused | waiting | running | finished
    label: str
    dot: str                   # ok | err | idle | mute | pulse
    detail: str | None = None
    run_label: str | None = None    # how the shown run ended or is going, even while disconnected


def _run_label(run: LiveRun | None) -> str | None:
    if run is None:
        return None
    return "Running" if run.status is None else _FINISHED[run.status][0]


def summarize(client) -> Summary:
    """The viewer's state from its client (``connection``, ``run``, ``error``)."""
    run, run_label = client.run, _run_label(client.run)
    if client.connection == "connected":
        if run is None:
            return Summary("waiting", "Waiting for a run", "idle", "Start an experiment in the notebook.")
        if run.status is None:
            return Summary("running", "Running", "pulse", run_label=run_label)
        label, dot = _FINISHED[run.status]
        return Summary("finished", label, dot, run_label=run_label)
    if client.connection == "connecting" and run is None:
        return Summary("connecting", "Connecting…", "mute")
    if client.error and client.error.startswith("the server refused"):
        return Summary("refused", "Refused", "err", client.error, run_label)
    detail = "No endpoint found. In your notebook, call bench.serve() on this machine; the viewer connects by itself."
    if run is not None:
        detail = ("Connection lost while the run was still going; showing what arrived. " if run.status is None
                  else "Showing the last run. ") + detail
    return Summary("disconnected", "Not connected", "mute", detail, run_label)


def elapsed_text(run: LiveRun | None, now: float | None = None) -> str:
    """``MM:SS`` (or ``H:MM:SS``) since the run started; frozen at the end of a finished run."""
    if run is None or run.started is None:
        return "--:--"
    end = run.finished if run.status is not None and run.finished is not None else (time.time() if now is None else now)
    seconds = max(int(end - run.started), 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def display_time(client, now: float | None = None) -> float:
    """The clock the header runs on: now while connected, frozen at the last update once the connection is lost."""
    now = time.time() if now is None else now
    if client.connection != "connected" and getattr(client, "last_update", None):
        return client.last_update
    return now


def shown_elapsed(client, now: float | None = None) -> str:
    """The header's elapsed time (see :func:`display_time`)."""
    return elapsed_text(client.run, display_time(client, now))


def elapsed_clock(client, now: float | None = None) -> dict:
    """What the page's clock needs to count the header's elapsed time by itself, once a second: when the run
    started (None: show ``--:--``), when the count stops (the run's end, or the last update while the connection is
    lost; None while it runs), and the server's time now (so a browser clock that differs does not matter)."""
    run = client.run
    now = time.time() if now is None else now
    if run is None or run.started is None:
        return {"start": None, "end": None, "now": now}
    if run.status is not None and run.finished is not None:
        end = run.finished
    elif client.connection != "connected" and getattr(client, "last_update", None):
        end = client.last_update
    else:
        end = None
    return {"start": run.started, "end": end, "now": now}


def data_dir_parts(data_dir: str | None, home: str | None = None):
    """``(parent, leaf)`` of the run's folder with the home folder as ``~``; ``"not saving"`` for an empty
    path (nothing is written); None when unknown."""
    if data_dir is None:
        return None
    if data_dir == "":
        return "not saving"
    home = os.path.expanduser("~") if home is None else home
    parent, leaf = os.path.dirname(data_dir), os.path.basename(data_dir)
    if parent == home or parent.startswith(home.rstrip(os.sep) + os.sep):
        parent = "~" + parent[len(home):]
    return parent.rstrip("/") + "/", leaf


KIND_LABELS = {"line": "Line", "multiline": "Multi-line", "heatmap": "Heatmap"}
TWO_DIM_KINDS = ("multiline", "heatmap")   # plots of values over x and y
TIME = "time"                    # the id of a monitor's time dimension
MAX_TIME_ROWS = 1000             # samples a heatmap with time on an axis draws; longer runs are thinned


@dataclass(frozen=True)
class PanelSpec:
    """One plot: a ``line`` (the readout's value against ``x``), a ``multiline`` (one line against ``x`` per value
    of ``y``, coloured along ``y``) or a ``heatmap`` (against ``x`` and ``y``).

    ``x`` and ``y`` are dimension ids: ``axis:<controller>`` (a sweep axis), ``dim:<name>`` (a dimension inside the
    readout, e.g. ``dim:freq``; ``dim:#<position>`` when it has no name) or ``time`` (a monitor's samples). In a monitor a
    line's x can also be another number read at the same time: ``readout:<name>``, ``readout:<name>:<component>``.
    ``component`` picks one label of the readout's ``"component"`` dimension. ``index_axes`` (``"x"``, ``"y"``) are
    drawn against the point number instead of the coordinates. Every other dimension gets a slider: ``slices`` pins
    one by its id; a sweep axis or time without a pin follows the latest point. ``window``: seconds of time shown
    when time is on an axis or the plot is one readout against another (None: all). A heatmap's colours: ``colormap`` (one of :data:`COLORMAPS`; None: the
    theme's own scale), ``reverse`` it, ``centre`` the range on zero (symmetric, zero at the middle colour); a
    multiline's ``colormap`` and ``reverse`` colour its lines. ``waterfall``: a multiline's lines are drawn apart, each
    ``spacing`` (in the readout's unit; None: chosen from the data) above the one before.

    ``scales``: ``"linear"`` or ``"log"`` for the drawn axes ``"x"`` and ``"y"`` (the values of a line and a multiline are
    on y) and a heatmap's colours (``"z"``). What is not in it is automatic: log for coordinates that are evenly
    spaced in log (:func:`log_spaced`), linear for measured values (see :func:`axis_scale`).

    ``directions``: ``"forward"``, ``"backward"`` or ``"difference"`` (forward − backward) for the axes (a line's ``"x"``, a
    heatmap's ``"x"`` and ``"y"``) that show only that of a sweep that goes there and back (:func:`there_and_back`); without
    it both are drawn, side by side in a heatmap, in two colours in a line. It has no effect on an axis that doesn't
    come back (a layout is used again for other runs)."""

    id: str
    kind: str
    title: str
    readout: str
    x: str | None = None
    y: str | None = None
    component: str | None = None
    index_axes: tuple[str, ...] = ()
    slices: dict = field(default_factory=dict)
    window: float | None = None
    colormap: str | None = None
    reverse: bool = False
    centre: bool = False
    waterfall: bool = False
    spacing: float | None = None
    scales: dict = field(default_factory=dict)
    directions: dict = field(default_factory=dict)


SCALES = ("linear", "log")
DIRECTIONS = ("forward", "backward", "difference")
DIRECTED = {"line": ("x",), "heatmap": ("x", "y")}      # plot type -> its axes with a direction to choose

COLORMAPS = {                    # name (plotly's) -> kind, for the form; None in a panel is the theme's own scale
    "Viridis": "sequential", "Cividis": "sequential", "Inferno": "sequential", "Magma": "sequential",
    "Plasma": "sequential", "Greys": "sequential", "RdBu": "diverging", "Balance": "diverging", "Twilight": "cyclic",
}


@dataclass(frozen=True)
class Dim:
    """A dimension a plot can put on an axis or a slider. ``source``: axis | trailing | time | stack | readout; ``position``: the
    sweep dimension (axis) or the place among the readout's trailing dimensions (trailing). A stacked dimension joins
    two sweep axes (``parts``: outer, inner) into one of ``len(outer) * len(inner)`` points; it only goes on an axis. A readout on x
    (``pick``: its name and component) has one value per sample, so it moves with time."""

    id: str
    name: str
    unit: str | None
    values: object               # coordinates (array), labels (list) or None
    size: int
    source: str
    position: int
    parts: tuple = ()
    pick: tuple = ()

    @property
    def label(self) -> str:
        return self.name + _unit_suffix(self.unit)

    @property
    def groups(self) -> frozenset:
        """The groups it covers; dimensions of one group move together (controllers swept on one axis)."""
        if self.parts:
            return frozenset().union(*(p.groups for p in self.parts))
        if self.pick:
            return frozenset({("time", 0)})
        return frozenset({(self.source, self.position)})

    @property
    def can_index(self) -> bool:
        """Whether its index toggle applies (not time or a readout, and a stacked axis is an index already)."""
        return self.source not in ("time", "stack", "readout")

    @property
    def can_follow(self) -> bool:
        """Whether its slider can follow the latest point (sweep axes and time; not a readout's own dimensions)."""
        return self.source != "trailing"


def _unit_suffix(unit) -> str:
    return f" ({unit})" if isinstance(unit, str) and unit else ""


STACK_MARK = " ▸ "


def dim_name(dim_id: str | None) -> str:
    """The name shown for a dimension id: ``axis:Vgt`` -> ``Vgt``, ``stack:Vsd,Vgt`` -> ``Vsd ▸ Vgt``."""
    if dim_id is None:
        return ""
    kind, _, name = dim_id.partition(":")
    if kind == "readout":
        return " · ".join(name.split(":", 1))
    return STACK_MARK.join(name.split(",")) if kind == "stack" else (name or kind)


def grid_axes(run: LiveRun) -> list:
    """One axis per dimension of a sweep (the first named on it), in dimension order."""
    first: dict[int, object] = {}
    for axis in run.axes.values():
        first.setdefault(axis.dim, axis)
    return [first[d] for d in sorted(first)]


def component_dim(info) -> tuple[int, list[str], list | None] | None:
    """``(position, labels, data_units)`` of the readout's trailing dimension named ``"component"``; None without one."""
    shape = tuple(info.shape or ())
    for position, dim in enumerate(info.trailing_dims or ()):
        if dim.name == "component" and position < len(shape):
            labels = [str(v) for v in dim.values] if isinstance(dim.values, list) else [str(i) for i in range(shape[position])]
            return position, labels, list(dim.data_units) if dim.data_units else None
    return None


def own_dims(info) -> list[Dim]:
    """The readout's own (trailing) dimensions, without its component dimension."""
    shape = tuple(info.shape or ())
    described = list(info.trailing_dims or ())
    component = component_dim(info)
    picture = len(shape) == 2 and component is None              # unnamed dimensions of a 2-D value: row, column
    dims = []
    for position, size in enumerate(shape):
        if component is not None and position == component[0]:
            continue
        dim = described[position] if position < len(described) else None
        if dim is None:
            name = ("row", "column")[position] if picture else "index"
            dims.append(Dim(f"dim:#{position}", name, None, None, int(size), "trailing", position))
        else:
            dims.append(Dim(f"dim:{dim.name}", dim.name, dim.unit, dim.values, int(size), "trailing", position))
    return dims


def _axis_dim(axis) -> Dim:
    return Dim(f"axis:{axis.name}", axis.name, axis.unit, axis.values, axis.length, "axis", axis.dim)


def _time_dim(run: LiveRun) -> Dim:
    return Dim(TIME, "time", "s", None, int(run.time.size), "time", 0)


def stacked_dims(run: LiveRun) -> list[Dim]:
    """Every ordered pair of sweep axes that do not move together, joined into one axis (outer first)."""
    if run.kind == "monitor":
        return []
    axes = [_axis_dim(a) for a in run.axes.values()]
    return [Dim(f"stack:{outer.name},{inner.name}", outer.name + STACK_MARK + inner.name, None, None,
                outer.size * inner.size, "stack", -1, (outer, inner))
            for outer in axes for inner in axes if outer.position != inner.position]


def dims_for(run: LiveRun, info) -> list[Dim]:
    """What can go on a plot's axes for this readout: every controller of a sweep (time for a monitor), the
    readout's own dimensions, then two sweep axes stacked into one."""
    lead = [_time_dim(run)] if run.kind == "monitor" else [_axis_dim(a) for a in run.axes.values()]
    return lead + own_dims(info) + stacked_dims(run)


def readout_dims(run: LiveRun, info, component: str | None) -> list[Dim]:
    """What a line of this number (its ``component``) can be drawn against in a monitor besides time: every other number
    read with it, each component on its own. Readouts with dimensions of their own (traces, images) are not offered."""
    if run.kind != "monitor" or info is None or own_dims(info):
        return []
    dims = []
    for other in run.readouts.values():
        if own_dims(other):
            continue
        comp = component_dim(other)
        for i, label in enumerate(comp[1] if comp is not None else [None]):
            if (other.name, label) == (info.name, component):
                continue
            unit = comp[2][i] if comp is not None and comp[2] else other.unit
            name = other.name if label is None else f"{other.name} · {label}"
            ident = f"readout:{other.name}" + ("" if label is None else f":{label}")
            dims.append(Dim(ident, name, unit if isinstance(unit, str) else None, None, int(run.time.size), "readout", 0,
                            pick=(other.name, label)))
    return dims


def axis_dims(run: LiveRun, info, kind: str, component: str | None = None) -> list[Dim]:
    """What can go on the axes of a plot of this type: :func:`dims_for`, and for a line the monitor's other readouts;
    a multiline draws one line per value, never along a stacked axis."""
    dims = dims_for(run, info)
    if kind == "multiline":
        return [d for d in dims if d.source != "stack"]
    return dims + readout_dims(run, info, component) if kind == "line" else dims


def _groups(run: LiveRun, info) -> int:
    return len(frozenset().union(*(d.groups for d in dims_for(run, info))))


def kinds_for(run: LiveRun | None) -> list[str]:
    """The plot types this run has a readout for: a line needs one dimension, a multiline and a heatmap two."""
    if run is None:
        return []
    return [kind for kind in KIND_LABELS if readouts_for(run, kind)]


def readouts_for(run: LiveRun, kind: str) -> list:
    """The readouts a plot type can show."""
    need = {"line": 1, "multiline": 2, "heatmap": 2}.get(kind)
    if need is None:
        return []
    return [info for info in run.readouts.values() if _groups(run, info) >= need]


def value_label(info, component: str | None = None) -> str:
    """What a plot's values are: ``vna · mag (dB)``; the component's own unit when it has one."""
    if component is None:
        return info.name + _unit_suffix(info.unit)
    comp = component_dim(info)
    unit = comp[2][comp[1].index(component)] if comp is not None and comp[2] and component in comp[1] else info.unit
    return f"{info.name} · {component}" + _unit_suffix(unit)


def index_axes_for(kind: str) -> tuple[str, ...]:
    """The plot axes of this type that can be drawn against the index."""
    return ("x", "y") if kind == "heatmap" else ("x",) if kind in ("line", "multiline") else ()


def shows_time(panel: PanelSpec) -> bool:
    return TIME in (panel.x, panel.y)


def is_time_series(panel: PanelSpec) -> bool:
    """A line against time: the plot with the events strip."""
    return panel.kind == "line" and panel.x == TIME


def is_versus(panel: PanelSpec) -> bool:
    """A line of one readout against another (a monitor)."""
    return (panel.x or "").startswith("readout:")


def validate(run: LiveRun, panel: PanelSpec) -> str | None:
    """Why this panel cannot show this run, or None if it can."""
    if panel.kind not in KIND_LABELS:
        return f"unknown plot type {panel.kind!r}"
    info = run.readouts.get(panel.readout)
    if info is None:
        return f"readout {panel.readout!r} is not in this run"
    comp = component_dim(info)
    if comp is None and panel.component is not None:
        return f"readout {panel.readout!r} has no components"
    if comp is not None:
        if panel.component is None:
            return f"readout {panel.readout!r} has components ({', '.join(comp[1])}): choose one"
        if panel.component not in comp[1]:
            return f"component {panel.component!r} is not in {panel.readout!r} ({', '.join(comp[1])})"
    dims = {d.id: d for d in dims_for(run, info)}
    if is_versus(panel):
        dims.update({d.id: d for d in axis_dims(run, info, panel.kind, panel.component)})
    if panel.x is None:
        return "choose an x axis"
    for dim_id in (panel.x, panel.y):
        if dim_id is not None and dim_id not in dims:
            return f"{dim_name(dim_id)!r} is not an axis of {panel.readout!r} in this run"
    if panel.kind in TWO_DIM_KINDS:
        if panel.y is None:
            return "a heatmap needs a y axis" if panel.kind == "heatmap" else "choose what to draw one line per"
        if panel.y == panel.x:
            return "x and y must be different"
        if panel.kind == "multiline" and "stack" in (dims[panel.x].source, dims[panel.y].source):
            return "a multi-line plot draws one line per value, not along a stacked axis"
        if dims[panel.x].groups & dims[panel.y].groups:
            if "stack" in (dims[panel.x].source, dims[panel.y].source):
                return "x and y share a sweep axis (a stacked axis includes both of its axes)"
            return "x and y are on the same dimension (they move together)"
    elif panel.y is not None:
        return "a line plot has no y axis to choose"
    for name in panel.index_axes:
        if name not in index_axes_for(panel.kind):
            return f"a {KIND_LABELS[panel.kind].lower()} plot has no {name} axis to show as an index"
        dim = dims[panel.x if name == "x" else panel.y]
        if dim.source in ("time", "readout"):
            return "time cannot be shown as an index" if dim.source == "time" else "a readout cannot be shown as an index"
        if dim.source == "stack":
            return "a stacked axis is always an index"
    if panel.window is not None and (not (shows_time(panel) or is_versus(panel)) or not panel.window > 0):
        return "a window (positive seconds) only applies when time is on an axis"
    if panel.colormap is not None and panel.colormap not in COLORMAPS:
        return f"unknown colour map {panel.colormap!r} (choose one of {', '.join(COLORMAPS)})"
    if panel.kind not in TWO_DIM_KINDS and (panel.colormap is not None or panel.reverse or panel.centre):
        return "colours only apply to heatmaps and multi-line plots"
    if panel.kind == "multiline" and panel.centre:
        return "centre on 0 only applies to heatmaps"
    if panel.kind != "multiline" and (panel.waterfall or panel.spacing is not None):
        return "a waterfall only applies to multi-line plots"
    drawn = {"x": dims[panel.x], "y": dims.get(panel.y) if panel.kind == "heatmap" else None, "z": None}
    for name, scale in panel.scales.items():
        if name not in drawn or scale not in SCALES:
            return f"unknown scale {scale!r} for {name!r} (choose linear or log for x, y or z)"
        dim = drawn[name]
        if scale == "log" and (name in panel.index_axes or (dim is not None and dim.source in ("time", "stack"))):
            return "a log scale is for coordinates and measured values (not time, an index or a stacked axis)"
        if name == "z" and panel.kind != "heatmap":
            return "a colour scale only applies to heatmaps"
    if panel.waterfall and panel.scales.get("y") == "log":
        return "a waterfall's lines are drawn apart by a fixed step, which a log scale cannot show"
    if panel.centre and panel.scales.get("z") == "log":
        return "a log colour scale has no zero to centre on"
    for name, direction in panel.directions.items():
        if name not in ("x", "y") or direction not in DIRECTIONS:
            return f"unknown direction {direction!r} for {name!r} (choose forward, backward or difference for x or y)"
        if name not in DIRECTED.get(panel.kind, ()):
            return "a direction only applies to the axes of a heatmap and to a line's x"
    if "difference" in panel.directions.values() and panel.scales.get("y" if panel.kind == "line" else "z") == "log":
        return "a difference has both signs, which a log scale cannot show"
    if panel.spacing is not None and (not panel.waterfall or not panel.spacing > 0 or not math.isfinite(panel.spacing)):
        return "a waterfall's spacing is a positive number"
    return None


def slider_dims(run: LiveRun, panel: PanelSpec) -> list[Dim]:
    """The dimensions a panel does not show (one per group): each gets a slider."""
    info = run.readouts.get(panel.readout)
    if info is None:
        return []
    shown = frozenset().union(*(d.groups for d in axis_dims(run, info, panel.kind, panel.component) if d.id in (panel.x, panel.y)))
    pool = ([_time_dim(run)] if run.kind == "monitor" else [_axis_dim(a) for a in grid_axes(run)]) + own_dims(info)
    return [d for d in pool if not d.groups & shown]


def slice_notes(run: LiveRun, panel: PanelSpec) -> list[tuple[Dim, int, bool]]:
    """``(dim, index, follows)`` for every slider: where it is and whether it follows the latest point."""
    notes = []
    for dim in slider_dims(run, panel):
        pin = panel.slices.get(dim.id)
        if pin is not None:
            notes.append((dim, min(max(int(pin), 0), max(dim.size - 1, 0)), False))
        elif dim.source == "axis":
            notes.append((dim, int(run.last_index[dim.position]) if run.last_index is not None else 0, True))
        elif dim.source == "time":
            notes.append((dim, max(dim.size - 1, 0), True))
        else:
            notes.append((dim, 0, False))
    return notes


@dataclass
class PlotData:
    """What a panel draws: ``values`` (``(nx,)`` for a line, ``(ny, nx)`` for a heatmap; None before a monitor's
    first sample when time is on a slider), the axes' coordinates (a monitor's absolute times for time), the slider
    positions, and the sample times of a monitor. Of an axis that shows one direction (or the difference), only the way there."""

    values: np.ndarray | None
    x: Dim
    y: Dim | None
    x_coords: object
    y_coords: object
    notes: list
    times: np.ndarray | None


def coords(dim: Dim, as_index: bool, times=None):
    """The coordinates of a dimension on an axis: its values or labels, the index, or a monitor's times."""
    if dim.source == "time":
        return times
    if as_index or dim.values is None or len(dim.values) != dim.size:
        return np.arange(dim.size, dtype=np.float64)
    return list(dim.values) if isinstance(dim.values, list) else np.asarray(dim.values)


def log_spaced(values) -> bool:
    """Whether coordinates are evenly spaced in log, like ``np.geomspace(1, 1e6, 50)`` or 1, 2, 5, 10, 20, 50: all
    positive, at least four different ones over at least a factor of five, and on a straight line in log (much
    straighter than as they are). Their order and repeats do not matter (falling, there and back)."""
    if values is None or isinstance(values, list):
        return False
    v = np.asarray(values)
    if v.ndim != 1 or v.size < 4 or v.dtype.kind not in "fiu":
        return False
    v = v.astype(np.float64)
    if not (np.isfinite(v).all() and v.min() > 0 and v.max() >= 5 * v.min()):
        return False
    v = np.sort(v)
    v = v[np.r_[True, np.diff(v) > 1e-6 * v[1:]]]                # rounding makes "the same" value slightly different
    if v.size < 4:
        return False

    def bend(u):                                                 # the largest distance from the line between the ends
        return float(np.abs(u - np.linspace(u[0], u[-1], u.size)).max() / (u[-1] - u[0]))

    in_log = bend(np.log(v))
    return in_log < 0.1 and in_log < bend(v) / 2


def there_and_back(values) -> tuple[slice, slice] | None:
    """The ``(forward, backward)`` halves of the coordinates of a sweep that returns the way it went (``reverse=True``),
    each with the turning point; None for any other sweep. A turning point measured once belongs to both."""
    if values is None or isinstance(values, list):
        return None
    v = np.asarray(values)
    if v.ndim != 1 or v.size < 3 or v.dtype.kind not in "fiu" or not np.array_equal(v, v[::-1]):
        return None
    half = (v.size + 1) // 2
    steps = np.diff(v[:half].astype(np.float64))
    if not (steps.size and ((steps > 0).all() or (steps < 0).all())):            # more than one turn, or standing still
        return None
    return slice(0, half), slice(v.size - half, v.size)


def axis_direction(panel: PanelSpec, axis: str, dim: Dim | None) -> str | None:
    """What a line or a heatmap draws of the sweep on ``axis`` (``"x"`` or ``"y"``): ``"both"`` or one of :data:`DIRECTIONS`; None
    when the sweep doesn't come back, or is drawn against its index (which already keeps the halves apart)."""
    if axis not in DIRECTED.get(panel.kind, ()) or dim is None or dim.source != "axis" or axis in panel.index_axes \
            or there_and_back(dim.values) is None:
        return None
    return panel.directions.get(axis, "both")


def scale_choices(panel_kind: str, axis: str, dim: Dim | None, as_index: bool = False) -> tuple[str, ...]:
    """The scales an axis of a plot can have: ``auto``, ``linear`` and ``log`` for coordinates, ``linear`` and ``log`` for
    measured values (``dim`` None: the values of a line, a multiline or, on ``"z"``, a heatmap's colours); none for
    time, an index, a stacked axis and labels, which are always linear."""
    if axis == "z":
        return SCALES if panel_kind == "heatmap" else ()
    if dim is None or dim.source == "readout":
        return SCALES
    if as_index or dim.source in ("time", "stack") or dim.values is None or isinstance(dim.values, list) \
            or len(dim.values) != dim.size:
        return ()
    return ("auto", *SCALES)


def axis_scale(panel: PanelSpec, axis: str, dim: Dim | None = None) -> str:
    """``"linear"`` or ``"log"``: the panel's choice, else automatic. Coordinates without a positive value are linear
    whatever was chosen (a layout is used again for runs with other values)."""
    choices = scale_choices(panel.kind, axis, dim, axis in panel.index_axes)
    if not choices:
        return "linear"
    chosen = panel.scales.get(axis)
    if "auto" not in choices:
        return chosen or "linear"
    if chosen == "log":
        return "log" if (np.asarray(dim.values, dtype=np.float64) > 0).any() else "linear"
    return chosen or ("log" if log_spaced(dim.values) else "linear")


def axis_title(dim: Dim, as_index: bool) -> str:
    return f"{dim.name} index" if as_index and dim.values is not None else dim.label


def plot_data(run: LiveRun, panel: PanelSpec, dtype=np.float64) -> PlotData:
    """The panel's values: the component picked, every slider dimension indexed, rows on y and columns on x."""
    info = run.readouts[panel.readout]
    comp = component_dim(info)
    with run.lock:
        data = run.data(panel.readout)
        monitor = run.kind == "monitor"
        times = np.array(run.time, dtype=np.float64) if monitor else None
        dims = {d.id: d for d in axis_dims(run, info, panel.kind, panel.component)}
        notes = slice_notes(run, panel)
        lead = 1 if monitor else len(run.shape)

        def array_axes(dim: Dim) -> list[int]:
            if dim.parts:
                return [a for part in dim.parts for a in array_axes(part)]
            return [dim.position if dim.source == "axis" else 0 if dim.source in ("time", "readout") else lead + dim.position]

        index = [slice(None)] * data.ndim
        for dim, i, _ in notes:
            index[array_axes(dim)[0]] = i
        if panel.component is not None:
            index[lead + comp[0]] = comp[1].index(panel.component)
        x, y = dims[panel.x], dims.get(panel.y)
        empty = monitor and not len(data) and any(d.source == "time" for d, _, _ in notes)
        values = None if empty else np.array(data[tuple(index)], dtype=dtype)
        x_coords = coords(x, "x" in panel.index_axes, times)
        if x.pick:                                           # read under the same lock: the same samples
            name, label = x.pick
            other = run.data(name)
            if label is not None:
                other = other[:, component_dim(run.readouts[name])[1].index(label)]
            x_coords = np.array(other, dtype=np.float64).reshape(-1)
    if values is not None:
        kept = [a for a in range(len(index)) if isinstance(index[a], slice)]      # the axes left, in array order
        order = (array_axes(y) if y is not None else []) + array_axes(x)          # rows (y) first, then x
        values = values.transpose([kept.index(a) for a in order])
        values = values.reshape((y.size, x.size) if y is not None else (x.size,))   # joins a stacked axis
    y_coords = None if y is None else coords(y, "y" in panel.index_axes, times)
    for axis, dim in (("x", x), ("y", y)):                   # one direction, or the difference: in the forward one's order
        direction = axis_direction(panel, axis, dim)
        if direction in DIRECTIONS:
            forward, _ = there_and_back(dim.values)
            if values is not None:
                along = -1 if axis == "x" else 0
                there = np.take(values, np.arange(forward.stop), axis=along)
                back = np.take(values, dim.size - 1 - np.arange(forward.stop), axis=along)
                values = there if direction == "forward" else back if direction == "backward" else there - back
            if axis == "x":
                x_coords = x_coords[forward]
            else:
                y_coords = y_coords[forward]
    return PlotData(values, x, y, x_coords, y_coords, notes, times)


def data_key(run: LiveRun, panel: PanelSpec) -> list:
    """Changes exactly when the panel's picture may have changed for data reasons: where its sliders are, when the
    part of the run it shows was last written (a monitor: its sample count, unless time is pinned on a slider and not
    on an axis), the events a line against time marks, and how the run ended. JSON-friendly, for the browser to keep."""
    with run.lock:
        notes = slice_notes(run, panel)
        pins = [[dim.id, int(index)] for dim, index, _ in notes]
        if run.kind == "monitor":
            pinned = any(dim.source == "time" and not follows for dim, _, follows in notes)
            written = 0 if pinned and not shows_time(panel) else run.last_write()
            events = len(run.events) if is_time_series(panel) else 0
            return [pins, written, events, run.status]
        region = [slice(None)] * len(run.shape)
        for dim, index, _ in notes:
            if dim.source == "axis":
                region[dim.position] = index
        return [pins, run.last_write(tuple(region)), run.status]


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _directions_text(run: LiveRun | None, panel: PanelSpec) -> str:
    """``forward``, ``forward − backward`` (with a direction chosen for both axes ``Vgt forward, B backward``); empty when all
    is drawn."""
    axes = {f"axis:{name}": axis.values for name, axis in run.axes.items()} if run is not None else {}
    chosen = [(dim_name(getattr(panel, a)), "forward \u2212 backward" if d == "difference" else d) for a, d in sorted(panel.directions.items())
              if a not in panel.index_axes and there_and_back(axes.get(getattr(panel, a))) is not None]
    return chosen[0][1] if len(chosen) == 1 else ", ".join(f"{name} {direction}" for name, direction in chosen)


def plot_title(run: LiveRun | None, panel: PanelSpec) -> tuple[str, str]:
    """``(title, subtitle)`` of a plot, built from its type and axes: a heatmap is ``Current map`` (``current · Vgt ×
    Vsd``; ``Current map, forward`` when it shows one direction of a there-and-back sweep); a line along a stacked axis ``Vgt sweeps`` (one block per outer value); a line with sliders (a cut through
    more dimensions) ``Line cut``; a line against time ``Current vs time``; any other line ``Current vs Vgt``. The
    subtitle names the readout (and component) and the axes; where the sliders are is added by the page."""
    what = panel.readout + (f" · {panel.component}" if panel.component else "")
    x, y = dim_name(panel.x), dim_name(panel.y)
    shown = _directions_text(run, panel)
    shown = f", {shown}" if shown else ""
    if panel.kind == "heatmap":
        return f"{_capital(what)} map{shown}", f"{what} · {x} × {y}"
    if panel.kind == "multiline":
        title = f"{x} sweeps" if (panel.x or "").startswith("axis:") else f"{_capital(what)} by {y}"
        return title, f"{what} vs {x}, one line per {y}" + (", waterfall" if panel.waterfall else "")
    if panel.x is not None and panel.x.startswith("stack:"):
        outer, _, inner = panel.x.partition(":")[2].partition(",")
        return f"{inner} sweeps", f"{what} vs {inner}, one trace per {outer}, colored by {outer}"
    last = f" · last {_window_text(panel.window)}" if panel.window else ""
    if panel.x == TIME:
        return f"{_capital(what)} vs time", what + last
    if is_versus(panel):
        return f"{_capital(what)} vs {x}", f"{what} vs {x}, colored by time{last}"
    cut = run is not None and panel.readout in run.readouts and any(
        d.source in ("axis", "time") for d in slider_dims(run, panel))
    return ("Line cut" if cut else f"{_capital(what)} vs {x}") + shown, f"{what} vs {x}"


def plot_titles(run: LiveRun | None, panels) -> dict[str, tuple[str, str]]:
    """:func:`plot_title` for every panel, made unique: plots that would share a title get their readout added
    (``Line cut · phase``), then a number (``Line cut 2``)."""
    titles = {p.id: plot_title(run, p) for p in panels}
    counts = Counter(t for t, _ in titles.values())
    for p in panels:
        title, sub = titles[p.id]
        what = p.readout + (f" · {p.component}" if p.component else "")
        if counts[title] > 1 and not title.lower().startswith(what.lower() + " "):     # "S map" names it already
            titles[p.id] = (f"{title} · {what}", sub)
    seen: Counter = Counter()
    for p in panels:
        title, sub = titles[p.id]
        seen[title] += 1
        if seen[title] > 1:
            titles[p.id] = (f"{title} {seen[title]}", sub)
    return titles


def panel_title(run: LiveRun, panel: PanelSpec) -> str:
    return plot_title(run, panel)[0]


def _window_text(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60} min" if seconds >= 60 and seconds % 60 == 0 else f"{seconds} s"


def panel_summary(panel: PanelSpec) -> str:
    """One line saying what a plot is, for the plot list: ``Line · Vgt``, ``Heatmap · freq × Vgt · last 30 s``."""
    parts = [KIND_LABELS.get(panel.kind, panel.kind)]
    if panel.kind == "multiline" and panel.x is not None:
        parts.append(f"{dim_name(panel.x)}, per {dim_name(panel.y)}")
    elif panel.x is not None:
        parts.append(dim_name(panel.x) + (f" × {dim_name(panel.y)}" if panel.y is not None else ""))
    if panel.waterfall:
        parts.append("waterfall")
    if panel.window:
        parts.append(f"last {_window_text(panel.window)}")
    if panel.index_axes:
        parts.append(f"{', '.join(panel.index_axes)} as index")
    if panel.colormap or panel.reverse or panel.centre:
        parts.append(" ".join(filter(None, [panel.colormap or "theme", "reversed" if panel.reverse else "",
                                            "centred" if panel.centre else ""])))
    logs = [name for name in ("x", "y", "z") if panel.scales.get(name) == "log"]
    if logs:
        parts.append("log " + ", ".join("colours" if name == "z" else name for name in logs))
    return " · ".join(parts)


def make_spec(
    run: LiveRun, kind: str, readout: str, x=None, y=None, *, component=None, index_axes=(), window=None,
    colormap=None, reverse=False, centre=False, waterfall=False, spacing=None, scales=None, directions=None, slices=None, id: str | None = None,
    existing_ids=(),
) -> PanelSpec:
    """A valid panel for the builder's fields; raises ``ValueError`` with the reason if it cannot be one."""
    if id is None:
        numbers = [int(i[1:]) for i in existing_ids if i[:1] == "p" and i[1:].isdigit()]
        id = f"p{max(numbers, default=0) + 1}"
    panel = PanelSpec(id, kind, "", readout, x, y, component or None, tuple(sorted(set(index_axes))),
                      {}, None if window is None else float(window), colormap or None, bool(reverse), bool(centre),
                      bool(waterfall), None if spacing is None else float(spacing), dict(scales or {}), dict(directions or {}))
    problem = validate(run, panel)
    if problem:
        raise ValueError(problem)
    free = {d.id for d in slider_dims(run, panel)}
    pins = {k: int(v) for k, v in (slices or {}).items() if k in free and isinstance(v, (int, np.integer)) and not isinstance(v, bool)}
    return replace(panel, title=panel_title(run, panel), slices=pins)


def default_xy(run: LiveRun, info, kind: str) -> tuple[str | None, str | None]:
    """The axes a new plot of this readout starts with: its own dimension(s) first (a trace's frequency on x; an
    image's second dimension across, its first down), then the innermost sweep axis (or time), then the outer ones."""
    own = own_dims(info)
    if kind in TWO_DIM_KINDS and len(own) >= 2:
        return own[1].id, own[0].id
    lead = [_time_dim(run)] if run.kind == "monitor" else [_axis_dim(a) for a in reversed(grid_axes(run))]
    pool = own + lead
    if not pool:
        return None, None
    x = pool[0]
    if kind == "line":
        return x.id, None
    y = next((d for d in pool if not d.groups & x.groups), None)
    return x.id, None if y is None else y.id


def default_panels(run: LiveRun | None) -> list[PanelSpec]:
    """The panels a run starts with, readout by readout: a number is a line against the innermost sweep axis (a
    heatmap with two or more; a line against time in a monitor), a readout with its own dimension a line against it
    (its first component), a 2-D readout without components a heatmap; a readout that is only components (a
    lock-in's X and Y) gets one plot per component. In a run without sweep axes (a record) a number gets none."""
    if run is None:
        return []
    panels: list[PanelSpec] = []
    many_axes = run.kind != "monitor" and len(grid_axes(run)) >= 2
    for info in run.readouts.values():
        comp, own = component_dim(info), own_dims(info)
        if not own:
            kind = "heatmap" if many_axes else "line"
        else:
            kind = "heatmap" if len(own) >= 2 else "line"
        x, y = default_xy(run, info, kind)
        if x is None:                    # a number in a run without sweep axes: nothing to plot it against
            continue
        for component in (comp[1] if comp is not None and not own else [comp[1][0]] if comp is not None else [None]):
            ident = f"{kind}:{info.name}" + (f":{component}" if component is not None else "")
            panel = PanelSpec(ident, kind, "", info.name, x, y, component)
            panels.append(replace(panel, title=panel_title(run, panel)))
    return panels[:MAX_DEFAULT_PANELS]


_LEGACY = {"trace", "trace_map", "image", "monitor", "time_map"}


def legacy_panel(entry: dict) -> PanelSpec | None:
    """A panel from a layout saved by the viewer's earlier plot types (line, heatmap, trace, trace_map, image,
    monitor, time_map with ``axes`` and ``layer``). The readout's own dimensions are written ``own:<n>`` and filled
    in by :func:`resolve_own` once the run is known."""
    kind, axes = entry.get("kind"), list(entry.get("axes") or [])
    a = [f"axis:{n}" for n in axes]
    table = {
        "line": ("line", a[:1] + [None]), "heatmap": ("heatmap", a[:2]), "trace": ("line", ["own:0", None]),
        "trace_map": ("heatmap", ["own:0"] + a[:1]), "image": ("heatmap", ["own:1", "own:0"]),
        "monitor": ("line", [TIME, None]), "time_map": ("heatmap", ["own:0", TIME]),
    }
    if kind not in table:
        return None
    new_kind, xy = table[kind]
    xy = (xy + [None, None])[:2]
    slices = {f"axis:{k}": v for k, v in (entry.get("slices") or {}).items()}
    return PanelSpec(entry["id"], new_kind, "", entry["readout"], xy[0], xy[1], entry.get("layer"),
                     tuple(entry.get("index_axes") or ()), slices, entry.get("window"))


def resolve_own(run: LiveRun, panel: PanelSpec) -> PanelSpec:
    """Fill in the ``own:<n>`` placeholders of a translated layout with this readout's own dimensions."""
    info = run.readouts.get(panel.readout)
    if info is None or not any(str(v).startswith("own:") for v in (panel.x, panel.y)):
        return panel
    own = own_dims(info)

    def fill(value):
        if isinstance(value, str) and value.startswith("own:"):
            n = int(value[4:])
            return own[n].id if n < len(own) else value
        return value

    return replace(panel, x=fill(panel.x), y=fill(panel.y))
