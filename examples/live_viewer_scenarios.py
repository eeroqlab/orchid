"""Scenarios for trying the live viewer: each one is a small simulated experiment with a bench that serves.

Usage (two terminals)
---------------------
    python examples/live_viewer_scenarios.py list                 # the menu
    python examples/live_viewer_scenarios.py heatmap              # terminal 1: run a scenario
    orchid-viewer                                                 # terminal 2 (or: python -m orchid.viewer)

The viewer connects by itself, so it may be started before, during or after the run.

Options
-------
    --repeat         run the scenario again and again (a fresh data folder each time), 6 s apart
    --wait N         seconds to wait before the first run (default 4: time to open the viewer)
    --speed X        multiply the delay per point / monitor interval (0.2 = five times faster)
    --quick          smaller grids and shorter monitors
    --stop-after S   ask the experiment to stop after S seconds (the run ends as "Stopped")
    --data-root DIR  where data goes (default: examples/data/live_viewer, which git ignores)
    --port N         endpoint port (default 8765 or $ORCHID_PORT)

What to look at
---------------
    line         1D sweep, two scalar readouts            -> two line plots; add a "Current trace"
    spectra      1D sweep with a trace readout            -> line + current trace; add a "Trace map"
    heatmap      2D snake scan (Coulomb diamonds)         -> heatmap fills row by row, direction alternating
    cube         3D scan, same name every run             -> sliders + "latest"; build plots, run again: layout is reused
    parametric   gate + back gate move together, B outer  -> 2 axes share one dimension (one slider, no clash)
    images       scalar + image readouts                  -> image readouts are skipped (not plottable yet)
    monitor      endless-style time series                -> time series (window choices in "Edit"); Stop ends it as "Stopped"
    events       monitor that sets controllers and an RF switch -> event strip above the plot, Events tab: select, compare
    long         slow 1D sweep (~75 s)                    -> progress/ETA and the Stop button (one click); Ctrl+C or --stop-after also end it
    error        readout fails after 80 points            -> run ends as "Failed", data kept
    big          2D 150 x 150 as fast as possible         -> how the viewer copes with a lot of points
    playlist     line, heatmap, spectra, cube, images     -> runs switch; layouts per name; late viewer start
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

from orchid import Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, TrailingDim, WriteMode
from orchid.endpoint.server import EndpointError
from orchid.utils import read_metadata

FREQ = np.linspace(4.0e9, 8.0e9, 61)
RNG = np.random.default_rng()
PAUSE_BETWEEN_RUNS = 6.0
DEFAULT_DATA = Path(__file__).resolve().parent / "data" / "live_viewer"


# ── the simulated bench ───────────────────────────────────────────────

class Sim:
    """Four controllers and four readouts whose values depend on them. ``delay`` is the time one point takes."""

    def __init__(self, delay: float = 0.02):
        self.v = {"Vgt": 0.0, "Vbg": 0.0, "B": 0.0, "Vsd": 0.0, "RF": False}
        self.delay = delay
        self.speed = 1.0
        self.reads = 0
        self.fail_after: int | None = None
        self.t0 = time.time()

    def current(self) -> float:
        time.sleep(self.delay)
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            raise RuntimeError("the instrument stopped answering (simulated)")
        g, s, b = self.v["Vgt"], self.v["Vsd"], self.v["B"]
        peak = 1.0 / (1.0 + ((g - 0.3 * (1 + b)) / 0.15) ** 2)
        diamonds = np.sign(s) * max(abs(s) - 2.0 * abs(np.sin(np.pi * g * 2.0)), 0.0) * 0.3
        drift = 0.2 * np.sin((time.time() - self.t0) / 7.0)
        value = peak * (1 + 0.5 * np.tanh(s)) + diamonds + drift + RNG.normal(0, 0.02)
        return float(value * 1.3 if self.v["RF"] else value)

    def phase(self) -> float:
        return float(40 * np.arctan((self.v["Vgt"] - 0.3) / 0.15) + RNG.normal(0, 1.0))

    def spectrum(self) -> np.ndarray:
        centre = 6.0e9 + 0.8e9 * np.tanh(self.v["Vgt"]) + 0.3e9 * self.v["B"]
        return -10 - 18 * np.exp(-(((FREQ - centre) / 0.12e9) ** 2)) + RNG.normal(0, 0.15, FREQ.size)

    def vna(self) -> np.ndarray:
        mag = self.spectrum()[:41]
        return np.vstack([mag, np.unwrap(np.linspace(0, 3, 41) + 0.01 * mag)])


def make_bench(root: Path, sim: Sim) -> Bench:
    bench = Bench(data_root=root)
    units = {"Vgt": "V", "Vbg": "V", "B": "T", "Vsd": "mV"}
    for name, unit in units.items():
        bench.add_controller(name, get_func=lambda n=name: sim.v[n], set_func=lambda value, n=name: sim.v.__setitem__(n, value), unit=unit)
    bench.add_controller("RF", get_func=lambda: sim.v["RF"], set_func=lambda value: sim.v.__setitem__("RF", bool(value)))   # on/off, no unit
    bench.add_readout("current", kind="scalar", unit="nA", get_func=sim.current)
    bench.add_readout("phase", kind="scalar", unit="deg", get_func=sim.phase)
    bench.add_readout("spectrum", kind="trace", shape=(FREQ.size,), unit="dB",
                      trailing_dims=[TrailingDim("freq", unit="Hz", values=FREQ)], get_func=sim.spectrum)
    bench.add_readout("vna", kind="image", shape=(2, 41), get_func=sim.vna,
                      trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "rad"]),
                                     TrailingDim("freq", unit="Hz", values=FREQ[:41])])
    return bench


# ── the scenarios: each returns the procedure to run ──────────────────

def line(bench, sim, quick):
    return Procedure(name="line", bench=bench, readouts=["current", "phase"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 41 if quick else 201))])


def spectra(bench, sim, quick):
    return Procedure(name="spectra", bench=bench, readouts=["current", "spectrum"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 15 if quick else 61))])


def heatmap(bench, sim, quick):
    n, m = (9, 21) if quick else (41, 101)
    return Procedure(name="heatmap", bench=bench, readouts=["current"], snake=True,
                     sweeps=[Sweep("Vsd", np.linspace(-5, 5, n)), Sweep("Vgt", np.linspace(-1, 1, m))])


def cube(bench, sim, quick):
    shape = (3, 5, 9) if quick else (5, 21, 41)
    return Procedure(name="cube", bench=bench, readouts=["current", "spectrum"], sweeps=[
        Sweep("B", np.linspace(0, 1, shape[0])), Sweep("Vsd", np.linspace(-5, 5, shape[1])),
        Sweep("Vgt", np.linspace(-1, 1, shape[2])),
    ])


def parametric(bench, sim, quick):
    n, m = (4, 12) if quick else (15, 31)
    return Procedure(name="parametric", bench=bench, readouts=["current", "spectrum"], sweeps=[
        Sweep("B", np.linspace(0, 1, n)),
        MultiSweep(["Vgt", "Vbg"], [np.linspace(-1, 1, m), np.linspace(0, 3, m)]),
    ])


def images(bench, sim, quick):
    return Procedure(name="images", bench=bench, readouts=["current", "vna"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 15 if quick else 61))])


def monitor(bench, sim, quick):
    return MonitorProcedure(name="monitor", bench=bench, readouts=["current", "spectrum"],
                            interval=0.2 * sim.speed, duration=1.5 if quick else 60)


def events(bench, sim, quick):
    actions = [("Vgt", 0.25), ("RF", True), ("Vsd", 2.0), ("Vgt", 0.5), ("RF", False), ("B", 0.3), ("Vsd", -2.0), ("Vgt", -0.5)]
    every = 5 if quick else 20

    def step(sample_index, data):
        if sample_index and sample_index % every == 0:
            param, value = actions[(sample_index // every - 1) % len(actions)]
            bench[param] = value                                    # logged as an event

    return MonitorProcedure(name="events", bench=bench, readouts=["current", "phase"], interval=0.1 * sim.speed,
                            duration=1.5 if quick else 40, after_point=step)


def long(bench, sim, quick):
    sim.delay = 0.01 if quick else 0.05 * sim.speed
    return Procedure(name="long", bench=bench, readouts=["current", "spectrum"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 60 if quick else 1500))])


def error(bench, sim, quick):
    sim.fail_after = 20 if quick else 80
    return Procedure(name="error", bench=bench, readouts=["current"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 40 if quick else 200))])


def big(bench, sim, quick):
    sim.delay = 0.0
    n = 30 if quick else 150
    return Procedure(name="big", bench=bench, readouts=["current"], write_mode=WriteMode.SWEEPWISE,
                     sweeps=[Sweep("Vsd", np.linspace(-5, 5, n)), Sweep("Vgt", np.linspace(-1, 1, n))])


SCENARIOS = {
    "line": (line, "1D sweep, two scalar readouts"),
    "spectra": (spectra, "1D sweep with a trace readout"),
    "heatmap": (heatmap, "2D snake scan"),
    "cube": (cube, "3D scan, same name every run (sliders, saved layout)"),
    "parametric": (parametric, "two controllers on one axis, plus an outer axis"),
    "images": (images, "scalar + image readouts (images are not plottable yet)"),
    "monitor": (monitor, "time series of a scalar and a trace"),
    "events": (events, "monitor that sets controllers and toggles an RF switch (events)"),
    "long": (long, "slow 1D sweep to try the builder and stopping"),
    "error": (error, "a readout fails part-way: the run ends as Failed"),
    "big": (big, "2D 150 x 150 as fast as possible"),
}
PLAYLIST = ["line", "heatmap", "spectra", "cube", "images"]


# ── running ───────────────────────────────────────────────────────────

def run_one(name: str, args, bench, sim) -> str:
    """Run one scenario and return how it ended (the status in its metadata: completed, stopped, error, interrupted)."""
    proc = SCENARIOS[name][0](bench, sim, args.quick)
    runner = ExperimentRunner()
    monitoring = isinstance(proc, MonitorProcedure)
    if args.stop_after:
        threading.Timer(args.stop_after, runner.stop_monitor if monitoring else runner.stop).start()
    print(f"\n── {name}: {SCENARIOS[name][1]}")
    try:
        path = (runner.run_monitor if monitoring else runner.run)(proc, save_plot=False)
    except Exception as exc:
        print(f"the run raised: {exc}")
        return "error"
    return (read_metadata(path).get("status") if path else None) or "unknown"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Scenarios for the orchid live viewer.", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", help="a scenario name, 'playlist', or 'list'")
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--wait", type=float, default=4.0)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--stop-after", type=float, default=None, metavar="SECONDS")
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    if args.scenario == "list":
        for name, (_, text) in SCENARIOS.items():
            print(f"  {name:<11}{text}")
        print(f"  {'playlist':<11}{', '.join(PLAYLIST)}, one after another")
        return 0
    if args.scenario != "playlist" and args.scenario not in SCENARIOS:
        parser.error(f"unknown scenario {args.scenario!r}; try: list")

    names = PLAYLIST if args.scenario == "playlist" else [args.scenario]
    args.data_root.mkdir(parents=True, exist_ok=True)
    sim = Sim(delay=0.02 * args.speed)
    sim.speed = args.speed
    bench = make_bench(args.data_root, sim)
    try:
        server = bench.serve(port=args.port)
    except EndpointError as exc:
        print(f"cannot start the endpoint: {exc}")
        return 1
    print(f"Endpoint on {server.url}. Start the viewer in another terminal:  orchid-viewer")
    print(f"Data goes to {args.data_root}")
    try:
        print(f"Waiting {args.wait:g} s before the first run (Ctrl+C to quit)…")
        time.sleep(args.wait)
        while True:
            for name in names:
                sim.fail_after, sim.delay = None, 0.02 * args.speed          # each scenario starts from the same sim
                sim.reads = 0
                outcome = run_one(name, args, bench, sim)
                print(f"   -> {outcome}")
                if outcome == "interrupted":
                    return 130
                time.sleep(PAUSE_BETWEEN_RUNS * args.speed if args.repeat or len(names) > 1 else 0)
            if not args.repeat:
                break
    except KeyboardInterrupt:
        pass
    finally:
        bench.stop_serving()
    return 0


if __name__ == "__main__":
    sys.exit(main())
