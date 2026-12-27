"""The event view without web code: the controller changes of a monitor run as records with a colour,
their formatting, the selection grammar (click, shift-range, clear), the compare panel (the reading at the
selected events, and the change between them) and where the label chips go.

Events are the dicts a :class:`LiveRun` keeps (``time``, ``param``, ``value`` and, when known, ``unit``). An
event's id is its position in that list, which never changes while the run lasts. Times here are seconds
since the first sample, the same origin as a monitor plot's time axis.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..state import LiveRun

__all__ = [
    "CompareRow", "DARK_PALETTE", "Event", "EventsView", "LIGHT_PALETTE", "Placement", "Selection", "chip_layout", "clear_selection", "compare_rows",
    "event_origin", "event_records", "fmt_set", "fmt_t", "fmt_value", "kind_label", "palette_for", "select", "selected_ids",
    "visible_ids",
]

# muted colours that sit well on the cream themes; the dark set is the same hues, lighter, for dark themes
LIGHT_PALETTE = ["#cc5500", "#4a6b2a", "#2a558a", "#8a2a5f", "#6b3a2a", "#3a5a6b", "#5a4a2a", "#a83a1f",
                 "#5a3a8a", "#2a7a6a", "#8a6a1f", "#4a4a4a"]
DARK_PALETTE = ["#f0a060", "#a8c880", "#80b0e8", "#e090c0", "#d0a090", "#90c0d0", "#d0c090", "#f09070",
                "#b8a0e8", "#80d0c0", "#e0c070", "#c0c0c0"]
SETTLE_MAX = 5.0          # seconds after an event that the "settled" reading looks at, at most
DEFAULT_WIDTH = 900       # plot width assumed until the page has reported the real one


def palette_for(theme: dict) -> list[str]:
    return DARK_PALETTE if theme.get("mode") == "dark" else LIGHT_PALETTE


# ── records ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Event:
    id: int
    t: float                     # seconds since the first sample
    param: str
    value: object
    unit: str | None
    toggle: bool                 # True for an on/off event
    on: bool | None              # the new state of a toggle
    color: str
    action: bool = False         # True if an action ran; ``value`` is then "done" or "failed"
    set: tuple = ()              # the (controller, value) pairs the action set, in order


def event_origin(run: LiveRun) -> float:
    """The time (epoch seconds) that event times are counted from: the first sample, else the run's start."""
    with run.lock:
        if run.kind == "monitor" and run.time.size:
            return float(run.time[0])
        events = list(run.events)
    if run.started is not None:
        return float(run.started)
    return float(events[0]["time"]) if events else 0.0


def event_records(run: LiveRun | None, palette: list[str]) -> list[Event]:
    """The run's events with colours: one colour per controller, in order of first appearance."""
    if run is None or run.kind != "monitor":
        return []
    origin = event_origin(run)
    with run.lock:
        raw = list(run.events)
    colours: dict[str, str] = {}
    records = []
    for i, event in enumerate(raw):
        param = event["param"]
        if param not in colours:
            colours[param] = palette[len(colours) % len(palette)]
        value = event["value"]
        toggle = isinstance(value, bool)
        records.append(Event(i, event["time"] - origin, param, value, event.get("unit"), toggle,
                             value if toggle else None, colours[param], event.get("kind") == "action",
                             tuple(tuple(pair) for pair in event.get("set") or ())))
    return records


@dataclass(frozen=True)
class EventsView:
    """What a monitor figure needs to know about the page: the selected event ids, whether this plot carries
    the label chips (only the top monitor plot does) and the plot's width in pixels (None until known)."""

    selected: tuple[int, ...] = ()
    chips: bool = False
    width: float | None = None


# ── formatting ────────────────────────────────────────────────────────

def fmt_t(t: float) -> str:
    """``mm:ss.s`` (minutes are not wrapped into hours)."""
    sign = "-" if t < 0 else ""
    t = abs(t)
    minutes = int(t // 60)
    return f"{sign}{minutes:02d}:{t - minutes * 60:04.1f}"


def fmt_value(event: Event, short: bool = False) -> str:
    """``0.85 V`` (``0.85V`` when short), ``ON`` / ``OFF`` for toggles, text as given."""
    if event.toggle:
        return "ON" if event.on else "OFF"
    value = event.value
    if isinstance(value, (int, float)):
        text = f"{float(value):.4g}"
        if event.unit:
            return text + ("" if short else " ") + event.unit
        return text
    return str(value)


def fmt_set(event: Event, most: int = 6) -> list[str]:
    """What an action set, one ``Vbg = 0.35`` each; the last ``most`` of them."""
    def text(value) -> str:
        return ("ON" if value else "OFF") if isinstance(value, bool) else f"{value:.4g}" if isinstance(value, (int, float)) else str(value)

    lines = [f"{name} = {text(value)}" for name, value in event.set]
    return lines if len(lines) <= most else [f"… {len(lines) - most} more", *lines[-most:]]


def kind_label(event: Event) -> str:
    if event.action:
        return "action"
    return ("enabled" if event.on else "disabled") if event.toggle else "setpoint"


# ── selection ─────────────────────────────────────────────────────────

@dataclass
class Selection:
    """The selected event ids in click order, the anchor for shift-range, and the run they belong to."""

    run: str | None
    ids: list[int] = field(default_factory=list)
    anchor: int | None = None

    def to_dict(self) -> dict:
        return {"run": self.run, "ids": list(self.ids), "anchor": self.anchor}

    @classmethod
    def from_dict(cls, data, run: str | None = None) -> "Selection":
        """Rebuild from the page's store; anything unusable gives an empty selection."""
        if not isinstance(data, dict):
            return cls(run)
        ids = data.get("ids")
        ids = [i for i in ids if isinstance(i, int) and not isinstance(i, bool)] if isinstance(ids, list) else []
        anchor = data.get("anchor")
        return cls(data.get("run", run), ids, anchor if isinstance(anchor, int) and not isinstance(anchor, bool) else None)


def clear_selection(run: str | None) -> Selection:
    return Selection(run)


def selected_ids(selection: Selection | None, run_id: str | None) -> list[int]:
    """The selected ids that belong to this run (a selection made in an earlier run counts as empty)."""
    return list(selection.ids) if selection is not None and selection.run == run_id else []


def select(selection: Selection | None, run_id: str | None, clicked: int, *, shift: bool, visible: list[int]) -> Selection:
    """The selection after a click. A plain click toggles the event and makes it the anchor. Shift-click
    adds every event between the anchor and the clicked one (in the order ``visible`` has them)."""
    current = selection if selection is not None and selection.run == run_id else Selection(run_id)
    ids = list(current.ids)
    anchor = current.anchor
    if shift and anchor is not None and anchor != clicked and anchor in visible and clicked in visible:
        i, j = visible.index(anchor), visible.index(clicked)
        for event_id in visible[min(i, j):max(i, j) + 1]:
            if event_id not in ids:
                ids.append(event_id)
        return Selection(run_id, ids, clicked)
    if clicked in ids:
        ids.remove(clicked)
    else:
        ids.append(clicked)
    return Selection(run_id, ids, clicked)


def visible_ids(records: list[Event], filter_key: str) -> list[int]:
    """The ids the log shows for a filter (``all``, ``num`` or ``toggle``), in time order."""
    keep = {"num": lambda e: not e.toggle and not e.action, "toggle": lambda e: e.toggle}.get(filter_key, lambda e: True)
    return [e.id for e in sorted(records, key=lambda e: e.t) if keep(e)]


# ── the compare panel ─────────────────────────────────────────────────

@dataclass(frozen=True)
class CompareRow:
    event: Event
    value: float | None          # the reading for this event, None if there is none yet
    delta: float | None          # change from the previous row, None for the first or when a value is missing


def compare_rows(run: LiveRun, readout: str, events: list[Event], mode: str, values=None) -> list[CompareRow]:
    """The reading at each selected event, in time order, and the change from one to the next.

    ``mode="event"`` takes the sample nearest the event. ``mode="settled"`` takes the median of the second half of
    the stretch after the event, up to the next event of the run (at most a few seconds): that is the value the
    event led to rather than the one it interrupted. ``values``: the reading per sample to use instead of the readout's
    own (a component, or a trace at a fixed point)."""
    if not events:
        return []
    origin = event_origin(run)
    with run.lock:
        t = np.array(run.time, dtype=np.float64) - origin
        y = np.array(run.data(readout) if values is None else values, dtype=np.float64)
        all_times = sorted(e["time"] - origin for e in run.events)
    t = t[: min(t.size, y.size)]
    y = y[: t.size]
    rows, previous = [], None
    for event in sorted(events, key=lambda e: e.t):
        value = _reading(t, y, event.t, all_times, mode)
        delta = None if value is None or previous is None else value - previous
        rows.append(CompareRow(event, value, delta))
        previous = value if value is not None else previous
    return rows


def _reading(t, y, at: float, event_times: list[float], mode: str) -> float | None:
    if not t.size:
        return None
    if mode != "settled":
        value = float(y[int(np.abs(t - at).argmin())])
        return None if math.isnan(value) else value
    later = [x for x in event_times if x > at]
    end = min(later[0] if later else math.inf, at + SETTLE_MAX, float(t[-1]))
    if end <= at:
        return None
    window = (t > at) & (t <= end)
    half = window & (t >= at + (end - at) / 2)
    values = y[half] if half.any() else y[window]
    values = values[~np.isnan(values)]
    return float(np.median(values)) if values.size else None


# ── label chips ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class Placement:
    id: int
    row: int                     # 0 is the row just above the marker strip
    dx: float                    # pixels the chip's centre sits right of its marker (clamped inside the plot)


def chip_layout(
    times: list[tuple[int, float]], *, lo: float, hi: float, width: float | None, chip: float = 96.0, gap: float = 4.0,
    max_rows: int = 3, left: float = 64.0, right: float = 24.0,
) -> tuple[list[Placement], list[int]]:
    """Where the label chips of ``(id, time)`` events go, in pixels: each chip takes the first row where it
    clears the previous chip by ``gap``; chips are nudged to stay inside the plot (the leader line then
    slants). Returns the placements and the ids that no longer fit within ``max_rows`` rows."""
    plot = max((DEFAULT_WIDTH if width is None else width) - left - right, 1.0)
    span = hi - lo
    placements, hidden, ends = [], [], []
    for event_id, t in sorted(times, key=lambda item: item[1]):
        if not lo <= t <= hi:
            continue
        x = plot / 2 if span <= 0 else (t - lo) / span * plot
        start = min(max(x - chip / 2, 0.0), max(plot - chip, 0.0))
        row = next((i for i, end in enumerate(ends) if start >= end + gap), None)
        if row is None:
            if len(ends) >= max_rows:
                hidden.append(event_id)
                continue
            ends.append(0.0)
            row = len(ends) - 1
        ends[row] = start + chip
        placements.append(Placement(event_id, row, start + chip / 2 - x))
    return placements, hidden
