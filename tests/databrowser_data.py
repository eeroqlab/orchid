"""Demo runs for the Data Browser's tests, written with plain zarr and pyyaml (the format in docs/data-format.md).

``tests/databrowser_demo.json`` holds the 20 demo runs of ``docs/design/data`` without their values: each
run's procedure.yaml and metadata.yaml, the vault's manifest and arrays (shapes, dtypes, fill values, dimension
names, units, coordinates), how many points a stopped or failed run wrote, and the events of the events monitor.
:func:`write_demo` writes those runs at the same paths, with values from the formulas of
``examples/live_viewer_scenarios.py`` (seeded noise, no clock), so the tests run on any checkout without
``docs/design`` and without orchid's runner.

``DATA`` is the folder of those runs, written once per test session into a temporary folder: copy runs out of it
before writing into them (``.orchid/``, workspace files), as the tests do.
"""

from __future__ import annotations

import atexit
import json
import shutil
import tempfile
import zlib
from functools import cache
from pathlib import Path

import numpy as np
import yaml
import zarr

SPEC = Path(__file__).resolve().parent / "databrowser_demo.json"
STATE = {"Vgt": 0.0, "Vbg": 0.0, "B": 0.0, "Vsd": 0.0, "RF": False}     # the simulated bench at rest

# ── the scenarios' readouts, on arrays of controller values ───────────


class Signals:
    """The readouts of examples/live_viewer_scenarios.py's ``Sim``, for many points at once. ``v`` maps each
    controller to an array of its value at every point (the grid's shape, or the samples of a monitor); ``t`` is
    the time of each point in seconds (the drift's clock, monitors only)."""

    def __init__(self, v: dict, t, seed: int):
        self.v, self.t, self.rng = v, t, np.random.default_rng(seed)
        self.shape = np.shape(v["Vgt"])

    def noise(self, scale, *tail):
        return self.rng.normal(0, scale, self.shape + tail)

    def current(self):
        g, s, b = self.v["Vgt"], self.v["Vsd"], self.v["B"]
        peak = 1.0 / (1.0 + ((g - 0.3 * (1 + b)) / 0.15) ** 2)
        diamonds = np.sign(s) * np.maximum(np.abs(s) - 2.0 * np.abs(np.sin(np.pi * g * 2.0)), 0.0) * 0.3
        drift = 0.2 * np.sin(self.t / 7.0) if self.t is not None else 0.0
        value = peak * (1 + 0.5 * np.tanh(s)) + diamonds + drift + self.noise(0.02)
        return np.where(self.v["RF"], value * 1.3, value)

    def phase(self):
        return 40 * np.arctan((self.v["Vgt"] - 0.3) / 0.15) + self.noise(1.0)

    def spectrum(self, freq):
        centre = 6.0e9 + 0.8e9 * np.tanh(self.v["Vgt"]) + 0.3e9 * self.v["B"]
        return -10 - 18 * np.exp(-(((freq - centre[..., None]) / 0.12e9) ** 2)) + self.noise(0.15, freq.size)

    def vna(self, freq):
        mag = self.spectrum(freq)                     # the spectrum's dip on the VNA's own (coarser) frequency axis
        phase = np.linspace(0, 3, freq.size) + 0.01 * mag
        return np.stack([mag, phase], axis=-2)

    def s21(self, freq):
        g, s = self.v["Vgt"][..., None], self.v["Vsd"][..., None]
        centre = 6.0e9 + 0.6e9 * np.tanh(2 * g) + 0.02e9 * s
        width = 20e6 + 8e6 * np.abs(s)
        response = 1 - 0.9 / (1 + 1j * (freq - centre) / (width / 2))
        mag = 20 * np.log10(np.abs(response)) + self.noise(0.1, freq.size)
        phase = np.degrees(np.angle(response)) + self.noise(0.5, freq.size)
        return np.stack([mag, phase], axis=-2)

    def lockin(self):
        amplitude, angle = np.abs(self.current()), np.deg2rad(self.phase())
        return np.stack([amplitude * np.cos(angle), amplitude * np.sin(angle)], axis=-1)

    def camera(self, y, x):
        g, b = self.v["Vgt"][..., None, None], self.v["B"][..., None, None]
        cx, cy, width = 20 * np.tanh(g), 5 * np.sin(3 * g), 6 + 6 * b
        spot = 900 * np.exp(-(((x - cx) ** 2 + (y[:, None] - cy) ** 2) / (2 * width**2)))
        return spot + self.rng.poisson(30, self.shape + (y.size, x.size))


# ── writing one run ───────────────────────────────────────────────────

def _coords(spec: dict) -> dict:
    """The values of every coordinate array (controllers, trailing axes, labels, ``_time``)."""
    out = {}
    for a in spec["arrays"]:
        v = a.get("values")
        if isinstance(v, dict) and "linspace" in v:
            out[a["name"]] = np.linspace(*v["linspace"], a["shape"][0])
        elif isinstance(v, dict) and "time" in v:
            out[a["name"]] = v["time"] + np.linspace(0.0, v["span"], a["shape"][0])
        elif isinstance(v, list):
            out[a["name"]] = np.array(v)
    return out


def _events(spec: dict, t0: float) -> list[dict]:
    actions = spec["events"]["actions"]
    return [{"elapsed": round(t + 0.0015, 3), "param": actions[k % len(actions)][0], "time": t0 + t,
             "value": actions[k % len(actions)][1]} for k, t in enumerate(spec["events"]["t"])]


def _state(spec: dict, coords: dict):
    """Each controller's value at every point, and each point's time (monitors) or None."""
    manifest = spec["manifest"]
    if manifest["kind"] == "monitor":
        t = coords["_time"] - coords["_time"][0]
        v = {k: np.full(t.shape, x, dtype=type(x)) for k, x in STATE.items()}
        for e in _events(spec, 0.0) if spec.get("events") else []:
            v[e["param"]][t >= e["time"]] = e["value"]
        return v, t
    dims = sorted({a["dim"] for a in manifest["axes"]})
    shape = tuple(len(coords[next(a["name"] for a in manifest["axes"] if a["dim"] == d)]) for d in dims)
    v = {k: np.full(shape, x, dtype=type(x)) for k, x in STATE.items()}
    for a in manifest["axes"]:
        index = [None] * len(shape)
        index[a["dim"]] = slice(None)
        v[a["name"]] = np.broadcast_to(coords[a["name"]][tuple(index)], shape)
    return v, None


def _readout(sig: Signals, name: str, coords: dict) -> np.ndarray:
    if name in ("current", "phase"):
        return getattr(sig, name)()
    if name == "spectrum":
        return sig.spectrum(coords["spectrum.freq"])
    if name == "vna":
        return sig.vna(coords["vna.freq"])
    if name == "vna_mag":
        return sig.vna(coords["vna_mag.freq"])[..., 0, :]
    if name == "vna_min":
        return sig.vna(coords["vna.freq"])[..., 0, :].min(axis=-1)
    if name == "s21":
        return sig.s21(coords["s21.freq"])
    if name == "lockin":
        return sig.lockin()
    if name == "camera":
        return sig.camera(coords["camera.y"], coords["camera.x"])
    raise KeyError(f"no formula for readout {name!r}")


def _visited(shape: tuple, snake: bool) -> np.ndarray:
    """For every grid position, the step at which the runner visits it (snake: an axis runs backwards while the
    loop counter of the axis outside it is odd)."""
    order = np.arange(int(np.prod(shape))).reshape(shape)
    if not snake or len(shape) < 2:
        return order
    counters = np.indices(shape)
    positions = tuple(np.where(counters[k - 1] % 2 == 1, n - 1 - counters[k], counters[k]) if k else counters[0]
                      for k, n in enumerate(shape))
    visited = np.empty_like(order)
    visited[positions] = order
    return visited


def write_run(spec: dict, run_dir: Path) -> Path:
    """Write one run of the spec into ``run_dir``: procedure.yaml, metadata.yaml, events.yaml and vault.zarr."""
    run_dir.mkdir(parents=True)
    coords = _coords(spec)
    v, t = _state(spec, coords)
    sig = Signals(v, t, seed=zlib.crc32(spec["path"].encode()))
    grid = np.shape(v["Vgt"])
    unwritten = None
    if "written" in spec:                                   # a stopped or failed sweep: points after these are NaN
        snake = bool((spec["procedure"].get("settings") or {}).get("snake"))
        unwritten = _visited(grid, snake) >= spec["written"]
    group = zarr.open_group(str(run_dir / "vault.zarr"), mode="w", zarr_format=3)
    group.attrs.update({"zarro": spec["manifest"], **spec["metadata"]})
    for a in spec["arrays"]:
        shape = tuple(a["shape"])
        if a["name"] in coords:
            data = coords[a["name"]]
        else:
            data = np.asarray(_readout(sig, a["name"], coords), dtype=np.float64)
            assert data.shape == shape, (spec["path"], a["name"], data.shape, shape)
            if unwritten is not None:
                data = data.copy()
                data[unwritten] = np.nan
        if a["dtype"] == "string":
            array = group.create_array(a["name"], shape=shape, dtype=str, dimension_names=a["dims"])
        else:
            fill = np.nan if a["fill"] == "NaN" else a["fill"]
            chunks = (min(256, shape[0]),) + shape[1:] if spec["manifest"]["kind"] == "monitor" else shape
            array = group.create_array(a["name"], shape=shape, dtype=a["dtype"], chunks=chunks, fill_value=fill,
                                       dimension_names=a["dims"])
        array[...] = data
        if a["attrs"]:
            array.attrs.update(a["attrs"])
    (run_dir / "procedure.yaml").write_text(yaml.safe_dump(spec["procedure"], sort_keys=False))
    (run_dir / "metadata.yaml").write_text(yaml.safe_dump(spec["metadata"], sort_keys=False))
    if spec.get("events"):
        (run_dir / "events.yaml").write_text(yaml.safe_dump(_events(spec, float(coords["_time"][0])), sort_keys=True))
    return run_dir


# ── a small sweep of your own ─────────────────────────────────────────

def write_sweep(run_dir: Path, x, readouts: dict, *, controller: str = "x", unit: str | None = "V",
                name: str = "p") -> Path:
    """A completed 1-axis sweep over ``controller`` (values ``x``), written as orchid's runner writes it (manifest,
    arrays, procedure.yaml, metadata.yaml) without the runner. ``readouts``: ``{name: {"kind", "shape", "unit",
    "values" (one row per x), "trailing_dims": [TrailingDim or {"name", "unit", "values", "data_units"}]}}``. A
    trailing dim without values stores none (its axis runs over the index); a readout without trailing dims has
    an unnamed axis (``<readout>.sample`` for xarray)."""
    x = np.asarray(x, dtype=np.float64)
    run_dir.mkdir(parents=True)
    group = zarr.open_group(str(run_dir / "vault.zarr"), mode="w", zarr_format=3)
    manifest = {"version": 2, "kind": "sweep", "scan": "raster", "axes": [{"name": controller, "dim": 0, "unit": unit}],
                "readouts": []}
    proc_readouts = []
    coord = group.create_array(controller, shape=x.shape, dtype="float64", dimension_names=[controller])
    coord[...] = x
    if unit:
        coord.attrs["units"] = unit
    for r_name, r in readouts.items():
        shape = tuple(r.get("shape") or ())
        dims = [{k: getattr(td, k, None) if not isinstance(td, dict) else td.get(k)
                 for k in ("name", "unit", "values", "data_units")} for td in r.get("trailing_dims") or []]
        entry_dims, proc_dims, dim_names = [], [], [controller]
        for k, td in enumerate(dims):
            values = None if td["values"] is None else list(td["values"])
            text = values is not None and any(isinstance(v, str) for v in values)
            entry = {"name": td["name"], **({"unit": td["unit"]} if td["unit"] else {})}
            if text:
                entry.update(data_units=td["data_units"], values=values)
                proc_dims.append({"name": td["name"], "n": len(values), "labels": values, "data_units": td["data_units"]})
            else:
                proc_dims.append({"name": td["name"], "unit": td["unit"], "n": None if values is None else len(values),
                                  "min": None if values is None else float(values[0]),
                                  "max": None if values is None else float(values[-1])})
            if values is not None:
                arr = group.create_array(f"{r_name}.{td['name']}", shape=(len(values),), dtype=str if text else "float64",
                                         dimension_names=[f"{r_name}.{td['name']}"])
                arr[...] = np.array(values) if text else np.asarray(values, dtype=np.float64)
                if td["unit"]:
                    arr.attrs["units"] = td["unit"]
            entry_dims.append(entry)
            dim_names.append(f"{r_name}.{td['name']}")
        if shape and not dims:
            dim_names.append(f"{r_name}.sample")
        manifest["readouts"].append({"name": r_name, "kind": r["kind"], "shape": list(shape), "unit": r.get("unit"),
                                     "trailing_dims": entry_dims})
        proc_readouts.append({"name": r_name, "kind": r["kind"], "unit": r.get("unit"), "shape": list(shape) or None,
                              **({"trailing_dims": proc_dims} if proc_dims else {})})
        data = np.asarray(r["values"], dtype=np.float64)
        assert data.shape == x.shape + shape, (r_name, data.shape)
        arr = group.create_array(r_name, shape=data.shape, dtype="float32", fill_value=np.nan, dimension_names=dim_names)
        arr[...] = data
        if isinstance(r.get("unit"), str):
            arr.attrs["units"] = r["unit"]
    meta = {"tags": [], "status": "completed", "started": "2026-12-10T12:00:00-06:00",
            "finished": "2026-12-10T12:00:01-06:00", "duration_s": 1.0}
    group.attrs.update({"zarro": manifest, **meta})
    procedure = {"kind": "sweep", "name": name, "tags": [], "ndim": 1, "shape": [len(x)], "total_points": len(x),
                 "sweeps": [{"axis": 0, "type": "single", "controller": controller, "min": float(x[0]), "max": float(x[-1]),
                             "n": len(x), "unit": unit, "reverse": False}],
                 "readouts": proc_readouts, "settings": {"write_mode": "pointwise", "snake": False}, "vault_layout": 2,
                 "started": meta["started"]}
    (run_dir / "procedure.yaml").write_text(yaml.safe_dump(procedure, sort_keys=False))
    (run_dir / "metadata.yaml").write_text(yaml.safe_dump(meta, sort_keys=False))
    return run_dir


def write_monitor(run_dir: Path, t, readouts: dict, *, events=None, name: str = "mon", t0: float = 1797523200.0,
                  interval: float = 0.005) -> Path:
    """A completed monitor of scalars, written as orchid's runner writes it: ``_time`` (Unix seconds, ``t0 + t``) and
    one array per readout (``{name: {"unit", "values"}}``), and ``events`` (``[(t, param, value)]``) in events.yaml
    with ``time``, ``elapsed``, ``param`` and ``value`` and no unit."""
    t = np.asarray(t, dtype=np.float64)
    run_dir.mkdir(parents=True)
    group = zarr.open_group(str(run_dir / "vault.zarr"), mode="w", zarr_format=3)
    manifest = {"version": 2, "kind": "monitor", "axes": [], "readouts": [
        {"name": n, "kind": "scalar", "shape": [], "unit": r.get("unit"), "trailing_dims": []} for n, r in readouts.items()]}
    time = group.create_array("_time", shape=t.shape, dtype="float64", fill_value=0.0, dimension_names=["time"])
    time[...] = t0 + t
    time.attrs["units"] = "s (unix epoch)"
    for n, r in readouts.items():
        arr = group.create_array(n, shape=t.shape, dtype="float32", fill_value=0.0, dimension_names=["time"])
        arr[...] = np.asarray(r["values"], dtype=np.float64)
        arr.attrs.update({**({"units": r["unit"]} if r.get("unit") else {}), "coordinates": "_time"})
    meta = {"count": int(t.size), "tags": [], "readouts": {n: [] for n in readouts}, "status": "completed",
            "started": "2026-12-10T12:00:00-06:00", "finished": "2026-12-10T12:00:01-06:00", "duration_s": float(t[-1])}
    group.attrs.update({"zarro": manifest, **meta})
    procedure = {"kind": "monitor", "name": name, "tags": [],
                 "readouts": [{"name": n, "kind": "scalar", "unit": r.get("unit"), "shape": None} for n, r in readouts.items()],
                 "settings": {"interval": interval, "duration": float(t[-1]), "chunk_size": 8}, "started": meta["started"]}
    (run_dir / "procedure.yaml").write_text(yaml.safe_dump(procedure, sort_keys=False))
    (run_dir / "metadata.yaml").write_text(yaml.safe_dump(meta, sort_keys=False))
    if events:
        rows = [{"elapsed": round(float(at), 3), "param": p, "time": t0 + float(at),
                 "value": v.item() if isinstance(v, np.generic) else v} for at, p, v in events]   # yaml can't write numpy
        (run_dir / "events.yaml").write_text(yaml.safe_dump(rows, sort_keys=True))
    return run_dir


# ── the demo root ─────────────────────────────────────────────────────

def specs() -> list[dict]:
    return json.loads(SPEC.read_text())["runs"]


def write_demo(root: Path, paths=None) -> Path:
    """Write the demo runs (all, or those in ``paths``) under ``root`` as ``<date>/<fridge>/<run_id>/``."""
    for spec in specs():
        if paths is None or spec["path"] in paths:
            write_run(spec, Path(root) / spec["path"])
    return Path(root)


@cache
def demo_root() -> Path:
    """The demo runs, written once per process into a temporary folder removed at exit."""
    tmp = Path(tempfile.mkdtemp(prefix="orchid-demo-"))
    atexit.register(shutil.rmtree, tmp, True)
    return write_demo(tmp / "data")


DATA = demo_root()
