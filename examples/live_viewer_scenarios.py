"""Scenarios for trying the live viewer: each one is a small simulated experiment with a bench that serves.

Usage (two terminals)
---------------------
    python examples/live_viewer_scenarios.py list                 # the menu
    python examples/live_viewer_scenarios.py heatmap              # terminal 1: run a scenario
    orchid-viewer                                                 # terminal 2 (or: python -m orchid.live.viewer)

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
    line         1D sweep, two scalar readouts            -> two line plots against Vgt
    spectra      1D sweep with a trace readout            -> line + the trace against freq; add a heatmap freq x Vgt
    heatmap      2D snake scan (Coulomb diamonds)         -> heatmap fills row by row, direction alternating
    logscan      2D scan, power and frequency in decades  -> log axes by themselves; in Edit, set Colours to Log
    hysteresis   field swept up and back at each temperature (reverse=True) -> both halves meet at the turn; Edit: Direction
    cube         3D scan, same name every run             -> sliders + "latest"; build plots, run again: layout is reused
    parametric   gate + back gate move together, B outer  -> 2 axes share one dimension (one slider, no clash)
    images       VNA image (mag/phase components) + lock-in -> mag against freq, X and Y against Vgt; "Edit": Component, index
    vna_scan     2D scan (Vsd x Vgt) of a (2, 801) VNA image -> mag trace with sliders; add a heatmap freq x Vgt, or freq x "Vsd > Vgt" (stacked)
    camera       a 2-D frame per point                    -> heatmap of x and y (um, or index) with sliders
    layers       an image and virtual readouts from it    -> the "mag" component directly and as a virtual trace, its minimum as a line
    monitor      endless-style time series                -> lines against time + latest trace; add a heatmap freq x time; Stop ends it as "Stopped"
    loop         monitor of a lock-in                     -> Edit "Lockin · Y vs time": X axis "lockin · X"
    events       monitor that sets controllers and an RF switch -> event strip above the plot, Events tab: select, compare
    long         slow 1D sweep (~75 s)                    -> progress/ETA and the Stop button (one click); Ctrl+C or --stop-after also end it
    error        readout fails after 80 points            -> run ends as "Failed", data kept
    big          2D 150 x 150 as fast as possible         -> how the viewer copes with a lot of points
    playlist     line, heatmap, spectra, cube, images, camera -> runs switch; layouts per name; late viewer start
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

from orchid import Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, TrailingDim, WriteMode
from orchid.live.server import EndpointError
from orchid.utils import read_metadata

FREQ = np.linspace(4.0e9, 8.0e9, 61)
VNA_FREQ = np.linspace(4.0e9, 8.0e9, 41)         # the image readout's frequency axis (same range, fewer points)
CAM_X, CAM_Y = np.linspace(-40, 40, 48), np.linspace(-20, 20, 32)      # camera pixel positions (um)
S21_FREQ = np.linspace(4.0e9, 8.0e9, 801)        # a full-resolution VNA sweep
RNG = np.random.default_rng()
PAUSE_BETWEEN_RUNS = 6.0
DEFAULT_DATA = Path(__file__).resolve().parent / "data" / "live_viewer"


# ── the simulated bench ───────────────────────────────────────────────

class Sim:
    """The controllers and the readouts whose values depend on them. ``delay`` is the time one point takes."""

    def __init__(self, delay: float = 0.02):
        self.v = {"Vgt": 0.0, "Vbg": 0.0, "B": 0.0, "Vsd": 0.0, "RF": False, "P": 1e-3, "f": 1e3, "T": 1.0}
        self.magnet = -1.0             # the magnetisation of the hysteresis scenario's sample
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
        """Magnitude (dB) and phase (rad) over VNA_FREQ: the spectrum's dip, seen by a VNA."""
        mag = np.interp(VNA_FREQ, FREQ, self.spectrum())
        return np.vstack([mag, np.unwrap(np.linspace(0, 3, VNA_FREQ.size) + 0.01 * mag)])

    def s21(self) -> np.ndarray:
        """A (2, 801) VNA trace over S21_FREQ: magnitude (dB) and phase (deg) of a resonance that Vgt tunes and
        Vsd broadens and shifts a little."""
        time.sleep(self.delay)
        g, s = self.v["Vgt"], self.v["Vsd"]
        centre = 6.0e9 + 0.6e9 * np.tanh(2 * g) + 0.02e9 * s
        width = 20e6 + 8e6 * abs(s)
        x = (S21_FREQ - centre) / (width / 2)
        response = 1 - 0.9 / (1 + 1j * x)                        # a notch: the dip deepens and the phase swings
        mag = 20 * np.log10(np.abs(response)) + RNG.normal(0, 0.1, S21_FREQ.size)
        phase = np.degrees(np.angle(response)) + RNG.normal(0, 0.5, S21_FREQ.size)
        return np.vstack([mag, phase])

    def lockin(self) -> np.ndarray:
        """X and Y (mV) of a lock-in: one trace made of two layers."""
        amplitude, angle = abs(self.current()), np.deg2rad(self.phase())
        return np.array([amplitude * np.cos(angle), amplitude * np.sin(angle)])

    def response(self) -> float:
        """The output (V) of a low-pass filter at 100 kHz, driven with power P at frequency f, over a small noise floor."""
        time.sleep(self.delay)
        return float(np.sqrt(self.v["P"]) / (1 + (self.v["f"] / 1e5) ** 2) + abs(RNG.normal(0, 2e-6)))

    def hall(self) -> float:
        """The Hall signal (mV) of a magnet that switches at its coercive field, against the way B is swept, and
        softens as T rises."""
        time.sleep(self.delay)
        b, t = self.v["B"], self.v["T"]
        coercive, width = 0.7 * (1 - t / 12), 0.08 + 0.01 * t
        up, down = np.tanh((b - coercive) / width), np.tanh((b + coercive) / width)      # the two branches of the loop
        self.magnet = min(max(self.magnet, up), down)
        return float((1 - t / 15) * self.magnet + 0.1 * b + RNG.normal(0, 0.015))

    def camera(self) -> np.ndarray:
        """A CAM_Y x CAM_X frame (counts): a spot that moves with Vgt and grows with B."""
        cx, cy, width = 20 * np.tanh(self.v["Vgt"]), 5 * np.sin(3 * self.v["Vgt"]), 6 + 6 * self.v["B"]
        spot = 900 * np.exp(-(((CAM_X[None, :] - cx) ** 2 + (CAM_Y[:, None] - cy) ** 2) / (2 * width**2)))
        return spot + RNG.poisson(30, (CAM_Y.size, CAM_X.size))


def make_bench(root: Path, sim: Sim) -> Bench:
    bench = Bench(data_root=root)
    units = {"Vgt": "V", "Vbg": "V", "B": "T", "Vsd": "mV", "P": "W", "f": "Hz", "T": "K"}
    for name, unit in units.items():
        bench.add_controller(name, get_func=lambda n=name: sim.v[n], set_func=lambda value, n=name: sim.v.__setitem__(n, value), unit=unit)
    bench.add_controller("RF", get_func=lambda: sim.v["RF"], set_func=lambda value: sim.v.__setitem__("RF", bool(value)))   # on/off, no unit
    bench.add_readout("current", kind="scalar", unit="nA", get_func=sim.current)
    bench.add_readout("phase", kind="scalar", unit="deg", get_func=sim.phase)
    bench.add_readout("spectrum", kind="trace", shape=(FREQ.size,), unit="dB",
                      trailing_dims=[TrailingDim("freq", unit="Hz", values=FREQ)], get_func=sim.spectrum)
    bench.add_readout("vna", kind="image", shape=(2, 41), get_func=sim.vna,
                      trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "rad"]),
                                     TrailingDim("freq", unit="Hz", values=VNA_FREQ)])
    bench.add_readout("s21", kind="image", shape=(2, S21_FREQ.size), get_func=sim.s21,
                      trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]),
                                     TrailingDim("freq", unit="Hz", values=S21_FREQ)])
    bench.add_readout("lockin", kind="trace", shape=(2,), get_func=sim.lockin,
                      trailing_dims=[TrailingDim("component", values=["X", "Y"], data_units=["mV", "mV"])])
    bench.add_readout("response", kind="scalar", unit="V", get_func=sim.response)
    bench.add_readout("hall", kind="scalar", unit="mV", get_func=sim.hall)
    bench.add_readout("camera", kind="image", shape=(CAM_Y.size, CAM_X.size), unit="counts", get_func=sim.camera,
                      trailing_dims=[TrailingDim("y", unit="um", values=CAM_Y), TrailingDim("x", unit="um", values=CAM_X)])
    # the viewer plots a component of an image directly; a virtual readout is the way to a derived value (the minimum)
    bench.add_virtual_readout("vna_mag", sources=["vna"], transform=lambda d: d["vna"][0], kind="trace",
                              shape=(41,), unit="dB", trailing_dims=[TrailingDim("freq", unit="Hz", values=VNA_FREQ)])
    bench.add_virtual_readout("vna_min", sources=["vna"], transform=lambda d: float(np.min(d["vna"][0])), unit="dB")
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


def logscan(bench, sim, quick):
    n, m = (5, 9) if quick else (25, 61)
    return Procedure(name="logscan", bench=bench, readouts=["response"],
                     sweeps=[Sweep("P", np.geomspace(1e-6, 1e-2, n)), Sweep("f", np.geomspace(1e3, 1e7, m))])


def hysteresis(bench, sim, quick):
    n, m = (6, 21) if quick else (21, 81)
    return Procedure(name="hysteresis", bench=bench, readouts=["hall"],
                     sweeps=[Sweep("T", np.linspace(1.5, 9.5, n)), Sweep("B", np.linspace(-2, 2, m), reverse=True)])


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
    return Procedure(name="images", bench=bench, readouts=["current", "vna", "lockin"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 15 if quick else 61))])


def lockin(bench, sim, quick):
    return Procedure(name="lockin", bench=bench, readouts=["current", "lockin"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 41 if quick else 101))])


def vna_scan(bench, sim, quick):
    # Vsd outer, Vgt inner: a (2, 801) image per point -> data of shape (Vsd, Vgt, 2, 801)
    n, m = (5, 9) if quick else (21, 41)
    return Procedure(name="vna_scan", bench=bench, readouts=["s21"], sweeps=[
        Sweep("Vsd", np.linspace(-5, 5, n)), Sweep("Vgt", np.linspace(-1, 1, m)),
    ])


def camera(bench, sim, quick):
    return Procedure(name="camera", bench=bench, readouts=["camera"], sweeps=[
        Sweep("B", np.linspace(0, 1, 2 if quick else 4)), Sweep("Vgt", np.linspace(-1, 1, 8 if quick else 41)),
    ])


def layers(bench, sim, quick):
    # the virtual readouts' source (the image) must be recorded too
    return Procedure(name="layers", bench=bench, readouts=["vna", "vna_mag", "vna_min"],
                     sweeps=[Sweep("Vgt", np.linspace(-1, 1, 15 if quick else 61))])


def monitor(bench, sim, quick):
    return MonitorProcedure(name="monitor", bench=bench, readouts=["current", "spectrum", "vna"],
                            interval=0.2 * sim.speed, duration=1.5 if quick else 60)


def loop(bench, sim, quick):
    def drift(sample_index, data):
        sim.v["Vgt"] = 0.3 + 0.4 * np.sin(sample_index / 40)      # the gate wanders over the peak: X and Y trace a loop

    return MonitorProcedure(name="loop", bench=bench, readouts=["lockin", "current"], interval=0.1 * sim.speed,
                            duration=1.5 if quick else 60, after_point=drift)


def events(bench, sim, quick):
    actions = [("Vgt", 0.25), ("RF", True), ("Vsd", 2.0), ("Vgt", 0.5), ("RF", False), ("B", 0.3), ("Vsd", -2.0), ("Vgt", -0.5)]
    every = 5 if quick else 20

    def step(sample_index, data):
        if sample_index and sample_index % every == 0:
            param, value = actions[(sample_index // every - 1) % len(actions)]
            bench[param] = value                                    # logged as an event

    return MonitorProcedure(name="events", bench=bench, readouts=["current", "phase", "spectrum"], interval=0.1 * sim.speed,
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
    "logscan": (logscan, "2D scan over decades of power and frequency (log axes by themselves)"),
    "hysteresis": (hysteresis, "2D scan with the field swept there and back (reverse=True)"),
    "cube": (cube, "3D scan, same name every run (sliders, saved layout)"),
    "parametric": (parametric, "two controllers on one axis, plus an outer axis"),
    "images": (images, "an image with components (VNA mag/phase) and a lock-in trace of components (X, Y)"),
    "lockin": (lockin, "1D sweep of a scalar and a lock-in trace of components (X, Y), no image"),
    "vna_scan": (vna_scan, "2D scan (Vsd, Vgt) of a VNA: a (2, 801) mag/phase image over frequency per point"),
    "camera": (camera, "a 2-D frame per point: a heatmap of the frame"),
    "layers": (layers, "an image's component plotted directly and through a virtual readout, plus a scalar from it"),
    "monitor": (monitor, "a scalar against time, the latest trace and image component"),
    "loop": (loop, "monitor of a lock-in: plot Y against X"),
    "events": (events, "monitor that sets controllers and toggles an RF switch (events)"),
    "long": (long, "slow 1D sweep to try the builder and stopping"),
    "error": (error, "a readout fails part-way: the run ends as Failed"),
    "big": (big, "2D 150 x 150 as fast as possible"),
}
PLAYLIST = ["line", "heatmap", "spectra", "cube", "images", "camera"]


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
        path = (runner.run_monitor if monitoring else runner.run)(proc)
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
