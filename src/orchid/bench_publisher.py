"""What the live endpoint needs to know about orchid's procedures: a bench's publisher.

``orchid.live`` streams runs and knows nothing about procedures or benches. ``bench.serve()`` gives it a
:class:`BenchPublisher`, which turns the procedure the runner is about to run into the description the viewers get.
"""

from __future__ import annotations

import uuid

import numpy as np

from . import __version__
from .live.publisher import Publisher
from .live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from .procedure import MonitorProcedure, MultiSweep

__all__ = ["BenchPublisher", "live_run_from_procedure"]


def live_run_from_procedure(proc) -> LiveRun:
    """Describe the run a procedure is about to perform."""
    readouts = []
    for name in proc.readouts:
        rd = proc.bench.readouts[name]
        dims = tuple(
            TrailingDim(d.name, d.unit, d.data_units, d.values) for d in (rd.schema_trailing_dims(warn=False) or [])
        )
        readouts.append(ReadoutInfo(name, rd.kind.value, tuple(rd.shape or ()), rd.unit, dims))
    common = dict(run_id=uuid.uuid4().hex[:12], name=proc.name, tags=list(proc.tags), readouts=readouts)
    if isinstance(proc, MonitorProcedure):
        return LiveRun(kind="monitor", estimated_duration=proc.duration, **common)

    axes, in_use = [], []
    for dim, sweep in enumerate(proc.sweeps):
        if isinstance(sweep, MultiSweep):
            axes += [AxisInfo(c.name, dim, c.unit, v) for c, v in zip(sweep.controllers, sweep.all_values)]
            in_use += [c.name for c in sweep.controllers]
        else:
            axes.append(AxisInfo(sweep.controller.name, dim, sweep.controller.unit, sweep.values))
            in_use.append(sweep.controller.name)
    points = int(np.prod([s.length for s in proc.sweeps])) if proc.sweeps else 0
    return LiveRun(
        kind="sweep", axes=axes, write_mode=str(proc.write_mode), snake=proc.snake, controllers_in_use=in_use,
        estimated_duration=round(points * (proc.settle_time + proc.readout_time), 2), **common,
    )


class BenchPublisher(Publisher):
    """The publisher of a bench: describes orchid's procedures to the viewers."""

    app_version = __version__

    def describe(self, proc) -> tuple[LiveRun, dict[str, str]]:
        units = {name: controller.unit for name, controller in proc.bench.controllers.items()
                 if isinstance(getattr(controller, "unit", None), str)}
        return live_run_from_procedure(proc), units
