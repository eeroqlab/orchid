"""Experiment runner — executes procedures and saves data via zarro."""

from __future__ import annotations

import abc
import asyncio
import inspect
import threading
import time
import warnings
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path

import numpy as np
import yaml

from .actions import refuse_run
from .bench_control import is_readable
from .controller import DataKind, VirtualController, VirtualReadout
from .procedure import ErrorPolicy, MonitorProcedure, MultiSweep, Procedure, WriteMode
from .utils import update_metadata
from .vault import VAULT_LAYOUT, comes_back

# Zarro imports — use absolute import from the sibling package
from zarro import (
    AxisSpecs,
    ControlVar,
    ExperimentID,
    MeasurementSchema,
    ReadoutSpecs,
    StreamingWriter,
    WriteType,
    ZarrWriter,
)


def _run_coro(coro):
    """Run a coroutine, handling both script and Jupyter (running loop) contexts.

    In script mode (no running event loop) uses ``asyncio.run()`` directly.
    In Jupyter / IPython mode the coroutine is executed in a dedicated
    background thread with its own event loop.  This avoids the
    ``RuntimeError: cannot enter context: already entered`` crash that
    ``nest_asyncio`` triggers on Python 3.12+ when an instrument driver
    has its own async callbacks running on the same loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No event loop running — normal script context.
        return asyncio.run(coro)

    # Event loop already running (Jupyter, IPython, etc.).
    # Run the coroutine in a background thread so it gets its own loop and
    # context, fully isolated from the notebook kernel's event loop.
    #
    # Capture stdout/stderr from the calling (main) thread and forward them
    # into the worker thread.  ipykernel 5+ routes output via thread-local
    # context, so worker threads don't inherit the current cell's output
    # automatically — without this, prints appear under the wrong cell.
    import sys
    import concurrent.futures

    _stdout, _stderr = sys.stdout, sys.stderr

    def _run_with_output():
        sys.stdout = _stdout
        sys.stderr = _stderr
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_run_with_output)
        try:
            return future.result()
        except KeyboardInterrupt:
            # Can't cancel a running Future directly; re-raise so that
            # run() / run_monitor() picks it up via their try/except.
            raise


_WRITEMODE_TO_ZARR = {
    WriteMode.POINTWISE: WriteType.POINTWISE,
    WriteMode.SWEEPWISE: WriteType.TRACEWISE,
    WriteMode.PLANEWISE: WriteType.IMAGEWISE,
    WriteMode.ALL: WriteType.ALL,
}


def _turned_axes(proc: Procedure) -> list[bool]:
    """Per sweep axis, whether it runs backwards on the odd rows of a snake scan. The outermost never does, nor does one
    that comes back the way it went (``reverse=True``): it ends where the next row starts, and turning it around would
    only swap the way there and the way back in the data."""
    return [proc.snake and axis > 0 and not comes_back(*(s.all_values if isinstance(s, MultiSweep) else [s.values]))
            for axis, s in enumerate(proc.sweeps)]


def _build_schema(proc: Procedure) -> MeasurementSchema:
    """Build a zarro MeasurementSchema from a Procedure."""
    control_axes = []
    for sweep in proc.sweeps:
        if isinstance(sweep, MultiSweep):
            cvs = [
                ControlVar(name=p.name, values=v, unit=p.unit)
                for p, v in zip(sweep.controllers, sweep.all_values)
            ]
            control_axes.append(AxisSpecs(cvs))
        else:
            cv = ControlVar(
                name=sweep.controller.name,
                values=sweep.values,
                unit=sweep.controller.unit,
            )
            control_axes.append(AxisSpecs([cv]))

    return MeasurementSchema(
        control=control_axes,
        readout=[_readout_specs(proc.bench.readouts[rname]) for rname in proc.readouts],
        writetype=_WRITEMODE_TO_ZARR[proc.write_mode],
        scan="snake" if any(_turned_axes(proc)) else "raster",   # recorded in the manifest, so readers without orchid know it
    )


def _readout_specs(rd) -> ReadoutSpecs:
    """The zarro spec of a bench readout, as the next run starts (axes are read now)."""
    return ReadoutSpecs(
        name=rd.name,
        kind=rd.kind,
        shape=rd.shape,
        unit=rd.unit,
        trailing_dims=rd.schema_trailing_dims(),
    )


def _hook_positional_capacity(hook) -> tuple[int, bool]:
    """Return (n_positional, has_var_positional) for a callable."""
    try:
        params = inspect.signature(hook).parameters.values()
    except (ValueError, TypeError):
        return 0, True  # can't introspect — pass everything
    has_var = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    n_pos = sum(
        1 for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                      inspect.Parameter.POSITIONAL_OR_KEYWORD)
    )
    return n_pos, has_var


async def _acall_hook(hook, *args):
    """Call a hook if it is not None.  Supports sync and async callables.

    The hook is called with as many positional arguments as it declares.
    This lets users write zero-argument hooks (e.g. ``def reset(): ...``)
    even when the runner passes contextual arguments such as *axis* or
    *index*.  Hooks that want the context should declare the corresponding
    parameter (e.g. ``def on_sweep(axis): ...``).
    """
    if hook is not None:
        n_pos, has_var = _hook_positional_capacity(hook)
        result = hook(*args) if has_var else hook(*args[:n_pos])
        if asyncio.iscoroutine(result):
            await result


# ══════════════════════════════════════════════════════════════════════
#  Write strategies
# ══════════════════════════════════════════════════════════════════════


class _NullWriter:
    """Drop-in writer used when write_mode=WriteMode.NONE — all calls are no-ops."""
    overwrite = True

    def write_point(self, *a, **kw): pass
    def write_trace(self, *a, **kw): pass
    def write_image(self, *a, **kw): pass
    def write_all(self, *a, **kw): pass
    def write_metadata(self, *a, **kw): pass


class _StopRequested(Exception):
    """Raised internally when runner.stop() is called mid-sweep."""


_hint_shown = False


def _publisher(proc):
    """The bench's live-endpoint publisher, or None if the bench is not serving (then a hint, once per process)."""
    global _hint_shown
    publisher = getattr(proc.bench, "_publisher", None)
    if publisher is None and not _hint_shown:
        _hint_shown = True
        print("orchid: to follow runs in the live viewer, call bench.serve() and start `orchid-viewer`.")
    return publisher


def _begin(publisher, proc, data_dir, stop) -> None:
    """Tell the viewers that the run starts; ``stop`` is what their Stop button calls."""
    if publisher is not None:
        publisher.setup(proc)
        publisher.set_run_info(data_dir)
        publisher.set_stop_callback(stop)
        publisher.begin()


def _end(publisher, status: str) -> None:
    """Tell the viewers how the run ended; harmless if they already know."""
    if publisher is not None:
        publisher.end(status)


class _Pair(list):
    """``[controller, value]``, written on one line."""


class _EventsDumper(yaml.SafeDumper):
    pass


_EventsDumper.add_representer(_Pair, lambda dumper, pair: dumper.represent_sequence("tag:yaml.org,2002:seq", pair, flow_style=True))


def _events_yaml(entries: list[dict]) -> str:
    """Entries of events.yaml: controller changes (``time``, ``elapsed``, ``param``, ``value``) and actions."""
    plain = []
    for entry in entries:
        entry = dict(entry)
        if "set" in entry:
            entry["set"] = [_Pair(pair) for pair in entry["set"]]
        if "point" in entry:
            entry["point"] = _Pair(entry["point"])
        plain.append(entry)
    return yaml.dump(plain, Dumper=_EventsDumper, sort_keys=True, allow_unicode=True)


def _save_events(data_dir: Path, entries: list[dict], start_time: float) -> None:
    """Write a monitor's events.yaml, if a controller was set or an action ran."""
    entries = sorted(entries, key=lambda entry: entry["time"])
    for entry in entries:
        entry["elapsed"] = round(entry["time"] - start_time, 3)
    if entries:
        (data_dir / "events.yaml").write_text(_events_yaml(entries), encoding="utf-8")


@contextmanager
def _action_log(bench, log):
    """Call ``log(entry)`` for every action that runs meanwhile."""
    bench._action_logs.append(log)
    try:
        yield
    finally:
        bench._action_logs.remove(log)


def _status_of(exc: BaseException) -> str:
    return "interrupted" if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)) else "error"


class WriteStrategy(abc.ABC):
    """Base class for sweep execution strategies.

    Holds shared state and helpers used by all write modes.
    """

    def __init__(self, proc: Procedure, writer: ZarrWriter, pbar, publisher=None,
                 stop_event: threading.Event | None = None):
        self.proc = proc
        self.writer = writer
        self.pbar = pbar
        self.publisher = publisher
        self._stop_event = stop_event
        self._turned = _turned_axes(proc)
        # Track the last-set index and reversal flag per axis so that
        # _sweep_current_values() can read values from arrays instead of
        # querying instruments (which may be slow GPIB/USB round-trips).
        self._current_indices: dict[int, int] = {}
        self._current_reversed_map: dict[int, bool] = {}
        self._at: tuple = (0,) * proc.ndim          # the point being measured, or the next one (loop counters)
        self._swept_at: dict = {}        # where the sweep last set its controllers (see _before_sweep)
        self.given: dict = {}          # readout -> value to save instead of reading it (runner.record)
        self.points_done = 0           # points measured so far (saved with the run as points_written)

    def _point_done(self) -> None:
        """Count one measured point and move the progress bar."""
        self.points_done += 1
        if self.pbar:
            self.pbar.update(1)

    def _check_stop(self) -> None:
        """Raise _StopRequested if runner.stop() was called."""
        if self._stop_event is not None and self._stop_event.is_set():
            raise _StopRequested

    @abc.abstractmethod
    async def execute(self) -> None:
        """Run the full sweep and write data."""

    # ── Shared helpers ────────────────────────────────────────────────

    def _maybe_snake(self, sweep, axis, index):
        """Return primary sweep values, reversed if snake scan on odd parent."""
        values = sweep.values  # works for both Sweep and MultiSweep (.values = first array)
        return values[::-1] if self._is_reversed(axis, index) else values

    def _is_reversed(self, axis: int, index: tuple) -> bool:
        """True if snake scan reversal applies at this axis/index."""
        return self._turned[axis] and index[-1] % 2 == 1

    def _pos(self, index: tuple) -> tuple:
        """Turn loop counters into the position of each point along its axes.

        The loop counter ``i`` counts steps in the order they are visited. On a
        reversed snake row step ``i`` is the point at position ``n - 1 - i``, so
        that is where its data belongs. Everything that stores data or hands an
        index to the viewers uses these positions, which keeps the vault and
        the live plot aligned with the coordinate arrays. Hooks and the limit
        log keep the loop counters.
        """
        if not self.proc.snake:
            return tuple(index)
        return tuple(
            self.proc.sweeps[k].length - 1 - i if self._is_reversed(k, index[:k]) else i
            for k, i in enumerate(index)
        )

    async def _aset_sweep_point(self, axis: int, sweep, i: int, reversed_: bool = False) -> None:
        """Set all parameters of a sweep to their i-th values.

        Also records (axis, i, reversed_) so that _sweep_current_values()
        can look up the current value from the array without re-querying
        the instrument.
        """
        self._current_indices[axis] = i
        self._current_reversed_map[axis] = reversed_
        # Full index up to and including this axis — used by limit logging
        full_index = tuple(self._current_indices.get(ax, 0) for ax in range(axis + 1))
        self._at = full_index + (0,) * (self.proc.ndim - axis - 1)
        if isinstance(sweep, MultiSweep):
            for ctrl, vals in zip(sweep.controllers, sweep.all_values):
                actual = vals[::-1] if reversed_ else vals
                ctrl._sweep_index = full_index
                await ctrl.aset(actual[i])
        else:
            vals = sweep.values[::-1] if reversed_ else sweep.values
            sweep.controller._sweep_index = full_index
            await sweep.controller.aset(vals[i])
        if self.proc.before_sweep is not None:
            self._swept_at.update(self._where([axis]))

    def _where(self, axes) -> dict:
        """The value last set of every controller swept on these axes, and of those a swept virtual controller moves."""
        found = {}
        todo = [ctrl for axis in axes for sweep in [self.proc.sweeps[axis]]
                for ctrl in (sweep.controllers if isinstance(sweep, MultiSweep) else [sweep.controller])]
        while todo:
            ctrl = todo.pop()
            if id(ctrl) in found:
                continue
            found[id(ctrl)] = ctrl.last_set
            if isinstance(ctrl, VirtualController) and ctrl.last_set is not None:
                todo += [ctrl._registry[name] for name in ctrl._resolve_targets(ctrl.last_set)]
        return found

    async def _before_sweep(self, axis: int) -> None:
        """The before_sweep hook. If it moved a controller swept further out (to load electrons, say), that one is set
        again: it only gets its next value after this whole sweep, whose data is saved under the value it has now."""
        if self.proc.before_sweep is None:
            return
        await _acall_hook(self.proc.before_sweep, axis)
        outer = range(axis)
        if any(self._swept_at.get(key) != value for key, value in self._where(outer).items()):
            for k in outer:
                await self._aset_sweep_point(k, self.proc.sweeps[k], self._current_indices[k], self._current_reversed_map[k])

    @property
    def point(self) -> list[int]:
        """Where in the saved data the point being measured is; before the first of a row is set, that one."""
        return list(self._pos(self._at))

    def _sweep_current_values(self) -> dict:
        """Return {param_name: current_value} for all sweep parameters.

        Reads from the in-memory value arrays using the last-recorded
        indices — no instrument round-trips.
        """
        result = {}
        for axis, sweep in enumerate(self.proc.sweeps):
            i = self._current_indices.get(axis, 0)
            rev = self._current_reversed_map.get(axis, False)
            if isinstance(sweep, MultiSweep):
                for ctrl, vals in zip(sweep.controllers, sweep.all_values):
                    actual = vals[::-1] if rev else vals
                    result[ctrl.name] = float(actual[i])
            else:
                vals = sweep.values[::-1] if rev else sweep.values
                result[sweep.controller.name] = float(vals[i])
        return result

    def _partition_readouts(self) -> tuple[list[str], list[str]]:
        """Return (physical_names, virtual_names) with physicals ordered first."""
        phys, virt = [], []
        for rname in self.proc.readouts:
            rd = self.proc.bench.readouts[rname]
            if isinstance(rd, VirtualReadout):
                virt.append(rname)
            else:
                phys.append(rname)
        return phys, virt

    async def _safe_read(self, readout):
        """Read a physical readout with error handling per the procedure's policy."""
        proc = self.proc
        for attempt in range(proc.max_retries + 1):
            try:
                return await readout.aread()
            except Exception as e:
                if proc.error_policy == ErrorPolicy.STOP_AND_SAVE:
                    raise
                if proc.error_policy == ErrorPolicy.RETRY_AND_SKIP:
                    if attempt < proc.max_retries:
                        print(f"  Retry {attempt + 1}/{proc.max_retries} for {readout.name}: {e}")
                        continue
                    print(f"  Skipping {readout.name} at point (max retries exceeded): {e}")
                    return self._nan_value(readout)
                if proc.error_policy == ErrorPolicy.IGNORE:
                    print(f"  Ignoring error for {readout.name}: {e}")
                    return self._nan_value(readout)
        return self._nan_value(readout)

    async def _compute_virtual(self, vrd: VirtualReadout, data: dict):
        """Compute a virtual readout; follows error_policy but no retries.

        If ``vrd.setup`` is set, it is called first and the sources are
        re-read fresh so that the transform receives data acquired with the
        new instrument settings.
        """
        proc = self.proc
        try:
            if vrd.setup is not None:
                await _acall_hook(vrd.setup)
                source_data = {}
                for src in vrd.sources:
                    source_data[src] = await self._safe_read(
                        proc.bench.readouts[src]
                    )
                return await vrd.acompute(source_data)
            return await vrd.acompute(data)
        except Exception as e:
            if proc.error_policy == ErrorPolicy.STOP_AND_SAVE:
                raise
            verb = "Ignoring" if proc.error_policy == ErrorPolicy.IGNORE else "Skipping"
            print(f"  {verb} virtual readout {vrd.name!r}: {e}")
            return self._nan_value(vrd)

    async def _read_all(self) -> dict:
        """Read all physical readouts then compute all virtual readouts."""
        phys_names, virt_names = self._partition_readouts()
        data = {}
        for rname in phys_names:
            data[rname] = self.given[rname] if rname in self.given else await self._safe_read(self.proc.bench.readouts[rname])
        for rname in virt_names:
            vrd = self.proc.bench.readouts[rname]
            data[rname] = self.given[rname] if rname in self.given else await self._compute_virtual(vrd, data)
        return data

    def _nan_value(self, readout):
        """Return a NaN-filled value matching the readout shape."""
        return _nan_for_readout(readout)

    def _allocate_buffers(self, shape: tuple[int, ...]) -> dict[str, np.ndarray]:
        """Pre-allocate numpy buffers for all readouts, NaN until a point is measured."""
        buffers = {}
        for rname in self.proc.readouts:
            rd = self.proc.bench.readouts[rname]
            trailing = rd.shape if rd.kind != DataKind.SCALAR else ()
            buffers[rname] = np.full(shape + trailing, np.nan, dtype=np.float32)
        return buffers

    def _save_partial(self, write, *args) -> None:
        """Write what a buffered mode had measured when the run ended early.

        Called while the exception that ended the run (Stop, an error, Ctrl+C) is on its way up,
        so a failure here is reported as a warning and never hides that exception.
        """
        try:
            write(*args)
        except Exception as exc:
            warnings.warn(f"Could not save the data measured before the run ended: {exc}", stacklevel=2)

    async def _measure_into(self, buffers, index):
        """Settle, read all readouts, store into buffers at index."""
        await _acall_hook(self.proc.before_point, index)
        if self.proc.settle_time > 0:
            await asyncio.sleep(self.proc.settle_time)

        data = await self._read_all()
        for rname in self.proc.readouts:
            buffers[rname][self._pos(index)] = data[rname]

        await _acall_hook(self.proc.after_point, index)
        self._point_done()

    def _publish_point(self, index, data):
        """Tell the viewers after a single measurement point."""
        if self.publisher is None:
            return
        self.publisher.update_point(index, data, self._sweep_current_values())

    def _publish_sweep(self, outer_index, buffers, inner_sweep):
        """Tell the viewers after a full inner sweep completes."""
        if self.publisher is None:
            return
        sweep_values = self._sweep_current_values()
        if isinstance(inner_sweep, MultiSweep):
            for ctrl, vals in zip(inner_sweep.controllers, inner_sweep.all_values):
                sweep_values[ctrl.name] = vals
        else:
            sweep_values[inner_sweep.controller.name] = inner_sweep.values
        self.publisher.update_sweep(outer_index, buffers, sweep_values)

    def _publish_plane(self, outer_index, buffers):
        """Tell the viewers after a full 2D plane completes."""
        if self.publisher is None:
            return
        self.publisher.update_plane(outer_index, buffers, self._sweep_current_values())

    async def _outer_loop(self, axis, index, on_leaf):
        """Generic recursive loop through outer sweep axes.

        Calls ``on_leaf(index)`` when reaching ``leaf_axis``.
        """
        sweep = self.proc.sweeps[axis]
        n = len(self._maybe_snake(sweep, axis, index))
        reversed_ = self._is_reversed(axis, index)

        await self._before_sweep(axis)
        for i in range(n):
            await self._aset_sweep_point(axis, sweep, i, reversed_)
            await on_leaf(axis + 1, index + (i,))
        await _acall_hook(self.proc.after_sweep, axis)


class PointwiseStrategy(WriteStrategy):
    """Write after every measurement point."""

    async def execute(self):
        await self._loop(axis=0, index=())

    async def _loop(self, axis, index):
        if axis == self.proc.ndim:
            await _acall_hook(self.proc.before_point, index)
            if self.proc.settle_time > 0:
                await asyncio.sleep(self.proc.settle_time)

            data = await self._read_all()

            pos = self._pos(index)
            self.writer.write_point(pos, data)
            self._publish_point(pos, data)

            await _acall_hook(self.proc.after_point, index)
            self._point_done()
            self._check_stop()
            return

        await self._outer_loop(axis, index, self._loop)


class SweepwiseStrategy(WriteStrategy):
    """Buffer the innermost sweep, write one trace at a time."""

    async def execute(self):
        if self.proc.ndim < 1:
            raise ValueError("SWEEPWISE requires at least 1 sweep axis")
        await self._recurse(axis=0, index=())

    async def _recurse(self, axis, index):
        if axis == self.proc.ndim - 1:
            await self._collect_trace(index)
            return

        await self._outer_loop(axis, index, self._recurse)

    async def _collect_trace(self, outer_index):
        """Sweep innermost axis, buffer all points, write_trace."""
        inner_axis = self.proc.ndim - 1
        sweep = self.proc.sweeps[inner_axis]
        n = len(self._maybe_snake(sweep, inner_axis, outer_index))
        reversed_ = self._is_reversed(inner_axis, outer_index)

        buffers = self._allocate_buffers((sweep.length,))
        measured = 0

        await self._before_sweep(inner_axis)

        try:
            for i in range(n):
                full_index = outer_index + (i,)
                await self._aset_sweep_point(inner_axis, sweep, i, reversed_)

                await _acall_hook(self.proc.before_point, full_index)
                if self.proc.settle_time > 0:
                    await asyncio.sleep(self.proc.settle_time)

                point_data = await self._read_all()
                pos = self._pos(full_index)
                for rname in self.proc.readouts:
                    buffers[rname][pos[-1]] = point_data[rname]
                measured += 1

                self._publish_point(pos, point_data)

                await _acall_hook(self.proc.after_point, full_index)
                self._point_done()
                self._check_stop()
        except BaseException:
            if measured:  # Stop, an error or Ctrl+C: keep the points measured in this row
                self._save_partial(self.writer.write_trace, self._pos(outer_index), buffers)
            raise

        outer_pos = self._pos(outer_index)
        self.writer.write_trace(outer_pos, buffers)
        self._publish_sweep(outer_pos, buffers, sweep)

        await _acall_hook(self.proc.after_sweep, inner_axis)


class PlanewiseStrategy(WriteStrategy):
    """Buffer the two innermost sweeps, write one plane at a time."""

    async def execute(self):
        if self.proc.ndim < 2:
            raise ValueError("PLANEWISE requires at least 2 sweep axes")
        await self._recurse(axis=0, index=())

    async def _recurse(self, axis, index):
        if axis == self.proc.ndim - 2:
            await self._collect_plane(index)
            return

        await self._outer_loop(axis, index, self._recurse)

    async def _collect_plane(self, outer_index):
        """Sweep two innermost axes, buffer all points, write_image."""
        axis_row = self.proc.ndim - 2
        axis_col = self.proc.ndim - 1
        sweep_row = self.proc.sweeps[axis_row]
        sweep_col = self.proc.sweeps[axis_col]

        plane_shape = (sweep_row.length, sweep_col.length)
        buffers = self._allocate_buffers(plane_shape)
        measured = 0

        await self._before_sweep(axis_row)

        n_rows = len(self._maybe_snake(sweep_row, axis_row, outer_index))
        reversed_row = self._is_reversed(axis_row, outer_index)

        try:
            for i in range(n_rows):
                await self._aset_sweep_point(axis_row, sweep_row, i, reversed_row)

                await self._before_sweep(axis_col)

                n_cols = len(self._maybe_snake(sweep_col, axis_col, outer_index + (i,)))
                reversed_col = self._is_reversed(axis_col, outer_index + (i,))
                for j in range(n_cols):
                    full_index = outer_index + (i, j)
                    await self._aset_sweep_point(axis_col, sweep_col, j, reversed_col)

                    await _acall_hook(self.proc.before_point, full_index)
                    if self.proc.settle_time > 0:
                        await asyncio.sleep(self.proc.settle_time)

                    point_data = await self._read_all()
                    pos = self._pos(full_index)
                    for rname in self.proc.readouts:
                        buffers[rname][pos[-2], pos[-1]] = point_data[rname]
                    measured += 1

                    self._publish_point(pos, point_data)

                    await _acall_hook(self.proc.after_point, full_index)
                    self._point_done()
                    self._check_stop()

                # Tell the viewers after each completed row
                row_pos = self._pos(outer_index + (i,))
                row_data = {rname: buffers[rname][row_pos[-1], :] for rname in self.proc.readouts}
                self._publish_sweep(row_pos, row_data, sweep_col)

                await _acall_hook(self.proc.after_sweep, axis_col)
        except BaseException:
            if measured:  # Stop, an error or Ctrl+C: keep the points measured in this plane
                self._save_partial(self.writer.write_image, self._pos(outer_index), buffers)
            raise

        outer_pos = self._pos(outer_index)
        self.writer.write_image(outer_pos, buffers)
        self._publish_plane(outer_pos, buffers)

        await _acall_hook(self.proc.after_sweep, axis_row)


class AllStrategy(WriteStrategy):
    """Buffer the entire experiment, write once at the end."""

    async def execute(self):
        buffers = self._allocate_buffers(self.proc.shape)
        self._measured = 0
        try:
            await self._loop(buffers, axis=0, index=())
        except BaseException:
            if self._measured:  # Stop, an error or Ctrl+C: keep every point measured so far
                self._save_partial(self.writer.write_all, buffers)
            raise
        self.writer.write_all(buffers)

    async def _loop(self, buffers, axis, index):
        if axis == self.proc.ndim:
            await _acall_hook(self.proc.before_point, index)
            if self.proc.settle_time > 0:
                await asyncio.sleep(self.proc.settle_time)

            point_data = await self._read_all()
            pos = self._pos(index)
            for rname in self.proc.readouts:
                buffers[rname][pos] = point_data[rname]
            self._measured += 1

            self._publish_point(pos, point_data)

            await _acall_hook(self.proc.after_point, index)
            self._point_done()
            self._check_stop()
            return

        sweep = self.proc.sweeps[axis]
        n = len(self._maybe_snake(sweep, axis, index))
        reversed_ = self._is_reversed(axis, index)

        await self._before_sweep(axis)
        for i in range(n):
            await self._aset_sweep_point(axis, sweep, i, reversed_)
            await self._loop(buffers, axis + 1, index + (i,))
        await _acall_hook(self.proc.after_sweep, axis)


def _nan_for_readout(readout) -> float | np.ndarray:
    """Return a NaN-filled value matching the readout's kind and shape."""
    if readout.kind == DataKind.SCALAR:
        return np.nan
    return np.full(readout.shape, np.nan, dtype=np.float32)


_STRATEGY_MAP: dict[WriteMode, type[WriteStrategy]] = {
    WriteMode.POINTWISE: PointwiseStrategy,
    WriteMode.SWEEPWISE: SweepwiseStrategy,
    WriteMode.PLANEWISE: PlanewiseStrategy,
    WriteMode.ALL: AllStrategy,
}


# ══════════════════════════════════════════════════════════════════════
#  ExperimentRunner
# ══════════════════════════════════════════════════════════════════════


def _iso(moment: datetime) -> str:
    """A time as runs record it: local time with its UTC offset, to the second (2026-12-06T14:02:11+01:00)."""
    return moment.isoformat(timespec="seconds")


def _run_start(bench) -> tuple[datetime, float]:
    """When a saved run starts: the wall-clock time (local, with its offset) and a monotonic stamp for its
    duration. Warns once per bench when there is no fridge to record."""
    if bench.fridge is None and not bench._fridge_warned:
        bench._fridge_warned = True
        warnings.warn("bench.fridge is not set, so runs record fridge: null; set Bench(fridge=...) to record "
                      "which fridge took the data", stacklevel=3)
    return datetime.now().astimezone(), time.monotonic()


def _started_entries(bench, start: tuple[datetime, float]) -> dict:
    """What procedure.yaml records when the run starts (so a run whose process dies still has them)."""
    return {"started": _iso(start[0]), "fridge": bench.fridge}


def _start_metadata(proc, start: tuple[datetime, float]) -> dict:
    """metadata.yaml as a run starts (zarro's writer writes it when it is created, so a running run already has
    it): the bench's and the procedure's metadata (sample, operator, ...), the fridge and when it started. A
    fridge given only in the metadata is kept. ``controllers`` (see :func:`_save_controllers`) joins them once read."""
    values = getattr(proc, "_controllers_at_start", None)
    meta = {**proc.bench.metadata, **({} if values is None else {"controllers": values}), **proc.metadata}
    if proc.bench.fridge is not None or "fridge" not in meta:
        meta["fridge"] = proc.bench.fridge
    meta["started"] = _iso(start[0])
    return meta


def _run_metadata(proc, status: str, start: tuple[datetime, float], points: int | None = None) -> dict:
    """metadata.yaml when a run ends: what it had at the start (:func:`_start_metadata`), when it finished, how
    long it took (seconds), how it ended, and for a sweep how many points it measured and saved
    (``points_written``, out of procedure.yaml's ``total_points``)."""
    meta = _start_metadata(proc, start)
    meta.update(finished=_iso(datetime.now().astimezone()), duration_s=round(time.monotonic() - start[1], 3),
                status=status)
    if points is not None:
        meta["points_written"] = int(points)
    return meta


def _checked_values(bench, values: dict) -> dict:
    """Values given to :meth:`ExperimentRunner.record`, checked against the readouts' shapes."""
    if not isinstance(values, dict):
        raise ValueError("values must be a dict {readout name: value}")
    checked = {}
    for name, value in values.items():
        readout = bench.readouts.get(name)
        if readout is None:
            raise ValueError(f"values: unknown readout {name!r}; the bench has {sorted(bench.readouts)}")
        expected = () if readout.kind == DataKind.SCALAR else tuple(readout.shape or ())
        array = np.asarray(value, dtype=np.float64)
        if array.shape != expected:
            raise ValueError(f"values[{name!r}]: shape {array.shape} does not match the readout's shape {expected}")
        checked[name] = float(array) if expected == () else array
    return checked


def _plain(value):
    """A controller value as YAML can store it (None when it cannot be read or is not a number or text)."""
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        return None if np.isnan(float(value)) else (int(value) if isinstance(value, (int, np.integer)) else float(value))
    return value if isinstance(value, str) else None


async def _controller_snapshot(bench) -> dict:
    """``{controller: {"value", "unit"}}`` for every controller of the bench, read now, one after the other.

    One that cannot be read back (set-only, virtual) gets the value last set through orchid. ``value: None`` if that is
    not known, or if the instrument does not answer; reading never stops a run.
    """
    snapshot = {}
    for name, ctrl in list(bench.controllers.items()):
        try:
            value = _plain(await ctrl.aget() if is_readable(ctrl) else ctrl.last_set)
        except Exception:
            value = None
        snapshot[name] = {"value": value, "unit": getattr(ctrl, "unit", None)}
    return snapshot


async def _save_controllers(proc, data_dir) -> None:
    """Keep what every controller is at as the run starts (after its before_experiment hook) in metadata.yaml: now, so
    a run whose process dies has it, and with the rest of the metadata when the run ends."""
    if data_dir is None or not proc.bench.save_controllers:
        return
    proc._controllers_at_start = await _controller_snapshot(proc.bench)
    if "controllers" not in proc.metadata:              # what the user says about them wins
        update_metadata(data_dir, controllers=proc._controllers_at_start)


class ExperimentRunner:
    """Executes experiment procedures and manages data flow to zarro.

    Parameters
    ----------
    use_experiment_id : bool
        If True, auto-create numbered subdirectories via ExperimentID.
    """

    def __init__(self, use_experiment_id: bool = True):
        self.use_experiment_id = use_experiment_id
        self._sweep_stop   = threading.Event()
        self._monitor_stop = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._monitor_result: Path | None = None

    def _get_data_dir(self, proc: Procedure | MonitorProcedure) -> Path:
        """Determine the output directory for this run."""
        root = Path(proc.bench.data_root)
        if self.use_experiment_id:
            eid = ExperimentID(root)
            return eid.next_dir()
        return root / proc.name

    def run(self, procedure: Procedure, *, print_summary: bool = False) -> Path | None:
        """Run a sweep experiment synchronously.

        Works both from scripts (no event loop) and from Jupyter
        notebooks (event loop already running). Handles Ctrl+C
        cleanly — saves collected data and prints a short message
        instead of a long traceback.

        Parameters
        ----------
        procedure : Procedure
            The experiment procedure to run.
        print_summary : bool
            If True, print the procedure summary table before running.
            Default is False.

        Returns
        -------
        Path or None
            Data directory path, or None if interrupted before any data
            directory was created.
        """
        refuse_run()
        # Store references so the interrupt handler can do cleanup
        # even when asyncio.run() kills arun() before it can clean up.
        self._run_state = {
            "writer": None, "pbar": None, "data_dir": None,
            "proc": procedure,
        }
        try:
            result = _run_coro(self.arun(procedure, print_summary=print_summary))
        except (KeyboardInterrupt, asyncio.CancelledError):
            result = self._handle_interrupt()

        return result

    def _handle_interrupt(self) -> Path | None:
        """Clean up after KeyboardInterrupt — save data, close progress bar."""
        s = self._run_state
        if s["pbar"]:
            s["pbar"].close()
        if s["writer"] and s["data_dir"]:
            meta = _run_metadata(s["proc"], "interrupted", s.get("start") or _run_start(s["proc"].bench),
                                 getattr(s.get("strategy"), "points_done", None))
            try:
                s["writer"].overwrite = True
                s["writer"].write_metadata(meta=meta)
            except Exception:
                pass
        data_dir = s["data_dir"]
        name = s["proc"].name
        if data_dir:
            print(f"\nExperiment '{name}' interrupted. Data saved to: {data_dir}")
        else:
            print(f"\nExperiment '{name}' interrupted.")
        return data_dir

    # ── Limit-log helpers ─────────────────────────────────────────────

    @staticmethod
    def _reset_limit_logs(proc) -> None:
        """Clear limit logs on all controllers before a run."""
        for ctrl in proc.bench.controllers.values():
            ctrl.clear_limit_log()

    @staticmethod
    def _save_limit_log(proc, data_dir: Path) -> None:
        """Collect limit-log entries from all controllers and write limit_log.yaml."""
        entries = []
        for ctrl in proc.bench.controllers.values():
            for entry in ctrl.limit_log:
                entries.append({
                    "controller": ctrl.name,
                    "index": list(entry.index),
                    "requested": entry.requested,
                    "clamped": entry.clamped,
                })
        if entries:
            (data_dir / "limit_log.yaml").write_text(
                yaml.safe_dump(entries, sort_keys=False, allow_unicode=True)
            )

    @staticmethod
    def _validate_virtual_readouts(proc) -> None:
        """Raise ValueError if any VirtualReadout has sources missing from proc.readouts.

        Virtual readouts with a ``setup`` callable are exempt — the runner
        re-reads their sources directly after calling ``setup()``, so those
        sources do not need to appear in ``proc.readouts``.
        """
        for rname in proc.readouts:
            rd = proc.bench.readouts[rname]
            if isinstance(rd, VirtualReadout) and rd.setup is None:
                missing = [s for s in rd.sources if s not in proc.readouts]
                if missing:
                    raise ValueError(
                        f"VirtualReadout {rname!r}: sources {missing} must be listed "
                        f"in proc.readouts so their data is recorded"
                    )

    async def arun(self, proc: Procedure, *, print_summary: bool = False) -> Path:
        """Run a sweep experiment asynchronously."""
        refuse_run()
        publisher = _publisher(proc)
        try:
            with proc.bench._control.sweep(proc.name):      # a control panel is locked until the run ends
                return await self._arun(proc, publisher, print_summary)
        except BaseException as exc:
            _end(publisher, _status_of(exc))    # a run that fails anywhere still tells its viewers
            raise

    async def _arun(self, proc: Procedure, publisher, print_summary: bool, given: dict | None = None) -> Path:
        record = given is not None               # runner.record: one point, no progress bar, one line at the end
        try:
            from tqdm import tqdm
        except ImportError:
            tqdm = None
        if record:
            tqdm = None

        if print_summary:
            proc.summary()

        self._sweep_stop.clear()
        proc._controllers_at_start = None
        self._validate_virtual_readouts(proc)
        self._reset_limit_logs(proc)

        no_save = proc.write_mode == WriteMode.NONE
        if no_save:
            data_dir = None
            writer = _NullWriter()
        else:
            data_dir = self._get_data_dir(proc)
            start = _run_start(proc.bench)
            schema = _build_schema(proc)
            writer = ZarrWriter(
                root=data_dir,
                schema=schema,
                tags=proc.tags,
                overwrite=False,
                initialize_arrays=True,
                meta=_start_metadata(proc, start),
            )
            described = {**proc.to_dict(), "vault_layout": VAULT_LAYOUT, **_started_entries(proc.bench, start)}
            if record:
                described["kind"] = "record"
            (data_dir / "procedure.yaml").write_text(
                yaml.safe_dump(described, sort_keys=False, allow_unicode=True)
            )

        _begin(publisher, proc, data_dir, self.stop)

        total_points = 1
        for s in proc.sweeps:
            total_points *= s.length

        pbar = None
        if tqdm is not None:
            pbar = tqdm(total=total_points, desc=proc.name, unit="pt")

        # Populate run state for interrupt cleanup in run()
        if hasattr(self, "_run_state"):
            self._run_state.update(writer=writer, pbar=pbar, data_dir=data_dir, start=None if no_save else start)

        going = {"strategy": None}               # the strategy while it measures: only then is there a point

        def _log(entry):
            entry["elapsed"] = round(entry["time"] - start[0].timestamp(), 3)
            if going["strategy"] is not None and proc.sweeps:
                entry["point"] = going["strategy"].point
            with open(data_dir / "events.yaml", "a", encoding="utf-8") as f:     # at once: a run that dies has it
                f.write(_events_yaml([entry]))

        with nullcontext() if no_save else _action_log(proc.bench, _log):
            return await self._sweep(proc, writer, pbar, publisher, data_dir, None if no_save else start, given, going)

    async def _sweep(self, proc, writer, pbar, publisher, data_dir, start, given, going) -> Path:
        """The part of a sweep that measures, from its first hook to its last. ``data_dir`` and ``start`` are None if
        nothing is saved."""
        record, no_save = given is not None, data_dir is None
        await _acall_hook(proc.before_experiment)
        await _save_controllers(proc, data_dir)

        strategy_cls = _STRATEGY_MAP.get(proc.write_mode, PointwiseStrategy)
        strategy = strategy_cls(proc, writer, pbar, publisher,
                                stop_event=self._sweep_stop)
        strategy.given = given or {}
        if hasattr(self, "_run_state"):
            self._run_state["strategy"] = strategy

        stopped_early = False
        going["strategy"] = strategy
        try:
            await strategy.execute()
        except _StopRequested:
            stopped_early = True
        except (KeyboardInterrupt, asyncio.CancelledError):
            # Let it propagate — run() handles cleanup via _handle_interrupt()
            raise
        except Exception:
            if not no_save:
                meta = _run_metadata(proc, "error", start, strategy.points_done)
                writer.overwrite = True
                writer.write_metadata(meta=meta)
            if pbar:
                pbar.close()
            raise

        going["strategy"] = None
        if pbar:
            pbar.close()

        status = "stopped" if stopped_early else "completed"
        if not no_save:
            meta = _run_metadata(proc, status, start, strategy.points_done)
            writer.overwrite = True
            writer.write_metadata(meta=meta)
        _end(publisher, status)

        await _acall_hook(proc.after_experiment)

        if not no_save:
            self._save_limit_log(proc, data_dir)

        verb = "stopped" if stopped_early else "completed"
        if record:
            print(f"Recorded {', '.join(proc.readouts)} → {data_dir}")
        elif no_save:
            print(f"Experiment '{proc.name}' {verb}. No data saved.")
        else:
            print(f"Experiment '{proc.name}' {verb}. Data saved to: {data_dir}")
        return data_dir

    # ── Recording without a sweep ─────────────────────────────────────

    def record(self, bench, *readouts: str, values: dict | None = None, name: str = "record",
               tags=(), meta: dict | None = None) -> Path | None:
        """Save one reading of some readouts as a run of its own, without a sweep.

        Reads ``readouts`` now, and/or saves ``values`` you already have (``{readout: value}``,
        each shaped like the readout), into a numbered run folder under ``bench.data_root``,
        exactly like a run with no sweep axes: the readouts keep their units and trailing
        dimensions, and :func:`orchid.vault.open_run` reads it back. ``procedure.yaml`` says
        ``kind: record``; ``metadata.yaml`` holds the bench's metadata, ``controllers`` (the
        value and unit of every controller at this moment) and ``meta``.

        Parameters
        ----------
        bench : Bench
            The bench the readouts belong to.
        *readouts : str
            Readouts to read now.
        values : dict, optional
            ``{readout name: value}`` to save as given instead of reading.
        name : str
            Name of the record (``procedure.yaml``; the folder name without experiment ids).
        tags : list of str
            Tags, as for a procedure.
        meta : dict, optional
            Extra metadata written to ``metadata.yaml`` (after the bench's metadata and the
            controller snapshot, so its keys win).

        Returns
        -------
        Path or None
            The run folder (None if interrupted before it existed).

        Raises
        ------
        ValueError
            Nothing to record, an unknown readout, or a value whose shape does not match.
        """
        refuse_run()
        given = _checked_values(bench, values or {})
        names = list(dict.fromkeys([*readouts, *given]))
        if not names:
            raise ValueError("record needs at least one readout to read, or values to save")
        unknown = [n for n in names if n not in bench.readouts]
        if unknown:
            raise ValueError(f"unknown readout(s) {unknown}; the bench has {sorted(bench.readouts)}")
        with bench._control.sweep(name):                    # a control panel waits
            proc = Procedure(name=name, bench=bench, sweeps=[], readouts=names, tags=list(tags), metadata=dict(meta or {}))
            self._run_state = {"writer": None, "pbar": None, "data_dir": None, "proc": proc}
            try:
                return _run_coro(self._arecord(proc, given))
            except (KeyboardInterrupt, asyncio.CancelledError):
                return self._handle_interrupt()

    async def _arecord(self, proc: Procedure, given: dict) -> Path:
        publisher = _publisher(proc)
        try:
            return await self._arun(proc, publisher, False, given=given)
        except BaseException as exc:
            _end(publisher, _status_of(exc))
            raise

    def stop(self) -> None:
        """Stop a running sweep after the current measurement point completes.

        Safe to call from a separate thread or (in background-monitor mode)
        from the next notebook cell.  Data collected so far is saved in every
        write mode (in the buffered modes the row, plane or run in progress is
        written with NaN at the points not measured yet), as if the experiment
        had finished naturally, but with ``status: "stopped"`` in the metadata.

        Has no effect if no sweep is currently running.
        """
        self._sweep_stop.set()

    # ── Monitor mode ──────────────────────────────────────────────────

    def run_monitor(self, procedure: MonitorProcedure, *, background: bool = False,
                    print_summary: bool = False) -> Path | None:
        """Run time-series monitoring.

        Parameters
        ----------
        procedure : MonitorProcedure
            The monitoring procedure to run.
        background : bool
            If True, run in a background thread and return immediately.
            Use ``bench["Vgt"] = 0.5`` in the next cell to change parameters
            while monitoring. Call ``runner.stop_monitor()`` to stop.
        print_summary : bool
            If True, print the procedure summary table before running.
            Default is False.

        Returns
        -------
        Path or None
            Data directory path, or None if interrupted before any data
            directory was created. In background mode, always returns None
            immediately; the path is available via ``runner.stop_monitor()``
            after stopping.
        """
        refuse_run()
        if background:
            return self._run_monitor_background(procedure)

        self._monitor_stop.clear()
        self._run_state = {
            "writer": None, "pbar": None, "data_dir": None,
            "proc": procedure,
        }
        try:
            result = _run_coro(self.arun_monitor(procedure, print_summary=print_summary))
        except (KeyboardInterrupt, asyncio.CancelledError):
            result = self._handle_interrupt()

        return result

    def _run_monitor_background(self, procedure) -> None:
        """Start monitor in a background thread."""
        self._monitor_stop.clear()
        self._monitor_result = None

        def _target():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(
                    self.arun_monitor(procedure)
                )
                self._monitor_result = result
            except (KeyboardInterrupt, asyncio.CancelledError):
                pass
            finally:
                loop.close()

        self._monitor_thread = threading.Thread(target=_target, daemon=True)
        self._monitor_thread.start()
        print(f"Monitor '{procedure.name}' running in background. Use runner.stop_monitor() to stop.")

    @property
    def is_monitoring(self) -> bool:
        """True if a background monitor is currently running."""
        return self._monitor_thread is not None and self._monitor_thread.is_alive()

    def stop_monitor(self) -> Path | None:
        """Stop a background monitor and return the data directory.

        Returns
        -------
        Path or None
            Path to the saved data directory.
        """
        self._monitor_stop.set()
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=10)
            self._monitor_thread = None
        result = self._monitor_result
        if result:
            print(f"Monitor stopped. Data saved to: {result}")
        return result

    async def arun_monitor(self, proc: MonitorProcedure, *, print_summary: bool = False) -> Path:
        """Run time-series monitoring asynchronously."""
        refuse_run()
        publisher = _publisher(proc)
        try:
            return await self._arun_monitor(proc, publisher, print_summary)
        except BaseException as exc:
            _end(publisher, _status_of(exc))    # a run that fails anywhere still tells its viewers
            raise

    async def _arun_monitor(self, proc: MonitorProcedure, publisher, print_summary: bool) -> Path:
        if print_summary:
            proc.summary()

        proc._controllers_at_start = None
        self._validate_virtual_readouts(proc)
        self._reset_limit_logs(proc)

        data_dir = self._get_data_dir(proc)
        start = _run_start(proc.bench)

        writer = StreamingWriter(
            root=data_dir,
            readouts={rname: _readout_specs(proc.bench.readouts[rname]) for rname in proc.readouts},
            chunk_size=proc.chunk_size,
            overwrite=False,
            tags=proc.tags,
            meta=_start_metadata(proc, start),
        )

        (data_dir / "procedure.yaml").write_text(
            yaml.safe_dump({**proc.to_dict(), **_started_entries(proc.bench, start)}, sort_keys=False, allow_unicode=True)
        )

        _begin(publisher, proc, data_dir, self._monitor_stop.set)

        # Populate run state so interrupt handler can print the data path
        if hasattr(self, "_run_state"):
            self._run_state.update(data_dir=data_dir)

        ran: list[dict] = []                    # the actions, from the first hook to the last

        def _on_action(entry):
            ran.append(entry)
            if publisher is not None:
                publisher.notify_event(entry["time"], entry["param"], entry["value"], kind="action", set=entry["set"])

        with _action_log(proc.bench, _on_action):
            return await self._monitor(proc, writer, publisher, data_dir, start, ran)

    async def _monitor(self, proc, writer, publisher, data_dir, start, ran: list[dict]) -> Path:
        """The part of a monitor that measures, from its first hook to its last. ``ran`` collects the actions."""
        try:
            await _acall_hook(proc.before_experiment)
        except BaseException:
            _save_events(data_dir, ran, time.time())
            raise
        async with proc.bench._control.sample():            # a control panel waits until they are read
            await _save_controllers(proc, data_dir)

        start_time = time.time()
        sample_idx = 0

        # Register event callback — fires on every bench["param"] = value
        def _on_event(entry):
            if publisher is not None:
                publisher.notify_event(entry["time"], entry["param"], entry["value"])

        proc.bench._start_event_log(on_event=_on_event)

        interrupted = False
        stopped = False
        failure: BaseException | None = None
        try:
            while True:
                # Check stop signal from stop_monitor() (or a viewer's Stop button)
                if self._monitor_stop.is_set():
                    stopped = True
                    break

                # Check duration
                if proc.duration is not None:
                    elapsed = time.time() - start_time
                    if elapsed >= proc.duration:
                        break

                # Read physical readouts first, then compute virtuals.
                # Errors are caught per-readout so a single instrument hiccup
                # doesn't abort a long-running monitor session.
                data = {}
                phys_names = [r for r in proc.readouts
                              if not isinstance(proc.bench.readouts[r], VirtualReadout)]
                virt_names = [r for r in proc.readouts
                              if isinstance(proc.bench.readouts[r], VirtualReadout)]

                async with proc.bench._control.sample():    # a control panel waits until the sample is measured
                    for rname in phys_names:
                        readout = proc.bench.readouts[rname]
                        try:
                            data[rname] = await readout.aread()
                        except Exception as e:
                            print(f"  Warning: read error for '{rname}' at sample {sample_idx}: {e}")
                            data[rname] = _nan_for_readout(readout)

                    for rname in virt_names:
                        vrd = proc.bench.readouts[rname]
                        try:
                            if vrd.setup is not None:
                                await _acall_hook(vrd.setup)
                                source_data = {}
                                for src in vrd.sources:
                                    try:
                                        source_data[src] = await proc.bench.readouts[src].aread()
                                    except Exception as e:
                                        print(f"  Warning: re-read error for '{src}' (setup of '{rname}'): {e}")
                                        source_data[src] = _nan_for_readout(proc.bench.readouts[src])
                                data[rname] = await vrd.acompute(source_data)
                            else:
                                data[rname] = await vrd.acompute(data)
                        except Exception as e:
                            print(f"  Warning: compute error for virtual '{rname}' at sample {sample_idx}: {e}")
                            data[rname] = _nan_for_readout(vrd)

                timestamp = time.time()
                writer.append(data, timestamp=timestamp)

                if publisher is not None:
                    publisher.update_monitor(sample_idx, data, timestamp)

                if proc.after_point is not None:
                    await _acall_hook(proc.after_point, sample_idx, data)

                # Check stop condition
                if proc.stop_condition is not None and proc.stop_condition(data):
                    break

                sample_idx += 1

                # if sample_idx % 100 == 0:
                #     print(f"  Monitor: {sample_idx} samples collected")

                await asyncio.sleep(proc.interval)

        except KeyboardInterrupt:
            interrupted = True
        except (Exception, asyncio.CancelledError) as exc:
            failure = exc      # a hook failed, or the run was cancelled: save the samples, then re-raise
        finally:
            event_log = proc.bench._stop_event_log()

        if failure is None:
            status = "interrupted" if interrupted else ("stopped" if stopped else "completed")
        else:
            status = "interrupted" if isinstance(failure, asyncio.CancelledError) else "error"
        meta = _run_metadata(proc, status, start)
        writer.close(meta=meta, status=status)   # zarro sets status itself (default "completed"), after meta

        _save_events(data_dir, [*event_log, *ran], start_time)
        _end(publisher, status)

        if failure is not None:
            raise failure

        so_far = len(ran)
        try:
            await _acall_hook(proc.after_experiment)
        finally:
            if len(ran) > so_far:
                _save_events(data_dir, [*event_log, *ran], start_time)

        self._save_limit_log(proc, data_dir)

        if interrupted or stopped:
            print(f"\nMonitor '{proc.name}' stopped by user after {sample_idx} samples. Data saved to: {data_dir}")
        else:
            print(f"Monitor '{proc.name}' completed. Data saved to: {data_dir}")
        return data_dir
