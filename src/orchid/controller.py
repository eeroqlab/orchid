"""Controller and Readout classes — the bridge between instruments and experiments."""

from __future__ import annotations

import abc
import asyncio
import inspect
import math
import warnings
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Callable, NamedTuple

import numpy as np
from zarro import DataKind, ReadoutSpecs, TrailingDim

from .instrument import InstrumentAdapter


class LimitPolicy(StrEnum):
    """How to respond when a set value exceeds the controller limits.

    WARN  : clamp the value, emit a warning on the first violation per run,
            then log further violations silently.
    RAISE : raise ValueError immediately — use for hard safety limits.
    LOG   : clamp silently and record every violation; inspect via
            ``controller.limit_log`` after the experiment.
    """
    WARN  = "warn"
    RAISE = "raise"
    LOG   = "log"


class ControllerKind(StrEnum):
    """What a controller's value is.

    NUMBER : a number, with an optional unit and limits (the default).
    TOGGLE : on or off (``True`` / ``False``).
    CHOICE : one of a fixed list.
    """
    NUMBER = "number"
    TOGGLE = "toggle"
    CHOICE = "choice"


_ON, _OFF = ("on", "true", "1"), ("off", "false", "0")


def _unwrap(value):
    """A numpy number, string or bool as the Python one."""
    return value.item() if isinstance(value, np.generic) else value


def _same(a, b) -> bool:
    """True if an instrument's answer ``a`` means ``b``: numbers may differ by rounding, text by spaces around it."""
    a, b = _unwrap(a), _unwrap(b)
    if isinstance(a, str) and isinstance(b, str):
        return a.strip() == b.strip()
    numbers = [isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b)]
    if all(numbers):
        return math.isclose(a, b, rel_tol=1e-6)
    return type(a) is type(b) and a == b


class LimitEntry(NamedTuple):
    """One limit-violation record.

    Attributes
    ----------
    index : tuple
        Sweep index at the time of the violation, e.g. ``(42,)`` for 1D
        or ``(3, 17)`` for 2D. Empty tuple ``()`` for manual/monitor calls.
    requested : float
        The value that was requested.
    clamped : float
        The value that was actually applied after clamping.
    """
    index: tuple
    requested: float
    clamped: float


# ══════════════════════════════════════════════════════════════════════
#  ControllerBase — shared identity, limits, and bookkeeping
# ══════════════════════════════════════════════════════════════════════

class ControllerBase(abc.ABC):
    """Abstract base for all controller types.

    Holds shared state (name, unit, limits, limit log) and enforces the
    ``set`` / ``aset`` interface.  Subclasses implement the actual
    dispatch to hardware (:class:`PhysicalController`) or to other
    controllers (:class:`VirtualController`).
    """

    kind: ControllerKind = ControllerKind.NUMBER

    def __init__(
        self,
        name: str,
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
    ) -> None:
        self.name = name
        self.unit = unit
        self.limits = limits
        self.limit_policy = limit_policy
        # Runtime state — not included in repr/eq
        self._limit_hit: bool = False
        self._last_set: float | None = None     # the value last applied, by whoever set it
        self._limit_log: list[LimitEntry] = []
        self._sweep_index: tuple = ()   # set by runner before each aset()

    @property
    def last_set(self) -> float | bool | str | None:
        """The value last set through orchid (after limits), or None if it was never set."""
        return self._last_set

    # ── Limit helpers ─────────────────────────────────────────────────

    @property
    def limit_log(self) -> list[LimitEntry]:
        """All limit violations recorded since the last reset."""
        return list(self._limit_log)

    def clear_limit_log(self) -> None:
        """Reset violation log and warn-once flag. Called by the runner before each run."""
        self._limit_log = []
        self._limit_hit = False

    def _clamp(self, value: float) -> float:
        """Return value clamped to limits; record/warn/raise on violation."""
        if self.limits is None:
            return value
        lo, hi = self.limits
        clamped = max(lo, min(hi, value))
        if clamped == value:
            return value

        if self.limit_policy == LimitPolicy.RAISE:
            raise ValueError(
                f"Controller {self.name!r}: value {value} outside limits [{lo}, {hi}]"
            )

        entry = LimitEntry(index=self._sweep_index, requested=value, clamped=clamped)
        self._limit_log.append(entry)

        if self.limit_policy == LimitPolicy.WARN and not self._limit_hit:
            warnings.warn(
                f"Controller {self.name!r}: value {value} clamped to {clamped} "
                f"(limits [{lo}, {hi}]). Further violations logged silently.",
                stacklevel=3,
            )
            self._limit_hit = True

        return clamped

    # ── Abstract interface ─────────────────────────────────────────────

    @abc.abstractmethod
    def set(self, value: float) -> None:
        """Apply ``value`` (after clamping)."""

    @abc.abstractmethod
    async def aset(self, value: float) -> None:
        """Apply ``value`` asynchronously (after clamping)."""

    def get(self) -> Any:
        """Read current value.

        Raises ``RuntimeError`` for virtual controllers which have no
        readback path. Override in :class:`PhysicalController`.
        """
        raise RuntimeError(
            f"Controller {self.name!r} is a virtual controller and has no readback."
        )


# ══════════════════════════════════════════════════════════════════════
#  PhysicalController — wraps a real instrument channel
# ══════════════════════════════════════════════════════════════════════

class PhysicalController(ControllerBase):
    """A named control parameter mapped to an instrument channel.

    Provide either an ``instrument + attr`` pair or custom
    ``get_func`` / ``set_func`` callables.

    Parameters
    ----------
    name : str
        Short label, e.g. ``"Vgt"``, ``"fac"``.
    instrument : InstrumentAdapter, optional
        Instrument this controller belongs to.
    attr : str, optional
        Attribute name on the instrument.
    get_func : callable, optional
        Custom getter (overrides ``instrument.get``).
    set_func : callable, optional
        Custom setter (overrides ``instrument.set``).
    unit : str, optional
        Physical unit.
    limits : tuple[float, float] or None, optional
        ``(lo, hi)`` inclusive bounds. ``None`` means unconstrained.
    limit_policy : LimitPolicy, optional
        How to respond to limit violations. Default is ``WARN``.

    Examples
    --------
    >>> ctrl = PhysicalController("Vgt", set_func=qdac.ch01.set, get_func=qdac.ch01.get)
    >>> ctrl.set(-0.5)
    >>> ctrl.get()
    -0.5
    """

    def __init__(
        self,
        name: str,
        instrument: InstrumentAdapter | None = None,
        attr: str | None = None,
        get_func: Callable[[], Any] | None = None,
        set_func: Callable[[Any], None] | None = None,
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
        kind: ControllerKind | str = ControllerKind.NUMBER,
        choices: list | dict | None = None,
    ) -> None:
        super().__init__(name, unit=unit, limits=limits, limit_policy=limit_policy)
        try:
            self.kind = ControllerKind(kind)
        except ValueError:
            raise ValueError(f"Controller {name!r}: kind must be 'number', 'toggle' or 'choice', not {kind!r}") from None
        self.choices = self._checked_choices(choices)
        if instrument is None and get_func is None and set_func is None:
            raise ValueError(
                f"PhysicalController {name!r}: provide instrument+attr or get_func/set_func"
            )
        self.instrument = instrument
        self.attr = attr
        self.get_func = get_func
        self.set_func = set_func

    # ── Toggles and choices ───────────────────────────────────────────

    def _checked_choices(self, choices) -> dict | None:
        """``{value: what the instrument gets}``, or None (a number, or a toggle whose instrument takes True / False).
        Arguments that mean nothing for the kind are errors, so that none is silently ignored."""
        if self.kind is ControllerKind.NUMBER:
            if choices is not None:
                raise ValueError(f"{self.name} is a number: choices need kind=\"choice\"")
            return None
        if self.limits is not None or self.limit_policy != LimitPolicy.WARN:
            raise ValueError(f"{self.name} is a {self.kind}: limits don't apply")
        if self.kind is ControllerKind.TOGGLE:
            if self.unit is not None:
                raise ValueError(f"{self.name} is a toggle: it has no unit")
            if choices is None:
                return None
            if not isinstance(choices, dict) or [type(k) for k in choices] != [bool, bool]:
                raise ValueError(f"{self.name} is a toggle: choices say what the instrument gets, "
                                 'e.g. {True: "ON", False: "OFF"}')
            return dict(choices)
        if choices is None or isinstance(choices, (str, bytes)) or len(choices) == 0:
            raise ValueError(f"{self.name} is a choice: give the values to choose from, e.g. choices=[\"AC\", \"DC\"]")
        pairs = choices.items() if isinstance(choices, dict) else [(c, c) for c in choices]
        checked = {}
        for value, sent in pairs:
            value = _unwrap(value)
            if not isinstance(value, (str, int, float, bool)):
                raise ValueError(f"{self.name}: a choice must be text or a number, not {value!r}")
            if value in checked:
                raise ValueError(f"{self.name}: {value!r} is in choices twice")
            checked[value] = _unwrap(sent)
        return checked

    def check(self, value):
        """The value as this controller holds it: a number within the limits, True / False, or one of the choices.
        Raises ValueError for anything else."""
        if self.kind is ControllerKind.NUMBER:
            return self._clamp(float(value))
        value = _unwrap(value)
        if self.kind is ControllerKind.TOGGLE:
            state = self._on_or_off(value)
            if state is None:
                raise ValueError(f"{self.name} is a toggle: set it to True or False (or \"on\" / \"off\"), not {value!r}")
            return state
        for choice in self.choices:
            if _same(value, choice):
                return choice
        raise ValueError(f"{self.name} can be {', '.join(repr(c) for c in self.choices)}; not {value!r}")

    @staticmethod
    def _on_or_off(value) -> bool | None:
        if isinstance(value, (bool, int, float)):
            return bool(value) if value in (0, 1) else None
        text = value.strip().lower() if isinstance(value, str) else None
        return True if text in _ON else False if text in _OFF else None

    def _to_instrument(self, value):
        return value if self.choices is None else self.choices[value]

    def _from_instrument(self, answer):
        """What the instrument's answer means. A choice that is not in the list (picked at the instrument) is returned
        as the instrument gave it."""
        if self.kind is ControllerKind.NUMBER:
            return answer
        for value, sent in (self.choices or {}).items():
            if _same(answer, sent):
                return value
        answer = _unwrap(answer)
        if self.kind is ControllerKind.CHOICE:
            return answer
        state = self._on_or_off(answer)
        if state is None:
            raise ValueError(f"{self.name} reads {answer!r}, which is neither on nor off; "
                             'say what the instrument answers with choices={True: ..., False: ...}')
        return state

    # ── Public API ────────────────────────────────────────────────────

    def get(self) -> Any:
        """Read current value from instrument or get_func."""
        if self.get_func is not None:
            return self._from_instrument(self.get_func())
        if self.instrument is not None:
            return self._from_instrument(self.instrument.get(self.attr))
        raise RuntimeError(f"Controller {self.name!r} is set-only (no getter)")

    def set(self, value) -> None:
        """Check the value (clamp it to the limits, if any) and apply it."""
        value = self.check(value)
        sent = self._to_instrument(value)
        if self.set_func is not None:
            self.set_func(sent)
        elif self.instrument is not None and self.attr is not None:
            self.instrument.set(self.attr, sent)
        else:
            raise RuntimeError(f"Controller {self.name!r} is read-only (no setter)")
        self._last_set = value

    async def aget(self) -> Any:
        """Read current value asynchronously."""
        if self.get_func is not None:
            if inspect.iscoroutinefunction(self.get_func):
                return self._from_instrument(await self.get_func())
            return self._from_instrument(await asyncio.to_thread(self.get_func))
        return self._from_instrument(await self.instrument.aget(self.attr))

    async def aset(self, value) -> None:
        """Check the value (clamp it to the limits, if any) and apply it asynchronously."""
        value = self.check(value)
        sent = self._to_instrument(value)
        if self.set_func is not None:
            if inspect.iscoroutinefunction(self.set_func):
                await self.set_func(sent)
            else:
                await asyncio.to_thread(self.set_func, sent)
        elif self.instrument is not None and self.attr is not None:
            await self.instrument.aset(self.attr, sent)
        else:
            raise RuntimeError(f"Controller {self.name!r} is read-only (no setter)")
        self._last_set = value

    def __repr__(self) -> str:
        src = self.attr or "callable"
        if self.kind is not ControllerKind.NUMBER:
            among = f", choices={list(self.choices)}" if self.kind is ControllerKind.CHOICE else ""
            return f"PhysicalController({self.name!r}, {src}, kind={str(self.kind)!r}{among})"
        lim = f", limits={self.limits}" if self.limits is not None else ""
        return f"PhysicalController({self.name!r}, {src}, unit={self.unit!r}{lim})"


def require_numbers(where: str, controllers) -> None:
    """Raise ValueError if one of the controllers is a toggle or a choice: ``where`` only works with numbers."""
    for ctrl in controllers:
        if getattr(ctrl, "kind", ControllerKind.NUMBER) != ControllerKind.NUMBER:
            raise ValueError(f"{ctrl.name} is a {ctrl.kind}: {where}")


# ══════════════════════════════════════════════════════════════════════
#  VirtualController — dispatches to physical controllers via a binding
# ══════════════════════════════════════════════════════════════════════

class VirtualController(ControllerBase):
    """A controller that dispatches to physical controllers via a binding function.

    No hardware readback — ``get()`` returns the last value written (or ``nan``
    if never written).

    Two binding modes:

    **Linear** — ``binding`` is a ``dict[str, float]`` mapping each target
    controller name to a scale factor.  ``set(v)`` calls
    ``target.set(factor * v)`` for every entry::

        VirtualController("VP1", binding={"P1": 1.0, "P2": 0.5}, registry=...)

    **Callable** — ``binding`` is a function ``f(v) -> dict[str, float]``
    that maps the virtual value to a per-controller target dict::

        VirtualController("VP1",
            binding=lambda v: {"P1": np.tanh(v), "P2": v ** 2},
            registry=...)

    Parameters
    ----------
    name : str
        Short label, e.g. ``"VP1"``.
    binding : dict[str, float] or callable
        Linear weights or arbitrary mapping function.
    registry : dict[str, ControllerBase]
        Live reference to the bench's controller dict.  Target lookups
        happen at ``set`` time, so controllers added after construction
        are automatically available.
    unit : str, optional
        Physical unit.
    limits : tuple[float, float] or None, optional
        ``(lo, hi)`` bounds applied to the *virtual* value before dispatch.
    limit_policy : LimitPolicy, optional
        How to respond to limit violations. Default is ``WARN``.
    initial : float, optional
        Seed value for the setpoint cache returned by ``get()``.  Pass the
        known hardware state at construction to avoid a ``nan`` warning on
        the first read.  Defaults to ``nan``.

    Examples
    --------
    Cross-capacitance correction (linear)::

        bench.add_virtual_controller("VP1", binding={"P1": 1.0, "B1": -0.3})
        bench["VP1"] = -0.5   # → P1.set(-0.5), B1.set(0.15)

    Non-linear binding (callable)::

        bench.add_virtual_controller(
            "VB",
            binding=lambda v: {"B1": v, "B2": v + 0.05 * v**2},
        )
    """

    def __init__(
        self,
        name: str,
        binding: dict[str, float] | Callable[[float], dict[str, float]],
        registry: dict[str, ControllerBase],
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
        initial: float = np.nan,
    ) -> None:
        super().__init__(name, unit=unit, limits=limits, limit_policy=limit_policy)
        self._binding = binding
        self._registry = registry   # live reference — not a copy
        self._last_value: float = float(initial)

    @property
    def last_set(self) -> float | None:
        """The value last set (or ``initial``), or None if there is none."""
        return None if np.isnan(self._last_value) else self._last_value

    # ── Internal ──────────────────────────────────────────────────────

    def _resolve_targets(self, value: float) -> dict[str, float]:
        """Return {ctrl_name: target_value} for the given virtual value."""
        if callable(self._binding):
            return self._binding(value)
        return {name: coeff * value for name, coeff in self._binding.items()}

    # ── Public API ────────────────────────────────────────────────────

    def get(self) -> float:
        """Return the last value written to this controller.

        Raises a warning the first time it is called before any ``set()``.
        Pass ``initial=`` at construction to pre-seed the cache and suppress
        the warning.
        """
        if np.isnan(self._last_value):
            warnings.warn(
                f"VirtualController '{self.name}': get() called before first set(). "
                "Returning nan. Pass initial= at construction to suppress this warning.",
                stacklevel=2,
            )
        return self._last_value

    async def aget(self) -> float:
        """Async version of :meth:`get`."""
        return self.get()

    def set(self, value: float) -> None:
        """Clamp to virtual limits, cache the value, then dispatch to all bound controllers."""
        value = self._clamp(float(value))
        self._last_value = value
        for ctrl_name, ctrl_val in self._resolve_targets(value).items():
            self._registry[ctrl_name].set(ctrl_val)

    async def aset(self, value: float) -> None:
        """Clamp to virtual limits, cache the value, then set all bound controllers concurrently."""
        value = self._clamp(float(value))
        self._last_value = value
        targets = self._resolve_targets(value)
        await asyncio.gather(*[
            self._registry[name].aset(val)
            for name, val in targets.items()
        ])

    def __repr__(self) -> str:
        if callable(self._binding):
            binding_repr = f"callable({getattr(self._binding, '__name__', '?')})"
        else:
            binding_repr = "{" + ", ".join(f"{k}: {v}" for k, v in self._binding.items()) + "}"
        lim = f", limits={self.limits}" if self.limits is not None else ""
        return f"VirtualController({self.name!r}, binding={binding_repr}{lim})"


# Backward-compatible alias — existing code using Controller keeps working
Controller = PhysicalController


# ══════════════════════════════════════════════════════════════════════
#  Readout — read-only measurement channel
# ══════════════════════════════════════════════════════════════════════

def _dim_hint(readout: str, entry) -> str:
    """The error for a trailing_dims entry that is not a TrailingDim, with the line to write instead."""
    if isinstance(entry, dict) and isinstance(entry.get("name"), str):
        parts = [f'"{entry["name"]}"']
        if entry.get("unit") is not None:
            parts.append(f"unit={entry['unit']!r}")
        units = entry.get("data_units", entry.get("units"))
        if units is not None:
            parts.append(f"data_units={units!r}")
        if entry.get("values") is not None:
            parts.append("values=...")
        example = f"TrailingDim({', '.join(parts)})"
    else:
        example = 'TrailingDim("freq", unit="Hz", values=freqs)'
    return (f"Readout {readout!r}: trailing_dims entries must be TrailingDim objects (from orchid import TrailingDim), "
            f"e.g. {example}; got {type(entry).__name__}")


def _copy_dim(dim: TrailingDim) -> TrailingDim:
    """A TrailingDim with its own copy of the values: numbers as a float array, labels as a list."""
    values = dim.values
    if values is not None:
        values = list(values) if _is_labels(values) else np.array(values, dtype=float)
    data_units = None if dim.data_units is None else list(dim.data_units)
    return TrailingDim(dim.name, unit=dim.unit, data_units=data_units, values=values)


def _is_labels(values) -> bool:
    return isinstance(values, (list, tuple)) and len(values) > 0 and all(isinstance(v, str) for v in values)


class _TrailingDims:
    """Trailing axes of a readout (the frequency axis of a trace, the layers of an image) and how to change them.

    A readout with ``shape=(1601,)`` records 1601 numbers per point, but not what they belong to.
    ``trailing_dims`` says so, with one :class:`TrailingDim` per trailing axis, in order::

        trailing_dims=[TrailingDim("freq", unit="Hz", values=freqs)]

    Layers are a dimension too, usually named ``"component"``, with labels as values and, if the
    layers have different units, ``data_units``::

        shape=(2, 1601), trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]),
                                        TrailingDim("freq", unit="Hz", values=freqs)]

    Fewer entries than axes describe the first axes. The values are stored in the vault when a run
    starts. After changing the instrument, change them without registering the readout again::

        readout.update(trailing_dims={"freq": freqs})
    """

    _UPDATABLE = ("trailing_dims",)

    def _init_trailing_dims(self) -> None:
        if isinstance(self.unit, (list, tuple)):
            raise TypeError(
                f"Readout {self.name!r}: unit must be a single string or None; put the unit of each layer in the "
                f'layer dimension, e.g. TrailingDim("component", values=[...], data_units={list(self.unit)!r})'
            )
        dims = self.trailing_dims
        if dims is None:
            return
        if isinstance(dims, (TrailingDim, dict, str)) or not isinstance(dims, (list, tuple)):
            raise TypeError(
                f"Readout {self.name!r}: trailing_dims must be a list of TrailingDim, one per trailing axis in order, "
                f"e.g. [TrailingDim(\"freq\", unit=\"Hz\", values=freqs)]"
            )
        for entry in dims:
            if not isinstance(entry, TrailingDim):
                raise TypeError(_dim_hint(self.name, entry))
        copied = [_copy_dim(d) for d in dims]
        # the same rules as the vault: one entry per axis at most, sizes, data_units, distinct names
        ReadoutSpecs(name=self.name, kind=self.kind, unit=self.unit, shape=self.shape, trailing_dims=copied)
        self.trailing_dims = copied

    def _axis_length(self, position: int) -> int:
        return tuple(self.shape or ())[position]

    def _checked_values(self, dim: TrailingDim, values, n: int):
        """New values for ``dim``: labels for a dimension of labels, numbers otherwise; ``n`` of them."""
        if dim.values is not None:
            labels = _is_labels(dim.values)
        else:                                      # nothing registered yet: the new values decide
            labels = not isinstance(values, str) and _is_labels(list(values))
        if labels:
            values = [values] if isinstance(values, str) else list(values)
            if not all(isinstance(v, str) for v in values):
                raise ValueError(f"Readout {self.name!r}: {dim.name!r} holds labels; give {n} strings")
            if len(values) != n:
                raise ValueError(f"Readout {self.name!r}: {dim.name!r} has {len(values)} labels but the axis has {n}")
            return values
        try:
            array = np.array(values, dtype=float)  # a copy: later changes by the caller do not leak in
        except (TypeError, ValueError):
            raise ValueError(f"Readout {self.name!r}: the values of {dim.name!r} must be numbers") from None
        if array.shape != (n,):
            raise ValueError(
                f"Readout {self.name!r}: {dim.name!r} has {array.size} values but the trace axis has {n} points"
            )
        return array

    def update(self, **fields) -> None:
        """Change values of a readout that is already registered.

        Takes the same keyword names as ``add_readout``. Only ``trailing_dims`` can be
        updated for now, as ``{dimension name: new values}`` (numbers for an axis, labels for
        layers). The dimension must have been registered, and the number of values must match
        its axis. Nothing changes if any part is rejected. Runs started afterwards use the new
        values; a run that is already going, and runs already saved, keep theirs.
        """
        unknown = sorted(set(fields) - set(self._UPDATABLE))
        if unknown:
            raise TypeError(
                f"Readout {self.name!r}: cannot update {unknown}; updatable: {list(self._UPDATABLE)}"
            )
        if "trailing_dims" in fields:
            self._update_trailing_dims(fields["trailing_dims"])

    def _update_trailing_dims(self, values_by_dim: dict) -> None:
        if self.trailing_dims is None:
            raise ValueError(
                f"Readout {self.name!r} has no trailing_dims; "
                "register them with add_readout(trailing_dims=[TrailingDim(...)]) first"
            )
        index = {d.name: i for i, d in enumerate(self.trailing_dims)}
        missing = [k for k in values_by_dim if k not in index]
        if missing:
            raise ValueError(
                f"Readout {self.name!r} has no trailing dimension {missing[0]!r}; available: {list(index)}"
            )
        new = [_copy_dim(d) for d in self.trailing_dims]
        for name, values in values_by_dim.items():
            i = index[name]
            new[i] = replace(new[i], values=self._checked_values(new[i], values, self._axis_length(i)))
        self.trailing_dims = new

    def schema_trailing_dims(self, warn: bool = True) -> list[TrailingDim] | None:
        """The trailing dimensions to hand to zarro for a run that starts now (None: nothing registered)."""
        if self.trailing_dims is None:
            return None
        if warn:
            for d in self.trailing_dims:
                if d.values is None:
                    warnings.warn(
                        f"Readout {self.name!r}: trailing dimension {d.name!r} has no values, so this run "
                        f"stores none. Set them with readout.update(trailing_dims={{{d.name!r}: values}}).",
                        stacklevel=2,
                    )
        return [_copy_dim(d) for d in self.trailing_dims]

    def trailing_dims_summary(self) -> list[dict] | None:
        """Each registered dimension in short, for procedure.yaml: the range of an axis, the labels of layers."""
        if self.trailing_dims is None:
            return None
        summary = []
        for d in self.trailing_dims:
            if d.values is not None and _is_labels(d.values):
                entry = {"name": d.name, "n": len(d.values), "labels": list(d.values)}
                if d.data_units is not None:
                    entry["data_units"] = list(d.data_units)
            else:
                values = None if d.values is None else np.asarray(d.values, dtype=float)
                entry = {
                    "name": d.name, "unit": d.unit,
                    "n": None if values is None else int(values.size),
                    "min": None if values is None else float(values.min()),
                    "max": None if values is None else float(values.max()),
                }
            summary.append(entry)
        return summary

    def _dims_repr(self) -> str:
        if not self.trailing_dims:
            return ""
        parts = []
        for d in self.trailing_dims:
            if d.values is None:
                parts.append(f"{d.name}=<no values>")
            elif _is_labels(d.values):
                parts.append(f"{d.name}=[{', '.join(d.values)}]")
            else:
                values = np.asarray(d.values, dtype=float)
                parts.append(f"{d.name}={values.min():.4g}..{values.max():.4g} ({values.size} pts)")
        return ", " + ", ".join(parts)


@dataclass
class PhysicalReadout(_TrailingDims):
    """A read-only measurement channel backed by a real instrument.

    Supply either ``get_func`` **or** ``instrument + attr``; the latter is
    fully serializable by :py:meth:`Bench.save` / :py:meth:`Bench.load`.

    Parameters
    ----------
    name : str
        Label, e.g. "S21", "lockin_X".
    kind : DataKind
        SCALAR, TRACE, or IMAGE.
    get_func : callable, optional
        Function that acquires and returns the measurement data.
        Mutually exclusive with ``instrument + attr``.
    instrument : InstrumentAdapter, optional
        Instrument to read from.  Used together with ``attr``.
    attr : str, optional
        Attribute name on the instrument.  Used together with ``instrument``.
    shape : tuple, optional
        Trailing shape for TRACE (N,) or IMAGE (H, W). Required for non-scalar.
    unit : str, optional
        Physical unit of the measured data (one string; per-layer units go in a layer
        dimension's ``data_units``).
    trailing_dims : list of TrailingDim, optional
        One :class:`TrailingDim` per trailing axis, in order, e.g.
        ``[TrailingDim("freq", unit="Hz", values=freqs)]``; layers are a dimension named
        ``"component"`` with labels as values. See :class:`_TrailingDims`. Change the
        values later with :meth:`update`.
    """

    name: str
    kind: DataKind
    get_func: Callable[[], Any] | None = None
    instrument: InstrumentAdapter | None = None
    attr: str | None = None
    shape: tuple[int, ...] | None = None
    unit: str | None = None
    trailing_dims: list[TrailingDim] | None = field(default=None, compare=False)

    def __post_init__(self):
        has_func = self.get_func is not None
        has_instr = self.instrument is not None and self.attr is not None
        if not has_func and not has_instr:
            raise ValueError(
                f"Readout {self.name!r}: provide either get_func or instrument+attr"
            )
        if has_func and has_instr:
            raise ValueError(
                f"Readout {self.name!r}: provide get_func OR instrument+attr, not both"
            )
        if self.kind != DataKind.SCALAR and self.shape is None:
            raise ValueError(
                f"Readout {self.name!r}: shape is required for {self.kind} kind"
            )
        self._init_trailing_dims()

    def read(self) -> np.ndarray | float:
        """Acquire one measurement."""
        if self.get_func is not None:
            return self.get_func()
        return self.instrument.get(self.attr)

    async def aread(self) -> np.ndarray | float:
        if self.get_func is not None:
            if inspect.iscoroutinefunction(self.get_func):
                return await self.get_func()
            return await asyncio.to_thread(self.get_func)
        return await self.instrument.aget(self.attr)

    def __repr__(self) -> str:
        src = self.attr if self.attr else "callable"
        return f"PhysicalReadout({self.name!r}, {self.kind}, src={src!r}, shape={self.shape}{self._dims_repr()})"


@dataclass
class VirtualReadout(_TrailingDims):
    """A derived measurement channel computed from physical readout data.

    VirtualReadout has no hardware connection — it calls ``transform`` on a
    subset of already-measured data.  This is useful for fitting, unit
    conversion, or any derived quantity (e.g. extracting resonance frequency
    from a VNA trace).

    The runner always measures physical readouts first, then computes virtuals
    in the order they appear in ``proc.readouts``.  All ``sources`` must be
    listed explicitly in ``proc.readouts``; the runner raises ``ValueError``
    otherwise so the user has full control over what is recorded.

    No ``read()`` or ``aread()`` — use ``compute(data)`` / ``acompute(data)``.

    Parameters
    ----------
    name : str
        Label, e.g. "resonance_freq".
    kind : DataKind
        SCALAR, TRACE, or IMAGE.
    sources : list of str
        Names of physical readouts whose data is passed to ``transform``.
        Must be :class:`PhysicalReadout` entries (no virtual-to-virtual).
    transform : callable
        ``f(data: dict) -> Any`` where the dict contains ``{source: value}``
        for each source name.  May be a coroutine function.
    shape : tuple, optional
        Trailing shape for TRACE/IMAGE output. Required for non-scalar.
    unit : str, optional
        Physical unit of the computed result.
    setup : callable or None, optional
        Zero-argument callable (sync or async) invoked by the runner
        **before** the sources are read.  Use it to reconfigure instruments
        (change frequency span, time constant, averaging, etc.) so the
        source data is acquired with the desired settings.  The function
        can read bench controllers to make decisions conditionally::

            def narrow_span():
                center = bench["vna_center"]   # from previous broad scan
                bench["vna_start"] = center - 5e6
                bench["vna_stop"]  = center + 5e6

            bench.add_virtual_readout("res_fit", ..., setup=narrow_span)

    Examples
    --------
    Extract resonance frequency and linewidth from a VNA trace::

        def fit_resonance(data):
            f, mag = data["f_axis"], data["S21"]
            idx = np.argmin(mag)
            return np.array([f[idx], 0.1e6])  # freq, linewidth

        bench.add_virtual_readout(
            "res_fit",
            sources=["S21"],
            transform=fit_resonance,
            kind=DataKind.TRACE,
            shape=(2,),
            unit="Hz",
        )
    """

    name: str
    kind: DataKind
    sources: list[str]
    transform: Callable[[dict], Any]
    shape: tuple[int, ...] | None = None
    unit: str | None = None
    setup: Callable[[], None] | None = field(default=None, repr=False)
    trailing_dims: list[TrailingDim] | None = field(default=None, compare=False)

    def __post_init__(self):
        if self.kind != DataKind.SCALAR and self.shape is None:
            raise ValueError(
                f"VirtualReadout {self.name!r}: shape is required for {self.kind} kind"
            )
        self._init_trailing_dims()

    def compute(self, data: dict) -> Any:
        """Compute the virtual readout from a dict of source data."""
        subset = {src: data[src] for src in self.sources}
        return self.transform(subset)

    async def acompute(self, data: dict) -> Any:
        """Compute the virtual readout asynchronously."""
        if inspect.iscoroutinefunction(self.transform):
            subset = {src: data[src] for src in self.sources}
            return await self.transform(subset)
        return await asyncio.to_thread(self.compute, data)

    def __repr__(self) -> str:
        setup_str = f", setup={self.setup.__name__!r}" if self.setup is not None else ""
        return f"VirtualReadout({self.name!r}, {self.kind}, sources={self.sources}{setup_str}{self._dims_repr()})"


# Backward-compatible alias
Readout = PhysicalReadout
