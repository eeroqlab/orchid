"""ControlPanel — standalone Dash/DAQ instrument control UI."""

from __future__ import annotations

import math
import pathlib
import threading
import time
import uuid
from concurrent.futures import Future, TimeoutError as FutureTimeout
from typing import TYPE_CHECKING

from .bench_control import ControlRefused, is_number, is_readable

if TYPE_CHECKING:
    from .bench import Bench
    from .controller import Controller

_ASSETS_DIR = pathlib.Path(__file__).parent / "assets"

# One color per instrument group, cycling if more than 8
_GROUP_COLORS = [
    "#5bb4ff",
    "#5bd7a9",
    "#ffd23a",
    "#ff5d3b",
    "#c87cff",
    "#ff7dbf",
    "#ff9f43",
    "#00d2d3",
]


def _step_options(lo: float, hi: float) -> list[float]:
    """Return up to 4 logarithmically-spaced step options for [lo, hi]."""
    span = hi - lo
    if span <= 0:
        return [1.0]
    mag = 10 ** math.floor(math.log10(span))
    raw = [mag / 100, mag / 10, mag, mag * 10]
    opts = [o for o in raw if 0 < o < span]
    return opts[-4:] or [span / 100]


def _fmt_step(v: float) -> str:
    """Format a step value compactly: 0.001 → '1m', 1000 → '1k'."""
    if v <= 0:
        return f"{v:g}"
    if v >= 1e6:
        return f"{v / 1e6:g}M"
    if v >= 1e3:
        return f"{v / 1e3:g}k"
    if v >= 1:
        return f"{v:g}"
    if v >= 1e-3:
        m = v * 1e3
        return f"{m:g}m"
    if v >= 1e-6:
        u = v * 1e6
        return f"{u:g}μ"
    return f"{v:.2g}"


def _nice_marks(lo: float, hi: float) -> dict:
    """Labeled tick marks at nice intervals, skeleton style (+X for positive values).

    Targets ~5 ticks; rounds the interval to 1 / 2 / 5 × a power of 10.
    Returns a Dash marks dict: ``{value: {"label": str}}``.
    """
    span = hi - lo
    if span <= 0:
        return {lo: {"label": f"{lo:g}"}}

    raw = span / 5
    mag = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * mag:
            tick_step = factor * mag
            break
    else:
        tick_step = mag

    first = math.ceil(lo / tick_step - 1e-9) * tick_step
    ticks: list[float] = []
    v = first
    while v <= hi + tick_step * 1e-9:
        tv = round(v, 10)
        if lo - tick_step * 0.01 <= tv <= hi + tick_step * 0.01:
            ticks.append(tv)
        v += tick_step

    def _fmt(val: float) -> str:
        s = f"{val:g}"
        return f"+{s}" if val > 0 else s

    return {v: {"label": _fmt(v)} for v in ticks}


def _is_virtual(ctrl: Controller) -> bool:
    """Return True for VirtualController instances."""
    from .controller import VirtualController
    return isinstance(ctrl, VirtualController)


def _fmt_sp(v: float | None, unit: str = "") -> str:
    """Format a setpoint value: sign prefix + fixed decimals + optional unit."""
    if v is None:
        return "—"
    sign = "−" if v < 0 else "+"
    return f"{sign}{abs(v):.4f}" + (f" {unit}" if unit else "")


def _fmt_field(v: float | None) -> str:
    return "" if v is None else f"{v:.10g}"


def _fmt_lcd(v: float | None) -> str:
    return "---" if v is None else f"{v:.4g}"


def time_of_day(epoch: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(epoch))


def _fmt_state(v) -> str:
    """A toggle's or a choice's value: ON, OFF or the choice."""
    return "—" if v is None else ("ON" if v else "OFF") if isinstance(v, bool) else str(v)


def _lcd_text(ctrl, v) -> str:
    return _fmt_lcd(v) if is_number(ctrl) else _fmt_state(v)


def _limit_warning(v: float | None, lo: float, hi: float) -> tuple[str, str]:
    """The text under the slider near or beyond a limit, and its class."""
    if v is None:
        return "", "limit-warn"
    if v < lo or v > hi:
        return "⚠ OUT OF LIMIT", "limit-warn limit-over"
    if v < lo + (hi - lo) * 0.05 or v > hi - (hi - lo) * 0.05:
        return "⚠ NEAR LIMIT", "limit-warn limit-near"
    return "", "limit-warn"


# ══════════════════════════════════════════════════════════════════════
#  Thread-safe last-value-wins queue
# ══════════════════════════════════════════════════════════════════════


class _Change:
    """What is still to be done: set a controller to ``amount``, move it by ``amount``, or (``do``) run an action."""

    def __init__(self, kind: str, amount) -> None:
        self.kind, self.amount = kind, amount
        self.done: Future = Future()        # the value it got, or why it was not changed


class _SetterQueue:
    """The changes that wait for the setter thread, one per controller.

    A new value replaces one that still waits; steps add up. The setter thread blocks in ``take()`` until there is
    something to do. ``stop()`` lets it finish what waits and then end.
    """

    def __init__(self) -> None:
        self._pending: dict[str, _Change] = {}
        self._active: str | None = None
        self._cond = threading.Condition()
        self._stopped = False

    # ── Producer side ─────────────────────────────────────────────────

    def put(self, name: str, value) -> Future:
        """Queue a set; replaces a waiting change of *name*."""
        with self._cond:
            return self._add(name, _Change("set", value))

    def step(self, name: str, delta: float) -> Future:
        """Queue a step; added to a waiting change of *name*."""
        with self._cond:
            waiting = self._pending.get(name)
            if waiting is None:
                return self._add(name, _Change("step", delta))
            waiting.amount += delta
            return waiting.done

    def do(self, name: str) -> Future:
        """Queue an action; one that waits already runs once."""
        with self._cond:
            waiting = self._pending.get(name)
            return waiting.done if waiting is not None else self._add(name, _Change("do", None))

    def _add(self, name: str, change: _Change) -> Future:
        replaced = self._pending.get(name)
        if replaced is not None:
            change.done = replaced.done     # who waits for the old change gets the value the controller ends at
        self._pending[name] = change
        self._cond.notify_all()
        return change.done

    def stop(self) -> None:
        """Signal the consumer thread to exit after what waits is done."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    # ── Consumer side ─────────────────────────────────────────────────

    def take(self) -> tuple[str, _Change] | None:
        """The next change (blocks until there is one), or None when stopped and nothing waits."""
        with self._cond:
            self._active = None
            self._cond.wait_for(lambda: self._pending or self._stopped)
            if not self._pending:
                return None
            self._active = next(iter(self._pending))
            return self._active, self._pending.pop(self._active)

    def is_busy(self, name: str) -> bool:
        """True while a change of *name* waits or is being made."""
        with self._cond:
            return name == self._active or name in self._pending

    @property
    def depth(self) -> int:
        with self._cond:
            return len(self._pending) + (self._active is not None)


# ══════════════════════════════════════════════════════════════════════
#  ControlPanel
# ══════════════════════════════════════════════════════════════════════


class ControlPanel:
    """Standalone Dash/DAQ control panel for bench controllers.

    Displays one vertical strip per controller, grouped by instrument
    with tab switching.  Controller writes are queued through a dedicated
    setter thread so blocking instrument I/O never stalls the UI.

    While a sweep runs the panel is locked: it neither sets nor reads anything.
    While a monitor runs it takes turns with the samples.

    Parameters
    ----------
    bench : Bench
        The lab bench whose controllers this panel controls.
    read_only : bool
        If ``True`` the panel only shows values and refuses every change.
    port : int
        TCP port for the Dash server (default ``8051``).
    controllers : list of str, optional
        Names of controllers to show.  ``None`` shows all.
    open_browser : bool
        Open a browser tab automatically when the panel starts.
    readback : bool
        If ``True`` (default), poll each controller's current value
        periodically and display it on the LCD.
    readback_interval : int
        Readback poll period in milliseconds (default ``2000``).
    steps : dict[str, float], optional
        Override the default selected step size per controller.
        Keys are controller names; values are step sizes.

    Examples
    --------
    >>> panel = ControlPanel(bench, port=8051)
    >>> panel.start()
    >>> panel.set("Vgt", 0.5)
    >>> panel.stop()
    """

    def __init__(
        self,
        bench: Bench,
        read_only: bool = False,
        host: str = "127.0.0.1",
        port: int = 8051,
        controllers: list[str] | None = None,
        open_browser: bool = False,
        readback: bool = True,
        readback_interval: int = 2000,
        steps: dict[str, float] | None = None,
    ) -> None:
        self.bench = bench
        self.read_only = read_only
        self.host = host
        self.port = port
        self._ctrl_names: list[str] = controllers or list(bench.controllers.keys())
        self.open_browser = open_browser
        self.readback = readback
        self.readback_interval = readback_interval
        self._steps: dict[str, float] = steps or {}

        self._queue = _SetterQueue()
        self._setter_thread: threading.Thread | None = None
        self._server_thread: threading.Thread | None = None
        self._wsgi_server = None
        self._last_error: str | None = None  # set by setter thread on exception
        self._lcd: dict[str, str] = {}       # controller -> what its LCD shows
        self._read_lock = threading.Lock()   # one round of readings at a time, however many pages are open
        self._read_at = -math.inf
        self._pages: set[str] = set()        # the pages this panel gave out
        self._clicks: dict[tuple, int] = {}  # (page, controller, direction) -> clicks already done
        self._clicks_lock = threading.Lock()

    # ── Public API ────────────────────────────────────────────────────

    def start(self) -> None:
        """Start the setter thread and Dash server."""
        self._start_setter_thread()
        self._start_dash()

    def stop(self) -> None:
        """Stop the setter thread and Dash server."""
        self._queue.stop()
        if self._wsgi_server is not None:
            self._wsgi_server.shutdown()
            self._wsgi_server.server_close()
            self._wsgi_server = None
        self._server_thread = None
        print("Control panel stopped.")

    def set(self, name: str, value) -> None:
        """Queue a controller write (a number, or a toggle's or a choice's value).  Safe to call from any thread.

        Raises :class:`~orchid.bench_control.ControlRefused` if the panel is read-only or a sweep is running.
        """
        self._check(name)
        ctrl = self.bench.controllers[name]
        self._queue.put(name, float(value) if is_number(ctrl) else ctrl.check(value))

    def step(self, name: str, delta: float) -> Future:
        """Queue a move by ``delta`` from where the controller is.  The future gives the value it got."""
        self._check(name)
        return self._queue.step(name, float(delta))

    def do(self, name: str) -> Future:
        """Queue an action of the bench.  The future is done when the action is, and raises its error."""
        self.bench._action(name)
        self._check_locked()
        return self._queue.do(name)

    def _check(self, name: str) -> None:
        if name not in self._ctrl_names:
            raise KeyError(
                f"Controller {name!r} is not in this panel. "
                f"Available: {self._ctrl_names}"
            )
        self._check_locked()

    def _check_locked(self) -> None:
        why = self._locked()
        if why is not None:
            raise ControlRefused(why)

    def _locked(self) -> str | None:
        """Why nothing can be changed now, or None."""
        if self.read_only:
            return "This panel is read-only."
        return self.bench._control.refusal()

    @property
    def is_running(self) -> bool:
        """``True`` while the Dash server thread is alive."""
        return self._server_thread is not None and self._server_thread.is_alive()

    # ── Setter thread ─────────────────────────────────────────────────

    def _start_setter_thread(self) -> None:
        control = self.bench._control

        def _loop() -> None:
            while (item := self._queue.take()) is not None:
                name, change = item
                try:
                    if change.kind == "do":
                        value = control.do(name)
                    else:
                        value = (control.set if change.kind == "set" else control.step)(name, change.amount)
                    self._last_error = None
                    change.done.set_result(value)
                except Exception as exc:
                    if change.kind == "do":
                        self._last_error = f"‘{name}’ failed: {exc}"
                    else:
                        self._last_error = str(exc) if name in str(exc) else f"{name} was not changed: {exc}"
                    print(f"ControlPanel: {self._last_error}")
                    change.done.set_exception(exc)

        self._setter_thread = threading.Thread(target=_loop, daemon=True)
        self._setter_thread.start()

    # ── Readings ──────────────────────────────────────────────────────

    def _read_all(self) -> None:
        """Ask the instruments, unless another page just did or is doing so."""
        if not self._read_lock.acquire(blocking=False):
            return
        try:
            if time.monotonic() - self._read_at < 0.8 * self.readback_interval / 1000:
                return
            for name, value in self.bench._control.read(self._ctrl_names).items():
                self._lcd[name] = "Err" if value is None else _lcd_text(self.bench.controllers[name], value)
            if self.bench._control.refusal() is None:
                self._read_at = time.monotonic()
        finally:
            self._read_lock.release()

    def _new_page(self) -> str:
        page = uuid.uuid4().hex
        self._pages.add(page)
        return page

    def _new_clicks(self, page: str, name: str, direction: int, count: int | None, triggered: bool) -> int:
        """How many clicks of a − or + button were not counted yet. The browser puts fast clicks into one request."""
        count, key = count or 0, (page, name, direction)
        with self._clicks_lock:
            # a page left open from an earlier panel: its older clicks are not ours
            before = self._clicks.get(key, 0 if page in self._pages else count - bool(triggered and count))
            self._clicks[key] = max(before, count)
            return max(0, count - before)

    # ── Dash server ───────────────────────────────────────────────────

    def _start_dash(self) -> None:
        import logging

        from dash import ALL, Dash, Input, Output, State, ctx, dcc, html, no_update

        for lg in ("werkzeug", "dash", "dash.dash", "flask", "flask.app"):
            logging.getLogger(lg).setLevel(logging.ERROR)

        app = Dash(
            __name__,
            assets_folder=str(_ASSETS_DIR),
            update_title=None,
            suppress_callback_exceptions=True,
        )
        app.title = "Orchid Control Panel"
        app.logger.setLevel(logging.ERROR)

        panel = self
        bench = self.bench
        ctrl_names = self._ctrl_names

        # ── Group controllers by instrument ───────────────────────────
        # ___Instruments first, gate arrays last________________________
        # Reverse map: controller name -> gate array that owns it (the first one found)
        ga_of: dict[str, str] = {}
        for ga_name, ga in bench.gate_arrays.items():
            for ch in ga:
                if ch in ga_of:
                    print(
                        f"ControlPanel: {ch!r} is in multiple gate arrays"
                        f"({ga_of[ch]!r},{ga_name!r}); keeping {ga_of[ch]!r}."
                    )
                    continue
                ga_of[ch] = ga_name
        instr_groups: dict[str, list[str]] = {}
        ga_groups: dict[str, list[str]] = {}
        for name in ctrl_names:
            if name in ga_of:
                ga_groups.setdefault(ga_of[name], []).append(name)
                continue
            ctrl = bench.controllers[name]
            if hasattr(ctrl, "instrument"):
                instr_name = ctrl.instrument.name if ctrl.instrument else "Custom"
            else:
                instr_name = "Custom"
            instr_groups.setdefault(instr_name, []).append(name)

        ga_group_names = set(ga_groups)
        groups = {**instr_groups, **ga_groups}

        group_color: dict[str, str] = {
            instr: _GROUP_COLORS[i % len(_GROUP_COLORS)]
            for i, instr in enumerate(groups)
        }

        tabs = ["ALL"] + list(groups.keys())

        control = bench._control
        self._read_all()                    # so that the first page knows where everything is

        # ── Layout helpers ─────────────────────────────────────────────

        def _strip(name: str, color: str) -> html.Div:
            ctrl = bench.controllers[name]
            number = is_number(ctrl)
            val = control.current(name)     # None: not known
            unit = ctrl.unit or ""
            has_limits = ctrl.limits is not None
            readable = is_readable(ctrl) or _is_virtual(ctrl)
            is_virtual = _is_virtual(ctrl)
            # show LCD if readback is on (readable) OR controller is set-only
            show_lcd = panel.readback or not readable
            lcd_role = "lcd" if readable else "lcd-sp"

            if has_limits:
                lo, hi = ctrl.limits
                opts = _step_options(lo, hi)
                default_step = panel._steps.get(
                    name, opts[1] if len(opts) > 1 else opts[0]
                )
                slider_val = max(lo, min(hi, 0.0 if val is None else val))
                marks = _nice_marks(lo, hi)
            else:
                opts = []
                default_step = panel._steps.get(name, 1.0)

            children: list = [
                # ── Header ───────────────────────────────────────────
                html.Div(
                    className="strip-head",
                    children=[
                        html.Div(
                            className="strip-label-row",
                            children=[
                                html.Span(
                                    className="strip-color-dot",
                                    style={"background": color},
                                ),
                                html.Span(name, className="strip-label"),
                            ],
                        ),
                        html.Span(unit, className="strip-unit"),
                    ],
                ),
                # ── LCD: readback (readable) or setpoint mirror (set-only) ──
                *([ html.Div(className="lcd-frame", children=[
                    html.Span(
                        id={"role": lcd_role, "ch": name},
                        className="lcd-value" + ("" if number else " lcd-state"),
                        children=panel._lcd.get(name, _lcd_text(ctrl, val)),
                    ),
                    html.Span(unit, className="lcd-unit"),
                ])] if show_lcd else []),

                # ── Setpoint row (readable) / badge (virtual or set-only) ──
                html.Div(className="sp-row", children=[
                    *([
                        html.Span("SP", className="sp-tag"),
                        html.Span(
                            id={"role": "sp-text", "ch": name},
                            className="sp-text",
                            children=_fmt_sp(val, unit) if number else _fmt_state(val),
                        ),
                    ] if readable and not is_virtual else [
                        html.Span(
                            "VIRTUAL" if is_virtual else "NO RDBACK",
                            className="no-rdback-badge",
                        ),
                        # hidden sink keeps the callback output valid
                        html.Span(
                            id={"role": "sp-text", "ch": name},
                            style={"display": "none"},
                        ),
                    ]),
                ]),
            ]

            # ── ON / OFF, or the list to choose from ──────────────────
            if not number and not panel.read_only:
                pick = {"id": {"role": "pick", "ch": name}, "value": val}
                children.append(
                    dcc.RadioItems(options=[{"label": "OFF", "value": False}, {"label": "ON", "value": True}],
                                   className="switch", labelClassName="switch-side", **pick)
                    if ctrl.kind == "toggle" else
                    dcc.Dropdown(options=[{"label": str(c), "value": c} for c in ctrl.choices],
                                 clearable=False, searchable=False, placeholder="Choose", className="choice", **pick)
                )

            # ── Vertical slider ───────────────────────────────────────
            if number and not panel.read_only:
                if has_limits:
                    children.append(
                        dcc.Slider(
                            id={"role": "slider", "ch": name},
                            min=lo,
                            max=hi,
                            value=slider_val,
                            step=default_step,
                            marks=marks,
                            vertical=True,
                            verticalHeight=320,
                            updatemode="mouseup",
                            className="vslider",
                            tooltip={"placement": "right", "always_visible": False},
                        )
                    )
                    children.append(
                        html.Div(
                            id={"role": "limit", "ch": name}, className="limit-warn"
                        )
                    )

                # ── Value field ───────────────────────────────────────────
                # text, not number: a number field has −/+ and arrow keys of its own, which count from what the
                # page shows instead of from where the controller is
                children.append(
                    dcc.Input(
                        id={"role": "input", "ch": name},
                        type="text",
                        inputMode="decimal",
                        value=_fmt_field(val),
                        className="sci-input",
                        debounce=True,
                    )
                )

                # ── Step chips + nudge ────────────────────────────────────
                if opts:
                    children.append(
                        html.Div(
                            className="step-chips",
                            children=[
                                html.Button(
                                    _fmt_step(s),
                                    id={"role": "step-chip", "ch": name, "step": s},
                                    className=(
                                        "step-chip step-chip-on"
                                        if abs(s - default_step) < 1e-12
                                        else "step-chip"
                                    ),
                                    n_clicks=0,
                                )
                                for s in opts
                            ],
                        ),
                    )
                children.append(
                    html.Div(
                        className="nudge-row",
                        children=[
                            html.Button(
                                "−",
                                id={"role": "nudge", "ch": name, "dir": -1},
                                className="nudge-btn",
                                n_clicks=0,
                            ),
                            html.Button(
                                "+",
                                id={"role": "nudge", "ch": name, "dir": 1},
                                className="nudge-btn",
                                n_clicks=0,
                            ),
                        ],
                    ),
                )
                children.append(
                    dcc.Store(id={"role": "step-store", "ch": name}, data=default_step)
                )

            # What this page shows as the value, and (from _follow) that it changed somewhere else
            children.append(dcc.Store(id={"role": "known", "ch": name}, data=val))
            children.append(dcc.Store(id={"role": "real", "ch": name}, data=None))

            return html.Div(className="strip", children=children)

        ACCENTS = [
            ("Blue", "#4f8ef7"),
            ("Red", "#ff3838"),
            ("Amber", "#ffb000"),
            ("Green", "#39ff14"),
            ("Cyan", "#00e7ff"),
            ("Magenta", "#c87cff"),
        ]

        def _appearance_menu() -> html.Div:
            return html.Div(
                id="appearance",
                className="appearance",
                children=[
                    html.Button(
                        id="appearance-toggle",
                        className="appearance-btn",
                        n_clicks=0,
                        children=[
                            html.Span(className="appearance-icon"),
                            html.Span("APPEARANCE", className="appearance-label"),
                            html.Span(
                                id="appearance-accent-dot",
                                className="appearance-accent-dot",
                            ),
                            html.Span("▾", className="appearance-chev"),
                        ],
                    ),
                    html.Div(
                        id="appearance-panel",
                        className="appearance-panel appearance-hidden",
                        children=[
                            html.Div("Theme", className="appearance-section"),
                            html.Div(
                                className="theme-row",
                                children=[
                                    html.Button(
                                        "◐  Dark",
                                        id={"role": "theme", "v": "dark"},
                                        className="theme-btn",
                                        n_clicks=0,
                                    ),
                                    html.Button(
                                        "◑  Light",
                                        id={"role": "theme", "v": "light"},
                                        className="theme-btn",
                                        n_clicks=0,
                                    ),
                                ],
                            ),
                            html.Div("LCD accent", className="appearance-section"),
                            html.Div(
                                className="accent-row",
                                children=[
                                    html.Button(
                                        "8.8",
                                        id={"role": "accent", "v": hexc},
                                        className="accent-swatch",
                                        style={
                                            "color": hexc,
                                            "textShadow": f"0 0 6px {hexc}99",
                                        },
                                        n_clicks=0,
                                    )
                                    for _, hexc in ACCENTS
                                ],
                            ),
                            html.Div(
                                id="appearance-accent-name",
                                className="appearance-accent-name",
                                children=ACCENTS[0][0],
                            ),
                        ],
                    ),
                ],
            )

        def _strip_group(instr_name: str) -> html.Div:
            color = group_color[instr_name]
            strips = [_strip(n, color) for n in groups[instr_name]]
            is_ga = instr_name in ga_group_names
            children = (
                [
                    html.Div(instr_name, className="ga-title"),
                    html.Div(strips, className="ga-strip-row"),
                ]
                if is_ga
                else strips
            )
            return html.Div(
                id={"role": "strip-group", "instr": instr_name},
                className="strip-group" + (" ga-group" if is_ga else ""),
                children=children,
            )

        def _rack() -> list:
            children: list = [_strip_group(g) for g in instr_groups]
            if ga_groups:
                children.append(html.Div(id="rack-divider", className="rack-divider"))
                children += [_strip_group(g) for g in ga_groups]
            return children

        # ── Actions ────────────────────────────────────────────────────

        def _action_state(name: str) -> tuple[str, str, str]:
            """What the page says beside an action's button, its class, and why it failed (shown on hover)."""
            action = bench.actions.get(name)
            if name in control.running_actions or panel._queue.is_busy(name):
                return "running", "action-state is-running", ""
            if action is None or action.last is None:
                return "", "action-state", ""
            at = time_of_day(action.last["time"] + action.last["duration"])
            if action.last["error"]:
                return f"failed {at}", "action-state is-failed", action.last["error"]
            return f"done {at}", "action-state", ""

        def _action_buttons() -> list:
            if panel.read_only:
                return []
            out = []
            for name, action in bench.actions.items():
                text, cls, why = _action_state(name)
                if action.ask_first:
                    button = dcc.ConfirmDialogProvider(html.Button(f"{name}…", className="action-btn"),
                                                       id={"role": "ask", "action": name}, message=f"Run ‘{name}’?")
                else:
                    button = html.Button(name, id={"role": "do", "action": name}, className="action-btn", n_clicks=0)
                out.append(html.Div(className="action", children=[
                    button, html.Span(text, id={"role": "action-state", "action": name}, className=cls, title=why, role="status")]))
            return out

        def _action_key() -> list:
            """Changes when the buttons have to be drawn again."""
            return [[name, action.ask_first] for name, action in bench.actions.items()]

        # ── Full layout ────────────────────────────────────────────────
        tab_buttons = [
            html.Button(
                t,
                id={"role": "tab", "tab": t},
                className="tab" + (" tab-on" if t == "ALL" else ""),
                n_clicks=0,
            )
            for t in tabs
        ]

        has_readable = any(is_readable(bench.controllers[n]) or _is_virtual(bench.controllers[n]) for n in ctrl_names)

        intervals: list = [
            dcc.Interval(id="status-interval", interval=500, n_intervals=0),
        ]
        if panel.readback and has_readable:
            intervals.append(
                dcc.Interval(
                    id="readback-interval",
                    interval=panel.readback_interval,
                    n_intervals=0,
                )
            )

        # built anew for every page that opens, with the values of that moment
        app.layout = lambda: html.Div(
            id="app-root",
            className="app",
            children=[
                html.Div(
                    className="chassis-head",
                    children=[
                        html.Div(className="chassis-screw"),
                        html.Div(
                            className="brand",
                            children=[
                                html.Div("ORCHID · CONTROL", className="brand-name"),
                                html.Div(
                                    f"{len(ctrl_names)}-CH · {len(groups)} instrument"
                                    + ("s" if len(groups) != 1 else ""),
                                    className="brand-sub",
                                ),
                            ],
                        ),
                        html.Div(className="tabs", children=tab_buttons),
                        html.Div(className="spacer"),
                        html.Div(
                            className="indicators",
                            children=[
                                html.Div(
                                    className="indicator",
                                    children=[
                                        html.Span(className="led led-green"),
                                        html.Span("PWR", className="led-label"),
                                    ],
                                ),
                                html.Div(
                                    className="indicator",
                                    children=[
                                        html.Span(
                                            id="led-run",
                                            className="led led-green pulse",
                                        ),
                                        html.Span("RUN", className="led-label"),
                                    ],
                                ),
                                html.Div(
                                    className="indicator",
                                    children=[
                                        html.Span(
                                            id="led-fault", className="led led-off"
                                        ),
                                        html.Span("FAULT", className="led-label"),
                                    ],
                                ),
                            ],
                        ),
                        _appearance_menu(),
                        html.Div(className="chassis-screw"),
                    ],
                ),
                dcc.Store(id="page-id", data=panel._new_page()),
                html.Div(id="panel-notice", className="panel-notice", role="status"),
                html.Div(_action_buttons(), id="action-bar", className="action-bar"),
                dcc.Store(id="action-key", data=_action_key()),
                dcc.Store(id="action-asked"),
                html.Div(
                    id="strip-rack",
                    className="strip-rack",
                    children=_rack(),
                ),
                dcc.Store(id="active-tab", data="ALL"),
                dcc.Store(
                    id="appearance-state",
                    storage_type="local",
                    data={"theme": "dark", "accent": "#4f8ef7", "open": False},
                ),
                *intervals,
            ],
        )

        # ── Callbacks ──────────────────────────────────────────────────

        # Tab click → update active-tab store (clientside, instant)
        app.clientside_callback(
            """
            function(clicks, ids) {
                const t = window.dash_clientside.callback_context.triggered;
                if (!t || !t.length) return window.dash_clientside.no_update;
                const id = JSON.parse(t[0].prop_id.split('.')[0]);
                return id.tab;
            }
            """,
            Output("active-tab", "data"),
            Input({"role": "tab", "tab": ALL}, "n_clicks"),
            prevent_initial_call=True,
        )

        # RUN + FAULT LEDs, the line that says why, and the lock during a sweep
        @app.callback(
            Output("led-run", "className"),
            Output("led-fault", "className"),
            Output("panel-notice", "children"),
            Output("panel-notice", "className"),
            Output("strip-rack", "className"),
            Output("action-bar", "className"),
            Input("status-interval", "n_intervals"),
        )
        def _update_status(_n):
            # sweep: or an action, which locks the panel the same way
            pending, error, sweep = panel._queue.depth, panel._last_error, control.refusal()
            return (
                "led led-amber pulse" if pending else "led led-green pulse",
                "led led-red pulse" if error else "led led-off",
                sweep or error or "",
                "panel-notice" + (" notice-lock" if sweep else " notice-error" if error else ""),
                "strip-rack" + (" is-locked" if sweep else ""),
                "action-bar" + (" is-locked" if sweep else ""),
            )

        # Actions: how they are doing, new buttons when the notebook defined others, and a click on one
        @app.callback(
            Output({"role": "action-state", "action": ALL}, "children"),
            Output({"role": "action-state", "action": ALL}, "className"),
            Output({"role": "action-state", "action": ALL}, "title"),
            Output("action-bar", "children"),
            Output("action-key", "data"),
            Input("status-interval", "n_intervals"),
            State({"role": "action-state", "action": ALL}, "id"),
            State("action-key", "data"),
        )
        def _follow_actions(_n, ids, key):
            now = _action_key()
            if now != key:
                same = [no_update] * len(ids)
                return same, same, same, _action_buttons(), now
            states = [_action_state(i["action"]) for i in ids]
            return *([state[k] for state in states] for k in range(3)), no_update, no_update

        @app.callback(
            Output("action-asked", "data"),
            Input({"role": "do", "action": ALL}, "n_clicks"),
            Input({"role": "ask", "action": ALL}, "submit_n_clicks"),
            prevent_initial_call=True,
        )
        def _do_action(_clicks, _confirmed):
            for prop, cid in ctx.triggered_prop_ids.items():
                if not next(t["value"] for t in ctx.triggered if t["prop_id"] == prop):
                    continue                                    # a button that has just been drawn
                try:
                    panel.do(cid["action"])
                except ControlRefused:
                    pass                                        # the line under the header says why
                except KeyError:
                    panel._last_error = f"‘{cid['action']}’ was not run: the notebook has no such action now"
            return no_update

        # A value changed somewhere else (a notebook, a sweep, another page, the instrument): tell this page.
        # Asks no instrument: it uses the last readings.
        @app.callback(
            Output({"role": "real", "ch": ALL}, "data"),
            Input("status-interval", "n_intervals"),
            State({"role": "known", "ch": ALL}, "data"),
            State({"role": "known", "ch": ALL}, "id"),
        )
        def _follow(_n, known, ids):
            if panel._read_at == -math.inf:
                panel._read_all()           # a sweep was running when the panel started
            out = []
            for shown, cid in zip(known, ids):
                name = cid["ch"]
                # while a change waits, the page shows what was asked for
                value = None if panel._queue.is_busy(name) else control.current(name)
                out.append({"value": value} if value is not None and control.differs(name, value, shown) else no_update)
            return out

        # Active tab → update tab button classes (clientside)
        app.clientside_callback(
            """
            function(active, tab_ids) {
                return tab_ids.map(id =>
                    id.tab === active ? 'tab tab-on' : 'tab'
                );
            }
            """,
            Output({"role": "tab", "tab": ALL}, "className"),
            Input("active-tab", "data"),
            State({"role": "tab", "tab": ALL}, "id"),
        )

        # Appearance: toggle open/closed
        app.clientside_callback(
            """
            function(n, state) {
                state = state || {theme:'dark', accent:'#4f8ef7', open:false};
                return Object.assign({}, state, {open: !state.open});
            }
            """,
            Output("appearance-state", "data", allow_duplicate=True),
            Input("appearance-toggle", "n_clicks"),
            State("appearance-state", "data"),
            prevent_initial_call=True,
        )

        # Appearance: theme buttons
        app.clientside_callback(
            """
            function(clicks, state) {
                const t = window.dash_clientside.callback_context.triggered;
                if (!t || !t.length || !t[0].value) return window.dash_clientside.no_update;
                const id = JSON.parse(t[0].prop_id.split('.')[0]);
                return Object.assign({}, state, {theme: id.v});
            }
            """,
            Output("appearance-state", "data", allow_duplicate=True),
            Input({"role": "theme", "v": ALL}, "n_clicks"),
            State("appearance-state", "data"),
            prevent_initial_call=True,
        )

        # Appearance: accent swatches
        app.clientside_callback(
            """
            function(clicks, state) {
                const t = window.dash_clientside.callback_context.triggered;
                if (!t || !t.length || !t[0].value) return window.dash_clientside.no_update;
                const id = JSON.parse(t[0].prop_id.split('.')[0]);
                return Object.assign({}, state, {accent: id.v});
            }
            """,
            Output("appearance-state", "data", allow_duplicate=True),
            Input({"role": "accent", "v": ALL}, "n_clicks"),
            State("appearance-state", "data"),
            prevent_initial_call=True,
        )

        # Appearance: apply state → DOM (theme attr + --accent var + panel visibility)
        accent_names = {hexc: label for label, hexc in ACCENTS}
        app.clientside_callback(
            f"""
            function(state) {{
                state = state || {{theme:'dark', accent:'#4f8ef7', open:false}};
                document.documentElement.setAttribute('data-theme', state.theme);
                document.documentElement.style.setProperty('--accent', state.accent);
                const names = {accent_names};
                return [
                    state.open ? 'appearance-panel' : 'appearance-panel appearance-hidden',
                    {{background: state.accent, boxShadow: '0 0 6px ' + state.accent + 'aa'}},
                    names[state.accent] || state.accent,
                ];
            }}
            """,
            Output("appearance-panel", "className"),
            Output("appearance-accent-dot", "style"),
            Output("appearance-accent-name", "children"),
            Input("appearance-state", "data"),
        )

        # Appearance: close panel on click outside
        app.clientside_callback(
            """
            function(_n) {
                if (window.__orchidAppearanceBound) return window.dash_clientside.no_update;
                window.__orchidAppearanceBound = true;
                document.addEventListener('pointerdown', function(e) {
                    const root = document.getElementById('appearance');
                    if (!root || root.contains(e.target)) return;
                    const panel = document.getElementById('appearance-panel');
                    if (panel && !panel.classList.contains('appearance-hidden')) {
                        document.getElementById('appearance-toggle').click();
                    }
                }, true);
                return window.dash_clientside.no_update;
            }
            """,
            Output("appearance-state", "data", allow_duplicate=True),
            Input("status-interval", "n_intervals"),
            prevent_initial_call="initial_duplicate",
        )

        # Active tab → show/hide strip groups (clientside)
        app.clientside_callback(
            """
            function(active, group_ids) {
                return group_ids.map(id =>
                    (active === 'ALL' || id.instr === active)
                        ? {display: 'flex', gap: '10px'}
                        : {display: 'none'}
                );
            }
            """,
            Output({"role": "strip-group", "instr": ALL}, "style"),
            Input("active-tab", "data"),
            State({"role": "strip-group", "instr": ALL}, "id"),
        )

        # Per-controller callbacks: one for everything that can change a value, so that a control moved by the
        # page itself is never taken for the user's hand
        def _register(name: str) -> None:
            ctrl = bench.controllers[name]
            unit = ctrl.unit or ""
            bounded = ctrl.limits is not None and not panel.read_only
            mirrors = not is_readable(ctrl) and not _is_virtual(ctrl)     # set-only: the LCD shows the last set value

            def at(role: str, **more) -> dict:
                return {"role": role, "ch": name, **more}

            def within(value: float) -> float:
                return value if ctrl.limits is None else max(ctrl.limits[0], min(ctrl.limits[1], value))

            def shown(value: float | None) -> list:
                """The outputs that show ``value``."""
                out = [value, _fmt_sp(value, unit)]
                if not panel.read_only:
                    out.append(_fmt_field(value))
                if bounded:
                    out += [no_update if value is None else within(value),
                            *_limit_warning(value, *ctrl.limits)]
                if mirrors:
                    out.append(_fmt_lcd(value))
                return out

            outputs = [Output(at("known"), "data"), Output(at("sp-text"), "children")]
            if not panel.read_only:
                outputs.append(Output(at("input"), "value"))
            if bounded:
                outputs += [Output(at("slider"), "value"), Output(at("limit"), "children"), Output(at("limit"), "className")]
            if mirrors:
                outputs.append(Output(at("lcd-sp"), "children"))

            inputs, states = {"real": Input(at("real"), "data")}, {"known": State(at("known"), "data")}
            if not panel.read_only:
                inputs.update(field=Input(at("input"), "value"), minus=Input(at("nudge", dir=-1), "n_clicks"),
                              plus=Input(at("nudge", dir=1), "n_clicks"))
                states.update(step=State(at("step-store"), "data"), page=State("page-id", "data"))
            if bounded:
                inputs["slider"] = Input(at("slider"), "value")

            @app.callback(output=outputs, inputs=inputs, state=states, prevent_initial_call=True)
            def _change(real, known, field=None, minus=None, plus=None, slider=None, step=None, page=None):
                # One request can carry several changes. What the user did comes before what changed elsewhere.
                nothing = [no_update] * len(outputs)
                came = {(cid["role"], cid.get("dir")) for cid in ctx.triggered_prop_ids.values()}
                try:
                    if not panel.read_only:
                        clicks = (panel._new_clicks(page, name, 1, plus, ("nudge", 1) in came)
                                  - panel._new_clicks(page, name, -1, minus, ("nudge", -1) in came))
                        if clicks and step:
                            # not from what the page shows: the bench steps from where the controller is
                            return shown(panel.step(name, clicks * step).result(timeout=2.0))
                        value = None
                        if ("input", None) in came and field != _fmt_field(known):
                            try:
                                value = float(field)
                            except (TypeError, ValueError):
                                value = math.nan
                            if not math.isfinite(value):
                                return shown(known)             # an emptied field, or not a number
                        elif ("slider", None) in came and (known is None or slider != within(known)):
                            value = float(slider)
                        if value is not None and value != known:
                            panel.set(name, value)
                            return shown(within(value))
                    if ("real", None) in came and real:
                        return shown(real["value"])
                    return nothing                              # the page moved it, or nothing changed
                except FutureTimeout:
                    return nothing                              # it waits for a sample; _follow shows it when it is done
                except Exception:                               # refused or failed: the line under the header says why
                    return shown(control.current(name))

            if not bounded:
                return

            # Step chip → update step store + highlight + slider step
            @app.callback(
                Output(at("step-store"), "data"),
                Output(at("step-chip", step=ALL), "className"),
                Output(at("slider"), "step"),
                Input(at("step-chip", step=ALL), "n_clicks"),
                State(at("step-chip", step=ALL), "id"),
                prevent_initial_call=True,
            )
            def _on_step_chip(_clicks, chip_ids):
                trig = ctx.triggered_id
                if trig is None:
                    return no_update, [no_update] * len(chip_ids), no_update
                step = float(trig["step"])
                classes = [
                    "step-chip step-chip-on" if abs(float(cid["step"]) - step) < 1e-12 else "step-chip"
                    for cid in chip_ids
                ]
                return step, classes, step

        def _register_pick(name: str) -> None:
            """The same for a toggle or a choice."""
            ctrl = bench.controllers[name]
            mirrors = not is_readable(ctrl)
            outputs = [Output({"role": role, "ch": name}, prop) for role, prop in
                       [("known", "data"), ("sp-text", "children")] + [("pick", "value")] * (not panel.read_only)
                       + [("lcd-sp", "children")] * mirrors]
            inputs = {"real": Input({"role": "real", "ch": name}, "data")}
            if not panel.read_only:
                inputs["picked"] = Input({"role": "pick", "ch": name}, "value")

            def shown(value) -> list:
                return [value, _fmt_state(value)] + [value] * (not panel.read_only) + [_fmt_state(value)] * mirrors

            @app.callback(output=outputs, inputs=inputs, state={"known": State({"role": "known", "ch": name}, "data")},
                          prevent_initial_call=True)
            def _change(real, known, picked=None):
                came = {cid["role"] for cid in ctx.triggered_prop_ids.values()}
                try:
                    if "pick" in came and picked is not None and picked != known:
                        panel.set(name, picked)
                        return shown(ctrl.check(picked))
                except Exception:                               # refused: the line under the header says why
                    return shown(control.current(name))
                return shown(real["value"]) if "real" in came and real else [no_update] * len(outputs)

        for name in ctrl_names:
            (_register if is_number(bench.controllers[name]) else _register_pick)(name)

        # Readback: what the instruments say (a virtual controller: what was set). Nothing is read during a sweep;
        # the LCDs then show the values the sweep sets.
        if panel.readback and has_readable:

            @app.callback(
                Output({"role": "lcd", "ch": ALL}, "children"),
                Input("readback-interval", "n_intervals"),
                State({"role": "lcd", "ch": ALL}, "id"),
            )
            def _update_readbacks(_n, ids):
                panel._read_all()
                by_reading = control.refusal() is None
                return [
                    panel._lcd[i["ch"]] if by_reading and i["ch"] in panel._lcd
                    else _lcd_text(bench.controllers[i["ch"]], control.current(i["ch"]))
                    for i in ids
                ]

        # ── Start WSGI server ──────────────────────────────────────────
        try:
            import flask.cli

            flask.cli.show_server_banner = lambda *a, **kw: None
        except (ImportError, AttributeError):
            pass

        from werkzeug.serving import make_server

        srv = make_server(self.host, self.port, app.server, threaded=True)
        self._wsgi_server = srv
        self._server_thread = threading.Thread(target=srv.serve_forever, daemon=True)
        self._server_thread.start()

        time.sleep(0.5)

        # 0.0.0.0 means every interface; it is not an address a browser can open
        host = "localhost" if self.host in ("0.0.0.0", "") else self.host
        if self.open_browser:
            import webbrowser

            webbrowser.open(f"http://{host}:{self.port}")

        print(f"Control panel started at http://{host}:{self.port}")
