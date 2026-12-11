"""Thumbnails of saved runs, computed from the vault with strided reads and cached in the run folder.

Which data (first rule that applies):

1. ``spec``: a plot saved as the run's preview (``preview.json``, one panel in the live viewer's
   ``viewer/layout.py _panel_to_dict`` format), drawn as a line or a map.
2. ``scalar``: the first scalar readout. One sweep axis: a line against it; two or more: a map of the
   two innermost axes, outer axes at their middle index; a monitor: a line against its samples.
3. With no scalar: ``component``, a readout with a ``component`` dimension, its first component, minimum
   over its other trailing axes; ``frame``, a 2-D frame without components at the middle grid point;
   ``trace``, any other trace, minimum over its axis.

Lines have at most 120 points and maps at most 48 × 64 cells. Values are scaled to integers 0–99
between their 1st and 99th percentile; unwritten points are -1. The result, with the written fraction
and the size on disk, goes to ``<run>/.orchid/preview.json`` and is computed again when
``vault.zarr/zarr.json`` or ``metadata.yaml`` changes, or after a few seconds for a run with no
``status`` yet (its data changes without either file changing). A folder that can't be written keeps
its thumbnail in memory.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from ..vault import open_run
from . import process
from .plotdata import spec_thumb

log = logging.getLogger("orchid.databrowser.thumbs")

VERSION = 2                                   # 2: maps carry Auto colours (cmap), plot-2d
CACHE_DIR = ".orchid"
CACHE_FILE = "preview.json"
LINE_POINTS = 120
MAP_ROWS, MAP_COLS = 48, 64
RUNNING_REFRESH_S = 10.0


def _mtime(path: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def made_from(run_dir: str) -> dict:
    return {"zarr_json_mtime": _mtime(os.path.join(run_dir, "vault.zarr", "zarr.json")),
            "metadata_mtime": _mtime(os.path.join(run_dir, "metadata.yaml"))}


def size_on_disk(run_dir: str) -> int:
    """Bytes in the run folder's files, not counting the thumbnail cache."""
    total = 0
    for top, dirs, files in os.walk(run_dir):
        if top == run_dir and CACHE_DIR in dirs:
            dirs.remove(CACHE_DIR)
        for f in files:
            try:
                total += os.stat(os.path.join(top, f)).st_size
            except OSError:
                pass
    return total


def cache_path(run_dir: str) -> str:
    return os.path.join(run_dir, CACHE_DIR, CACHE_FILE)


def read_cache(run_dir: str) -> dict | None:
    try:
        with open(cache_path(run_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_cache(run_dir: str, record: dict) -> bool:
    """Write the record into the run folder; False if the folder can't be written."""
    folder = os.path.join(run_dir, CACHE_DIR)
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".preview-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, separators=(",", ":"))
        os.chmod(tmp, 0o644)              # mkstemp makes it owner-only; others opening the run must read it
        os.replace(tmp, cache_path(run_dir))
        return True
    except OSError:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


# ── which data ───────────────────────────────────────────────────────

def _grid_dims(run) -> list[dict]:
    """One entry per grid dimension: label, unit, n, first and last coordinate."""
    if run.kind == "monitor":
        n = run.shape[0]
        return [{"label": "time", "unit": "s", "n": n, "min": 0.0, "max": float(run.duration or 0.0), "names": ["time"]}]
    on_dim: dict[int, list] = {}
    for ax in run.axes.values():
        on_dim.setdefault(ax.dim, []).append(ax)
    dims = []
    for d in sorted(on_dim):
        axes = on_dim[d]
        first = axes[0]
        label = first.name if len(axes) == 1 else f"({', '.join(a.name for a in axes)})"
        values = np.asarray(first.values, dtype=float) if first.values.dtype.kind in "iuf" else None
        dims.append({"label": label, "unit": run.control_units.get(first.name, first.unit), "n": first.length,
                     "min": float(values[0]) if values is not None and len(values) else None,
                     "max": float(values[-1]) if values is not None and len(values) else None,
                     "names": [a.name for a in axes]})
    return dims


def _trailing_dims(run, readout) -> list[dict]:
    coords = run.trailing_coords.get(readout.name, {})
    units = getattr(run, "_dim_unit", {}).get(readout.name, {})
    dims = []
    for i, name in enumerate(readout.trailing_dims or tuple(f"dim{k}" for k in range(len(readout.shape)))):
        values = coords.get(name)
        numeric = values is not None and np.asarray(values).dtype.kind in "iuf" and len(values)
        dims.append({"label": name, "unit": units.get(name), "n": readout.shape[i] if i < len(readout.shape) else None,
                     "min": float(values[0]) if numeric else None, "max": float(values[-1]) if numeric else None,
                     "names": [name], "labels": [str(v) for v in values] if values is not None and not numeric else None})
    return dims


def choose(run, spec: dict | None = None) -> dict | None:
    """The plan for a run's thumbnail: readout, what to do with each array dimension, and labels.

    Each dimension of the readout's array (grid dims, then trailing dims) gets ``"x"``, ``"y"``,
    ``"min"`` or an index."""
    grid = _grid_dims(run)
    readouts = list(run.readouts.values())
    if not readouts:
        return None

    def middle(dims):
        return [d["n"] // 2 if d["n"] else 0 for d in dims]

    def for_grid():
        roles: list = middle(grid)
        if len(grid) >= 1:
            roles[-1] = "x"
        if len(grid) >= 2:
            roles[-2] = "y"
        return roles

    if spec and spec.get("readout") in run.readouts:
        r = run.readouts[spec["readout"]]
        trailing = _trailing_dims(run, r)
        dims = grid + trailing
        roles: list = middle(dims)
        slices = spec.get("slices") or {}
        for i, d in enumerate(dims):
            for name in d["names"]:
                if name in slices and isinstance(slices[name], int):
                    roles[i] = max(0, min(slices[name], (d["n"] or 1) - 1))
            if d["label"] == "component" and spec.get("component") and d.get("labels") and spec["component"] in d["labels"]:
                roles[i] = d["labels"].index(spec["component"])

        def find(name):
            return next((i for i, d in enumerate(dims) if name in d["names"] or name == d["label"]), None)

        xi = find(spec.get("x")) if spec.get("x") else len(grid) - 1
        if xi is not None:
            roles[xi] = "x"
        if spec.get("kind") == "heatmap" and spec.get("y"):
            yi = find(spec["y"])
            if yi is not None and yi != xi:
                roles[yi] = "y"
        label = spec["readout"] + (f" · {spec['component']}" if spec.get("component") else "") + " (saved preview)"
        return {"readout": r, "dims": dims, "roles": roles, "rule": "spec", "label": label}

    scalar = next((r for r in readouts if r.kind == "scalar"), None)
    if scalar is not None:
        return {"readout": scalar, "dims": grid, "roles": for_grid(), "rule": "scalar", "label": scalar.name}

    comp = next((r for r in readouts if "component" in (r.trailing_dims or ())), None)
    if comp is not None:
        trailing = _trailing_dims(run, comp)
        roles = for_grid() + ["min"] * len(trailing)
        others = []
        first = None
        for i, d in enumerate(trailing):
            if d["label"] == "component":
                roles[len(grid) + i] = 0
                first = (d.get("labels") or ["0"])[0]
            else:
                others.append(d["label"])
        label = f"{comp.name} · {first}" + (f", min over {', '.join(others)}" if others else "")
        return {"readout": comp, "dims": grid + trailing, "roles": roles, "rule": "component", "label": label}

    frame = next((r for r in readouts if len(r.shape) == 2), None)
    if frame is not None:
        trailing = _trailing_dims(run, frame)
        roles = middle(grid) + ["y", "x"]
        at = ", ".join(f"{d['label']} {i + 1}/{d['n']}" for d, i in zip(grid, middle(grid)))
        label = f"{frame.name} · frame" + (f" at {at}" if at else "")
        return {"readout": frame, "dims": grid + trailing, "roles": roles, "rule": "frame", "label": label}

    trace = readouts[0]
    trailing = _trailing_dims(run, trace)
    label = trace.name + (f", min over {', '.join(d['label'] for d in trailing)}" if trailing else "")
    return {"readout": trace, "dims": grid + trailing, "roles": for_grid() + ["min"] * len(trailing),
            "rule": "trace", "label": label}


# ── reading and scaling ──────────────────────────────────────────────

def _stride(n: int, most: int) -> int:
    return max(1, math.ceil(n / most)) if n else 1


def _scale(values: np.ndarray) -> tuple[list, float | None, float | None, float | None, float | None]:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.full(values.shape, -1, dtype=int).tolist(), None, None, None, None
    lo, hi = (float(v) for v in np.percentile(finite, [1, 99]))
    if hi > lo:
        scaled = np.clip(np.rint((values - lo) / (hi - lo) * 99), 0, 99)
    else:
        scaled = np.full(values.shape, 50.0)
    out = np.where(np.isfinite(values), scaled, -1).astype(int)
    return out.tolist(), lo, hi, float(finite.min()), float(finite.max())


def extract(run, plan: dict, mask: np.ndarray | None = None) -> dict:
    """Read the plan's selection with strided slices and reduce it to a line or a map. *mask* is the
    readout's written mask over the whole grid, for a run that did not complete."""
    r, dims, roles = plan["readout"], plan["dims"], plan["roles"]
    n_grid = len(run.shape)
    is_map = "y" in roles
    selection = []
    for d, role in zip(dims, roles):
        n = d["n"] or 1
        if role == "x":
            selection.append(slice(None, None, _stride(n, MAP_COLS if is_map else LINE_POINTS)))
        elif role == "y":
            selection.append(slice(None, None, _stride(n, MAP_ROWS)))
        elif role == "min":
            selection.append(slice(None))
        else:
            selection.append(int(role))
    data = np.asarray(run.read(r.name, tuple(selection)), dtype=float)
    # Dimensions left in `data`, in order: those with a slice. Reduce the "min" ones.
    kept = [role for role in roles if not isinstance(role, int)]
    mins = tuple(i for i, role in enumerate(kept) if role == "min")
    if mins:
        with np.errstate(all="ignore"):
            all_nan = np.isnan(data).all(axis=mins)
            data = np.where(all_nan, np.nan, np.nanmin(np.where(np.isnan(data), np.inf, data), axis=mins))
        kept = [role for role in kept if role != "min"]
    if is_map and kept.index("y") > kept.index("x"):
        data = data.T
    # Old vaults fill unwritten points with 0.0: blank them with the written mask.
    if mask is not None:
        mask = np.asarray(mask)[tuple(selection[:n_grid])]
        if mask.ndim == 0:
            if not mask:
                data = np.full(data.shape, np.nan)
        elif mask.shape == data.shape:
            data = np.where(mask, data, np.nan)
        elif mask.T.shape == data.shape:
            data = np.where(mask.T, data, np.nan)
    v, lo, hi, vmin, vmax = _scale(data)
    cmap = None
    if is_map:
        # A map takes the Plot page's Auto colours when they aren't plain magnitude (signed, or mostly negative
        # like dB); a magnitude map keeps the 1–99 % scale so one spike doesn't wash it out.
        auto = process.auto_colours(data)
        if auto["map"] != "mag":
            cells, cmap, lo, hi = process.auto_cells(data)
            v = cells.tolist()
        else:
            cmap = "mag"
    xi = roles.index("x") if "x" in roles else None
    yi = roles.index("y") if "y" in roles else None

    def axis(i):
        if i is None:
            return None
        d = dims[i]
        return {"label": d["label"], "unit": d["unit"], "min": d["min"], "max": d["max"], "n": d["n"]}

    slices = [{"label": d["label"], "index": role, "n": d["n"]}
              for d, role in zip(dims[:n_grid], roles[:n_grid]) if isinstance(role, int) and plan["rule"] != "frame"]
    unit = r.unit if isinstance(r.unit, str) else None
    if plan["rule"] == "component":
        comp = next((d for d in dims if d["label"] == "component"), None)
        units = run.trailing_units.get(r.name, {}).get("component")
        if comp is not None and units:
            unit = units[0]
    out = {"type": "map" if is_map else "line", "v": v, "lo": lo, "hi": hi, "min": vmin, "max": vmax,
            "unit": unit, "x": axis(xi), "y": axis(yi),
            "slice": ", ".join(f"{s['label']} mid" for s in slices) or None, "slices": slices}
    if cmap:
        out["cmap"] = cmap
    return out


def compute(run_dir: str, spec: dict | None = None) -> dict:
    """A fresh preview record for one run (thumbnail, written fraction, size). ``spec``: the preview chosen on the
    Plot page, when it can't be kept in the run folder (else it's read from there)."""
    started = time.perf_counter()
    stamp = made_from(run_dir)
    previous = read_cache(run_dir) or {}
    if spec is None:
        spec = previous.get("spec") if isinstance(previous.get("spec"), dict) else None
    record = {"version": VERSION, "made_from": stamp, "made_at": time.time(), "size": size_on_disk(run_dir)}
    if spec:
        record["spec"] = spec
    try:
        run = open_run(run_dir)
        if spec and spec.get("q") and spec.get("kind") in ("map", "line2d"):
            from . import plot2d
            made = plot2d.spec_thumb(run, spec, LINE_POINTS)
        else:
            made = spec_thumb(run, spec, LINE_POINTS, _scale) if spec and spec.get("q") else None
        plan = None if made else choose(run, spec)
        if made:
            record["thumb"], label = made
            record["source"] = {"readout": label, "rule": "spec"}
            record["written"] = 1.0 if run.kind == "monitor" or run.is_complete else None
        elif plan is None:
            record.update(source=None, thumb=None, written=1.0 if run.is_complete else None)
        else:
            mask = None
            if run.kind != "monitor" and not run.is_complete:
                try:
                    mask = np.asarray(run.written_mask(plan["readout"].name))
                except Exception:                 # noqa: BLE001 - a half-written vault: keep the NaNs it has
                    mask = None
            record["source"] = {"readout": plan["label"], "rule": plan["rule"]}
            record["thumb"] = extract(run, plan, mask)
            if run.kind == "monitor" or run.is_complete:
                record["written"] = 1.0
            else:
                record["written"] = round(float(mask.mean()), 4) if mask is not None else None
        record["status"] = run.status
    except Exception as exc:                      # noqa: BLE001 - a broken run gets an empty well, not an error page
        log.warning("thumbnail of %s failed: %s", run_dir, exc)
        record.update(source=None, thumb=None, written=None, error=str(exc), status=None)
    record["ms"] = round((time.perf_counter() - started) * 1000, 1)
    return record


def fresh(record: dict | None, run_dir: str) -> bool:
    if not record or record.get("version") != VERSION:
        return False
    if record.get("made_from") != made_from(run_dir):
        return False
    if record.get("status") is None and time.time() - float(record.get("made_at") or 0) > RUNNING_REFRESH_S:
        return False
    return True


# ── the queue ────────────────────────────────────────────────────────

class ThumbQueue:
    """Computes thumbnails in background threads, most wanted first.

    Each :meth:`request` names the runs on screen, in view order: cached thumbnails come back at once,
    and the missing ones replace whatever was still waiting, so runs scrolled past are dropped."""

    def __init__(self, workers: int = 2):
        self._memory: dict[str, dict] = {}       # run_dir → record
        self._waiting: list[str] = []
        self._busy: set[str] = set()
        self._cond = threading.Condition()
        self.read_only: set[str] = set()         # run folders the cache could not be written to
        self.specs: dict[str, dict] = {}         # run_dir → a chosen preview kept in memory (read-only folders)
        self.computed = 0
        self._closed = False
        self._threads = [threading.Thread(target=self._work, name=f"thumbs-{i}", daemon=True) for i in range(workers)]
        for t in self._threads:
            t.start()

    def set_spec(self, run_dir: str, spec: dict) -> None:
        """Keep the preview chosen on the Plot page (in the run folder, or in memory if it can't be written there)
        and forget the thumbnail, so the next request draws it from the spec."""
        record = read_cache(run_dir) or {}
        record.pop("made_from", None)
        record["spec"] = spec
        if write_cache(run_dir, record):
            self.specs.pop(run_dir, None)
        else:
            self.specs[run_dir] = spec
        self._memory.pop(run_dir, None)

    def cached(self, run_dir: str) -> dict | None:
        record = self._memory.get(run_dir)
        if fresh(record, run_dir):
            return record
        record = read_cache(run_dir)
        if fresh(record, run_dir):
            self._memory[run_dir] = record
            return record
        return None

    def request(self, run_dirs: list[str]) -> tuple[dict[str, dict], list[str]]:
        ready, missing = {}, []
        for run_dir in run_dirs:
            record = self.cached(run_dir)
            if record is not None:
                ready[run_dir] = record
            else:
                missing.append(run_dir)
        with self._cond:
            dropped = [d for d in self._waiting if d not in missing]
            self._waiting = [d for d in missing if d not in self._busy]
            if dropped:
                log.info("queue: dropped %d no longer in view", len(dropped))
            if self._waiting:
                log.info("queue: %d waiting (%s%s)", len(self._waiting), ", ".join(_short(d) for d in self._waiting[:4]),
                         " …" if len(self._waiting) > 4 else "")
                self._cond.notify_all()
        return ready, missing

    def close(self) -> None:
        """Stop the workers (a removed root). A thumbnail being computed is finished first."""
        with self._cond:
            self._closed = True
            self._waiting = []
            self._cond.notify_all()

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._waiting and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                run_dir = self._waiting.pop(0)
                self._busy.add(run_dir)
            try:
                log.info("queue: computing %s", _short(run_dir))
                record = compute(run_dir, self.specs.get(run_dir))
                if write_cache(run_dir, record):
                    self.read_only.discard(run_dir)
                else:
                    self.read_only.add(run_dir)
                self._memory[run_dir] = record
                self.computed += 1
                log.info("queue: done %s in %s ms", _short(run_dir), record.get("ms"))
            finally:
                with self._cond:
                    self._busy.discard(run_dir)


def _short(run_dir: str) -> str:
    parts = Path(run_dir).parts
    return "/".join(parts[-3:])
