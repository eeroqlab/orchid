"""Actions: named commands of a bench that have no value to read back, such as a pulse that loads electrons.

``bench.do("load electrons")`` runs one, from a notebook, a hook or the control panel. This module holds what an action
is and what is written down about it while it runs; the bench (bench.py) defines and runs them, the runner (runner.py)
puts what they did into the run's events.yaml.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable

__all__ = ["Action", "ActionRun", "current", "finish", "refuse_run", "running"]


@dataclass
class Action:
    """A command of the bench. ``last`` says how it ended the last time: ``{"time", "duration", "error"}``, where
    ``time`` is when it started and ``error`` is None if it worked."""

    name: str
    func: Callable[[], Any]
    ask_first: bool = False
    last: dict | None = field(default=None, repr=False)

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"an action needs a name, not {self.name!r}")
        if not callable(self.func):
            raise ValueError(f"action {self.name!r}: {self.func!r} is not a function")
        try:
            params = inspect.signature(self.func).parameters.values()
        except (TypeError, ValueError):
            return                                              # some built-in functions do not say
        needs = [p.name for p in params if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)]
        if needs:
            raise ValueError(f"action {self.name!r}: an action takes no arguments, but the function needs {', '.join(needs)}. "
                             "Keep a value that changes in a controller")


class ActionRun:
    """What an action does while it runs: the controllers it sets, in order, and the actions it calls."""

    def __init__(self, bench, name: str):
        self.bench, self.name = bench, name
        self.set: list[tuple[str, Any]] = []
        self.calls: list[str] = []
        self._quiet, self._last = 0, {}

    def note(self, name: str, value) -> None:
        """A controller was set. During a ramp only the last value of each counts."""
        value = getattr(value, "item", lambda: value)()         # a numpy number as a plain one
        if self._quiet:
            self._last.pop(name, None)
            self._last[name] = value
        else:
            self.set.append((name, value))

    @contextmanager
    def quiet(self):
        """A ramp (``bench.suppress_events()``): write down where it ended, also if it did not get to its end."""
        self._quiet += 1
        try:
            yield
        finally:
            self._quiet -= 1
            if not self._quiet:
                self.set += self._last.items()
                self._last = {}


# The action this code runs in. A new thread starts without one, so what a panel or another notebook thread sets
# meanwhile is not taken for the action's.
_running: contextvars.ContextVar[ActionRun | None] = contextvars.ContextVar("orchid_action", default=None)


def current(bench) -> ActionRun | None:
    """The bench's action that the calling code is part of, or None."""
    run = _running.get()
    return run if run is not None and run.bench is bench else None


def refuse_run() -> None:
    """Raise RuntimeError if the calling code is part of an action: a run cannot be started from one."""
    run = _running.get()
    if run is not None:
        raise RuntimeError(f"action {run.name!r} cannot start a run. Start it from the notebook, and use the action in its hooks")


@contextmanager
def running(bench, action: Action):
    """Run ``action`` inside. The outermost action tells the bench what it did, for the run's log."""
    outer = current(bench)
    began, clock, error = time.time(), time.monotonic(), None
    if outer is not None:
        outer.calls.append(action.name)
        run = outer
    else:
        run = ActionRun(bench, action.name)
        token = _running.set(run)
    try:
        yield
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        raise
    finally:
        duration = round(time.monotonic() - clock, 3)
        action.last = {"time": began, "duration": duration, "error": error}
        if outer is None:
            _running.reset(token)
            entry = {"kind": "action", "param": action.name, "value": "failed" if error else "done", "time": began,
                     "duration": duration}
            if error:
                entry["error"] = error
            entry["set"] = [list(pair) for pair in run.set]
            if run.calls:
                entry["calls"] = run.calls
            bench._log_action(entry)


def finish(awaitable):
    """The result of an async action, waited for from code that is not async."""
    async def wait():
        return await awaitable

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(wait())
    # a loop runs here already (Jupyter's, or a hook's): use one in another thread, still as part of the action
    context, out = contextvars.copy_context(), {}

    def work():
        try:
            out["result"] = context.run(asyncio.run, wait())
        except BaseException as exc:
            out["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join()
    if "error" in out:
        raise out["error"]
    return out["result"]
