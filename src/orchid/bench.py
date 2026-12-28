"""Bench — the lab bench configuration holding instruments, controllers, and readouts."""

from __future__ import annotations

import functools
import inspect
import textwrap
import time as _time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
from zarro import TrailingDim

from . import actions as _actions
from .instrument import InstrumentAdapter
from .controller import (
    DataKind, Controller, ControllerBase, PhysicalController, VirtualController,
    ControllerKind, LimitPolicy, Readout, PhysicalReadout, VirtualReadout, require_numbers,
)


def _func_source(func) -> str | None:
    """Return a best-effort source string for *func* (informational only).

    Tries ``inspect.getsource()`` first — works for named functions and for
    lambdas defined in Jupyter cells (IPython keeps cell source in memory via
    ``linecache``).  Falls back to the qualified name if source is unavailable.
    Returns ``None`` for ``None`` input.
    """
    if func is None:
        return None
    try:
        src = inspect.getsource(func)
        return textwrap.dedent(src).strip()
    except (OSError, TypeError):
        pass
    try:
        return func.__qualname__
    except AttributeError:
        return repr(func)


_CHOICES_NOTE = "What the instrument gets for each choice cannot be saved; re-register manually after load."


def _choices_for_yaml(ctrl) -> list | dict | None:
    """A toggle's or a choice's ``choices`` as plain YAML, or None if the instrument gets something YAML cannot hold
    (an enum of its driver, say)."""
    if ctrl.choices is None:
        return None
    if not all(isinstance(sent, (str, int, float, bool)) for sent in ctrl.choices.values()):
        return None
    if ctrl.kind == ControllerKind.CHOICE and all(type(value) is type(sent) and value == sent for value, sent in ctrl.choices.items()):
        return list(ctrl.choices)
    return dict(ctrl.choices)


def _dims_for_yaml(dims: list[TrailingDim] | None) -> list[dict] | None:
    """Trailing dimensions as plain YAML: name, and unit / data_units / values where they are set."""
    if dims is None:
        return None
    out = []
    for d in dims:
        entry: dict = {"name": d.name}
        if d.unit is not None:
            entry["unit"] = d.unit
        if d.data_units is not None:
            entry["data_units"] = list(d.data_units)
        if d.values is not None:
            entry["values"] = list(d.values) if isinstance(d.values, list) else np.asarray(d.values, dtype=float).tolist()
        out.append(entry)
    return out


def _saved_axes(rcfg: dict) -> tuple[str | None, list[TrailingDim] | None, bool]:
    """The unit and trailing dimensions of a saved readout, and whether the file used the old format.

    Files saved before dimensions were TrailingDim objects described layers with ``contains`` (a list of
    labels, with the dimensions after the layer axis in ``trailing_dims``), per-layer units as a list
    ``unit``, and ``units`` instead of ``data_units``; a ``contains`` string was only a description.
    """
    unit, contains, raw = rcfg.get("unit"), rcfg.get("contains"), rcfg.get("trailing_dims")
    old = contains is not None or isinstance(unit, list) or any(isinstance(d, dict) and "units" in d for d in raw or [])
    dims = []
    for entry in raw or []:
        entry = dict(entry)
        if "units" in entry:
            entry["data_units"] = entry.pop("units")
        dims.append(entry)
    shape = tuple(rcfg.get("shape") or ())
    if isinstance(contains, list) and shape and shape[0] == len(contains) and not any(d.get("name") == "component" for d in dims):
        dims.insert(0, {"name": "component", "values": list(contains)})
    if isinstance(unit, list):
        layer = next((d for d in dims if d.get("name") == "component"), None)
        if layer is not None and layer.get("data_units") is None and len(unit) == len(layer.get("values") or []):
            layer["data_units"] = list(unit)
        unit = None
    if raw is None and not dims:
        return unit, None, old
    return unit, [TrailingDim(d["name"], unit=d.get("unit"), data_units=d.get("data_units"), values=d.get("values"))
                  for d in dims], old


def _refuse_contains(where: str, name: str, contains) -> None:
    """``contains`` was removed: say what to write instead."""
    if isinstance(contains, (list, tuple)):
        raise TypeError(
            f"{where}({name!r}): contains was removed. Name the layers as a trailing dimension: "
            f"trailing_dims=[TrailingDim(\"component\", values={list(contains)!r}), ...] "
            "(one TrailingDim per trailing axis, in order; from orchid import TrailingDim)"
        )
    raise TypeError(
        f"{where}({name!r}): contains was removed, and a description has no replacement: "
        "the readout's name, unit and trailing_dims describe it"
    )


_REMOVED = object()      # default of the removed `contains` argument, to recognise it was given


@dataclass
class Bench:
    """Container for all instruments, controllers, and readouts.

    Acts as the "lab bench" configuration passed to procedures.

    Parameters
    ----------
    data_root : str or Path
        Root directory where experiment data will be saved.
    metadata : dict
        User metadata (sample name, operator, etc.).
    fridge : str, optional
        The fridge (or setup) this bench measures on, e.g. ``"iceox"``. Every run records it in
        ``procedure.yaml`` and ``metadata.yaml``. Data usually lives in a folder per fridge
        (``data_root="data/2026-12-06/iceox"``); the runner does not build that path itself.
    save_controllers : bool
        Whether every saved run reads all controllers once as it starts and keeps their values in ``metadata.yaml``
        (default ``True``). Turn it off if reading them all takes too long.
    """

    data_root: str | Path = "./data"
    metadata: dict = field(default_factory=dict)
    fridge: str | None = None
    save_controllers: bool = True

    instruments: dict[str, InstrumentAdapter] = field(default_factory=dict, init=False)
    controllers: dict[str, ControllerBase] = field(default_factory=dict, init=False)
    readouts: dict[str, PhysicalReadout | VirtualReadout] = field(default_factory=dict, init=False)

    # Stubs — entries skipped during Bench.load() that need manual re-registration
    # Each value: {"kind": "controller"|"readout", "unit", "limits",
    #              "limit_policy", "get_func_src", "set_func_src"}
    _stubs: dict = field(default_factory=dict, init=False, repr=False)

    # Event log — active only during run_monitor(); None when idle
    _event_log: list | None = field(default=None, init=False, repr=False)
    _event_callback: Callable | None = field(default=None, init=False, repr=False)

    # The live endpoint's publisher — set by serve(); the runner streams every run to it
    _publisher: Any = field(default=None, init=False, repr=False)
    _server: Any = field(default=None, init=False, repr=False)

    # What a control panel sets and reads through (see bench_control.py); the runner tells it about its runs
    _control: Any = field(default=None, init=False, repr=False, compare=False)

    # Event suppression flag — set by suppress_events() during bulk operations
    _suppress_events: bool = field(default=False, init=False, repr=False)

    # Gate arrays registered via add_gate_array()
    _gate_arrays: dict = field(default_factory=dict, init=False, repr=False)

    # Named commands (see actions.py), and the runs that want to know when one has run
    actions: dict[str, _actions.Action] = field(default_factory=dict, init=False)
    _action_logs: list = field(default_factory=list, init=False, repr=False)

    # The runner warns once per bench when a saved run has no fridge to record
    _fridge_warned: bool = field(default=False, init=False, repr=False)

    def __post_init__(self):
        from .bench_control import BenchControl

        self.data_root = Path(self.data_root)
        self._control = BenchControl(self)
        if self.fridge is not None:
            if not isinstance(self.fridge, str) or not self.fridge.strip():
                raise ValueError(f"fridge must be a non-empty name, not {self.fridge!r}")
            self.fridge = self.fridge.strip()

    def serve(self, port: int | None = None, **options):
        """Start the live endpoint: viewers on this machine can follow every run of this bench.

        Listens on localhost only (port 8765, or ``$ORCHID_PORT``, or ``port``); viewers need the token
        in ``~/.orchid/token``. Returns the server; calling this again while serving returns the same one.
        Fails with :class:`~orchid.live.server.EndpointError` if the port is taken, for example by
        another bench that is serving. Stop with :meth:`stop_serving`.
        """
        from .bench_publisher import BenchPublisher
        from .live.server import EndpointServer

        if self._server is not None and self._server.running:
            return self._server
        publisher = BenchPublisher()
        server = EndpointServer(publisher, port=port, **options).start()
        self._publisher, self._server = publisher, server
        return server

    def stop_serving(self) -> None:
        """Stop the live endpoint and disconnect its viewers. Does nothing if it is not serving."""
        server, self._server, self._publisher = self._server, None, None
        if server is not None:
            server.close()

    def add_instrument(
        self,
        name: str,
        instrument: Any,
        backend: str = "auto",
        *,
        class_path: str | None = None,
        args: list | None = None,
        kwargs: dict | None = None,
    ):
        """Register an instrument.

        Parameters
        ----------
        name : str
            Unique name for the instrument.
        instrument : Any
            The raw driver object.
        backend : str
            "pymeasure", "qcodes", "custom", or "auto" (auto-detect).
        class_path : str, optional
            Full importable class path, e.g.
            ``"pymeasure.instruments.keithley.Keithley2400"``.
            Auto-detected from ``type(instrument)`` if omitted; instruments
            defined in ``__main__`` produce a stub with a warning.
        args : list, optional
            Positional arguments originally passed to the instrument
            constructor.  Stored for :py:meth:`save` / :py:meth:`load`.
        kwargs : dict, optional
            Keyword arguments originally passed to the instrument constructor.
        """
        if backend == "auto":
            adapter = InstrumentAdapter.auto(name, instrument)
        elif backend == "pymeasure":
            adapter = InstrumentAdapter.from_pymeasure(name, instrument)
        elif backend == "qcodes":
            adapter = InstrumentAdapter.from_qcodes(name, instrument)
        else:
            adapter = InstrumentAdapter.from_custom(name, instrument)

        # Build connection_info for serialisation
        if class_path is None:
            cls = type(instrument)
            class_path = f"{cls.__module__}.{cls.__qualname__}"
        adapter.connection_info = {
            "class": class_path,
            "args": list(args) if args else [],
            "kwargs": dict(kwargs) if kwargs else {},
        }
        self.instruments[name] = adapter

    def add_controller(
        self,
        name: str,
        instrument: InstrumentAdapter | str | None = None,
        attr: str | None = None,
        get_func=None,
        set_func=None,
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
        kind: ControllerKind | str = ControllerKind.NUMBER,
        choices: list | dict | None = None,
    ):
        """Register a control parameter: a number, a toggle (on / off) or a choice from a list.

        Usage::

            bench.add_controller("Vgt", instrument="yoko", attr="voltage", unit="V", limits=(-1, 1))
            bench.add_controller("RF", kind="toggle", instrument="vna", attr="rf_output")
            bench.add_controller("coupling", kind="choice", choices=["AC", "DC"], instrument="lockin", attr="coupling")

        Parameters
        ----------
        name : str
            Short label, e.g. "Vgt".
        instrument : InstrumentAdapter or str, optional
            Instrument or its registered name.
        attr : str, optional
            Attribute name on the instrument.
        get_func, set_func : callable, optional
            Custom getter/setter (override instrument access).
        unit : str, optional
            Physical unit.
        limits : tuple[float, float], optional
            Inclusive bounds for the controller.
        limit_policy : LimitPolicy
            How to handle controller limit violations.
        kind : {"number", "toggle", "choice"}
            What the value is. A toggle is set with True / False (or "on" / "off"), a choice with one of ``choices``.
            Neither has limits, and neither can be swept.
        choices : list or dict, optional
            For a choice: the values, or ``{value: what the instrument gets}``. For a toggle whose instrument does not
            take True and False: ``{True: "ON", False: "OFF"}``.
        """
        if isinstance(instrument, str):
            instrument = self.instruments[instrument]
        ctrl = PhysicalController(
            name=name,
            instrument=instrument,
            attr=attr,
            get_func=get_func,
            set_func=set_func,
            unit=unit,
            limits=limits,
            limit_policy=limit_policy,
            kind=kind,
            choices=choices,
        )
        self._not_an_action(name)
        self.controllers[name] = ctrl

    def add_virtual_controller(
        self,
        name: str,
        binding: dict[str, float] | Callable[[float], dict[str, float]],
        *,
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
        initial: float = float("nan"),
    ) -> None:
        """Register a virtual controller that dispatches to physical controllers.

        Two binding modes:

        **Linear** — pass a ``dict`` mapping target controller names to scale
        factors.  ``bench["VP1"] = v`` calls ``target.set(factor * v)`` for
        each entry::

            bench.add_virtual_controller("VP1", binding={"P1": 1.0, "B1": -0.3})

        **Callable** — pass a function ``f(v) -> dict[str, float]`` for
        arbitrary (non-linear) mappings::

            bench.add_virtual_controller(
                "VB",
                binding=lambda v: {"B1": v, "B2": v + 0.05 * v**2},
            )

        Virtual controllers cache the last value written; ``bench["VP1"]``
        returns that cached setpoint (or ``nan`` if never set).  They can
        appear as sweep controllers in :class:`~orchid.procedure.Sweep` and
        their limits apply to the *virtual* value before dispatch.

        Parameters
        ----------
        name : str
            Name for the virtual controller.
        binding : dict[str, float] or callable
            Linear weights or arbitrary mapping function.
        unit : str, optional
            Unit for the virtual controller. If omitted, inferred from
            bound controllers (linear binding only).
        limits : tuple[float, float], optional
            Inclusive bounds applied to the virtual value before dispatch.
        limit_policy : LimitPolicy
            How to handle virtual-value limit violations.
        initial : float, optional
            Seed value for the setpoint cache.  Pass the known hardware state
            to avoid a ``nan`` warning on the first ``get()``.
        """
        if callable(binding):
            target_names: list[str] = []
        else:
            target_names = list(binding.keys())
            missing = [n for n in target_names if n not in self.controllers]
            if missing:
                raise KeyError(
                    f"add_virtual_controller {name!r}: unknown targets {missing}"
                )
            self._check_no_cycle(name, target_names)
            require_numbers("a virtual controller can only move numbers", [self.controllers[n] for n in target_names])

        if unit is None and not callable(binding):
            units = list(dict.fromkeys(
                self.controllers[n].unit
                for n in binding
                if self.controllers[n].unit
            ))
            unit = units[0] if units else None

        self._not_an_action(name)
        self.controllers[name] = VirtualController(
            name=name,
            binding=binding,
            registry=self.controllers,
            unit=unit,
            limits=limits,
            limit_policy=limit_policy,
            initial=initial,
        )

    def _check_no_cycle(self, new_name: str, target_names: list[str]) -> None:
        """Raise ValueError if adding new_name → targets would create a cycle."""
        def deps(ctrl_name: str) -> list[str]:
            ctrl = self.controllers.get(ctrl_name)
            if isinstance(ctrl, VirtualController) and not callable(ctrl._binding):
                return list(ctrl._binding.keys())
            return []

        def dfs(node: str, visiting: set[str]) -> None:
            if node == new_name:
                raise ValueError(
                    f"add_virtual_controller {new_name!r}: binding would create a cycle"
                )
            if node in visiting:
                return
            visiting.add(node)
            for dep in deps(node):
                dfs(dep, visiting)

        for target in target_names:
            dfs(target, set())

    def add_controller_binding(
        self,
        name: str,
        gate_names: list[str],
        *,
        unit: str | None = None,
        limits: tuple[float, float] | None = None,
        limit_policy: LimitPolicy = LimitPolicy.WARN,
    ) -> None:
        """Register a virtual controller that mirrors multiple controllers at weight 1.

        Sets all bound controllers to the same value. Equivalent to
        ``add_virtual_controller(name, binding={g: 1.0 for g in gate_names})``.

        Parameters
        ----------
        name : str
            Name for the virtual controller.
        gate_names : list[str]
            Existing controller names to bind.
        unit : str, optional
            Unit for the virtual controller. If omitted, inferred from bound
            controllers.
        """
        if not gate_names:
            raise ValueError("add_controller_binding requires at least one controller")
        self.add_virtual_controller(
            name,
            binding={g: 1.0 for g in gate_names},
            unit=unit,
            limits=limits,
            limit_policy=limit_policy,
        )

    def add_readout(
        self,
        name: str,
        kind: DataKind | str,
        get_func=None,
        instrument: "InstrumentAdapter | str | None" = None,
        attr: str | None = None,
        shape: tuple[int, ...] | None = None,
        unit: str | None = None,
        trailing_dims: list[TrailingDim] | None = None,
        contains=_REMOVED,
    ):
        """Register a measurement readout.

        Supply either ``get_func`` **or** ``instrument + attr``.  The
        ``instrument + attr`` form is fully serializable by
        :py:meth:`save` / :py:meth:`load`.

        Parameters
        ----------
        name : str
            Label, e.g. "S21".
        kind : DataKind or str
            "scalar", "trace", or "image".
        get_func : callable, optional
            Function that acquires and returns the measurement.
        instrument : InstrumentAdapter or str, optional
            Instrument or its registered name.
        attr : str, optional
            Attribute name on the instrument.
        shape : tuple, optional
            Trailing shape for trace/image readouts.
        unit : str, optional
            Physical unit of the measured data. Layers with different units (a VNA's
            magnitude and phase) give theirs as ``data_units`` of the layer dimension.
        trailing_dims : list of TrailingDim, optional
            The axes of a trace or image readout, one :class:`TrailingDim` per trailing axis,
            in order (fewer entries describe the first axes)::

                trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]),
                               TrailingDim("freq", unit="Hz", values=freqs)]

            They are stored with each run. After changing the instrument (center, span),
            change the values without registering again::

                bench.readouts["S21"].update(trailing_dims={"freq": freqs})

        contains :
            Removed: layers are a ``TrailingDim("component", values=[...])``. Giving it raises
            ``TypeError`` with the line to write instead.
        """
        if contains is not _REMOVED:
            _refuse_contains("add_readout", name, contains)
        if isinstance(kind, str):
            kind = DataKind(kind)
        if isinstance(instrument, str):
            instrument = self.instruments[instrument]
        readout = Readout(
            name=name,
            kind=kind,
            get_func=get_func,
            instrument=instrument,
            attr=attr,
            shape=shape,
            unit=unit,
            trailing_dims=trailing_dims,
        )
        self.readouts[name] = readout

    def add_virtual_readout(
        self,
        name: str,
        sources: list[str],
        transform: Callable,
        *,
        kind: DataKind | str = DataKind.SCALAR,
        shape: tuple[int, ...] | None = None,
        unit: str | None = None,
        setup: Callable[[], None] | None = None,
        trailing_dims: list[TrailingDim] | None = None,
        contains=_REMOVED,
    ) -> VirtualReadout:
        """Register a derived readout computed from physical readout data.

        The runner measures all physical readouts first, then — for each
        virtual readout — optionally calls ``setup()``, re-reads sources if
        needed, then calls ``transform``.  This keeps derived quantities
        (fits, unit conversions, etc.) in the same dataset as the raw data.

        All ``sources`` must be :class:`PhysicalReadout` entries registered
        on this bench — virtual-to-virtual chaining is not supported.  When
        used in a procedure, every source must also be listed in
        ``proc.readouts``; the runner validates this at setup time.

        Parameters
        ----------
        name : str
            Label for the derived readout.
        sources : list of str
            Names of physical readouts whose data is passed to ``transform``.
        transform : callable
            ``f(data: dict) -> Any``.  The dict contains ``{source: value}``
            for each listed source.  May be a coroutine function.
        kind : DataKind or str
            "scalar", "trace", or "image".
        shape : tuple, optional
            Trailing shape for trace/image outputs. Required for non-scalar.
        unit : str, optional
            Physical unit of the computed result.
        setup : callable or None, optional
            Zero-argument callable (sync or async) invoked by the runner
            **before** the sources are re-read for this virtual readout.
            Use it to reconfigure instruments prior to acquisition::

                def narrow_span():
                    bench["vna_start"] = bench["vna_center"] - 5e6
                    bench["vna_stop"]  = bench["vna_center"] + 5e6

                bench.add_virtual_readout("res_fit", ..., setup=narrow_span)

        trailing_dims : list of TrailingDim, optional
            Axes of a trace or image result, as for :py:meth:`add_readout`.
        contains :
            Removed, as for :py:meth:`add_readout`.

        Returns
        -------
        VirtualReadout
            The registered readout object.

        Examples
        --------
        ::

            def fit_dip(data):
                mag = data["S21"][1]   # mag row from IMAGE readout
                return float(np.min(mag))

            bench.add_virtual_readout(
                "res_depth",
                sources=["S21"],
                transform=fit_dip,
                kind=DataKind.SCALAR,
                unit="dB",
            )
        """
        if contains is not _REMOVED:
            _refuse_contains("add_virtual_readout", name, contains)
        if isinstance(kind, str):
            kind = DataKind(kind)
        missing = [s for s in sources if s not in self.readouts]
        if missing:
            raise KeyError(
                f"add_virtual_readout {name!r}: source readouts not in bench: {missing}"
            )
        non_physical = [s for s in sources if isinstance(self.readouts[s], VirtualReadout)]
        if non_physical:
            raise ValueError(
                f"add_virtual_readout {name!r}: sources must be PhysicalReadouts, "
                f"virtual-to-virtual chaining is not supported: {non_physical}"
            )
        vrd = VirtualReadout(
            name=name,
            kind=kind,
            sources=sources,
            transform=transform,
            shape=shape,
            unit=unit,
            setup=setup,
            trailing_dims=trailing_dims,
        )
        self.readouts[name] = vrd
        return vrd

    def remove_instrument(self, name: str) -> None:
        """Remove an instrument and the controllers that use it (readouts are left in place).

        Parameters
        ----------
        name : str
            Name of the instrument to remove.
        """
        if name not in self.instruments:
            raise KeyError(f"No instrument named {name!r}")
        adapter = self.instruments.pop(name)
        # Remove controllers that reference this instrument (virtual controllers have no instrument)
        to_remove = [
            pname for pname, p in self.controllers.items()
            if getattr(p, "instrument", None) is adapter
        ]
        for pname in to_remove:
            del self.controllers[pname]
        if to_remove:
            print(f"Removed dependent controllers: {to_remove}")

    def remove_controller(self, name: str) -> None:
        """Remove a controller.

        Parameters
        ----------
        name : str
            Name of the controller to remove.
        """
        if name not in self.controllers:
            raise KeyError(f"No controller named {name!r}")
        del self.controllers[name]

    def remove_readout(self, name: str) -> None:
        """Remove a readout.

        Parameters
        ----------
        name : str
            Name of the readout to remove.
        """
        if name not in self.readouts:
            raise KeyError(f"No readout named {name!r}")
        del self.readouts[name]

    def __getitem__(self, name: str):
        """Get current value of a controller or readout.

        Usage::

            bench["Vgt"]       # reads voltage from instrument
            bench["lockin_X"]  # reads lockin X channel
        """
        if name in self.controllers:
            return self.controllers[name].get()
        if name in self.readouts:
            rd = self.readouts[name]
            if isinstance(rd, VirtualReadout):
                if rd.setup is not None:
                    rd.setup()
                data = {src: self.readouts[src].read() for src in rd.sources}
                return rd.compute(data)
            return rd.read()
        raise KeyError(f"No controller or readout named {name!r}")

    def __setitem__(self, name: str, value) -> None:
        """Set a controller value.

        Usage::

            bench["Vgt"] = 0.4   # sets voltage on instrument
        """
        if name in self.controllers:
            ctrl = self.controllers[name]
            ctrl.set(value)
            action = _actions.current(self)
            if action is not None:          # part of what the action did, not an event of its own
                action.note(name, ctrl.last_set)
                return
            if ctrl.kind != ControllerKind.NUMBER:
                value = ctrl.last_set       # "on" is recorded as True
            if not self._suppress_events:
                self._log_event({"time": _time.time(), "param": name, "value": value})
        else:
            raise KeyError(f"No controller named {name!r}")

    def _start_event_log(self, on_event: Callable | None = None) -> None:
        """Start recording controller change events.

        Called by ExperimentRunner at the start of a monitor run.
        """
        self._event_log = []
        self._event_callback = on_event

    def _stop_event_log(self) -> list:
        """Stop recording and return the collected events.

        Called by ExperimentRunner at the end of a monitor run.
        """
        log = self._event_log or []
        self._event_log = None
        self._event_callback = None
        return log

    def suppress_events(self):
        """Context manager: temporarily suppress bench event logging.

        Use this around bulk operations (e.g. ramps) to avoid flooding the
        monitor event log with intermediate steps.  Re-entrant: nested calls
        are safe.

        Example
        -------
        >>> with bench.suppress_events():
        ...     for v in np.linspace(0, 1, 100):
        ...         bench["Vgt"] = v
        ...         time.sleep(0.01)
        >>> # one event can be emitted manually afterwards if desired
        """
        from contextlib import contextmanager

        @contextmanager
        def _ctx():
            action = _actions.current(self)
            if action is not None:          # the action writes down where the ramp ended
                with action.quiet():
                    yield
                return
            prev = self._suppress_events
            self._suppress_events = True
            try:
                yield
            finally:
                self._suppress_events = prev

        return _ctx()

    def _fire_event(self, param: str, value) -> None:
        """Fire one event entry unconditionally, bypassing the suppress flag.

        Does not call ``controller.set`` — only appends to the event log and
        triggers the callback.  No-op when no monitor is running.

        Used by :class:`~orchid.gate_array.GateArray` to emit a single
        summary event per channel after a ramp completes.
        """
        if _actions.current(self) is None:
            self._log_event({"time": _time.time(), "param": param, "value": value})

    def _log_event(self, entry: dict) -> None:
        """Add an entry to the event log and tell the viewers; does nothing when no monitor is running."""
        if self._event_log is None:
            return
        if isinstance(entry["value"], np.generic):      # YAML and JSON only take plain numbers
            entry["value"] = entry["value"].item()
        self._event_log.append(entry)
        if self._event_callback is not None:
            try:
                self._event_callback(entry)
            except Exception as e:
                import warnings
                warnings.warn(f"Event callback error for {entry['param']!r}: {e}")

    # ── Actions ───────────────────────────────────────────────────────

    def add_action(self, name: str, func: Callable[[], Any], *, ask_first: bool = False) -> None:
        """Define a named command that has no value to read back, such as a pulse or a short sequence.

        Usage::

            bench.add_action("load electrons", awg.trigger)
            bench.do("load electrons")

        A run that is going writes down each time the action runs (``events.yaml``). Defining a name again replaces
        the action.

        Parameters
        ----------
        name : str
            Name of the action. It can't be the name of a controller.
        func : callable
            The function to run, normal or async. It takes no arguments; keep a value that changes in a controller.
        ask_first : bool
            If True, the control panel asks before it runs the action. ``bench.do`` never asks.
        """
        action = _actions.Action(name, func, ask_first=bool(ask_first))
        if name in self.controllers:
            raise ValueError(f"{name!r} is a controller; an action needs a name of its own")
        self.actions[name] = action

    def action(self, name: str, *, ask_first: bool = False):
        """Decorator: define the function below as an action (see :meth:`add_action`).

        Usage::

            @bench.action("load electrons")
            def load():
                bench["Vbg"] = bench["V_load"]
                awg.trigger()
                bench["Vbg"] = 0.35

        Calling ``load()`` is then the same as ``bench.do("load electrons")``.
        """
        if not isinstance(name, str):
            raise ValueError('an action needs a name: @bench.action("load electrons")')

        def define(func):
            self.add_action(name, func, ask_first=ask_first)
            if inspect.iscoroutinefunction(func):
                @functools.wraps(func)
                async def run():
                    return await self.ado(name)
            else:
                @functools.wraps(func)
                def run():
                    return self.do(name)
            return run

        return define

    def do(self, name: str):
        """Run an action and wait until it is done. An error in it is raised here, after it was written down; what the
        action had set by then stays as it is. Returns what the action's function returns."""
        action = self._action(name)
        with self._control.action(name), _actions.running(self, action):
            result = action.func()
            return _actions.finish(result) if inspect.isawaitable(result) else result

    async def ado(self, name: str):
        """:meth:`do` for async code: an async action does not block the event loop."""
        action = self._action(name)
        with self._control.action(name), _actions.running(self, action):
            result = action.func()
            return await result if inspect.isawaitable(result) else result

    def remove_action(self, name: str) -> None:
        """Remove an action."""
        self._action(name)
        del self.actions[name]

    def _action(self, name: str) -> _actions.Action:
        if name not in self.actions:
            have = ", ".join(repr(n) for n in self.actions) or "none"
            raise KeyError(f"No action named {name!r}. Defined: {have}")
        return self.actions[name]

    def _not_an_action(self, name: str) -> None:
        if name in self.actions:
            raise ValueError(f"{name!r} is an action; a controller needs a name of its own")

    def _log_action(self, entry: dict) -> None:
        """An action has run: tell the runs that are going."""
        for log in list(self._action_logs):
            try:
                log(dict(entry))
            except Exception as e:
                import warnings
                warnings.warn(f"Could not write down that {entry['param']!r} ran: {e}", stacklevel=2)

    # ── Gate arrays ───────────────────────────────────────────────────

    @property
    def gate_arrays(self) -> dict:
        """Registered :class:`~orchid.gate_array.GateArray` instances."""
        return self._gate_arrays

    def add_gate_array(self, name: str, channels: list[str], *, ramp: float | None = None) -> "GateArray":
        """Register a gate array and return it.

        Parameters
        ----------
        name : str
            Identifier for this array (used as key in ``bench.gate_arrays``).
        channels : list[str]
            Ordered list of controller names to include.  All must already be
            registered on this bench.
        ramp : float, optional
            Speed of this array's ramps, in the channels' unit per second (``0.1`` is 0.1 V/s for voltages). The channel
            that moves furthest goes at this speed, the others arrive with it. With a speed, ``apply_preset`` ramps
            instead of jumping. Change it later with ``gates.ramp_speed``.

        Adding an array again, or after :meth:`load` could not restore it, keeps the presets it had.

        Returns
        -------
        GateArray
            The newly created (and registered) array.

        Raises
        ------
        KeyError
            If any channel name is not a registered controller.

        Example
        -------
        >>> gates = bench.add_gate_array("gates", ["P1", "B1", "B2", "ST"])
        >>> gates.ramp({"P1": -0.4}, steps=100)
        """
        from .gate_array import GateArray

        missing = [c for c in channels if c not in self.controllers]
        if missing:
            raise KeyError(
                f"Controller(s) not found in bench: {missing}. "
                "Register them with add_controller() first."
            )
        ga = GateArray(self, channels, name=name, ramp=ramp)
        known = self._gate_arrays[name]._presets if name in self._gate_arrays else self._stub_array(name).get("presets")
        if known:
            ga._presets.update(known)
            print(f"GateArray {name!r}: kept its {len(known)} preset(s)")
        self._gate_arrays[name] = ga
        return ga

    def _stub_array(self, name: str) -> dict:
        """What :meth:`load` found out about a gate array that it could not (fully) restore."""
        stub = self._stubs.get(name, {})
        return stub if stub.get("kind") == "gate_array" else {}

    def snapshot(
        self,
        names: list[str] | None = None,
        *,
        include_readouts: bool = False,
    ) -> None:
        """Print a table of current parameter and readout values.

        By default only controllers are read — readouts can involve slow
        instrument acquisitions (lock-in time constants, VNA sweeps, etc.)
        and are excluded unless explicitly requested.

        Parameters
        ----------
        names : list of str, optional
            If given, read exactly these controllers/readouts (by name).
            If None, read all controllers and, if ``include_readouts=True``,
            all readouts too.
        include_readouts : bool
            If True, include all registered readouts when ``names`` is None.
            Ignored when an explicit ``names`` list is supplied.
        """
        from tabulate import tabulate as _tabulate

        if names is None:
            names = list(self.controllers.keys())
            if include_readouts:
                names += list(self.readouts.keys())

        rows = []
        for name in names:
            if name in self.controllers:
                p = self.controllers[name]
                try:
                    val = p.get()
                except Exception as e:
                    val = f"ERR: {e}"
                kind = "ctrl" if p.kind == ControllerKind.NUMBER else str(p.kind)
                among = " | ".join(map(str, p.choices)) if p.kind == ControllerKind.CHOICE else ""
                rows.append([name, kind, val, p.unit or "", p.limits or among])
            elif name in self.readouts:
                r = self.readouts[name]
                if isinstance(r, VirtualReadout):
                    try:
                        src_data = {s: self.readouts[s].read() for s in r.sources}
                        val = r.compute(src_data)
                        if r.kind.value == "trace":
                            val = "[...]"
                        elif r.kind.value == "image":
                            val = "[[...]]"
                    except Exception as e:
                        val = f"ERR: {e}"
                    rows.append([name, f"virtual / {r.kind.value}", val, r.unit or "", f"sources={r.sources}"])
                else:
                    try:
                        val = r.read()
                    except Exception as e:
                        val = f"ERR: {e}"
                    # Compact display for large array readouts
                    if r.kind.value == "trace" and not isinstance(val, str):
                        val = "[...]"
                    elif r.kind.value == "image" and not isinstance(val, str):
                        val = "[[...]]"
                    rows.append([name, f"read / {r.kind.value}", val, r.unit or "", "N/A"])
            else:
                rows.append([name, "?", "NOT FOUND", ""])

        print(_tabulate(rows, headers=["Name", "Type", "Value", "Unit", "Limits"],
                        tablefmt="simple"))

    # ── Persistence ───────────────────────────────────────────────────

    def save(self, path: "str | Path") -> None:
        """Save bench configuration to a YAML file.

        Instruments are stored by class path + constructor args so they can
        be re-instantiated without any ``eval``.  Controllers and
        ``instrument + attr`` readouts are fully round-tripped.  Custom
        ``get_func`` / ``set_func`` callables and ``__main__`` instrument
        classes cannot be serialized; a comment stub is emitted and a
        warning is printed.

        Parameters
        ----------
        path : str or Path
            Destination ``.yaml`` file.
        """
        import yaml

        config: dict = {
            "bench": {
                "data_root": str(self.data_root),
                "fridge": self.fridge,
                "metadata": dict(self.metadata),
                **({} if self.save_controllers else {"save_controllers": False}),
            },
            "instruments": {},
            "controllers": {},
            "readouts": {},
        }

        # ── instruments ───────────────────────────────────────────────
        for iname, adapter in self.instruments.items():
            ci = adapter.connection_info
            class_path: str | None = ci.get("class")
            is_main = (not class_path) or class_path.startswith("__main__.")
            entry: dict = {
                "class": None if is_main else class_path,
                "args": ci.get("args", []),
                "kwargs": ci.get("kwargs", {}),
                "backend": adapter.backend,
            }
            if is_main:
                entry["_note"] = (
                    f"Class {class_path!r} is not importable. "
                    "Set 'class' to the full module path before calling Bench.load()."
                )
                import warnings
                warnings.warn(
                    f"Bench.save: instrument {iname!r} class {class_path!r} is "
                    "defined in __main__ and cannot be auto-loaded. "
                    "Update the 'class' field in the saved YAML manually.",
                    stacklevel=2,
                )
            config["instruments"][iname] = entry

        # ── controllers ───────────────────────────────────────────────
        import warnings as _warnings
        for cname, ctrl in self.controllers.items():
            lim = list(ctrl.limits) if ctrl.limits is not None else None
            base_meta: dict = {
                "unit": ctrl.unit,
                "limits": lim,
                "limit_policy": str(ctrl.limit_policy),
            }
            if ctrl.kind != ControllerKind.NUMBER:
                base_meta["kind"] = str(ctrl.kind)
                if ctrl.choices is not None:
                    base_meta["choices"] = _choices_for_yaml(ctrl)

            if isinstance(ctrl, VirtualController):
                if callable(ctrl._binding):
                    entry = {
                        "virtual": True,
                        "binding": None,
                        **base_meta,
                        "_note": "Callable binding — re-register manually after load.",
                    }
                    src = _func_source(ctrl._binding)
                    if src is not None:
                        entry["binding_src"] = src
                    _warnings.warn(
                        f"Bench.save: virtual controller {cname!r} has a callable "
                        "binding that cannot be serialized. A stub will be saved.",
                        stacklevel=2,
                    )
                else:
                    entry = {
                        "virtual": True,
                        "binding": dict(ctrl._binding),
                        **base_meta,
                    }
                    import math as _math
                    if not _math.isnan(ctrl._last_value):
                        entry["last_value"] = ctrl._last_value
                config["controllers"][cname] = entry

            elif base_meta.get("choices", ()) is None:
                config["controllers"][cname] = {
                    "instrument": None,
                    "attr": None,
                    **base_meta,
                    "choices": list(ctrl.choices),
                    "_note": _CHOICES_NOTE,
                }
                _warnings.warn(f"Bench.save: what {cname!r} sends for its choices cannot be saved. A stub will be saved.",
                               stacklevel=2)

            elif ctrl.instrument is not None and ctrl.attr is not None:
                instr_name = next(
                    (n for n, a in self.instruments.items() if a is ctrl.instrument),
                    None,
                )
                config["controllers"][cname] = {
                    "instrument": instr_name,
                    "attr": ctrl.attr,
                    **base_meta,
                }
            else:
                entry = {
                    "instrument": None,
                    "attr": None,
                    **base_meta,
                    "_note": "Custom get_func/set_func — re-register manually after load.",
                }
                src_get = _func_source(ctrl.get_func)
                src_set = _func_source(ctrl.set_func)
                if src_get is not None:
                    entry["get_func_src"] = src_get
                if src_set is not None:
                    entry["set_func_src"] = src_set
                config["controllers"][cname] = entry

        # ── readouts ──────────────────────────────────────────────────
        import warnings as _ro_warnings
        for rname, ro in self.readouts.items():
            base: dict = {
                "kind": str(ro.kind),
                "shape": list(ro.shape) if ro.shape is not None else None,
                "unit": ro.unit,
                "trailing_dims": _dims_for_yaml(ro.trailing_dims),
            }
            if isinstance(ro, VirtualReadout):
                vro_entry: dict = {
                    **base,
                    "virtual": True,
                    "sources": list(ro.sources),
                    "_note": "Virtual readout — transform cannot be serialized. Re-register manually after load.",
                }
                src_transform = _func_source(ro.transform)
                if src_transform is not None:
                    vro_entry["transform_src"] = src_transform
                config["readouts"][rname] = vro_entry
                _ro_warnings.warn(
                    f"Bench.save: virtual readout {rname!r} transform cannot be serialized. "
                    "A stub will be saved.",
                    stacklevel=2,
                )
            elif ro.instrument is not None and ro.attr is not None:
                instr_name = next(
                    (n for n, a in self.instruments.items() if a is ro.instrument),
                    None,
                )
                config["readouts"][rname] = {
                    **base,
                    "instrument": instr_name,
                    "attr": ro.attr,
                }
            else:
                ro_entry: dict = {
                    **base,
                    "instrument": None,
                    "attr": None,
                    "_note": "Custom get_func — re-register manually after load.",
                }
                src_get = _func_source(ro.get_func)
                if src_get is not None:
                    ro_entry["get_func_src"] = src_get
                config["readouts"][rname] = ro_entry

        # ── gate arrays with their presets ─────
        arrays = {name: {"channels": list(ga._channels), "ramp": ga.ramp_speed,
                         "presets": {p: dict(values) for p, values in ga._presets.items()}}
                  for name, ga in self._gate_arrays.items()}
        for name in self._stubs:            # not added again since load(): do not lose its presets
            if name not in arrays and self._stub_array(name).get("presets"):
                arrays[name] = {key: self._stubs[name][key] for key in ("channels", "ramp", "presets")}
        if arrays:
            config["gate_arrays"] = arrays

        if self.actions:
            config["actions"] = {
                name: {"ask_first": action.ask_first, "func_src": _func_source(action.func),
                       "_note": "Define the action again after load."}
                for name, action in self.actions.items()
            }

        path = Path(path)
        with open(path, "w") as f:
            yaml.dump(config, f, default_flow_style=False,
                      allow_unicode=True, sort_keys=False)
        print(f"Bench saved → {path}")

    @classmethod
    def load(cls, path: "str | Path") -> "Bench":
        """Load a bench configuration from a YAML file saved by :py:meth:`save`.

        Instruments are instantiated by importing their class and calling it
        with the stored ``args`` / ``kwargs``.  Controllers and
        ``instrument + attr`` readouts are wired automatically.

        Entries that cannot be auto-loaded (custom ``get_func``/``set_func``,
        ``__main__`` instruments, failed connections) are collected silently as
        *stubs* — call :py:meth:`show_stubs` after loading to review them.

        Parameters
        ----------
        path : str or Path
            Source ``.yaml`` file (produced by :py:meth:`save`).
        """
        import importlib
        import yaml

        path = Path(path)
        with open(path) as f:
            config = yaml.safe_load(f)

        bench_cfg = config.get("bench", {})
        bench = cls(
            data_root=bench_cfg.get("data_root", "./data"),
            metadata=bench_cfg.get("metadata", {}),
            fridge=bench_cfg.get("fridge"),
            save_controllers=bench_cfg.get("save_controllers", True),
        )

        failed_instruments: set[str] = set()

        # ── instruments ───────────────────────────────────────────────
        for iname, icfg in config.get("instruments", {}).items():
            class_path = icfg.get("class")
            if not class_path:
                bench._stubs[iname] = {
                    "kind": "instrument",
                    "reason": "no class path (stub) — update YAML and reload",
                    "class": None,
                    "args": icfg.get("args", []),
                    "kwargs": icfg.get("kwargs", {}),
                }
                failed_instruments.add(iname)
                continue
            try:
                module_path, cls_name = class_path.rsplit(".", 1)
                module = importlib.import_module(module_path)
                instrument_cls = getattr(module, cls_name)
                i_args = icfg.get("args") or []
                i_kwargs = icfg.get("kwargs") or {}
                driver = instrument_cls(*i_args, **i_kwargs)
                bench.add_instrument(
                    iname, driver,
                    backend=icfg.get("backend", "auto"),
                    class_path=class_path,
                    args=i_args,
                    kwargs=i_kwargs,
                )
            except Exception as exc:
                bench._stubs[iname] = {
                    "kind": "instrument",
                    "reason": f"connection failed: {exc}",
                    "class": class_path,
                    "args": icfg.get("args", []),
                    "kwargs": icfg.get("kwargs", {}),
                }
                failed_instruments.add(iname)

        # ── controllers ───────────────────────────────────────────────
        all_ctrl_cfgs = config.get("controllers", {})
        physical_cfgs = {n: c for n, c in all_ctrl_cfgs.items() if not c.get("virtual")}
        virtual_cfgs  = {n: c for n, c in all_ctrl_cfgs.items() if c.get("virtual")}

        def _what(ccfg) -> dict:
            """The kind and choices of a stub that is a toggle or a choice."""
            return {"controller_kind": ccfg["kind"], "choices": ccfg.get("choices")} if ccfg.get("kind") else {}

        # Physical controllers first
        for cname, ccfg in physical_cfgs.items():
            instr_name = ccfg.get("instrument")
            attr = ccfg.get("attr")
            raw_limits = ccfg.get("limits")

            if not instr_name or not attr:
                bench._stubs[cname] = {
                    "kind": "controller",
                    "reason": "choices could not be saved" if ccfg.get("_note") == _CHOICES_NOTE else "custom get_func/set_func",
                    "unit": ccfg.get("unit"),
                    "limits": raw_limits,
                    "limit_policy": ccfg.get("limit_policy", "warn"),
                    "get_func_src": ccfg.get("get_func_src"),
                    "set_func_src": ccfg.get("set_func_src"),
                    **_what(ccfg),
                }
                continue
            if instr_name in failed_instruments:
                bench._stubs[cname] = {
                    "kind": "controller",
                    "reason": f"instrument {instr_name!r} not loaded",
                    "unit": ccfg.get("unit"),
                    "limits": raw_limits,
                    "limit_policy": ccfg.get("limit_policy", "warn"),
                    **_what(ccfg),
                }
                continue
            bench.add_controller(
                cname,
                instrument=instr_name,
                attr=attr,
                unit=ccfg.get("unit"),
                limits=tuple(raw_limits) if raw_limits is not None else None,
                limit_policy=LimitPolicy(ccfg.get("limit_policy", "warn")),
                kind=ccfg.get("kind", "number"),
                choices=ccfg.get("choices"),
            )

        # Virtual controllers second — dependency-ordered so chains load correctly.
        # Repeat passes until all are resolved or no progress is made.
        pending = dict(virtual_cfgs)
        while pending:
            progress = False
            for cname, ccfg in list(pending.items()):
                binding = ccfg.get("binding")
                raw_limits = ccfg.get("limits")

                if binding is None:
                    # Callable binding — cannot restore, becomes a stub
                    bench._stubs[cname] = {
                        "kind": "controller",
                        "reason": "callable virtual binding — re-register manually",
                        "unit": ccfg.get("unit"),
                        "limits": raw_limits,
                        "limit_policy": ccfg.get("limit_policy", "warn"),
                        "binding_src": ccfg.get("binding_src"),
                    }
                    del pending[cname]
                    progress = True
                    continue

                # Check all targets are already registered
                missing = [t for t in binding if t not in bench.controllers]
                if missing:
                    continue  # retry after other virtuals load

                try:
                    import math as _math
                    _last_val = ccfg.get("last_value", float("nan"))
                    bench.add_virtual_controller(
                        cname,
                        binding={k: float(v) for k, v in binding.items()},
                        unit=ccfg.get("unit"),
                        limits=tuple(raw_limits) if raw_limits is not None else None,
                        limit_policy=LimitPolicy(ccfg.get("limit_policy", "warn")),
                        initial=float(_last_val),
                    )
                except Exception as exc:
                    bench._stubs[cname] = {
                        "kind": "controller",
                        "reason": f"virtual load failed: {exc}",
                        "unit": ccfg.get("unit"),
                        "limits": raw_limits,
                        "binding": binding,
                    }
                del pending[cname]
                progress = True

            if not progress:
                # Remaining entries have unresolvable targets
                for cname, ccfg in pending.items():
                    missing = [t for t in (ccfg.get("binding") or {})
                               if t not in bench.controllers]
                    bench._stubs[cname] = {
                        "kind": "controller",
                        "reason": f"virtual targets not available: {missing}",
                        "unit": ccfg.get("unit"),
                        "limits": ccfg.get("limits"),
                        "binding": ccfg.get("binding"),
                    }
                break

        # ── readouts ──────────────────────────────────────────────────
        old_format = []
        for rname, rcfg in config.get("readouts", {}).items():
            unit, dims, was_old = _saved_axes(rcfg)
            if was_old:
                old_format.append(rname)
            rcfg = {**rcfg, "unit": unit, "trailing_dims": _dims_for_yaml(dims)}
            if rcfg.get("virtual"):
                bench._stubs[rname] = {
                    "kind": "readout",
                    "reason": "virtual readout — transform not serializable, re-register manually",
                    "readout_kind": rcfg.get("kind", "scalar"),
                    "unit": rcfg.get("unit"),
                    "shape": rcfg.get("shape"),
                    "sources": rcfg.get("sources", []),
                    "transform_src": rcfg.get("transform_src"),
                    "trailing_dims": rcfg.get("trailing_dims"),
                }
                continue

            instr_name = rcfg.get("instrument")
            attr = rcfg.get("attr")

            if not instr_name or not attr:
                bench._stubs[rname] = {
                    "kind": "readout",
                    "reason": "custom get_func",
                    "readout_kind": rcfg.get("kind", "scalar"),
                    "unit": rcfg.get("unit"),
                    "shape": rcfg.get("shape"),
                    "get_func_src": rcfg.get("get_func_src"),
                    "trailing_dims": rcfg.get("trailing_dims"),
                }
                continue
            if instr_name in failed_instruments:
                bench._stubs[rname] = {
                    "kind": "readout",
                    "reason": f"instrument {instr_name!r} not loaded",
                    "readout_kind": rcfg.get("kind", "scalar"),
                    "unit": rcfg.get("unit"),
                    "shape": rcfg.get("shape"),
                    "trailing_dims": rcfg.get("trailing_dims"),
                }
                continue
            raw_shape = rcfg.get("shape")
            bench.add_readout(
                rname,
                kind=rcfg.get("kind", "scalar"),
                instrument=instr_name,
                attr=attr,
                shape=tuple(raw_shape) if raw_shape is not None else None,
                unit=unit,
                trailing_dims=dims,
            )
        if old_format:
            print(f"Bench.load: {', '.join(old_format)} saved in the old format (contains / list units / units) "
                  "were translated to TrailingDim; call bench.save() again to update the file.")

        # ── gate arrays ───────────────────────────────────────────────
        for ga_name, ga_cfg in config.get("gate_arrays", {}).items():
            channels = ga_cfg.get("channels", [])
            valid = [c for c in channels if c in bench.controllers]
            ramp, presets = ga_cfg.get("ramp"), ga_cfg.get("presets") or {}
            if valid:
                bench.add_gate_array(ga_name, valid, ramp=ramp)._presets.update(presets)
            if len(valid) < len(channels):
                missing = [c for c in channels if c not in bench.controllers]
                bench._stubs[ga_name] = {
                    "kind": "gate_array",
                    "reason": f"missing controller(s): {missing}",
                    "channels": channels,
                    "ramp": ramp,
                    "presets": presets,
                }

        for aname, acfg in (config.get("actions") or {}).items():
            bench._stubs[aname] = {
                "kind": "action",
                "reason": "define it again",
                "ask_first": acfg.get("ask_first", False),
                "func_src": acfg.get("func_src"),
            }

        n_stubs = len(bench._stubs)
        stub_hint = f"  ·  {n_stubs} stub{'s' if n_stubs != 1 else ''} — call bench.show_stubs()" if n_stubs else ""
        print(f"Bench loaded ← {path}{stub_hint}")
        return bench

    # ── Stub inspection ───────────────────────────────────────────────

    @property
    def stubs(self) -> dict:
        """Raw dict of entries that could not be auto-loaded.

        Keys are names (instrument / controller / readout).  Each value is a
        dict with at least ``"kind"`` and ``"reason"``.  Controller stubs also
        carry ``"get_func_src"`` / ``"set_func_src"`` when source was recorded
        at :py:meth:`save` time.
        """
        return dict(self._stubs)

    def show_stubs(self, *, full_source: bool = False) -> None:
        """Print a formatted summary of entries that need manual re-registration.

        Parameters
        ----------
        full_source : bool
            If ``False`` (default), source strings are truncated to their first
            line (≤ 72 chars) so the table stays compact.  Pass ``True`` to
            print every line of recorded source.
        """
        from tabulate import tabulate as _tabulate

        if not self._stubs:
            print("No stubs — all entries loaded successfully.")
            return

        def _fmt_src(src: str | None) -> str:
            if not src:
                return "—"
            if full_source:
                return src
            first = src.split("\n")[0]
            return first[:72] + ("…" if len(first) > 72 or "\n" in src else "")

        rows = []
        for name, stub in self._stubs.items():
            kind = stub.get("kind", "?")
            reason = stub.get("reason", "")

            if kind == "instrument":
                rows.append([name, kind, reason, "—", "—"])

            elif kind == "controller":
                meta_parts = [stub["controller_kind"]] if stub.get("controller_kind") else []
                if stub.get("choices"):
                    meta_parts.append(f"choices={stub['choices']}")
                if stub.get("unit"):
                    meta_parts.append(stub["unit"])
                lims = stub.get("limits")
                if lims:
                    meta_parts.append(f"{lims[0]}…{lims[1]}")
                meta = "  ".join(meta_parts) or "—"
                get_s = _fmt_src(stub.get("get_func_src"))
                set_s = _fmt_src(stub.get("set_func_src"))
                rows.append([name, kind, reason, meta, f"get: {get_s}\nset: {set_s}"])

            elif kind == "readout":
                meta_parts = [stub.get("readout_kind", "scalar")]
                if stub.get("unit"):
                    meta_parts.append(stub["unit"])
                if stub.get("shape"):
                    meta_parts.append(str(tuple(stub["shape"])))
                meta = "  ".join(meta_parts)
                get_s = _fmt_src(stub.get("get_func_src"))
                rows.append([name, kind, reason, meta, f"get: {get_s}"])

            elif kind == "gate_array":
                channels = stub.get("channels", [])
                meta = f"{len(channels)} ch: {channels}"
                if stub.get("ramp"):
                    meta += f"  ramp={stub['ramp']}"
                if stub.get("presets"):
                    meta += f"  {len(stub['presets'])} preset(s)"
                rows.append([name, kind, reason, meta, "—"])

            elif kind == "action":
                rows.append([name, kind, reason, "asks first" if stub.get("ask_first") else "—", _fmt_src(stub.get("func_src"))])

        print(_tabulate(rows,
                        headers=["Name", "Kind", "Reason", "Info", "Source (hint)"],
                        tablefmt="simple",
                        maxcolwidths=[None, None, None, None, 72]))
        if not full_source and any(
            (s.get("get_func_src") or "") + (s.get("set_func_src") or "") + (s.get("func_src") or "")
            for s in self._stubs.values()
        ):
            print("  (pass full_source=True to see complete source)")

    def __repr__(self) -> str:
        return (
            f"Bench("
            f"{len(self.instruments)} instruments, "
            f"{len(self.controllers)} controllers, "
            f"{len(self.readouts)} readouts)"
        )
