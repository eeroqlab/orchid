"""The experiment side of the endpoint: streams the runs of a bench to its viewers.

``Publisher`` implements the runner's plotter interface (``setup``, ``update_point``,
``update_sweep``, ``update_plane``, ``update_monitor``, ``notify_event``, ...) plus ``begin`` and
``end(status)``, and keeps the current run in a :class:`~orchid.endpoint.state.LiveRun`. The
runner attaches a bench's publisher to every run next to any plotter the user passes.

Viewers use :meth:`Publisher.subscribe`: each subscription has its own cursor, so a viewer that
joins mid-run is brought up to date and a slow one never holds the others back. The server
(``bench.serve()``) polls one subscription per connected viewer.

The experiment always comes first: nothing that goes wrong here may reach the runner. A failure
is reported once as a warning and the publisher stays quiet for the rest of that run.
"""

from __future__ import annotations

import threading
import time
import uuid
import warnings
from collections.abc import Callable

import numpy as np

from ..procedure import MonitorProcedure, MultiSweep
from .protocol import Message
from .state import AxisInfo, Cursor, LiveRun, ReadoutInfo, TrailingDim

__all__ = ["Publisher", "Subscription", "live_run_from_procedure"]


def live_run_from_procedure(proc) -> LiveRun:
    """Describe the run a procedure is about to perform."""
    readouts = []
    for name in proc.readouts:
        rd = proc.bench.readouts[name]
        dims = tuple(
            TrailingDim(d["name"], d.get("unit"), d.get("units"), d.get("values"))
            for d in (rd.schema_trailing_dims(warn=False) or [])
        )
        readouts.append(ReadoutInfo(name, rd.kind.value, tuple(rd.shape or ()), rd.unit, rd.contains, dims))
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


class Publisher:
    """Holds the current run of a bench and hands updates to any number of subscriptions."""

    def __init__(self):
        self.lock = threading.RLock()
        self._changed = threading.Condition(self.lock)
        self.run: LiveRun | None = None
        self.generation = 0          # counts the runs that have begun
        self.tick = 0                # counts changes; wakes the waiting subscriptions
        self.error: Exception | None = None
        self._pending: LiveRun | None = None
        self._units: dict[str, str] = {}          # controller name -> unit, for the events of the run
        self._stop_callback: Callable[[], None] | None = None

    # ── the plotter interface the runner drives ───────────────────────

    def setup(self, proc) -> None:
        self.error = None
        self._pending = None
        self._units = {name: controller.unit for name, controller in proc.bench.controllers.items()
                       if isinstance(getattr(controller, "unit", None), str)}
        try:
            self._pending = live_run_from_procedure(proc)
        except Exception as exc:
            self._fail("could not describe the run", exc)

    def set_run_info(self, data_dir, experiment_id=None) -> None:
        if self._pending is not None:
            self._pending.data_dir = None if data_dir is None else str(data_dir)

    def set_stop_callback(self, fn) -> None:
        self._stop_callback = fn

    def begin(self) -> None:
        """The run is about to start: make it visible to the viewers."""
        pending, self._pending = self._pending, None
        if pending is None:
            return
        pending.started = time.time()
        with self.lock:
            self.run = pending
            self.generation += 1
            self._notify()

    def update_point(self, index, data, sweep_values=None) -> None:
        self._write(lambda run: run.set_point(index, data))

    def update_sweep(self, outer_index, data, sweep_values=None) -> None:
        self._write(lambda run: run.set_block(outer_index, data))

    update_plane = update_sweep

    def update_monitor(self, sample_idx, data, timestamp) -> None:
        self._write(lambda run: run.append(timestamp, data))

    def notify_event(self, timestamp, param, value) -> None:
        unit = self._units.get(param)
        self._write(lambda run: run.add_event(timestamp, param, value, unit=unit))

    def end(self, status: str) -> None:
        """The run is over (``completed``, ``stopped``, ``error`` or ``interrupted``)."""
        run = self.run
        if run is None or run.status is not None or run is self._pending:
            return
        try:
            run.finish(status)
        except Exception as exc:
            self._fail("could not finish the run", exc)
        self._notify()

    def finalize(self) -> None:
        """Nothing to do: :meth:`end` already told the viewers how the run ended."""

    # ── what viewers and the server use ───────────────────────────────

    @property
    def state(self) -> str:
        run = self.run
        return "idle" if run is None else run.state

    def hello_info(self) -> dict:
        from .. import __version__
        return {"orchid_version": __version__, "run_state": self.state}

    def request_stop(self) -> bool:
        """Ask the running experiment to stop; False if there is nothing to stop."""
        run, callback = self.run, self._stop_callback
        if run is None or run.status is not None or callback is None:
            return False
        callback()
        return True

    def subscribe(self) -> "Subscription":
        return Subscription(self)

    # ── internals ─────────────────────────────────────────────────────

    def _write(self, action: Callable[[LiveRun], None]) -> None:
        run = self.run
        if run is None or self.error is not None or run.status is not None:
            return
        try:
            action(run)
        except Exception as exc:
            self._fail("stopped publishing this run", exc)
        self._notify()

    def _notify(self) -> None:
        with self._changed:
            self.tick += 1
            self._changed.notify_all()

    def _fail(self, what: str, exc: Exception) -> None:
        """Report a problem once and keep out of the experiment's way."""
        if self.error is None:
            self.error = exc
            warnings.warn(f"Live endpoint: {what}: {exc}. The experiment is not affected.", stacklevel=3)


class Subscription:
    """One viewer's view of a publisher: what it still has to be told."""

    def __init__(self, publisher: Publisher):
        self._publisher = publisher
        self._generation: int | None = None
        self._cursor = Cursor()
        self._finish_sent = False
        self._tick = publisher.tick

    def poll(self) -> list[Message]:
        """The messages to send now: a new run (start and snapshot), updates, or the end of the run."""
        p = self._publisher
        with p.lock:
            self._tick = p.tick
            run, generation = p.run, p.generation
            if run is None:
                self._generation = generation
                return []
            if generation != self._generation:      # a run this viewer has not seen yet
                self._generation = generation
                messages, self._cursor = run.replay_messages()
                self._finish_sent = run.status is not None
                return messages
            if run.status is not None:
                if self._finish_sent:
                    return []
                messages, self._cursor = run.finish_messages(self._cursor)
                self._finish_sent = True
                return messages
            messages, self._cursor = run.updates_since(self._cursor)
            return messages

    def resync(self) -> None:
        """Forget what this viewer has seen: the next poll replays the run from its start."""
        with self._publisher.lock:
            self._generation = None
            self._publisher._changed.notify_all()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until there is something to send (a change, or a run not seen yet); False on timeout."""
        p = self._publisher
        with p._changed:
            return p._changed.wait_for(
                lambda: p.tick != self._tick or (p.run is not None and p.generation != self._generation), timeout
            )
