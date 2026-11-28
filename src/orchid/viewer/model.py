"""What the viewer shows, decided without any web code: the connection summary, header texts and
the default panels for a run. Everything here is a plain function of a client / a :class:`LiveRun`.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field, replace

import numpy as np

from ..endpoint.state import LiveRun

__all__ = [
    "KIND_LABELS", "MAX_DEFAULT_PANELS", "PanelSpec", "Summary", "data_dir_parts", "default_panels", "display_time", "elapsed_text",
    "free_axes", "grid_axes", "kinds_for", "make_spec", "panel_summary", "panel_title", "readouts_for", "resolve_index", "shown_elapsed",
    "slice_notes", "summarize", "validate",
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


KIND_LABELS = {
    "line": "Line", "heatmap": "Heatmap", "trace": "Current trace", "trace_map": "Trace map", "monitor": "Time series",
}
_NEEDS = {                      # kind -> (readout kind, number of axes)
    "line": ("scalar", 1), "heatmap": ("scalar", 2), "trace": ("trace", 0), "trace_map": ("trace", 1),
    "monitor": ("scalar", 0),
}


@dataclass(frozen=True)
class PanelSpec:
    """One plot. ``kind``: line | heatmap | trace | trace_map | monitor. ``axes``: the sweep axes shown
    (line: x; heatmap: x then y; trace_map: the axis on y, the trace's own axis on x). ``slices`` pins
    the axes that are not shown to an index; an axis without a pin follows the latest point. ``window``:
    seconds shown by a monitor plot (None: all)."""

    id: str
    kind: str
    title: str
    readout: str
    axes: tuple[str, ...] = ()
    slices: dict = field(default_factory=dict)
    window: float | None = None


def _unit_suffix(unit) -> str:
    return f" ({unit})" if isinstance(unit, str) and unit else ""


def grid_axes(run: LiveRun) -> list:
    """One axis per dimension of a sweep (the first named on it), in dimension order."""
    first: dict[int, object] = {}
    for axis in run.axes.values():
        first.setdefault(axis.dim, axis)
    return [first[d] for d in sorted(first)]


def kinds_for(run: LiveRun | None) -> list[str]:
    """The plot types that make sense for this run."""
    if run is None:
        return []
    if run.kind == "monitor":
        return ["monitor"]
    return [k for k in ("line", "heatmap", "trace", "trace_map") if k != "heatmap" or len(grid_axes(run)) >= 2]


def readouts_for(run: LiveRun, kind: str) -> list:
    """The readouts a plot type can show."""
    need = _NEEDS.get(kind, (None,))[0]
    return [info for info in run.readouts.values() if info.kind == need]


def validate(run: LiveRun, panel: PanelSpec) -> str | None:
    """Why this panel cannot show this run, or None if it can."""
    if panel.kind not in _NEEDS:
        return f"unknown plot type {panel.kind!r}"
    label = KIND_LABELS[panel.kind].lower()
    if (panel.kind == "monitor") != (run.kind == "monitor"):
        return ("this is a monitor run: only time series plots fit" if run.kind == "monitor"
                else "a time series plot needs a monitor run")
    info = run.readouts.get(panel.readout)
    if info is None:
        return f"readout {panel.readout!r} is not in this run"
    if info.kind == "image":
        return f"readout {panel.readout!r} is an image; image plots are not available yet"
    need, count = _NEEDS[panel.kind]
    if info.kind != need:
        return f"a {label} plot needs a {need} readout, but {panel.readout!r} is a {info.kind}"
    if panel.window is not None and (panel.kind != "monitor" or not panel.window > 0):
        return "a window (positive seconds) only applies to time series plots"
    if len(panel.axes) != count:
        return (f"a {label} plot takes no axes" if count == 0
                else f"a {label} plot needs {count} {'axis' if count == 1 else 'axes'}")
    dims = []
    for name in panel.axes:
        if name not in run.axes:
            return f"axis {name!r} is not in this run"
        dims.append(run.axes[name].dim)
    if len(set(dims)) != len(dims):
        same = panel.axes[0] != panel.axes[1] and dims[0] == dims[1]
        return ("the two axes are on the same dimension (they move together)" if same
                else "the two axes of a heatmap must be different")
    return None


def _plotted_dims(run: LiveRun, panel: PanelSpec) -> set[int]:
    return {run.axes[name].dim for name in panel.axes if name in run.axes}


def free_axes(run: LiveRun, panel: PanelSpec) -> list:
    """The axes a panel does not show: each gets a slider (or follows the latest point)."""
    if run.kind == "monitor":
        return []
    plotted = _plotted_dims(run, panel)
    return [axis for axis in grid_axes(run) if axis.dim not in plotted]


def _clamped(pin, length: int) -> int:
    return min(max(int(pin), 0), length - 1)


def slice_notes(run: LiveRun, panel: PanelSpec) -> list[tuple[object, int, bool]]:
    """``(axis, index, follows)`` for every free axis: where the slice is and whether it follows the latest point."""
    notes = []
    for axis in free_axes(run, panel):
        pin = panel.slices.get(axis.name)
        if pin is not None:
            notes.append((axis, _clamped(pin, axis.length), False))
        else:
            latest = run.last_index[axis.dim] if run.last_index is not None else 0
            notes.append((axis, int(latest), True))
    return notes


def resolve_index(run: LiveRun, panel: PanelSpec) -> tuple:
    """The index into a sweep's arrays: ``slice(None)`` for shown dimensions, a position for the others."""
    chosen = {axis.dim: index for axis, index, _ in slice_notes(run, panel)}
    return tuple(chosen.get(d, slice(None)) for d in range(len(run.shape)))


def panel_title(run: LiveRun, panel: PanelSpec) -> str:
    info = run.readouts.get(panel.readout)
    title = panel.readout + (_unit_suffix(info.unit) if info is not None else "")
    return f"{title} vs {panel.axes[0]}" if panel.kind == "trace_map" and panel.axes else title


def _window_text(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 60} min" if seconds >= 60 and seconds % 60 == 0 else f"{seconds} s"


def panel_summary(panel: PanelSpec) -> str:
    """One line saying what a plot is, for the plot list: ``Line · x``, ``Heatmap · y × x``, ``Time series · last 30 s``."""
    label = KIND_LABELS.get(panel.kind, panel.kind)
    if panel.kind in ("line", "trace_map") and panel.axes:
        return f"{label} · {panel.axes[0]}"
    if panel.kind == "heatmap" and len(panel.axes) == 2:
        return f"{label} · {panel.axes[0]} × {panel.axes[1]}"
    if panel.kind == "monitor" and panel.window:
        return f"{label} · last {_window_text(panel.window)}"
    return label


def make_spec(
    run: LiveRun, kind: str, readout: str, axes=(), *, window=None, slices=None, id: str | None = None,
    existing_ids=(),
) -> PanelSpec:
    """A valid panel for the builder's fields; raises ``ValueError`` with the reason if it cannot be one."""
    if id is None:
        numbers = [int(i[1:]) for i in existing_ids if i[:1] == "p" and i[1:].isdigit()]
        id = f"p{max(numbers, default=0) + 1}"
    panel = PanelSpec(id, kind, "", readout, tuple(axes), {}, None if window is None else float(window))
    problem = validate(run, panel)
    if problem:
        raise ValueError(problem)
    free = {axis.name for axis in free_axes(run, panel)}
    pins = {k: int(v) for k, v in (slices or {}).items() if k in free and isinstance(v, (int, np.integer)) and not isinstance(v, bool)}
    return replace(panel, title=panel_title(run, panel), slices=pins)


def default_panels(run: LiveRun | None) -> list[PanelSpec]:
    """The panels a run starts with: a line or a heatmap per scalar readout (by the number of sweep
    dimensions), the current trace of a trace readout, a time series per scalar for a monitor."""
    if run is None:
        return []
    panels: list[PanelSpec] = []
    if run.kind == "monitor":
        for info in run.readouts.values():
            if info.kind == "scalar":
                panels.append(PanelSpec(f"monitor:{info.name}", "monitor", info.name + _unit_suffix(info.unit), info.name))
    else:
        by_dim: dict[int, str] = {}
        for axis in run.axes.values():
            by_dim.setdefault(axis.dim, axis.name)
        ndim = len(by_dim)
        for info in run.readouts.values():
            title = info.name + _unit_suffix(info.unit)
            if info.kind == "scalar":
                if ndim == 1:
                    panels.append(PanelSpec(f"line:{info.name}", "line", title, info.name, (by_dim[0],)))
                else:
                    panels.append(PanelSpec(f"heatmap:{info.name}", "heatmap", title, info.name,
                                            (by_dim[ndim - 1], by_dim[ndim - 2])))
            elif info.kind == "trace":
                panels.append(PanelSpec(f"trace:{info.name}", "trace", title, info.name))
    return panels[:MAX_DEFAULT_PANELS]
