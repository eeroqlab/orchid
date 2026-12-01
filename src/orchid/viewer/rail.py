"""What the rail and the header's run controls show, decided without web code: progress and time left, the
latest value of each scalar readout, where a sweep is now, recent events, the measurement schema, and the
state of the Stop button. Everything is a plain function of a :class:`LiveRun`.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from ..endpoint.state import LiveRun

__all__ = [
    "LEFT_RAIL_MIN_WIDTH", "Progress", "format_duration", "format_value", "left_rail_open", "position_rows", "progress", "readout_rows", "recent_events",
    "schema_sections", "stop_button",
]

_ENDINGS = {"completed": "done", "stopped": "stopped", "error": "failed", "interrupted": "interrupted"}
_BASE_UNITS = {"Hz", "V", "A", "T", "s", "W", "Ω", "ohm", "K", "m", "J", "F", "H", "S"}
_PREFIXES = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")]
DASH = "—"


# ── formatting ────────────────────────────────────────────────────────

def format_duration(seconds: float) -> str:
    """``MM:SS``, or ``H:MM:SS`` from an hour on."""
    seconds = max(int(seconds), 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def format_value(value, unit=None) -> str:
    """A number with its unit: four significant digits, and an SI prefix when the unit is a plain base unit
    (``4e9, "Hz"`` -> ``4 GHz``; ``0.8, "nA"`` stays ``0.8 nA`` since the unit already has its prefix)."""
    value = float(value)
    if math.isnan(value):
        return DASH
    unit = unit if isinstance(unit, str) and unit else ""
    if unit in _BASE_UNITS and math.isfinite(value) and value != 0:
        for scale, prefix in _PREFIXES:
            if abs(value) >= scale * 0.9999999:
                return f"{value / scale:.4g} {prefix}{unit}"
        scale, prefix = _PREFIXES[-1]
        return f"{value / scale:.4g} {prefix}{unit}"
    text = f"{value:.4g}"
    return f"{text} {unit}" if unit else text


def _clock(seconds: float | None) -> str:
    return format_duration(seconds) if seconds is not None else DASH


# ── progress ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Progress:
    done: int
    total: int | None            # points of a sweep; None for a monitor
    fraction: float | None       # 0..1, None if unknown
    elapsed: float | None        # seconds since the start (frozen at the end)
    remaining: float | None      # seconds left, None if unknown or finished
    text: str


def progress(run: LiveRun | None, now: float | None = None) -> Progress | None:
    """How far a run is: points done, fraction, time elapsed and left (from its own pace, or from the
    procedure's estimate before there is a pace to go on)."""
    if run is None:
        return None
    now = time.time() if now is None else now
    finished = run.status is not None
    end = run.finished if finished and run.finished is not None else now
    elapsed = max(end - run.started, 0.0) if run.started is not None else None
    done, duration = run.done, run.estimated_duration
    remaining: float | None = None
    if run.kind == "monitor":
        total = None
        fraction = None
        if duration:
            fraction = 0.0 if elapsed is None else min(elapsed / duration, 1.0)
            remaining = None if finished or elapsed is None else max(duration - elapsed, 0.0)
        text = f"{done} sample{'' if done == 1 else 's'}"
        if elapsed is not None:
            text += f" · {format_duration(elapsed)}" + (f" of {format_duration(duration)}" if duration else "")
    else:
        total = run.total
        fraction = done / total if total else None
        if not finished and elapsed is not None and total:
            if done >= 2 and elapsed > 0:
                remaining = elapsed / done * (total - done)
            elif duration:
                remaining = max(duration - elapsed, 0.0)
        text = f"{done} / {total} points" + (f" · {round(100 * fraction)}%" if fraction is not None else "")
        if remaining is not None:
            text += f" · ~{format_duration(remaining)} left"
    if finished:
        text += f" · {_ENDINGS[run.status]}"
    return Progress(done, total, fraction, elapsed, remaining, text)


# ── latest values and position ────────────────────────────────────────

def _latest(run: LiveRun, name: str):
    """The latest value of a scalar readout, or None before any data."""
    with run.lock:
        if run.last_index is None:
            return None
        return float(run.data(name)[run.last_index])


def readout_rows(run: LiveRun | None, hidden=()) -> list[tuple[str, str]]:
    """``(name, "value unit")`` for every scalar readout that is not hidden; a dash before any data."""
    if run is None:
        return []
    rows = []
    for info in run.readouts.values():
        if info.kind != "scalar" or info.name in hidden:
            continue
        value = _latest(run, info.name)
        rows.append((info.name, DASH if value is None else format_value(value, info.unit)))
    return rows


def position_rows(run: LiveRun | None) -> list[tuple[str, str]]:
    """Where a sweep is now: ``(axis, "value unit · i/n")``; empty for a monitor."""
    if run is None or run.kind == "monitor":
        return []
    last = run.last_index
    rows = []
    for axis in run.axes.values():
        if last is None:
            rows.append((axis.name, DASH))
        else:
            i = last[axis.dim]
            rows.append((axis.name, f"{format_value(axis.values[i], axis.unit)} · {i + 1}/{axis.length}"))
    return rows


def recent_events(run: LiveRun | None, n: int = 6) -> list[tuple[str, str]]:
    """The newest controller changes of a monitor run, newest first: ``(time since the start, "param → value")``."""
    if run is None or run.kind != "monitor":
        return []
    with run.lock:
        events = list(run.events[-n:])
    rows = []
    for event in reversed(events):
        value = event["value"]
        shown = format_value(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else str(value)
        start = run.started if run.started is not None else (events[0]["time"] if events else 0.0)
        rows.append((format_duration(event["time"] - start), f"{event['param']} → {shown}"))
    return rows


# ── the measurement schema ────────────────────────────────────────────

def _shape_text(shape) -> str:
    return f"{shape[0]} pts" if len(shape) == 1 else " × ".join(str(n) for n in shape)


def _readout_text(info) -> str:
    parts = [info.kind]
    if info.shape:
        parts.append(_shape_text(info.shape))
    if isinstance(info.unit, str) and info.unit:
        parts.append(info.unit)
    return " · ".join(parts)


def _trailing_text(dim) -> str:
    """``61 pts · 4 GHz → 8 GHz`` for an axis; ``2 pts · mag (dB), phase (deg)`` for layers, as zarro's snapshot."""
    values = dim.values
    if values is None:
        return DASH
    if isinstance(values, list):
        units = dim.data_units if dim.data_units and len(dim.data_units) == len(values) else None
        labels = [f"{v} ({u})" for v, u in zip(values, units)] if units else [str(v) for v in values]
        return f"{len(values)} pts · " + ", ".join(labels)
    return f"{len(values)} pts · {format_value(np.min(values), dim.unit)} → {format_value(np.max(values), dim.unit)}"


def schema_sections(run: LiveRun | None) -> list[tuple[str, list[tuple[str, str]]]]:
    """The measurement schema as ``(title, [(key, value), ...])``: the run, its axes, readouts and controllers."""
    if run is None:
        return []
    info = [("Name", run.name), ("Type", run.kind)]
    if run.kind == "sweep":
        info.append(("Grid", " × ".join(str(n) for n in run.shape) + f" = {run.total} points" if run.shape
                     else "1 point (no sweep)"))
    if run.started is not None:
        info.append(("Started", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run.started))))
    if run.estimated_duration:
        info.append(("Duration" if run.kind == "monitor" else "Estimated", format_duration(run.estimated_duration)))
    if run.write_mode:
        info.append(("Write mode", str(run.write_mode)))
    if run.snake:
        info.append(("Scan order", "snake"))
    if run.tags:
        info.append(("Tags", ", ".join(run.tags)))
    sections = [("Run", info)]
    if run.kind == "sweep":
        axes = []
        for axis in run.axes.values():
            lo, hi = np.min(axis.values), np.max(axis.values)
            axes.append((f"{axis.dim + 1}. {axis.name}",
                         f"{axis.length} pts · {format_value(lo, axis.unit)} → {format_value(hi, axis.unit)}"))
        sections.append(("Axes", axes))
    readouts = []
    for readout in run.readouts.values():
        readouts.append((readout.name, _readout_text(readout)))
        readouts += [(f"↳ {dim.name}", _trailing_text(dim)) for dim in readout.trailing_dims]
    sections.append(("Readouts", readouts))
    if run.controllers_in_use:
        sections.append(("Controllers", [("In use", ", ".join(run.controllers_in_use))]))
    return sections


# ── the left rail ─────────────────────────────────────────────────────

LEFT_RAIL_MIN_WIDTH = 1300       # window width (px) from which the left rail is open unless the user chose otherwise


def left_rail_open(preference, width, editing: bool) -> bool:
    """Whether the left rail is shown open: always while a plot is being added or edited; otherwise the user's
    choice (``"open"`` / ``"collapsed"``) if there is one, else open on a wide window (and before the width is known)."""
    if editing or preference == "open":
        return True
    if preference == "collapsed":
        return False
    return width is None or width >= LEFT_RAIL_MIN_WIDTH


RIGHT_RAIL_MIN_WIDTH = 1000      # window width (px) from which the right rail is open unless the user chose otherwise


def right_rail_open(preference, width) -> bool:
    """Whether the right rail (Info, Events) is shown open: the user's choice (``"open"`` / ``"collapsed"``) if there is
    one, else open unless the window is narrow (and before the width is known)."""
    if preference in ("open", "collapsed"):
        return preference == "open"
    return width is None or width >= RIGHT_RAIL_MIN_WIDTH


# ── the Stop button ───────────────────────────────────────────────────

def stop_button(client, requested_for: str | None) -> tuple[str, bool, bool]:
    """``(label, disabled, done)`` for the Stop button (the page adds the icon). ``requested_for`` is the id of the
    run Stop was last clicked for (or None): until that run ends the button says "Stopping…"."""
    run = client.run
    if run is not None and run.status == "stopped":
        return "Stopped", True, True
    if run is None or run.status is not None or client.connection != "connected":
        return "Stop", True, False
    if requested_for == run.run_id:
        return "Stopping…", True, False
    return "Stop", False, False
