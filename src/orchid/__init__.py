"""Orchid — Orchestrating Instruments & Data for lab experiments."""

from ._version import __version__
from .instrument import InstrumentAdapter
from .controller import (
    DataKind, TrailingDim, Controller, ControllerBase, PhysicalController, VirtualController,
    ControllerKind, LimitPolicy, LimitEntry, Readout, PhysicalReadout, VirtualReadout,
)
from .bench import Bench
from .gate_array import GateArray
from .procedure import ErrorPolicy, MonitorProcedure, MultiSweep, Procedure, Sweep, WriteMode
from .runner import ExperimentRunner
from .control_panel import ControlPanel
from .utils import apply_theme, read_events, read_limit_log, read_metadata, read_procedure, update_metadata, PALETTE

__all__ = [
    "__version__",
    "InstrumentAdapter",
    "DataKind",
    "TrailingDim",
    "Controller",
    "ControllerBase",
    "PhysicalController",
    "VirtualController",
    "ControllerKind",
    "LimitPolicy",
    "LimitEntry",
    "Readout",
    "PhysicalReadout",
    "VirtualReadout",
    "Bench",
    "GateArray",
    "ErrorPolicy",
    "MonitorProcedure",
    "MultiSweep",
    "Procedure",
    "Sweep",
    "WriteMode",
    "ExperimentRunner",
    "apply_theme",
    "PALETTE",
    "read_events",
    "read_limit_log",
    "read_metadata",
    "read_procedure",
    "update_metadata",
    "ControlPanel",
]

_REMOVED = (
    "{name} was removed after orchid v0.4.0. To follow a run, call bench.serve() and start `orchid-viewer`; "
    "to look at saved runs, use `orchid-databrowser`. Runs no longer take plotter= or save_plot=."
)


def __getattr__(name):
    if name in ("DashPlotter", "LivePlotter", "PlotSpec", "PostResult", "PlotterBase", "BrowseApp"):
        raise ImportError(_REMOVED.format(name=f"orchid.{name}"))    # `from orchid import ...` would hide an AttributeError
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


try:
    apply_theme()          # orchid's style is the default for plotly figures made in a notebook
except Exception:
    pass
