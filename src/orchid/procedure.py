"""Procedure definitions — what to do in an experiment."""

from __future__ import annotations

import copy
import inspect
import textwrap
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable

import numpy as np

from .bench import Bench
from .controller import ControllerBase, Controller, require_numbers
from .vault import comes_back


def _describe_hook(fn) -> dict | None:
    """Return a serializable description of a hook callable, or None.

    Strategy (best-effort, graceful degradation):
      - Named function in .py file  → full source captured via inspect
      - Named function in Jupyter   → full source via IPython linecache patch
      - Lambda                      → name + note, no source (too noisy)
      - Any callable                → name + module as fallback
    """
    if fn is None:
        return None

    result: dict = {"name": getattr(fn, "__name__", repr(fn))}

    # Docstring — clean one-liner for summary display
    doc = inspect.getdoc(fn)
    if doc:
        result["doc"] = doc

    if result["name"] == "<lambda>":
        result["note"] = "lambda — source not recorded"
        return result

    # Full source — works for .py files and Jupyter cells (IPython patches linecache)
    try:
        src = inspect.getsource(fn)
        result["source"] = textwrap.dedent(src)
    except (OSError, TypeError):
        module = getattr(fn, "__module__", None)
        if module:
            result["module"] = module

    return result


def _describe_actions(bench) -> dict:
    """``{"actions": {name: its code}}`` for procedure.yaml: a hook only says ``bench.do("load electrons")``."""
    if not bench.actions:
        return {}
    return {"actions": {name: _describe_hook(action.func) for name, action in bench.actions.items()}}


class ErrorPolicy(StrEnum):
    """How to handle errors during a sweep."""
    STOP_AND_SAVE = "stop_and_save"
    RETRY_AND_SKIP = "retry_and_skip"
    IGNORE = "ignore"


class WriteMode(StrEnum):
    """Controls when data is flushed to disk during a sweep.

    Maps directly to zarro WriteType and determines which ZarrWriter
    method is used.

    POINTWISE : write after every single measurement point.
        Uses ``ZarrWriter.write_point(index, data)``.
        Index length = number of sweep axes.
        Safest (nothing is buffered, so even a killed process keeps every point) but most I/O.

    SWEEPWISE : buffer the innermost sweep, write after it completes.
        Uses ``ZarrWriter.write_trace(outer_index, data)``.
        Index length = number of sweep axes - 1.
        Good balance for 2D/3D scans.

    PLANEWISE : buffer the two innermost sweeps, write after they complete.
        Uses ``ZarrWriter.write_image(outer_index, data)``.
        Index length = number of sweep axes - 2.
        Useful for 3D scans where a full 2D plane is acquired per outer step.

    ALL : buffer the entire experiment, write once at the end.
        Uses ``ZarrWriter.write_all(data)``.
        No index needed. Fastest I/O. Stop, an error or Ctrl+C still save the points
        measured so far; a killed process loses everything buffered.

    NONE : run the sweep without writing any data to disk.
        Useful for dry runs and live visualisation without recording.
        The live viewer still receives all updates.
    """
    POINTWISE = "pointwise"
    SWEEPWISE = "sweepwise"
    PLANEWISE = "planewise"
    ALL = "all"
    NONE = "none"


def _sweep_end(values) -> float:
    """Where a sweep goes: its last value, or where it turns when it comes back the way it went (``reverse=True``)."""
    return float(values[(len(values) - 1) // 2 if comes_back(values) else -1])


@dataclass
class Sweep:
    """Defines a sweep over one controller.

    Parameters
    ----------
    controller : ControllerBase or str
        The controller to sweep (or its name in the context).
    values : array-like
        Sweep values.
    reverse : bool
        If True, append reversed values for hysteresis sweep.
    """

    controller: ControllerBase | str
    values: np.ndarray
    reverse: bool = False

    def __post_init__(self):
        self.values = np.asarray(self.values)
        if self.reverse:
            self.values = np.concatenate([self.values, self.values[::-1]])

    @property
    def length(self) -> int:
        return len(self.values)


class MultiSweep:
    """Sweep multiple controllers simultaneously along a shared axis.

    All controllers step together: at point i,
    ``controllers[0]`` is set to ``values[0][i]``,
    ``controllers[1]`` is set to ``values[1][i]``, and so on.

    Parameters
    ----------
    controllers : list of ControllerBase or str
        Controllers to sweep simultaneously. String names are resolved
        against the context in ``Procedure.__post_init__``.
    values : list of array-like
        One values array per controller. All arrays must have the same length.
    reverse : bool
        If True, append reversed values for hysteresis on all arrays.

    Examples
    --------
    Gate and back-gate swept together::

        MultiSweep(
            controllers=["Vgt", "Vbg"],
            values=[np.linspace(0, 1, 100), np.linspace(0, 5, 100)],
        )
    """

    def __init__(self, controllers: list, values: list, reverse: bool = False):
        self.all_values = [np.asarray(v) for v in values]
        self.reverse = reverse

        if len(controllers) != len(self.all_values):
            raise ValueError(
                f"MultiSweep: number of controllers ({len(controllers)}) "
                f"must match number of value arrays ({len(self.all_values)})"
            )
        lengths = [len(v) for v in self.all_values]
        if len(set(lengths)) > 1:
            raise ValueError(
                f"MultiSweep: all value arrays must have the same length, got {lengths}"
            )
        if reverse:
            self.all_values = [np.concatenate([v, v[::-1]]) for v in self.all_values]

        # Keep controllers as-is — strings are resolved later by Procedure.__post_init__
        self.controllers = list(controllers)

    # ── Sweep-compatible interface ────────────────────────────────────

    @property
    def values(self) -> np.ndarray:
        """Primary (first) parameter's values — used for iteration and snake logic."""
        return self.all_values[0]

    @property
    def length(self) -> int:
        """Number of points along this axis."""
        return len(self.all_values[0])

    @property
    def controller(self):
        """First controller — used for naming and axis labels."""
        return self.controllers[0]

    @property
    def name(self) -> str:
        """Combined name, e.g. ``'Vgt+Vbg'``."""
        return "+".join(
            p.name if hasattr(p, "name") else str(p) for p in self.controllers
        )

    def __repr__(self) -> str:
        names = [p.name if hasattr(p, "name") else str(p) for p in self.controllers]
        return f"MultiSweep({names}, length={self.length})"


@dataclass
class Procedure:
    """Experiment procedure definition.

    Parameters
    ----------
    name : str
        Name for this experiment run.
    bench : Bench
        The lab bench configuration.
    sweeps : list of Sweep or MultiSweep
        Sweep axes. Length determines dimensionality: 1=1D, 2=2D, 3=3D.
        Outer sweeps first: sweeps[0] is slowest, sweeps[-1] is fastest.
        Use ``MultiSweep`` to step multiple parameters simultaneously along
        one axis.
    readouts : list of str
        Names of readouts to record (must be registered in context).
    settle_time : float
        Seconds to wait after setting parameters before reading.
    readout_time: float
        Instrument query time after the readout command was sent (in seconds). Defined by user.
    snake : bool
        If True, reverse inner sweep direction on alternating outer iterations. A sweep that comes back by itself
        (``reverse=True``) is not turned around: every row goes there first, then back.
    write_mode : WriteMode
        Controls when data is written to disk:
        - POINTWISE (default): write after every measurement point.
        - SWEEPWISE: buffer the innermost sweep, write after it completes.
        - PLANEWISE: buffer the two innermost sweeps, write after each plane.
        - ALL: buffer the entire experiment, write once at the end.
    error_policy : ErrorPolicy
        How to handle measurement errors.
    max_retries : int
        Number of retries when error_policy is RETRY_AND_SKIP.
    tags : list of str
        Free-form tags for metadata.
    metadata : dict
        Additional metadata to save.

    Hooks
    -----
    before_experiment, after_experiment : callable or None
        Called once at start/end. Signature: () -> None
    before_point, after_point : callable or None
        Called around each measurement point. Signature: (index_tuple) -> None
    before_sweep, after_sweep : callable or None
        Called before/after each sweep axis. Signature: (axis_index) -> None

    Properties
    ----------
    ndim : int
        Number of sweep axes.
    shape : tuple of int
        Shape of the sweep grid, e.g. ``(100, 50)`` for a 2D scan.

    Methods
    -------
    summary()
        Print a formatted table of sweeps, readouts, settings, and hooks.
        Called automatically by the runner before each experiment.
    to_dict()
        Serialize procedure to a plain dict. Saved as ``procedure.yaml``
        in the data directory alongside ``metadata.yaml``.
    """

    name: str
    bench: Bench
    sweeps: list[Sweep] = field(default_factory=list)
    readouts: list[str] = field(default_factory=list)
    settle_time: float = 0.0
    readout_time: float = 0.0
    snake: bool = False
    write_mode: WriteMode = WriteMode.POINTWISE
    error_policy: ErrorPolicy = ErrorPolicy.STOP_AND_SAVE
    max_retries: int = 3
    tags: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    before_experiment: Callable | None = None
    after_experiment: Callable | None = None
    before_point: Callable | None = None
    after_point: Callable | None = None
    before_sweep: Callable | None = None
    after_sweep: Callable | None = None

    def __post_init__(self):
        # Resolve string references to Controller objects, in copies: the sweeps given to us keep their names, so
        # the same ones can be used again with another bench (and get that bench's controllers)
        self.sweeps = [copy.copy(sweep) for sweep in self.sweeps]
        for sweep in self.sweeps:
            if isinstance(sweep, MultiSweep):
                sweep.controllers = [
                    self.bench.controllers[p] if isinstance(p, str) else p
                    for p in sweep.controllers
                ]
            elif isinstance(sweep.controller, str):
                sweep.controller = self.bench.controllers[sweep.controller]
            require_numbers("only numbers can be swept. Set it before the run, or in a hook",
                            sweep.controllers if isinstance(sweep, MultiSweep) else [sweep.controller])
        # Validate readout names
        for rname in self.readouts:
            if rname not in self.bench.readouts:
                raise KeyError(f"Readout {rname!r} not found in bench")

    @property
    def ndim(self) -> int:
        """Experiment dimensionality (number of sweep axes)."""
        return len(self.sweeps)

    @property
    def shape(self) -> tuple[int, ...]:
        """Shape of the sweep grid."""
        return tuple(s.length for s in self.sweeps)

    def to_dict(self) -> dict:
        """Serialize procedure to a plain dict for YAML / summary display."""
        sweeps_list = []
        for i, s in enumerate(self.sweeps):
            if isinstance(s, MultiSweep):
                params_info = [
                    {
                        "name": p.name,
                        "min": float(vals[0]),
                        "max": _sweep_end(vals),
                        "unit": p.unit,
                    }
                    for p, vals in zip(s.controllers, s.all_values)
                ]
                sweeps_list.append({
                    "axis": i,
                    "type": "multi",
                    "n": s.length,
                    "reverse": s.reverse,
                    "controllers": params_info,
                })
            else:
                sweeps_list.append({
                    "axis": i,
                    "type": "single",
                    "controller": s.controller.name,
                    "min": float(s.values[0]),
                    "max": _sweep_end(s.values),
                    "n": s.length,
                    "unit": s.controller.unit,
                    "reverse": s.reverse,
                })

        readouts_list = [
            {
                "name": self.bench.readouts[rname].name,
                "kind": self.bench.readouts[rname].kind.value,
                "unit": self.bench.readouts[rname].unit,
                "shape": list(self.bench.readouts[rname].shape)
                         if self.bench.readouts[rname].shape else None,
                **({"trailing_dims": self.bench.readouts[rname].trailing_dims_summary()}
                   if self.bench.readouts[rname].trailing_dims is not None else {}),
            }
            for rname in self.readouts
        ]

        total_points = int(np.prod([s.length for s in self.sweeps]))      # 1 without sweeps: a single point

        hooks = {
            name: _describe_hook(getattr(self, name))
            for name in (
                "before_experiment", "after_experiment",
                "before_point", "after_point",
                "before_sweep", "after_sweep",
            )
        }

        return {
            "kind": "sweep",
            "name": self.name,
            "tags": list(self.tags),
            "ndim": self.ndim,
            "shape": list(self.shape),
            "total_points": total_points,
            "sweeps": sweeps_list,
            "readouts": readouts_list,
            "settings": {
                "write_mode": str(self.write_mode),
                "settle_time": self.settle_time,
                "readout_time": self.readout_time,
                "snake": self.snake,
                "error_policy": str(self.error_policy),
                "max_retries": self.max_retries,
            },
            "hooks": hooks,
            **_describe_actions(self.bench),
            "estimated_duration_s": round(total_points * (self.settle_time + self.readout_time), 2),
        }

    def summary(self) -> None:
        """Print a formatted summary table of this procedure."""
        from .utils import _format_procedure_summary
        print(_format_procedure_summary(self.to_dict()))


@dataclass
class MonitorProcedure:
    """Time-series monitoring — periodic reads without sweeps.

    Parameters
    ----------
    name : str
        Name for this monitoring session.
    bench : Bench
        The lab bench configuration.
    readouts : list of str
        Names of readouts to record.
    interval : float
        Seconds between reads.
    duration : float or None
        Total duration in seconds. None = run until stopped.
    stop_condition : callable or None
        Called after each read with (data_dict) -> bool. Return True to stop.
    chunk_size : int
        Number of samples buffered in memory before flushing to disk (default 256).
        Smaller values reduce potential data loss on crash; larger values reduce I/O.
    tags : list of str
        Free-form tags.
    metadata : dict
        Additional metadata.

    Hooks
    -----
    before_experiment, after_experiment : callable or None
        Called once at start/end. Signature: () -> None
    after_point : callable or None
        Called after each read. Signature: (sample_index, data_dict) -> None

    Methods
    -------
    summary()
        Print a formatted table of readouts, settings, and hooks.
        Called automatically by the runner before each monitor run.
    to_dict()
        Serialize procedure to a plain dict. Saved as ``procedure.yaml``
        in the data directory alongside ``metadata.yaml``.
    """

    name: str
    bench: Bench
    readouts: list[str] = field(default_factory=list)
    interval: float = 1.0
    duration: float | None = None
    stop_condition: Callable | None = None
    chunk_size: int = 256
    tags: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    before_experiment: Callable | None = None
    after_experiment: Callable | None = None
    after_point: Callable | None = None

    def __post_init__(self):
        for rname in self.readouts:
            if rname not in self.bench.readouts:
                raise KeyError(f"Readout {rname!r} not found in bench")

    def to_dict(self) -> dict:
        """Serialize monitor procedure to a plain dict for YAML / summary display."""
        readouts_list = [
            {
                "name": self.bench.readouts[rname].name,
                "kind": self.bench.readouts[rname].kind.value,
                "unit": self.bench.readouts[rname].unit,
                "shape": list(self.bench.readouts[rname].shape)
                         if self.bench.readouts[rname].shape else None,
            }
            for rname in self.readouts
        ]

        hooks = {
            name: _describe_hook(getattr(self, name))
            for name in ("before_experiment", "after_experiment", "after_point")
        }

        return {
            "kind": "monitor",
            "name": self.name,
            "tags": list(self.tags),
            "readouts": readouts_list,
            "settings": {
                "interval": self.interval,
                "duration": self.duration,
                "chunk_size": self.chunk_size,
            },
            "hooks": hooks,
            **_describe_actions(self.bench),
        }

    def summary(self) -> None:
        """Print a formatted summary table of this monitor procedure."""
        from .utils import _format_procedure_summary
        print(_format_procedure_summary(self.to_dict()))
