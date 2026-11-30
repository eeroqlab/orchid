"""Orchid — Orchestrating Instruments & Data for lab experiments."""

from ._version import __version__
from .instrument import InstrumentAdapter
from .controller import (
    DataKind, TrailingDim, Controller, ControllerBase, PhysicalController, VirtualController,
    LimitPolicy, LimitEntry, Readout, PhysicalReadout, VirtualReadout,
)
from .bench import Bench
from .gate_array import GateArray
from .procedure import ErrorPolicy, MonitorProcedure, MultiSweep, Procedure, Sweep, WriteMode
from .runner import ExperimentRunner
from .plotting import LivePlotter, DashPlotter, BrowseApp, PlotterBase, PlotSpec, PostResult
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
    "PlotterBase",
    "DashPlotter",
    "BrowseApp",
    "LivePlotter",
    "PlotSpec",
    "PostResult",
    "apply_theme",
    "PALETTE",
    "read_events",
    "read_limit_log",
    "read_metadata",
    "read_procedure",
    "update_metadata",
    "ControlPanel",
]
