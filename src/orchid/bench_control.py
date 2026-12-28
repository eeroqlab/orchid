"""How a control panel sets and reads a bench's controllers without getting in the way of a run.

A run always owns the instruments. While a sweep (or :meth:`~orchid.runner.ExperimentRunner.record`) goes, a panel
can neither set nor read anything. While a monitor goes, the two take turns: a panel waits until the sample being
measured is finished, and the next sample waits until what the panel started is finished.

Only a panel goes through here. ``bench["Vgt"] = 1`` in a notebook, hooks and the runs themselves set controllers
directly, as always: hooks and a virtual readout's ``setup`` do so in the middle of a sample.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from contextlib import asynccontextmanager, contextmanager

from .controller import ControllerBase, ControllerKind, VirtualController

__all__ = ["BenchControl", "ControlRefused", "is_readable"]

READ_BUDGET = 0.2       # seconds a panel may go on reading before a waiting sample gets its turn


class ControlRefused(RuntimeError):
    """A panel's change was not made; the message says why."""


def is_readable(ctrl: ControllerBase) -> bool:
    """True if the instrument can say the controller's value. A virtual controller only knows what was set."""
    if isinstance(ctrl, VirtualController):
        return False
    return getattr(ctrl, "get_func", None) is not None or getattr(ctrl, "instrument", None) is not None


def is_number(ctrl: ControllerBase) -> bool:
    """False for a toggle or a choice."""
    return getattr(ctrl, "kind", ControllerKind.NUMBER) == ControllerKind.NUMBER


class BenchControl:
    """A panel's way to a bench's controllers (``bench._control``)."""

    def __init__(self, bench):
        self._bench = bench
        self._turn = threading.Condition()
        self._busy = False                                      # someone has the instruments now
        self._last = None                                       # who had them last
        self._waiting = {"run": 0, "set": 0, "read": 0}
        self._sweeps: list[str] = []                            # names of the sweeps that are going
        self._actions: list[str] = []                           # names of the actions that are running
        self._readings: dict = {}                   # controller -> what the instrument last said
        self._reached: dict = {}                    # controller -> the set value a reading agreed with

    # ── what the runner calls ─────────────────────────────────────────

    @contextmanager
    def sweep(self, name: str):
        """A sweep is going: panels are refused. Starts when what a panel is doing now is finished."""
        with self._turn:
            self._sweeps.append(name)
            self._turn.notify_all()                             # panels that wait for a turn give up
        try:
            with self._turn:
                self._turn.wait_for(lambda: not self._busy)
            yield
        finally:
            with self._turn:
                self._sweeps.remove(name)

    @contextmanager
    def action(self, name: str):
        """An action is running, whoever started it: panels are refused, and what a panel had already asked for waits."""
        with self._turn:
            self._actions.append(name)
            self._turn.notify_all()
        try:
            yield
        finally:
            with self._turn:
                self._actions.remove(name)
                self._turn.notify_all()

    @asynccontextmanager
    async def sample(self):
        """One sample of a monitor: a panel waits until it is finished."""
        with self._turn:
            self._waiting["run"] += 1
        try:
            while not self._take("run"):
                await asyncio.sleep(0.001)                      # the event loop goes on (it may be the notebook's)
        finally:
            with self._turn:
                self._waiting["run"] -= 1
        try:
            yield
        finally:
            self._give_back()

    # ── what a panel calls ────────────────────────────────────────────

    @property
    def running_actions(self) -> list[str]:
        return list(self._actions)

    def refusal(self) -> str | None:
        """Why a panel cannot change anything now, or None if it can."""
        what = [f"Sweep ‘{name}’" for name in self._sweeps[-1:]] or [f"‘{name}’" for name in self._actions[:1]]
        return f"{what[0]} is running. The controls are locked until it ends." if what else None

    def do(self, name: str) -> None:
        """Run an action of the bench. Like a change: refused during a sweep, and between two samples of a monitor."""
        with self._panel_turn("set"):
            self._bench.do(name)

    def set(self, name: str, value):
        """Set a controller; returns the value it got (limits may have changed it)."""
        ctrl = self._bench.controllers[name]
        if is_number(ctrl):
            value = float(value)
            if not math.isfinite(value):
                raise ControlRefused(f"{name} was not changed: {value} is not a value to set")
        else:
            value = ctrl.check(value)
        with self._panel_turn("set"):
            return self._apply(name, value)

    def step(self, name: str, delta: float) -> float:
        """Move a controller by ``delta`` from where it is now; stays within its limits. Returns the new value."""
        ctrl = self._bench.controllers[name]
        if not is_number(ctrl):
            raise ControlRefused(f"{name} was not changed: it is a {ctrl.kind}, which has no steps")
        with self._panel_turn("set"):
            if is_readable(ctrl):
                self._read(name)
            here = self.current(name)
            if here is None:
                raise ControlRefused(f"{name} was not changed: its value is not known yet. Set a value first")
            target = float(f"{here + delta:.12g}")              # 0.1 + 0.2 is 0.3
            if ctrl.limits is not None:
                target = max(ctrl.limits[0], min(ctrl.limits[1], target))
            return self._apply(name, target)

    def read(self, names) -> dict:
        """What the instruments say now, None for a controller that could not be read. Those not read because a
        sweep or an action started are left out."""
        values: dict = {}
        todo = [n for n in names if is_readable(self._bench.controllers[n])]
        while todo:
            try:
                with self._panel_turn("read"):
                    start = time.monotonic()
                    while todo and not self._waiting["set"] and (not self._waiting["run"] or time.monotonic() - start < READ_BUDGET):
                        name = todo.pop(0)
                        try:
                            values[name] = self._read(name)
                        except Exception:
                            self._readings.pop(name, None)
                            values[name] = None
            except ControlRefused:
                break
        return values

    def current(self, name: str):
        """Where a controller is, as far as is known without asking the instrument; None if nothing is known.

        This is the value last set, by whoever set it. A reading replaces it only once a reading had agreed with that
        value and a later one does not: then it was changed outside orchid. (Until one agrees, the instrument may
        still be on its way there, a magnet for example, or read a little off for good.)
        """
        ctrl = self._bench.controllers[name]
        was_set, reading = ctrl.last_set, self._readings.get(name)
        if was_set is None:
            return reading
        if reading is None or self._agree(ctrl, reading, was_set) or self._reached.get(name) != was_set:
            return was_set
        return reading

    def differs(self, name: str, a, b) -> bool:
        """True if two values of a controller are more than a reading's noise apart."""
        if a is None or b is None:
            return a is not b
        return not self._agree(self._bench.controllers[name], a, b)

    # ── internals ─────────────────────────────────────────────────────

    def _apply(self, name: str, value):
        self._bench[name] = value                               # through the bench: a monitor records the change
        applied = self._bench.controllers[name].last_set
        return value if applied is None else applied

    def _read(self, name: str):
        ctrl = self._bench.controllers[name]
        value = ctrl.get()
        if is_number(ctrl):
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{name} reads {value}")
        elif value is None:
            raise ValueError(f"{name} reads nothing")
        self._readings[name] = value
        if ctrl.last_set is not None and self._agree(ctrl, value, ctrl.last_set):
            self._reached[name] = ctrl.last_set
        return value

    @staticmethod
    def _agree(ctrl: ControllerBase, a, b) -> bool:
        if not is_number(ctrl):
            return a == b
        span = ctrl.limits[1] - ctrl.limits[0] if ctrl.limits is not None else math.inf
        tolerance = span / 2000 if math.isfinite(span) else 1e-3 * max(abs(a), abs(b))
        return abs(a - b) <= tolerance

    def _may_go(self, who: str) -> bool:
        if self._busy:
            return False
        if who == "run":                                        # after a sample, a waiting panel goes first
            return not (self._last == "run" and (self._waiting["set"] or self._waiting["read"]))
        if self._waiting["run"] and self._last != "run":        # after a panel, a waiting sample goes first
            return False
        return who == "set" or not self._waiting["set"]         # changes before readings

    def _take(self, who: str) -> bool:
        with self._turn:
            if not self._may_go(who):
                return False
            self._busy, self._last = True, who
            return True

    def _give_back(self) -> None:
        with self._turn:
            self._busy = False
            self._turn.notify_all()

    @contextmanager
    def _panel_turn(self, who: str):
        with self._turn:
            self._waiting[who] += 1
            try:
                # an action may be a quick one in a hook: a change waits for it, readings can come later
                self._turn.wait_for(lambda: self._sweeps or (who == "read" if self._actions else self._may_go(who)))
            finally:
                self._waiting[who] -= 1
            if self._sweeps or self._actions:
                raise ControlRefused(self.refusal())
            self._busy, self._last = True, who
        try:
            yield
        finally:
            self._give_back()
