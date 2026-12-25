"""What the rail and the header's run controls show, decided without web code: progress and time left, the
latest value of each scalar readout, where a sweep is now, the measurement schema, and the
state of the Stop button. Everything is a plain function of a :class:`LiveRun`.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from ..state import LiveRun
from .model import log_spaced

__all__ = [
    "Progress", "Reading", "activity_text", "run_summary", "scan_direction", "format_duration", "format_reading", "format_value", "position_rows", "progress", "readout_rows",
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
                return f"{_g4(value / scale)} {prefix}{unit}"
        scale, prefix = _PREFIXES[-1]
        return f"{_g4(value / scale)} {prefix}{unit}"
    text = _g4(value)
    return f"{text} {unit}" if unit else text


def _g4(value: float) -> str:
    """Four significant digits with a real minus sign (U+2212)."""
    text = f"{abs(value):.4g}"
    return (MINUS if value < 0 and float(text) != 0 else "") + text


# ── readings: numbers that change in place without moving sideways ──

@dataclass(frozen=True)
class Reading:
    """A value as the Now strip shows it, in columns that keep their width as the value changes: ``number`` (padding
    in figure spaces, which are as wide as a digit in any font, then the sign slot, " " or "−", attached to the
    digits), ``unit`` (with its SI prefix) and, for a sweep axis, ``count`` (``"\u20073/41"``, padded to the width of
    the total)."""

    number: str
    unit: str = ""
    count: str = ""

    def __str__(self) -> str:
        text = " ".join(part for part in (self.number.strip(), self.unit) if part)
        return f"{text} · {self.count.strip()}" if self.count else text


FIGURE_SPACE = "\u2007"         # as wide as a digit, so padding keeps the columns even in a proportional font
MINUS = "\u2212"                # a real minus sign, attached to the number: −1.25 mV
SWITCH_DOWN = 0.1                # a reading moves to a smaller range only below a tenth of it: values that wander across a
                                 # boundary (0.4 to 1.1 nA) keep one unit and columns, with at least 3 significant digits
_PREFIX_SCALE = {prefix: scale for scale, prefix in _PREFIXES if prefix}
_PREFIX_OF = {round(math.log10(scale) / 3): prefix for scale, prefix in _PREFIXES}


def _split_unit(unit) -> tuple[float, str, bool]:
    """``(factor to the base unit, base unit, takes SI prefixes)``: "mV" is (1e-3, "V", True), "deg" (1, "deg", False)."""
    unit = unit if isinstance(unit, str) else ""
    if unit in _BASE_UNITS:
        return 1.0, unit, True
    if len(unit) > 1 and unit[0] in _PREFIX_SCALE and unit[1:] in _BASE_UNITS:
        return _PREFIX_SCALE[unit[0]], unit[1:], True
    return 1.0, unit, False


def _decade(magnitude: float) -> int:
    return math.floor(math.log10(magnitude))


def _shown(value: float, exponent: int, prefixed: bool, decimals: int | None = None):
    """``(digits, unit prefix, decimals)`` of a base-unit value shown in the range 10**exponent: four significant
    digits for the range (1.234, 12.34, 123.4), the prefix from the range when the unit takes one."""
    if prefixed:
        group = min(max(exponent // 3, min(_PREFIX_OF)), max(_PREFIX_OF))
        scale, prefix, digit = 1000.0 ** group, _PREFIX_OF[group], exponent - 3 * group
    else:
        scale, prefix, digit = 1.0, "", exponent
    places = max(3 - digit, 0) if decimals is None else decimals
    return f"{abs(value) / scale:.{places}f}", prefix, max(digit, 0) + 1 + (places + 1 if places else 0)


def next_range(previous: int | None, value: float) -> int:
    """The range (a power of ten) to show ``value`` in, given the one it was shown in: up as soon as it no longer
    fits, down only below SWITCH_DOWN of it (so a value hovering at a boundary keeps its unit and its columns)."""
    magnitude = abs(value)
    if magnitude == 0 or not math.isfinite(magnitude):
        return 0 if previous is None else previous
    decade = _decade(magnitude)
    if previous is None or decade > previous or magnitude < SWITCH_DOWN * 10.0 ** previous:
        return decade
    return previous


def format_reading(value, unit=None, ranges: dict | None = None, key=None) -> Reading | str:
    """A readout's latest value in fixed-width columns: a sign slot, four significant digits with their trailing zeros
    (2.500, 25.00, 250.0), and an SI prefix chosen from the value's range (a prefixed unit like "nA" is re-prefixed
    the same way). ``ranges[key]`` remembers the range between calls so it changes with hysteresis (see next_range)."""
    value = float(value)
    if math.isnan(value):
        return DASH
    factor, base, prefixed = _split_unit(unit)
    value *= factor
    if not math.isfinite(value):
        return Reading(f"{MINUS if value < 0 else ' '}inf", base)
    exponent = next_range(None if ranges is None else ranges.get(key), value)
    digits, prefix, width = _shown(value, exponent, prefixed)
    if float(digits) >= 10.0 ** (exponent - 3 * (exponent // 3 if prefixed else 0) + 1) - 1e-12 and value != 0:
        exponent += 1                                    # 999.96 rounds to 1000.0: that is the next range
        digits, prefix, width = _shown(value, exponent, prefixed)
    if ranges is not None:
        ranges[key] = exponent
    sign = MINUS if value < 0 and float(digits) != 0 else " "
    return Reading((sign + digits).rjust(width + 1, FIGURE_SPACE), prefix + base)


def _axis_reading(axis, index: int) -> Reading:
    """A sweep axis's value at ``index``, formatted for the whole axis at once (it is known before the run): the
    largest value picks the unit, and the decimals are the fewest that show every value of the axis exactly (at most
    6), so every value has the same width and unit. An axis evenly spaced in log spans decades, where one unit would
    show its small values as 0.001000 MHz or as zero: there each value picks its own unit, with four significant digits
    (1.000 kHz … 10.00 MHz) in the same width."""
    total = len(axis.values)
    count = str(index + 1).rjust(len(str(total)), FIGURE_SPACE) + f"/{total}"
    if log_spaced(axis.values):
        texts = [format_reading(v, axis.unit) for v in (axis.values[index], np.min(axis.values), np.max(axis.values))]
        width = max(5, *(len(t.number.strip()) for t in texts))             # 5: "1.000", as every value in between
        return Reading(texts[0].number.strip().rjust(width, FIGURE_SPACE), texts[0].unit, count)
    factor, base, prefixed = _split_unit(axis.unit)
    values = np.asarray(axis.values, dtype=float) * factor
    finite = values[np.isfinite(values)]
    largest = float(np.max(np.abs(finite))) if finite.size else 0.0
    exponent = _decade(largest) if largest else 0
    scale = 1000.0 ** (exponent // 3) if prefixed else 1.0
    scaled = finite / scale
    tolerance = 1e-9 * max(float(np.max(np.abs(scaled))) if scaled.size else 0.0, 1.0)
    decimals = next((d for d in range(7) if np.allclose(np.round(scaled, d), scaled, rtol=0, atol=tolerance)), 6)
    _, prefix, _ = _shown(largest, exponent, prefixed)
    width = len(f"{largest / scale:.{decimals}f}")
    value = float(values[index])
    digits = f"{abs(value) / scale:.{decimals}f}"
    signed = bool((finite < 0).any())
    sign = (MINUS if value < 0 and float(digits) != 0 else " ") if signed else ""
    return Reading((sign + digits).rjust(width + signed, FIGURE_SPACE), prefix + base, count)


# ── progress ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Progress:
    done: int
    total: int | None            # points of a sweep; None for a monitor
    fraction: float | None       # 0..1, None if unknown
    elapsed: float | None        # seconds since the start (frozen at the end)
    remaining: float | None      # seconds left, None if unknown or finished
    text: str


PACE_MIN_POINTS = 3              # the run's own pace is trusted from this many points ...
PACE_MIN_SECONDS = 3.0           # ... and this many seconds on; before that the procedure's estimate (or nothing)


def _steady(seconds: float) -> float:
    """The time left as shown: to the second under a minute, to 5 s above, so a long count does not flicker."""
    return seconds if seconds < 60 else 5 * round(seconds / 5)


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
            if done >= PACE_MIN_POINTS and elapsed >= PACE_MIN_SECONDS:
                remaining = elapsed / done * (total - done)
            elif duration:
                remaining = max(duration - elapsed, 0.0)
        text = f"{done} / {total} pts"                                   # the bar under the header shows the fraction
        if remaining is not None:
            text += f" · ~{format_duration(_steady(remaining))} left"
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


def readout_rows(run: LiveRun | None, hidden=(), ranges: dict | None = None) -> list[tuple[str, Reading | str]]:
    """``(name, Reading)`` for every scalar readout that is not hidden; a dash before any data. ``ranges`` (per run,
    kept by the caller) lets each readout keep its range between calls (see format_reading)."""
    if run is None:
        return []
    rows = []
    for info in run.readouts.values():
        if info.kind != "scalar" or info.name in hidden:
            continue
        value = _latest(run, info.name)
        rows.append((info.name, DASH if value is None else format_reading(value, info.unit, ranges, info.name)))
    return rows


def position_rows(run: LiveRun | None) -> list[tuple[str, Reading | str]]:
    """Where a sweep is now: ``(axis, Reading)`` with the value and ``i/n``, the same width all along the axis; empty
    for a monitor."""
    if run is None or run.kind == "monitor":
        return []
    last = run.last_index
    rows = []
    for axis in run.axes.values():
        if last is None:
            rows.append((axis.name, DASH))
        else:
            i = last[axis.dim]
            rows.append((axis.name, _axis_reading(axis, i)))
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


def run_summary(run: LiveRun | None) -> str:
    """The Run info card's one line: ``sweep · 41 × 101 · snake``, ``monitor · 3 readouts``."""
    if run is None:
        return ""
    if run.kind == "monitor":
        return f"monitor · {len(run.readouts)} readout{'' if len(run.readouts) == 1 else 's'}"
    parts = ["sweep", " × ".join(str(n) for n in run.shape) if run.shape else "1 point"]
    if run.snake:
        parts.append("snake")
    return " · ".join(parts)


def scan_direction(run: LiveRun | None) -> str | None:
    """Which way the fastest axis is going in a snake scan ("forward" or "reverse"), None otherwise. In snake order
    an axis runs backwards while the one outside it is at an odd index (see ExperimentRunner), so the position of the
    fastest axis is a grid index, not progress along the row. An axis swept there and back (``reverse=True``) is not
    turned around, so it has no direction here."""
    if run is None or run.kind != "sweep" or not run.snake or run.last_index is None or len(run.shape) < 2:
        return None
    fastest = [a.values for a in run.axes.values() if a.dim == len(run.shape) - 1]
    if all(np.array_equal(v, v[::-1]) for v in fastest):
        return None
    return "reverse" if run.last_index[-2] % 2 == 1 else "forward"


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


# ── activity: is the data still coming? ───────────────────────────

STALL_FACTOR = 5         # no new data for this many expected intervals (1 / rate) means the measurement stalled
STALL_MIN = 3.0          # … but never warn sooner than this many seconds


def _rate_text(rate: float) -> str:
    return f"{rate:.1f}" if rate < 10 else f"{rate:.0f}"


def activity_text(tracker: dict, run: LiveRun | None, live: bool, now: float, last_update: float | None = None) -> tuple[str, bool]:
    """The Now strip's "updated 0.4 s ago · 8 pts/s", and True when the run is going but no new data came for
    STALL_FACTOR expected intervals ("no new data for 12 s"): a stalled measurement, not a frozen viewer. ``tracker``
    (per run, kept by the caller) remembers when the data last grew and how fast; ``last_update`` is when the client
    last heard from the endpoint (more precise than ``now``). Empty for a finished or an earlier run."""
    if run is None or not live or run.status is not None:
        return "", False
    entry = tracker.get(run)
    if entry is None:
        entry = tracker[run] = {"done": run.done, "t": now, "rate": None}
    if run.done > entry["done"]:
        when = last_update if last_update is not None and last_update > entry["t"] else now
        if when > entry["t"]:
            rate = (run.done - entry["done"]) / (when - entry["t"])
            entry["rate"] = rate if entry["rate"] is None else 0.7 * entry["rate"] + 0.3 * rate
        entry["done"], entry["t"] = run.done, when
    since = max(now - entry["t"], 0.0)
    unit = "samples/s" if run.kind == "monitor" else "pts/s"
    rate = entry["rate"]
    if rate and since > max(STALL_FACTOR / rate, STALL_MIN):
        return f"no new data for {since:.0f} s", True
    if not run.done:
        return "waiting for the first point", False
    return f"updated {since:.1f} s ago" + (f" · {_rate_text(rate)} {unit}" if rate else ""), False


# ── the Stop button ───────────────────────────────────────────────────

STOP_LABEL = "Stop run…"        # it asks first


def stop_button(client, requested_for: str | None) -> tuple[str, bool, bool]:
    """``(label, disabled, done)`` for the Stop button (the page adds the icon). ``requested_for`` is the id of the
    run Stop was last clicked for (or None): until that run ends the button says "Stopping…"."""
    run = client.run
    if run is not None and run.status == "stopped":
        return "Stopped", True, True
    if run is None or run.status is not None or client.connection != "connected":
        return STOP_LABEL, True, False
    if requested_for == run.run_id:
        return "Stopping…", True, False
    return STOP_LABEL, False, False
