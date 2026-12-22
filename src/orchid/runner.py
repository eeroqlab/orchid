"""Experiment runner — executes procedures and saves data via zarro."""

from __future__ import annotations

import abc
import asyncio
import inspect
import threading
import time
import warnings
from datetime import datetime
from pathlib import Path

import numpy as np
import yaml

from .controller import DataKind, VirtualReadout
from .procedure import ErrorPolicy, MonitorProcedure, MultiSweep, Procedure, WriteMode
from .vault import VAULT_LAYOUT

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
        scan="snake" if proc.snake else "raster",   # recorded in the manifest, so readers without orchid know it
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


class _Fanout:
    """The plotter interface forwarded to several plotters at once.

    Used when a bench has a live-endpoint publisher: the user's plotter (if any) and the publisher
    both follow the run. Members need only implement the methods they care about.
    """

    _prepared = False   # the runner's "already set up" flag; each member keeps its own

    def __init__(self, members):
        self.members = list(members)

    def _each(self, name, *args, **kwargs):
        for member in self.members:
            method = getattr(member, name, None)
            if method is not None:
                method(*args, **kwargs)

    def setup(self, proc):
        for member in self.members:
            if not getattr(member, "_prepared", False):
                member.setup(proc)
            member._prepared = False      # consume the flag, as for a single plotter

    def _mark_start(self): self._each("_mark_start")
    def set_run_info(self, data_dir, experiment_id=None): self._each("set_run_info", data_dir)
    def set_stop_callback(self, fn): self._each("set_stop_callback", fn)
    def begin(self): self._each("begin")
    def end(self, status): self._each("end", status)
    def update_point(self, *args): self._each("update_point", *args)
    def update_sweep(self, *args): self._each("update_sweep", *args)
    def update_plane(self, *args): self._each("update_plane", *args)
    def update_monitor(self, *args): self._each("update_monitor", *args)
    def notify_event(self, *args): self._each("notify_event", *args)
    def finalize(self): self._each("finalize")
    def save(self, data_dir): self._each("save", data_dir)
    def stop(self, _silent=False): self._each("stop", _silent=_silent)


_hint_shown = False


def _plotters(plotter, proc):
    """The plotter(s) to drive for this run: the user's plotter, plus the bench's publisher if it has one."""
    global _hint_shown
    publisher = getattr(proc.bench, "_publisher", None)
    if publisher is None:
        if not _hint_shown:
            _hint_shown = True
            print("orchid: to follow runs in the live viewer, call bench.serve() and start `orchid-viewer`.")
        return plotter
    return _Fanout([publisher] if plotter is None else [plotter, publisher])


def _begin(plotter) -> None:
    """Tell the plotter that the run is about to start (only plotters that care have ``begin``)."""
    begin = getattr(plotter, "begin", None)
    if begin is not None:
        begin()


def _end(plotter, status: str) -> None:
    """Tell the plotter how the run ended; harmless if it already knows."""
    end = getattr(plotter, "end", None)
    if end is not None:
        end(status)


def _status_of(exc: BaseException) -> str:
    return "interrupted" if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)) else "error"


class WriteStrategy(abc.ABC):
    """Base class for sweep execution strategies.

    Holds shared state and helpers used by all write modes.
    """

    def __init__(self, proc: Procedure, writer: ZarrWriter, pbar, plotter=None,
                 stop_event: threading.Event | None = None):
        self.proc = proc
        self.writer = writer
        self.pbar = pbar
        self.plotter = plotter
        self._stop_event = stop_event
        # Track the last-set index and reversal flag per axis so that
        # _sweep_current_values() can read values from arrays instead of
        # querying instruments (which may be slow GPIB/USB round-trips).
        self._current_indices: dict[int, int] = {}
        self._current_reversed_map: dict[int, bool] = {}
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
        if self.proc.snake and axis > 0 and len(index) > 0 and index[-1] % 2 == 1:
            values = values[::-1]
        return values

    def _is_reversed(self, axis: int, index: tuple) -> bool:
        """True if snake scan reversal applies at this axis/index."""
        return self.proc.snake and axis > 0 and len(index) > 0 and index[-1] % 2 == 1

    def _pos(self, index: tuple) -> tuple:
        """Turn loop counters into the position of each point along its axes.

        The loop counter ``i`` counts steps in the order they are visited. On a
        reversed snake row step ``i`` is the point at position ``n - 1 - i``, so
        that is where its data belongs. Everything that stores data or hands an
        index to the plotter uses these positions, which keeps the vault and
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
        if isinstance(sweep, MultiSweep):
            for ctrl, vals in zip(sweep.controllers, sweep.all_values):
                actual = vals[::-1] if reversed_ else vals
                ctrl._sweep_index = full_index
                await ctrl.aset(actual[i])
        else:
            vals = sweep.values[::-1] if reversed_ else sweep.values
            sweep.controller._sweep_index = full_index
            await sweep.controller.aset(vals[i])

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

    def _notify_plotter_point(self, index, data):
        """Notify the plotter after a single measurement point."""
        if self.plotter is None:
            return
        self.plotter.update_point(index, data, self._sweep_current_values())

    def _notify_plotter_sweep(self, outer_index, buffers, inner_sweep):
        """Notify the plotter after a full inner sweep completes."""
        if self.plotter is None:
            return
        sweep_values = self._sweep_current_values()
        if isinstance(inner_sweep, MultiSweep):
            for ctrl, vals in zip(inner_sweep.controllers, inner_sweep.all_values):
                sweep_values[ctrl.name] = vals
        else:
            sweep_values[inner_sweep.controller.name] = inner_sweep.values
        self.plotter.update_sweep(outer_index, buffers, sweep_values)

    def _notify_plotter_plane(self, outer_index, buffers):
        """Notify the plotter after a full 2D plane completes."""
        if self.plotter is None:
            return
        self.plotter.update_plane(outer_index, buffers, self._sweep_current_values())

    async def _outer_loop(self, axis, index, on_leaf):
        """Generic recursive loop through outer sweep axes.

        Calls ``on_leaf(index)`` when reaching ``leaf_axis``.
        """
        sweep = self.proc.sweeps[axis]
        n = len(self._maybe_snake(sweep, axis, index))
        reversed_ = self._is_reversed(axis, index)

        await _acall_hook(self.proc.before_sweep, axis)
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
            self._notify_plotter_point(pos, data)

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

        await _acall_hook(self.proc.before_sweep, inner_axis)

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

                self._notify_plotter_point(pos, point_data)

                await _acall_hook(self.proc.after_point, full_index)
                self._point_done()
                self._check_stop()
        except BaseException:
            if measured:  # Stop, an error or Ctrl+C: keep the points measured in this row
                self._save_partial(self.writer.write_trace, self._pos(outer_index), buffers)
            raise

        outer_pos = self._pos(outer_index)
        self.writer.write_trace(outer_pos, buffers)
        self._notify_plotter_sweep(outer_pos, buffers, sweep)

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

        await _acall_hook(self.proc.before_sweep, axis_row)

        n_rows = len(self._maybe_snake(sweep_row, axis_row, outer_index))
        reversed_row = self._is_reversed(axis_row, outer_index)

        try:
            for i in range(n_rows):
                await self._aset_sweep_point(axis_row, sweep_row, i, reversed_row)

                await _acall_hook(self.proc.before_sweep, axis_col)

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

                    self._notify_plotter_point(pos, point_data)

                    await _acall_hook(self.proc.after_point, full_index)
                    self._point_done()
                    self._check_stop()

                # Notify plotter after each completed row
                row_pos = self._pos(outer_index + (i,))
                row_data = {rname: buffers[rname][row_pos[-1], :] for rname in self.proc.readouts}
                self._notify_plotter_sweep(row_pos, row_data, sweep_col)

                await _acall_hook(self.proc.after_sweep, axis_col)
        except BaseException:
            if measured:  # Stop, an error or Ctrl+C: keep the points measured in this plane
                self._save_partial(self.writer.write_image, self._pos(outer_index), buffers)
            raise

        outer_pos = self._pos(outer_index)
        self.writer.write_image(outer_pos, buffers)
        self._notify_plotter_plane(outer_pos, buffers)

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

            self._notify_plotter_point(pos, point_data)

            await _acall_hook(self.proc.after_point, index)
            self._point_done()
            self._check_stop()
            return

        sweep = self.proc.sweeps[axis]
        n = len(self._maybe_snake(sweep, axis, index))
        reversed_ = self._is_reversed(axis, index)

        await _acall_hook(self.proc.before_sweep, axis)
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
    fridge given only in the metadata is kept."""
    meta = {**proc.bench.metadata, **proc.metadata}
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


def _controller_snapshot(bench) -> dict:
    """``{controller: {"value", "unit"}}`` for every controller of the bench, read now.

    A controller that cannot be read (set-only, an instrument error) or a virtual one that was never set gets
    ``value: None``; reading never stops the record.
    """
    snapshot = {}
    for name, ctrl in bench.controllers.items():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                value = _plain(ctrl.get())
        except Exception:
            value = None
        snapshot[name] = {"value": value, "unit": getattr(ctrl, "unit", None)}
    return snapshot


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
        self._monitor_plotter = None

    def _get_data_dir(self, proc: Procedure | MonitorProcedure) -> Path:
        """Determine the output directory for this run."""
        root = Path(proc.bench.data_root)
        if self.use_experiment_id:
            eid = ExperimentID(root)
            return eid.next_dir()
        return root / proc.name

    def run(self, procedure: Procedure, plotter=None,
            print_summary: bool = False,
            save_plot: bool = True) -> Path | None:
        """Run a sweep experiment synchronously.

        Works both from scripts (no event loop) and from Jupyter
        notebooks (event loop already running). Handles Ctrl+C
        cleanly — saves collected data and prints a short message
        instead of a long traceback.

        Parameters
        ----------
        procedure : Procedure
            The experiment procedure to run.
        plotter : LivePlotter, optional
            Live plotter for real-time visualization.
        print_summary : bool
            If True, print the procedure summary table before running.
            Default is False.
        save_plot : bool
            If True (default), call ``plotter.save()`` at the end of the run
            so the figure can be reloaded with ``DashPlotter.load()``.
            Set to False to skip saving the figure (e.g. during quick tests).

        Returns
        -------
        Path or None
            Data directory path, or None if interrupted before any data
            directory was created.
        """
        # Store references so the interrupt handler can do cleanup
        # even when asyncio.run() kills arun() before it can clean up.
        self._run_state = {
            "writer": None, "pbar": None, "data_dir": None,
            "proc": procedure, "plotter": plotter,
        }
        try:
            result = _run_coro(self.arun(procedure, plotter=plotter,
                                         print_summary=print_summary,
                                         save_plot=save_plot))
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
        if s["plotter"]:
            try:
                s["plotter"].stop(_silent=True)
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

    async def arun(self, proc: Procedure, plotter=None,
                   print_summary: bool = False,
                   save_plot: bool = True) -> Path:
        """Run a sweep experiment asynchronously."""
        plotter = _plotters(plotter, proc)
        try:
            return await self._arun(proc, plotter, print_summary, save_plot)
        except BaseException as exc:
            _end(plotter, _status_of(exc))    # a run that fails anywhere still tells its viewers
            raise

    async def _arun(self, proc: Procedure, plotter, print_summary: bool, save_plot: bool,
                    given: dict | None = None) -> Path:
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

        if plotter is not None:
            if not getattr(plotter, '_prepared', False):
                plotter.setup(proc)
            plotter._prepared = False          # consume the flag
            if hasattr(plotter, '_mark_start'):
                plotter._mark_start()          # reset timer to actual experiment start
            plotter.set_run_info(data_dir)
            if hasattr(plotter, 'set_stop_callback'):
                plotter.set_stop_callback(self.stop)
        _begin(plotter)

        total_points = 1
        for s in proc.sweeps:
            total_points *= s.length

        pbar = None
        if tqdm is not None:
            pbar = tqdm(total=total_points, desc=proc.name, unit="pt")

        # Populate run state for interrupt cleanup in run()
        if hasattr(self, "_run_state"):
            self._run_state.update(writer=writer, pbar=pbar, data_dir=data_dir, start=None if no_save else start)

        await _acall_hook(proc.before_experiment)

        strategy_cls = _STRATEGY_MAP.get(proc.write_mode, PointwiseStrategy)
        strategy = strategy_cls(proc, writer, pbar, plotter,
                                stop_event=self._sweep_stop)
        strategy.given = given or {}
        if hasattr(self, "_run_state"):
            self._run_state["strategy"] = strategy

        stopped_early = False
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

        if pbar:
            pbar.close()

        status = "stopped" if stopped_early else "completed"
        if not no_save:
            meta = _run_metadata(proc, status, start, strategy.points_done)
            writer.overwrite = True
            writer.write_metadata(meta=meta)
        _end(plotter, status)

        await _acall_hook(proc.after_experiment)

        if not no_save:
            self._save_limit_log(proc, data_dir)

        if plotter is not None:
            plotter.finalize()
            if not no_save and save_plot and hasattr(plotter, 'save'):
                plotter.save(data_dir)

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
               tags=(), meta: dict | None = None, plotter=None) -> Path | None:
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
        plotter : optional
            A plotter to show the record on; a serving bench shows it in the live viewer anyway.

        Returns
        -------
        Path or None
            The run folder (None if interrupted before it existed).

        Raises
        ------
        ValueError
            Nothing to record, an unknown readout, or a value whose shape does not match.
        """
        given = _checked_values(bench, values or {})
        names = list(dict.fromkeys([*readouts, *given]))
        if not names:
            raise ValueError("record needs at least one readout to read, or values to save")
        unknown = [n for n in names if n not in bench.readouts]
        if unknown:
            raise ValueError(f"unknown readout(s) {unknown}; the bench has {sorted(bench.readouts)}")
        metadata = {"controllers": _controller_snapshot(bench), **(meta or {})}
        proc = Procedure(name=name, bench=bench, sweeps=[], readouts=names, tags=list(tags), metadata=metadata)
        self._run_state = {"writer": None, "pbar": None, "data_dir": None, "proc": proc, "plotter": plotter}
        try:
            return _run_coro(self._arecord(proc, plotter, given))
        except (KeyboardInterrupt, asyncio.CancelledError):
            return self._handle_interrupt()

    async def _arecord(self, proc: Procedure, plotter, given: dict) -> Path:
        plotter = _plotters(plotter, proc)
        try:
            return await self._arun(proc, plotter, False, True, given=given)
        except BaseException as exc:
            _end(plotter, _status_of(exc))
            raise

    def stop(self) -> None:
        """Stop a running sweep after the current measurement point completes.

        Safe to call from a separate thread or (in background-monitor mode)
        from the next notebook cell.  Data collected so far is saved in every
        write mode (in the buffered modes the row, plane or run in progress is
        written with NaN at the points not measured yet) and the plotter is
        finalized — identical to the experiment finishing naturally, but with
        ``status: "stopped"`` in the metadata.

        Has no effect if no sweep is currently running.
        """
        self._sweep_stop.set()

    # ── Monitor mode ──────────────────────────────────────────────────

    def run_monitor(self, procedure: MonitorProcedure, plotter=None,
                     background: bool = False,
                     print_summary: bool = False,
                     save_plot: bool = True) -> Path | None:
        """Run time-series monitoring.

        Parameters
        ----------
        procedure : MonitorProcedure
            The monitoring procedure to run.
        plotter : LivePlotter, optional
            Live plotter for real-time visualization.
        background : bool
            If True, run in a background thread and return immediately.
            Use ``bench["Vgt"] = 0.5`` in the next cell to change parameters
            while monitoring. Call ``runner.stop_monitor()`` to stop.
        print_summary : bool
            If True, print the procedure summary table before running.
            Default is False.
        save_plot : bool
            If True (default), call ``plotter.save()`` at the end of the run
            so the figure can be reloaded with ``DashPlotter.load()``.
            Set to False to skip saving the figure.

        Returns
        -------
        Path or None
            Data directory path, or None if interrupted before any data
            directory was created. In background mode, always returns None
            immediately; the path is available via ``runner.stop_monitor()``
            after stopping.
        """
        if background:
            return self._run_monitor_background(procedure, plotter)

        self._monitor_stop.clear()
        self._run_state = {
            "writer": None, "pbar": None, "data_dir": None,
            "proc": procedure, "plotter": plotter,
        }
        try:
            result = _run_coro(self.arun_monitor(procedure, plotter=plotter,
                                                  print_summary=print_summary,
                                                  save_plot=save_plot))
        except (KeyboardInterrupt, asyncio.CancelledError):
            result = self._handle_interrupt()

        return result

    def _run_monitor_background(self, procedure, plotter) -> None:
        """Start monitor in a background thread."""
        self._monitor_stop.clear()
        self._monitor_result = None
        self._monitor_plotter = plotter

        def _target():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(
                    self.arun_monitor(procedure, plotter=plotter)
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
        if self._monitor_plotter is not None:
            self._monitor_plotter.finalize()
            self._monitor_plotter = None
        result = self._monitor_result
        if result:
            print(f"Monitor stopped. Data saved to: {result}")
        return result

    async def arun_monitor(self, proc: MonitorProcedure, plotter=None,
                           print_summary: bool = False,
                           save_plot: bool = True) -> Path:
        """Run time-series monitoring asynchronously."""
        plotter = _plotters(plotter, proc)
        try:
            return await self._arun_monitor(proc, plotter, print_summary, save_plot)
        except BaseException as exc:
            _end(plotter, _status_of(exc))    # a run that fails anywhere still tells its viewers
            raise

    async def _arun_monitor(self, proc: MonitorProcedure, plotter, print_summary: bool, save_plot: bool) -> Path:
        if print_summary:
            proc.summary()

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

        if plotter is not None:
            if not getattr(plotter, '_prepared', False):
                plotter.setup(proc)
            plotter._prepared = False          # consume the flag
            if hasattr(plotter, '_mark_start'):
                plotter._mark_start()          # reset timer to actual experiment start
            plotter.set_run_info(data_dir)
            # Wire the Stop button in the browser to halt the monitor loop
            if hasattr(plotter, 'set_stop_callback'):
                plotter.set_stop_callback(lambda: self._monitor_stop.set())
        _begin(plotter)

        # Populate run state so interrupt handler can print the data path
        if hasattr(self, "_run_state"):
            self._run_state.update(data_dir=data_dir)

        await _acall_hook(proc.before_experiment)

        start_time = time.time()
        sample_idx = 0

        # Register event callback — fires on every bench["param"] = value
        def _on_event(entry):
            if plotter is not None:
                plotter.notify_event(entry["time"], entry["param"], entry["value"])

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

                if plotter is not None:
                    plotter.update_monitor(sample_idx, data, timestamp)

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

        # Write events.yaml if any parameter changes were recorded
        if event_log:
            for entry in event_log:
                entry["elapsed"] = round(entry["time"] - start_time, 3)
            (data_dir / "events.yaml").write_text(
                yaml.safe_dump(event_log, sort_keys=True, allow_unicode=True)
            )

        _end(plotter, status)

        if failure is not None:
            raise failure

        await _acall_hook(proc.after_experiment)

        self._save_limit_log(proc, data_dir)

        if plotter is not None:
            plotter.finalize()
            if save_plot and hasattr(plotter, 'save'):
                plotter.save(data_dir)

        if interrupted or stopped:
            print(f"\nMonitor '{proc.name}' stopped by user after {sample_idx} samples. Data saved to: {data_dir}")
        else:
            print(f"Monitor '{proc.name}' completed. Data saved to: {data_dir}")
        return data_dir
