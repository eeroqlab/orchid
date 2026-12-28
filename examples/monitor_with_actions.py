"""Example: toggles, choices and actions during a monitor run, with simulated instruments.

Usage (two terminals)
---------------------
    python examples/monitor_with_actions.py        # terminal 1: the monitor, and the control panel in your browser
    orchid-viewer                                  # terminal 2: the live viewer

Then click in the control panel and watch the signal and the Events card in the viewer. The monitor runs until you
press Ctrl+C here or Stop in the viewer; the events that were saved are then printed.

What to try                                        What you should see in the viewer
-----------                                        --------------------------------
    "load electrons" (action)                      the signal jumps up, then slowly decays; a square marker
    RF       (toggle)                              the signal drops to 60 % while it is on
    filter   (choice)                              more or less noise
    coupling (choice)                              DC adds an offset
    heater   (toggle that can't be read back)      the electrons are lost faster; its state is unknown until you set it
    "remove electrons…" (action that asks first)   the signal goes to zero
    "check level meter" (action that fails)        a marker with "failed"; the panel says why
    any control while "load electrons" runs        locked for a second; no samples are taken meanwhile

Options
-------
    --demo           make these changes by itself, one every 4 s, so that you only watch
    --duration S     stop after S seconds
    --no-browser     do not open the control panel in the browser (it is at http://localhost:8051)
    --panel-port N   port of the control panel (default 8051)
    --port N         port of the endpoint the viewer connects to (default 8765 or $ORCHID_PORT)
    --data-root DIR  where data goes (default: examples/data/monitor_with_actions, which git ignores)
"""

import argparse
import threading
import time
from pathlib import Path

import numpy as np

from orchid import Bench, ControlPanel, ExperimentRunner, MonitorProcedure, read_events

DEFAULT_DATA = Path(__file__).resolve().parent / "data" / "monitor_with_actions"


# ── the simulated instruments ─────────────────────────────────────────

class Sim:
    """Electrons over a gate. A pulse loads more of them the higher the gate is; then they slowly escape."""

    def __init__(self):
        self.gate, self.load_voltage = 0.35, 0.6
        self.rf, self.filter, self.coupling = "OFF", 0, "AC"         # as the instruments would say it
        self.heater = False
        self.electrons, self.at = 0.0, time.time()

    def escape(self):
        now, lifetime = time.time(), 5.0 if self.heater else 60.0
        self.electrons *= np.exp(-(now - self.at) / lifetime)
        self.at = now

    def pulse(self):
        self.escape()
        self.electrons = max(self.electrons, 2 * self.gate)

    def signal(self) -> float:
        self.escape()
        level = self.electrons * (0.6 if self.rf == "ON" else 1.0) + (0.3 if self.coupling == "DC" else 0.0)
        return float(level + np.random.normal(0, (0.05, 0.02, 0.005)[self.filter]))


# ── the bench ─────────────────────────────────────────────────────────

def make_bench(data_root, sim: Sim) -> Bench:
    bench = Bench(data_root=data_root, fridge="simulated")

    def control(name, attr, **kwargs):
        bench.add_controller(name, get_func=lambda: getattr(sim, attr), set_func=lambda value: setattr(sim, attr, value), **kwargs)

    # numbers
    control("Vbg", "gate", unit="V", limits=(0, 1))
    control("V_load", "load_voltage", unit="V", limits=(0, 1))         # only used by "load electrons"

    # toggles; `choices` says what the instrument gets for on and off
    control("RF", "rf", kind="toggle", choices={True: "ON", False: "OFF"})
    bench.add_controller("heater", kind="toggle", set_func=lambda on: setattr(sim, "heater", on))      # no get_func

    # choices: a plain list, and names for the instrument's codes
    control("coupling", "coupling", kind="choice", choices=["AC", "DC"])
    control("filter", "filter", kind="choice", choices={"off": 0, "50 Hz": 1, "50 and 100 Hz": 2})

    bench.add_readout("signal", kind="scalar", unit="mV", get_func=sim.signal)

    # actions
    @bench.action("load electrons")
    def load():
        measure_at = bench["Vbg"]
        bench["Vbg"] = bench["V_load"]
        time.sleep(0.5)
        sim.pulse()                          # sent straight to the instrument, so not in the event's list
        time.sleep(0.5)
        bench["Vbg"] = measure_at

    @bench.action("remove electrons", ask_first=True)
    def remove():
        bench["Vbg"] = 0
        sim.electrons = 0.0
        bench["Vbg"] = 0.35

    @bench.action("check level meter")
    def check():
        raise TimeoutError("the level meter did not answer (simulated)")

    return bench


# ── the changes that --demo makes ─────────────────────────────────────

DEMO = [
    ("do", "load electrons"), ("RF", True), ("RF", False), ("filter", "50 and 100 Hz"), ("coupling", "DC"), ("coupling", "AC"),
    ("V_load", 0.9), ("do", "load electrons"), ("do", "check level meter"), ("heater", True), ("heater", False),
    ("do", "remove electrons"),
]


def demo(bench, every: float, stop: threading.Event) -> None:
    for name, value in DEMO:
        if stop.wait(every):
            return
        print(f"   {name}: {value}")
        try:
            if name == "do":
                bench.do(value)
            else:
                bench[name] = value
        except TimeoutError as exc:
            print(f"   it failed, as it should: {exc}")


def show(events: list[dict]) -> None:
    print(f"\n{len(events)} events saved:")
    for e in events:
        sets = ", ".join(f"{name} = {value}" for name, value in e.get("set", []))
        print(f"  {e['elapsed']:7.1f} s  {e['param']:<18} {e['value']}{'   sets: ' + sets if sets else ''}{'   ' + e['error'] if 'error' in e else ''}")


def main(argv=None) -> Path | None:
    parser = argparse.ArgumentParser(description="Toggles, choices and actions during a monitor run.", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--every", type=float, default=4.0, help=argparse.SUPPRESS)          # seconds between demo changes
    parser.add_argument("--duration", type=float, default=None, metavar="SECONDS")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--panel-port", type=int, default=8051)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    args = parser.parse_args(argv)

    args.data_root.mkdir(parents=True, exist_ok=True)
    bench = make_bench(args.data_root, Sim())
    bench.serve(port=args.port)
    panel = ControlPanel(bench, port=args.panel_port, open_browser=not args.no_browser)
    panel.start()
    print("Start the viewer in another terminal:  orchid-viewer")
    print("Ctrl+C here, or Stop in the viewer, ends the run.")

    done = threading.Event()
    if args.demo:
        threading.Thread(target=demo, args=(bench, args.every, done), daemon=True).start()
    try:
        path = ExperimentRunner().run_monitor(MonitorProcedure(
            name="monitor_with_actions", bench=bench, readouts=["signal"], interval=0.1, duration=args.duration))
    finally:
        done.set()
        panel.stop()
        bench.stop_serving()
    if path:
        show(read_events(path))
    return path


if __name__ == "__main__":
    main()
