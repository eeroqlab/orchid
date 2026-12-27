"""The state of one live run, on both ends of the endpoint.

``LiveRun`` holds a run's schema and its data so far: NaN-preallocated arrays for a sweep
(plus a mask of the points written), growing arrays for a monitor. The experiment side fills it
(:meth:`set_point`, :meth:`set_block`, :meth:`append`) and produces messages for any number of
viewers (:meth:`updates_since`, :meth:`snapshot_for`, :meth:`replay_messages`,
:meth:`finish_messages`). The viewer side rebuilds an identical copy from those messages
(:meth:`from_started`, :meth:`apply`).

Indices are the stored positions the runner uses, so they line up with the axis coordinates
whatever the scan order (see ``ExperimentRunner``). Everything is guarded by ``run.lock``;
hold it while reading arrays that another thread may be filling.
"""

from __future__ import annotations

import threading
import time as _time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .protocol import (
    RUN_KINDS, STATUSES, Message, ProtocolError, axis_key, data_key, trailing_key,
)

__all__ = ["AxisInfo", "Cursor", "LiveRun", "ReadoutInfo", "StateError", "TrailingDim"]

READOUT_KINDS = ("scalar", "trace", "image")


class StateError(ValueError):
    """A write or a message does not fit the run (wrong index, shape, run, or state)."""


@dataclass(frozen=True, eq=False)
class TrailingDim:
    """One trailing axis of a readout as it travels to a viewer: numeric ``values`` (array), labels (list of str)
    or None; ``unit`` for an axis, ``data_units`` (one per label) for layers. Mirrors ``zarro.TrailingDim``."""

    name: str
    unit: str | None = None
    data_units: list | None = None
    values: Any = None

    def __post_init__(self):
        values = self.values
        if values is None:
            return
        if isinstance(values, (list, tuple)) and all(isinstance(v, str) for v in values):
            object.__setattr__(self, "values", [str(v) for v in values])
        else:
            object.__setattr__(self, "values", np.asarray(values, dtype=np.float64))


@dataclass(frozen=True, eq=False)
class AxisInfo:
    """One control variable: its dimension in the grid and its coordinates."""

    name: str
    dim: int
    unit: str | None
    values: np.ndarray

    def __post_init__(self):
        object.__setattr__(self, "values", np.asarray(self.values, dtype=np.float64))

    @property
    def length(self) -> int:
        return int(self.values.shape[0])


@dataclass(frozen=True)
class ReadoutInfo:
    """One readout. ``shape`` is the trailing shape: ``()`` for a scalar."""

    name: str
    kind: str
    shape: tuple[int, ...] = ()
    unit: Any = None
    trailing_dims: tuple[TrailingDim, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "shape", tuple(int(n) for n in self.shape))
        object.__setattr__(self, "trailing_dims", tuple(self.trailing_dims))


@dataclass(frozen=True)
class Cursor:
    """What one consumer has already been sent: per-consumer, so several viewers can differ."""

    stamp: int = 0
    samples: int = 0
    events: int = 0
    seq: int = 0


def _checked_name(name: str) -> str:
    try:
        data_key(name)
    except ProtocolError as exc:
        raise StateError(str(exc)) from None
    return name


class LiveRun:
    """One run's schema and data so far. See the module docstring."""

    def __init__(
        self, *, run_id: str, kind: str, name: str, axes=(), readouts=(), tags=(), data_dir=None,
        started=None, estimated_duration=None, write_mode=None, snake=False, controllers_in_use=(),
        dtype=np.float32, capacity: int = 256,
    ):
        if kind not in RUN_KINDS:
            raise StateError(f"unknown run kind {kind!r}; expected one of {list(RUN_KINDS)}")
        self.run_id, self.kind, self.name = run_id, kind, name
        self.tags = list(tags)
        self.data_dir, self.started, self.estimated_duration = data_dir, started, estimated_duration
        self.write_mode, self.snake = write_mode, bool(snake)
        self.controllers_in_use = list(controllers_in_use)
        self.dtype = np.dtype(dtype)

        self.axes: dict[str, AxisInfo] = {}
        self.readouts: dict[str, ReadoutInfo] = {}
        for axis in axes:
            if axis.name in self.axes:
                raise StateError(f"duplicate axis name {axis.name!r}")
            try:
                axis_key(axis.name)
            except ProtocolError as exc:
                raise StateError(str(exc)) from None
            self.axes[axis.name] = axis
        for readout in readouts:
            if readout.name in self.readouts:
                raise StateError(f"duplicate readout name {readout.name!r}")
            if readout.kind not in READOUT_KINDS:
                raise StateError(f"readout {readout.name!r}: unknown kind {readout.kind!r}")
            self.readouts[_checked_name(readout.name)] = readout

        self.lock = threading.RLock()
        self.version = 0
        self.status: str | None = None
        self.finished: float | None = None
        self.events: list[dict] = []
        self.out_of_sync = False
        self.last_index: tuple[int, ...] | None = None
        self.done = 0
        self._last_seq = 0

        if kind == "monitor":
            if self.axes:
                raise StateError("a monitor run has no axes")
            self.shape: tuple[int, ...] = ()
            self.total = None
            self._n = 0
            self._time = np.empty(max(int(capacity), 1), dtype=np.float64)
            self._buffers = {n: np.empty((self._time.size,) + r.shape, self.dtype) for n, r in self.readouts.items()}
        else:
            self.shape = self._grid_shape()
            self.total = int(np.prod(self.shape))
            self._arrays = {n: np.full(self.shape + r.shape, np.nan, self.dtype) for n, r in self.readouts.items()}
            self.written = np.zeros(self.shape, dtype=bool)
            self._stamp = np.zeros(self.shape, dtype=np.int64)
            self._counter = 0

    def _grid_shape(self) -> tuple[int, ...]:
        """The grid's shape; ``()`` for a sweep without axes (a single point, as ``runner.record`` makes)."""
        lengths: dict[int, int] = {}
        for axis in self.axes.values():
            if lengths.setdefault(axis.dim, axis.length) != axis.length:
                raise StateError(f"axes on dimension {axis.dim} have different lengths")
        if sorted(lengths) != list(range(len(lengths))):
            raise StateError(f"axis dimensions must be 0..{len(lengths) - 1}, got {sorted(lengths)}")
        return tuple(lengths[d] for d in sorted(lengths))

    # ── reading ───────────────────────────────────────────────────────

    @property
    def state(self) -> str:
        return "running" if self.status is None else "finished"

    @property
    def time(self) -> np.ndarray:
        """Timestamps of a monitor run (a view: hold ``lock`` if the run is still going)."""
        if self.kind != "monitor":
            raise StateError("only monitor runs have a time axis")
        return self._time[: self._n]

    def data(self, name: str) -> np.ndarray:
        """A readout's values: the whole grid (NaN where unwritten) or the samples so far (a view)."""
        if name not in self.readouts:
            raise StateError(f"unknown readout {name!r}")
        if self.kind == "monitor":
            return self._buffers[name][: self._n]
        return self._arrays[name]

    def recent(self, name: str, n: int) -> np.ndarray:
        """The last ``n`` values of a scalar readout in the order they were measured (a sweep's snake rows and pins
        do not matter): what a sparkline draws. Fewer before ``n`` points exist."""
        with self.lock:
            if self.kind == "monitor":
                return np.array(self._buffers[name][max(self._n - n, 0):self._n], dtype=np.float64).reshape(-1)
            stamps = self._stamp.reshape(-1)
            written = np.flatnonzero(stamps)
            if written.size > n:
                written = written[np.argpartition(stamps[written], -n)[-n:]]
            order = written[np.argsort(stamps[written])]
            return np.asarray(self._arrays[name].reshape(stamps.size, -1)[order, 0], dtype=np.float64)

    def last_write(self, region=Ellipsis) -> int:
        """When ``region`` of a sweep's grid was last written (a write counter, 0 if never); a monitor's sample
        count. Lets a viewer tell whether the part of the run a plot shows has changed."""
        with self.lock:
            if self.kind == "monitor":
                return self._n
            stamps = self._stamp[region]
            return int(np.max(stamps)) if np.size(stamps) else 0

    @property
    def nbytes(self) -> int:
        """Memory the run's arrays take (coordinates included)."""
        with self.lock:
            if self.kind == "monitor":
                arrays = [self._time, *self._buffers.values()]
            else:
                arrays = [*self._arrays.values(), self.written, self._stamp]
            coords = [np.asarray(a.values) for a in self.axes.values()]
            return int(sum(a.nbytes for a in arrays + coords))

    def __repr__(self) -> str:
        shape = "x".join(map(str, self.shape)) or "growing"
        return f"LiveRun({self.run_id!r}, {self.kind}, {self.name!r}, {shape}, {self.state}, done={self.done})"

    # ── writing (experiment side) ─────────────────────────────────────

    def _require(self, kind: str) -> None:
        if self.status is not None:
            raise StateError("the run is finished")
        if self.kind != kind:
            raise StateError(f"this is a {self.kind} run, but the operation needs a {kind} run")

    def _checked_values(self, data, lead: tuple[int, ...]) -> dict[str, np.ndarray]:
        checked = {}
        for name, value in data.items():
            if name not in self.readouts:
                raise StateError(f"unknown readout {name!r}")
            array = np.asarray(value, dtype=self.dtype)
            expected = lead + self.readouts[name].shape
            if array.shape != expected:
                raise StateError(f"readout {name!r}: shape {array.shape} does not match {expected}")
            checked[name] = array
        return checked

    def _checked_position(self, position, *, whole: bool) -> tuple[int, ...]:
        position = tuple(int(i) for i in position)
        ndim = len(self.shape)
        if whole and len(position) != ndim:
            raise StateError(f"index must have {ndim} entries, got {len(position)}")
        if not whole and len(position) >= ndim:
            raise StateError(f"prefix must have fewer than {ndim} entries, got {len(position)}")
        if any(not 0 <= i < n for i, n in zip(position, self.shape)):
            raise StateError(f"index {position} is out of range for the grid {self.shape}")
        return position

    def set_point(self, index, data) -> None:
        """Store one point's values (a subset of the readouts is fine)."""
        with self.lock:
            self._require("sweep")
            index = self._checked_position(index, whole=True)
            values = self._checked_values(data, ())
            for name, array in values.items():
                self._arrays[name][index] = array
            self._mark(index, 1 - int(self.written[index]), index)

    def set_block(self, prefix, data) -> None:
        """Store a block: every point below ``prefix`` (a row of a 2D scan, a plane of a 3D scan)."""
        with self.lock:
            self._require("sweep")
            prefix = self._checked_position(prefix, whole=False)
            values = self._checked_values(data, self.shape[len(prefix):])
            for name, array in values.items():
                self._arrays[name][prefix] = array
            last = prefix + tuple(n - 1 for n in self.shape[len(prefix):])
            self._mark(prefix, int(np.count_nonzero(~self.written[prefix])), last)

    def _mark(self, region, newly: int, last: tuple[int, ...]) -> None:
        self._counter += 1
        self.written[region] = True
        self._stamp[region] = self._counter
        self.done += newly
        self.last_index = last
        self.version += 1

    def append(self, timestamp: float, data) -> None:
        """Add one sample to a monitor run (every readout is required)."""
        self.append_many(np.array([timestamp], np.float64), {n: np.asarray(v)[None] for n, v in data.items()})

    def append_many(self, times, data) -> None:
        with self.lock:
            self._require("monitor")
            self._append(times, data)

    def _append(self, times, data) -> None:
        times = np.asarray(times, dtype=np.float64)
        if times.ndim != 1:
            raise StateError(f"times: shape {times.shape} is not 1-D")
        missing = [n for n in self.readouts if n not in data]
        if missing:
            raise StateError(f"sample is missing readout {missing[0]!r}")
        values = self._checked_values(data, (len(times),))
        end = self._n + len(times)
        if end > self._time.size:
            self._grow(end)
        self._time[self._n:end] = times
        for name, array in values.items():
            self._buffers[name][self._n:end] = array
        self._n = end
        self.done = end
        self.last_index = (end - 1,) if end else None
        self.version += 1

    def _grow(self, needed: int) -> None:
        capacity = max(needed, 2 * self._time.size)
        grown = np.empty(capacity, np.float64)
        grown[: self._n] = self._time[: self._n]
        self._time = grown
        for name, old in self._buffers.items():
            new = np.empty((capacity,) + old.shape[1:], self.dtype)
            new[: self._n] = old[: self._n]
            self._buffers[name] = new

    def add_event(self, timestamp: float, param: str, value, unit: str | None = None, kind: str | None = None,
                  set: list | None = None) -> None:
        """Record a controller change (shown as a marker on monitor plots). ``unit`` is the controller's unit, if it has one.
        For an action that ran, ``kind`` is ``"action"``, ``param`` its name, ``value`` ``"done"`` or ``"failed"`` and
        ``set`` the ``[controller, value]`` pairs it set (viewers get the last 50)."""
        event = {"time": float(timestamp), "param": str(param), "value": value}
        if isinstance(unit, str) and unit:
            event["unit"] = unit
        if kind == "action":
            event.update(kind=kind, set=[list(pair) for pair in (set or [])[-50:]])
        with self.lock:
            self.events.append(event)
            self.version += 1

    def finish(self, status: str, finished: float | None = None) -> None:
        with self.lock:
            if self.status is not None:
                raise StateError("the run is already finished")
            if status not in STATUSES:
                raise StateError(f"unknown status {status!r}; expected one of {list(STATUSES)}")
            self.status = status
            self.finished = _time.time() if finished is None else float(finished)
            self.version += 1

    # ── messages the experiment side sends ────────────────────────────

    def new_cursor(self) -> Cursor:
        return Cursor()

    def to_started_message(self) -> Message:
        """The ``run_started`` message: the schema, with coordinates as arrays."""
        arrays = {axis_key(a.name): a.values for a in self.axes.values()}
        readouts = []
        for r in self.readouts.values():
            dims = []
            for d in r.trailing_dims:
                entry = {"name": d.name, "unit": d.unit}
                if d.data_units is not None:
                    entry["data_units"] = list(d.data_units)
                if isinstance(d.values, list):
                    entry["values"] = d.values
                elif d.values is not None:
                    arrays[trailing_key(r.name, d.name)] = d.values
                dims.append(entry)
            readouts.append({
                "name": r.name, "kind": r.kind, "shape": list(r.shape), "unit": r.unit, "trailing_dims": dims,
            })
        fields = dict(
            run_id=self.run_id, kind=self.kind, name=self.name, tags=self.tags, data_dir=self.data_dir,
            started=self.started, estimated_duration=self.estimated_duration, write_mode=self.write_mode,
            snake=self.snake, shape=list(self.shape), controllers_in_use=self.controllers_in_use,
            axes=[{"name": a.name, "dim": a.dim, "unit": a.unit, "length": a.length} for a in self.axes.values()],
            readouts=readouts,
        )
        return Message("run_started", fields, arrays)

    def updates_since(self, cursor: Cursor, *, max_points: int = 2000) -> tuple[list[Message], Cursor]:
        """What changed since ``cursor``, as ``points`` / ``monitor_samples`` / ``event`` messages."""
        with self.lock:
            messages: list[Message] = []
            seq = cursor.seq
            if self.kind == "sweep":
                changed = self._stamp > cursor.stamp
                if changed.any():
                    index = np.argwhere(changed)
                    index = index[np.argsort(self._stamp[changed], kind="stable")]  # oldest write first
                    for start in range(0, len(index), max_points):
                        batch = index[start:start + max_points]
                        arrays = {"index": batch.astype(np.int32)}
                        for name, array in self._arrays.items():
                            arrays[data_key(name)] = array[tuple(batch.T)]
                        seq += 1
                        messages.append(Message("points", {"run_id": self.run_id, "seq": seq, "done": self.done}, arrays))
            elif self._n > cursor.samples:
                for start in range(cursor.samples, self._n, max_points):
                    stop = min(start + max_points, self._n)
                    arrays = {"time": self._time[start:stop].copy()}
                    for name, buffer in self._buffers.items():
                        arrays[data_key(name)] = buffer[start:stop].copy()
                    seq += 1
                    messages.append(Message("monitor_samples", {"run_id": self.run_id, "seq": seq, "done": stop}, arrays))
            for event in self.events[cursor.events:]:
                messages.append(Message("event", {"run_id": self.run_id, **event}))
            return messages, self._cursor(seq)

    def _cursor(self, seq: int) -> Cursor:
        return Cursor(
            stamp=self._counter if self.kind == "sweep" else 0,
            samples=self._n if self.kind == "monitor" else 0,
            events=len(self.events), seq=seq,
        )

    def snapshot_for(self, cursor: Cursor, *, final: bool = False) -> tuple[Message, Cursor]:
        """Everything so far, for a new viewer or one that lost messages; the cursor moves past it."""
        with self.lock:
            arrays = {data_key(n): self.data(n).copy() for n in self.readouts}
            if self.kind == "sweep":
                arrays["written"] = self.written.copy()
            else:
                arrays["time"] = self.time.copy()
            fields = {
                "run_id": self.run_id, "final": bool(final), "done": self.done, "seq": cursor.seq,
                "events": [dict(e) for e in self.events],
                "last_index": None if self.last_index is None else list(self.last_index),
            }
            return Message("snapshot", fields, arrays), self._cursor(cursor.seq)

    def _finished_message(self) -> Message:
        return Message("run_finished", {"run_id": self.run_id, "status": self.status, "finished": self.finished})

    def replay_messages(self) -> tuple[list[Message], Cursor]:
        """What a viewer that connects now receives: the start, a snapshot, and the end if it is over."""
        with self.lock:
            snapshot, cursor = self.snapshot_for(self.new_cursor(), final=self.status is not None)
            messages = [self.to_started_message(), snapshot]
            if self.status is not None:
                messages.append(self._finished_message())
            return messages, cursor

    def finish_messages(self, cursor: Cursor) -> tuple[list[Message], Cursor]:
        """A final full snapshot and ``run_finished``: the viewer ends up identical to the experiment."""
        with self.lock:
            if self.status is None:
                raise StateError("the run has not finished yet")
            snapshot, cursor = self.snapshot_for(cursor, final=True)
            return [snapshot, self._finished_message()], cursor

    # ── messages the viewer side receives ─────────────────────────────

    @classmethod
    def from_started(cls, message: Message) -> "LiveRun":
        """Build the viewer's copy from a ``run_started`` message."""
        if message.type != "run_started":
            raise StateError(f"expected run_started, got {message.type!r}")
        f, arrays = message.fields, message.arrays
        try:
            axes = [AxisInfo(a["name"], a["dim"], a["unit"], arrays[axis_key(a["name"])]) for a in f["axes"]]
            readouts = []
            for r in f["readouts"]:
                dims = []
                for d in r["trailing_dims"]:
                    key = trailing_key(r["name"], d["name"])
                    values = arrays[key] if key in arrays else d.get("values")
                    dims.append(TrailingDim(d["name"], d.get("unit"), d.get("data_units"), values))
                readouts.append(ReadoutInfo(r["name"], r["kind"], tuple(r["shape"]), r["unit"], tuple(dims)))
        except (KeyError, TypeError, ProtocolError) as exc:
            raise StateError(f"malformed run_started message: {exc!r}") from None
        return cls(
            run_id=f["run_id"], kind=f["kind"], name=f["name"], axes=axes, readouts=readouts, tags=f["tags"],
            data_dir=f["data_dir"], started=f["started"], estimated_duration=f["estimated_duration"],
            write_mode=f["write_mode"], snake=f["snake"], controllers_in_use=f["controllers_in_use"],
        )

    def apply(self, message: Message) -> None:
        """Apply a message from the experiment side. Raises :class:`StateError`, changing nothing, if it does not fit."""
        with self.lock:
            handler = {
                "points": self._apply_points, "monitor_samples": self._apply_samples,
                "snapshot": self._apply_snapshot, "event": self._apply_event,
                "run_finished": self._apply_finished,
            }.get(message.type)
            if handler is None:
                raise StateError(f"cannot apply a {message.type!r} message to a run")
            if message.fields.get("run_id") != self.run_id:
                raise StateError(f"message is for run {message.fields.get('run_id')!r}, this is run {self.run_id!r}")
            handler(message)
            self.version += 1

    def _data_arrays(self, message: Message) -> dict[str, np.ndarray]:
        found = {}
        for key, array in message.arrays.items():
            if key.startswith("data/"):
                name = key[len("data/"):]
                if name not in self.readouts:
                    raise StateError(f"unknown readout {name!r}")
                found[name] = array
        return found

    def _apply_points(self, message: Message) -> None:
        if self.kind != "sweep":
            raise StateError("points belong to a sweep run")
        index = message.arrays["index"].astype(np.int64)
        if index.shape[1] != len(self.shape):
            raise StateError(f"index has {index.shape[1]} columns, the grid has {len(self.shape)} dimensions")
        if len(index) and ((index < 0).any() or (index >= np.array(self.shape)).any()):
            raise StateError(f"index is out of range for the grid {self.shape}")
        arrays = self._data_arrays(message)
        for name, array in arrays.items():
            expected = (len(index),) + self.readouts[name].shape
            if array.shape != expected:
                raise StateError(f"readout {name!r}: shape {array.shape} does not match {expected}")
        seq = message.fields["seq"]
        if seq != self._last_seq + 1:
            self.out_of_sync = True
        self._last_seq = seq
        if not len(index):
            return
        cells = tuple(index.T)
        flat = np.unique(np.ravel_multi_index(cells, self.shape))
        newly = int(np.count_nonzero(~self.written.reshape(-1)[flat]))
        for name, array in arrays.items():
            self._arrays[name][cells] = array
        self._counter += 1
        self.written[cells] = True
        self._stamp[cells] = self._counter
        self.done += newly
        self.last_index = tuple(int(i) for i in index[-1])

    def _apply_samples(self, message: Message) -> None:
        if self.kind != "monitor":
            raise StateError("monitor samples belong to a monitor run")
        seq = message.fields["seq"]
        if self.out_of_sync or seq != self._last_seq + 1:
            self.out_of_sync = True
            return
        self._last_seq = seq
        self._append(message.arrays["time"], self._data_arrays(message))

    def _apply_snapshot(self, message: Message) -> None:
        arrays = self._data_arrays(message)
        missing = [n for n in self.readouts if n not in arrays]
        if missing:
            raise StateError(f"snapshot is missing readout {missing[0]!r}")
        if self.kind == "sweep":
            for name, array in arrays.items():
                expected = self.shape + self.readouts[name].shape
                if array.shape != expected:
                    raise StateError(f"readout {name!r}: shape {array.shape} does not match {expected}")
            written = message.arrays.get("written")
            if written is None or written.shape != self.shape:
                raise StateError(f"snapshot 'written' mask must have the grid shape {self.shape}")
            for name, array in arrays.items():
                self._arrays[name][...] = array
            self.written[...] = written
            self._counter += 1
            self._stamp[...] = np.where(written, self._counter, 0)
            self.done = int(np.count_nonzero(written))
        else:
            times = message.arrays.get("time")
            if times is None:
                raise StateError("a monitor snapshot needs a 'time' array")
            for name, array in arrays.items():
                expected = (len(times),) + self.readouts[name].shape
                if array.shape != expected:
                    raise StateError(f"readout {name!r}: shape {array.shape} does not match {expected}")
            self._n = 0
            self._append(times, arrays)
        self.events = [dict(e) for e in message.fields.get("events", [])]
        last = message.fields.get("last_index")
        self.last_index = None if last is None else tuple(int(i) for i in last)
        self._last_seq = message.fields["seq"]
        self.out_of_sync = False

    def _apply_event(self, message: Message) -> None:
        f = message.fields
        event = {"time": f["time"], "param": f["param"], "value": f["value"]}
        if isinstance(f.get("unit"), str) and f["unit"]:
            event["unit"] = f["unit"]
        if f.get("kind") == "action":
            event.update(kind="action", set=f["set"] if isinstance(f.get("set"), list) else [])
        self.events.append(event)

    def _apply_finished(self, message: Message) -> None:
        self.status = message.fields["status"]
        self.finished = message.fields["finished"]
