"""The Plot page's data: what a run offers to plot, the arrays of the page's plots with their processing, the
Copy Python text and the ``preview.json`` spec. Everything is decided here, from the page's plain state, so the
page, Copy Python and the Browse thumbnail always agree.

Quantity ids: a sweep controller by name (``Vgt``), ``time`` (a monitor's samples, seconds from the first),
a scalar readout by name (``current``), one component of a readout as ``readout.label`` (``lockin.X``).

A plot (as the page keeps it): ``{"y": id, "x": id, "index": bool, "steps": [...]}``. Steps belong to the plot
and apply to its y against its x (the point index with ``index``): along the sweep axis when x is a controller (or
time), and in measurement order against a readout x, so a derivative there is dy/dx. x itself is never processed.
"""

from __future__ import annotations

import json
import keyword
import os
import re
import struct

import numpy as np

from . import process

__all__ = ["axis_info", "describe_run", "plot_series", "python_text", "quantities", "raw", "spec_for", "spec_thumb"]

SLOTS = ["#0072B2", "#E69F00", "#CC79A7"]          # colour.md: readout colours by order in the run (Okabe–Ito)
INDEX = "index"
TIME = "time"


def _unit(u) -> str | None:
    return u if isinstance(u, str) and u else None


# ── a readout's own axes ─────────────────────────────────────────────

def trailing_names(r) -> tuple[str, ...]:
    """The names of a readout's own axes (after the sweep grid): as declared, else ``dim0``, ``dim1``, …"""
    names = tuple(r.trailing_dims or ())
    return names if len(names) == len(r.shape or ()) else tuple(f"dim{i}" for i in range(len(r.shape or ())))


def _is_text(values) -> bool:
    return values is not None and len(values) > 0 and np.asarray(values).dtype.kind in "USO"


def labels_of(run, r) -> tuple[str, list[str], list] | None:
    """A readout's axis of labels (``component``, or any axis whose values are text, as I/Q or re/im), with its
    labels and their units: ``(name, labels, units)``, or None. Each label is plotted as its own quantity."""
    coords = run.trailing_coords.get(r.name) or {}
    for i, name in enumerate(trailing_names(r)):
        values = coords.get(name)
        if name == "component" or _is_text(values):
            labels = [str(v) for v in values] if values is not None else [str(k) for k in range(r.shape[i])]
            units = (run.trailing_units.get(r.name) or {}).get(name)
            units = list(units) if isinstance(units, (list, tuple)) else []
            return name, labels, [_unit(units[k]) if k < len(units) else _unit(r.unit) for k in range(len(labels))]
    return None


def text_axes(run, r) -> int:
    """How many of a readout's own axes hold text labels (only one can be plotted, as components)."""
    coords = run.trailing_coords.get(r.name) or {}
    return sum(1 for name in trailing_names(r) if name == "component" or _is_text(coords.get(name)))


def label_values(run, readout: str, label: str | None) -> np.ndarray:
    """A readout's values, or one label's (its label axis dropped), NaN where not measured."""
    if label is None:
        return run.values(readout)
    r = run.readouts[readout]
    name, labels, _ = labels_of(run, r)
    if name == "component":
        return run.values(readout, component=label)
    v = run.values(readout)
    return np.take(v, labels.index(label), axis=trailing_names(r).index(name) - len(r.shape))


def label_call(run, readout: str, label: str | None) -> str:
    """The Copy Python expression for :func:`label_values`."""
    if label is None:
        return f"run.values({readout!r})"
    r = run.readouts[readout]
    name, labels, _ = labels_of(run, r)
    if name == "component":
        return f"run.values({readout!r}, component={label!r})"
    axis = trailing_names(r).index(name) - len(r.shape)
    return f"np.take(run.values({readout!r}), {labels.index(label)}, axis={axis})"


def axis_info(run) -> dict:
    """The run's sweep axis for the Plot page: its controllers (or ``time``), the id steps run along, and whether
    the 1D workspace can show the run (one sweep axis, or a monitor)."""
    if run.kind == "monitor":
        return {"one_d": True, "controllers": [{"id": TIME, "name": "time", "unit": "s", "n": int(run.shape[0])}],
                "along": TIME, "axes": 1}
    dims = sorted({a.dim for a in run.axes.values()})
    controllers = [{"id": a.name, "name": a.name, "unit": _unit(run.control_units.get(a.name, a.unit)),
                    "n": int(a.length)} for a in run.axes.values() if a.dim == (dims[0] if dims else 0)]
    return {"one_d": len(dims) == 1, "controllers": controllers if len(dims) == 1 else [],
            "along": controllers[0]["id"] if len(dims) == 1 and controllers else None, "axes": len(dims)}


def quantities(run) -> list[dict]:
    """Every readout as the Plot page lists it: scalars and each label of a readout whose only own axis is a label
    axis (``lockin.X``, ``iq.I``) can be plotted; readouts with an axis of their own are listed with why not
    (``trace · in 2D``, or the 2D page's reason when it can't take them either). ``slot`` is the readout's
    colour, by its order in the run."""
    from . import plot2d
    out, later = [], None
    for order, r in enumerate(run.readouts.values()):
        colour = SLOTS[order % len(SLOTS)]
        lab = labels_of(run, r)
        if not r.shape:
            out.append({"id": r.name, "name": r.name, "readout": r.name, "component": None, "unit": _unit(r.unit),
                        "color": colour, "plot": True})
        elif len(r.shape) == 1 and lab is not None:
            for label, unit in zip(lab[1], lab[2]):
                out.append({"id": f"{r.name}.{label}", "name": f"{r.name}.{label}", "readout": r.name, "component": label,
                            "unit": unit, "color": colour, "plot": True})
        else:
            if later is None:
                later = {q["readout"]: q for q in plot2d.readouts(run)}
            q2 = later.get(r.name) or {}
            own = len(r.shape) - (1 if lab is not None else 0)          # axes besides the labels
            why = q2.get("why") or ("trace · in 2D" if own == 1 else "2-D trace · in 2D")
            out.append({"id": r.name, "name": r.name, "readout": r.name, "component": None, "unit": _unit(r.unit) if isinstance(r.unit, str) else None,
                        "color": colour, "plot": False, "why": why})
    return out


def _written(run) -> tuple[int, int | None]:
    """Points measured so far and in all (a monitor: samples so far, no total)."""
    if run.kind == "monitor":
        return int(run.shape[0]), None
    total = int(np.prod(run.shape)) if run.shape else 0
    if run.is_complete:
        return total, total
    names = [q["readout"] for q in quantities(run) if q["plot"]] or list(run.readouts)
    try:
        return int(np.asarray(run.written_mask(names[0])).sum()), total
    except Exception:                              # noqa: BLE001 - a half-written vault: say nothing measured
        return 0, total


def _nothing(run) -> str:
    """Why a run opens on neither page, from its readouts' reasons."""
    from . import plot2d
    why = [f"{q['readout']} ({q['why'].split(' · ')[-1] if 'too large' not in q['why'] else q['why'].replace(' · ', ', ')})"
           for q in plot2d.readouts(run) if q["why"]]
    return "Nothing here can be plotted yet" + (f": {', '.join(dict.fromkeys(why))}." if why else ".")


def describe_run(run, rel: str) -> dict:
    """What ``/api/plot/run`` returns. A run where some readout has 2 or more swept dimensions opens in the 2D
    workspace (``two_d``, with ``dims`` and 2D ``quantities``: see plot2d)."""
    from . import plot2d
    info = axis_info(run)
    written, total = _written(run)
    parts = rel.split("/")
    out = {"path": rel, "id": parts[-1], "day": parts[0] if len(parts) > 2 else None,
           "fridge": parts[-2] if len(parts) > 2 else None, "kind": run.kind, "name": run.name, "status": run.status,
           "written": written, "total": total, **info, "quantities": quantities(run), "two_d": False,
           "note": None if info["one_d"] else _nothing(run)}
    if plot2d.is_two_d(run):
        out.update(plot2d.describe(run), one_d=False, note=None)
    elif out["one_d"] and not any(q["plot"] for q in out["quantities"]):
        out.update(one_d=False, note=_nothing(run))        # e.g. one readout, too large: say so instead of empty plots
    return out


def _q(run, qid: str) -> dict | None:
    for c in axis_info(run)["controllers"]:
        if c["id"] == qid:
            return {"id": qid, "name": c["name"], "unit": c["unit"], "kind": "axis"}
    for q in quantities(run):
        if q["id"] == qid and q["plot"]:
            return {**q, "kind": "readout"}
    return None


def raw(run, qid: str) -> np.ndarray:
    """A quantity's values in measurement order, float64, NaN where not measured."""
    if qid == TIME and run.kind == "monitor":
        t = np.asarray(run.time, dtype=np.float64)
        return t - t[0] if t.size else t
    if qid in run.axes:
        return np.asarray(run.axes[qid].values, dtype=np.float64)
    q = _q(run, qid)
    if q is None:
        raise KeyError(f"{qid!r} is not a 1-D quantity of this run")
    values = label_values(run, q["readout"], q["component"])
    return np.asarray(values, dtype=np.float64).reshape(-1)


def _steps(steps) -> list[dict]:
    return [s for s in (steps or []) if isinstance(s, dict) and s.get("op") in process.OPS]


def _active(steps) -> list[dict]:
    return [s for s in _steps(steps) if s.get("on", True)]


SHORT = {"smooth": "smoothed", "background": "background off", "normalize": "normalized", "offset_scale": "a·y + b"}


def _chip(steps, along: str) -> list[str]:
    return [f"d/d{along}" if s["op"] == "derivative" else SHORT[s["op"]] for s in _active(steps)]


def _plan(run, plot: dict) -> dict:
    """How one plot's arrays are made: y, x, the plot's steps and what they run against (its x, or the index)."""
    y, x, index = plot.get("y"), plot.get("x"), bool(plot.get("index"))
    if _q(run, y) is None:
        raise KeyError(f"{y!r} is not a 1-D quantity of this run")
    if not index and _q(run, x) is None:
        raise KeyError(f"{x!r} is not a 1-D quantity of this run")
    steps = _steps(plot.get("steps")) if _q(run, y)["kind"] == "readout" else []     # the sweep axis on y: raw
    return {"y": y, "x": None if index else x, "index": index, "y_steps": steps,
            "y_along": INDEX if index else x}


def _along_values(run, along: str, n: int, cache) -> np.ndarray:
    return np.arange(n, dtype=np.float64) if along == INDEX else cache(along)


def _label(run, qid: str | None, steps, along: str) -> tuple[str, str | None]:
    if qid is None:
        return INDEX, None
    q = _q(run, qid)
    if along == INDEX:
        a_name, a_unit = INDEX, None
    else:
        a = _q(run, along)
        a_name, a_unit = (a["name"], a["unit"]) if a else (along, None)
    return process.describe(steps, q["name"], q["unit"], a_name, a_unit)


def plot_series(run, plots: list, selected: int | None = None, *,
                measure: bool = True) -> tuple[dict, list[np.ndarray]]:
    """The arrays of every plot, deduplicated, and a header saying which is which: per plot its x, y and raw y
    (arrays by position), labels and units, the steps chip, whether the unit changed (no raw, no Δ), a y range for
    a derivative against a readout, whether y has a derivative on (drawn as points only against a readout), and
    the selected plot's measurements, unless ``measure`` is False (Measurements collapsed):

    - ``measure`` and ``measure_raw``: peak or dip as the plot's ``find`` asks (``auto``, ``peak`` or ``dip``),
      processed and raw measured the same way;
    - with a derivative on, ``slope`` instead of ``measure``: zero crossing nearest the raw peak or dip, max slope
      and baseline (``process.measure_slope``)."""
    cache: dict[str, np.ndarray] = {}

    def get(qid):
        if qid not in cache:
            cache[qid] = raw(run, qid)
        return cache[qid]

    arrays: list[np.ndarray] = []
    keys: dict[str, int] = {}

    def put(key, make):
        if key not in keys:
            keys[key] = len(arrays)
            arrays.append(np.asarray(make(), dtype=np.float64))
        return keys[key]

    out = []
    for i, plot in enumerate(plots or []):
        try:
            p = _plan(run, plot)
        except KeyError as exc:
            out.append({"ok": False, "why": str(exc).strip("'\"")})
            continue
        ys = get(p["y"])
        n = ys.size
        xr = np.arange(n, dtype=np.float64) if p["index"] else get(p["x"])
        xi = put(INDEX if p["index"] else p["x"], lambda: xr)
        along_vals = _along_values(run, p["y_along"], n, get)
        y_key = f"{p['y']}|{p['y_along']}|{json.dumps(_active(p['y_steps']))}" if _active(p["y_steps"]) else f"{p['y']}|raw"
        yi = put(y_key, lambda: process.apply(p["y_steps"], ys, along_vals) if _active(p["y_steps"]) else ys)
        ri = put(f"{p['y']}|raw", lambda: ys)
        y_label, y_unit = _label(run, p["y"], p["y_steps"], p["y_along"])
        x_label, x_unit = _label(run, p["x"], [], INDEX) if not p["index"] else (INDEX, None)
        changed = any(s["op"] in ("derivative", "normalize") for s in _active(p["y_steps"]))
        y_range = None
        if any(s["op"] == "derivative" for s in _active(p["y_steps"])) and not p["index"] \
                and p["x"] is not None and _q(run, p["x"])["kind"] == "readout":
            finite = arrays[yi][np.isfinite(arrays[yi])]
            if finite.size:
                lo, hi = (float(v) for v in np.percentile(finite, [3, 97]))
                pad = (hi - lo) * 0.06 or abs(hi) * 0.1 or 1.0
                y_range = [lo - pad, hi + pad]
        along_name = _q(run, p["y_along"])["name"] if p["y_along"] not in (INDEX,) and _q(run, p["y_along"]) else INDEX
        chip = _chip(p["y_steps"], along_name)
        entry = {"ok": True, "x": xi, "y": yi, "raw": ri, "y_label": y_label, "y_unit": y_unit, "x_label": x_label,
                 "x_unit": x_unit, "chip": chip, "unit_changed": changed, "has_steps": bool(_active(p["y_steps"])),
                 "y_range": y_range, "sweep_x": p["index"] or _q(run, p["x"])["kind"] == "axis",
                 "deriv": any(s["op"] == "derivative" for s in _active(p["y_steps"]))}
        if selected == i and measure:
            sweep, find = entry["sweep_x"], plot.get("find") if plot.get("find") in process.FINDS else "auto"
            m_raw = process.measure(ys, xr, sweep=sweep, find=find)
            entry["measure_raw"] = _clean(m_raw)
            if entry["deriv"]:
                entry["slope"] = _clean({**process.measure_slope(arrays[yi], arrays[xi], near=m_raw["at"]),
                                         "near_dip": m_raw["dip"]})
            else:
                entry["measure"] = _clean(process.measure(arrays[yi], arrays[xi], sweep=sweep, find=find))
        out.append(entry)
    ranges = {}
    for qid, values in cache.items():                 # raw ranges, for the offset slider
        finite = values[np.isfinite(values)]
        ranges[qid] = [float(finite.min()), float(finite.max())] if finite.size else None
    return {"plots": out, "ranges": ranges}, arrays


def pack(header: dict, arrays: list[np.ndarray]) -> bytes:
    """One binary body: a little-endian uint32 header length, the JSON header (padded to 4 bytes) with each array's
    ``offset`` and ``n`` (in float32 items, from the start of the data), then the arrays as float32."""
    offsets, at = [], 0
    for a in arrays:
        offsets.append({"offset": at, "n": int(a.size)})
        at += int(a.size)
    header = {**header, "arrays": offsets}
    text = json.dumps(header, separators=(",", ":"), allow_nan=False, default=_json_default).encode()
    text += b" " * (-len(text) % 4)
    body = b"".join(np.asarray(a, dtype="<f4").tobytes() for a in arrays)
    return struct.pack("<I", len(text)) + text + body


def _json_default(value):
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    raise TypeError(type(value))


def _clean(value):
    """Measurements for JSON: NaN and infinities become None."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


# ── Copy Python ──────────────────────────────────────────────────────

RESERVED = {"run", "P", "np", "open_run", "open_vault", "yaml"}


def _ident(name: str, taken: set) -> str:
    v = re.sub(r"\W+", "_", name).strip("_") or "q"
    if v[0].isdigit():
        v = "_" + v
    if keyword.iskeyword(v) or v in RESERVED or re.fullmatch(r"[xy]\d+", v):
        v += "_"
    while v in taken:
        v += "_"
    return v


def _call(step: dict, var: str, along_var: str) -> str:
    op = step["op"]
    if op == "smooth":
        return f"P.smooth({var}, window={int(step.get('window', 5))})"
    if op == "background":
        return f"P.subtract_background({var}, {along_var}, mode={step.get('mode', 'linear')!r}, region={float(step.get('region', 15))!r})"
    if op == "derivative":
        return f"P.derivative({var}, {along_var})"
    if op == "normalize":
        return f"P.normalize({var})"
    return f"P.offset_scale({var}, a={float(step.get('a', 1.0))!r}, b={float(step.get('b', 0.0))!r})"


def _pystr(text: str) -> str:
    return json.dumps(text) if '"' in text or text.endswith("\\") or "\n" in text else f'r"{text}"'


def python_text(run_dir: str, run, plots: list) -> str:
    """Python that reproduces the plots' arrays with the same steps (``x1``, ``y1``, … for Plot 1, …)."""
    names: dict[str, str] = {}
    taken: set = set()
    from .runs import open_lines
    opener, open_line = open_lines(run, _pystr(str(run_dir)))
    head = [opener, "from orchid.databrowser import process as P"]
    body = [open_line]
    needs_np = False
    plans = []
    for plot in plots or []:
        try:
            plans.append(_plan(run, plot))
        except KeyError:
            plans.append(None)

    def name_of(qid: str) -> str:
        if qid in names:
            return names[qid]
        v = names[qid] = _ident(qid, taken)
        taken.add(v)
        q = _q(run, qid)
        unit = f"{q['unit']}" if q and q["unit"] else ""
        if qid == TIME:
            body.append(f"{v} = run.time - run.time[0]".ljust(44) + "  # s, from the first sample")
        elif qid in run.axes:
            body.append(f"{v} = run.axes[{qid!r}].values".ljust(44) + f"  # sweep axis{f' ({unit})' if unit else ''}")
        elif q["component"] is not None:
            body.append(f"{v} = {label_call(run, q['readout'], q['component'])}".ljust(44) + f"  # {unit or 'no unit'}, NaN where not measured")
        else:
            body.append(f"{v} = run.values({qid!r})".ljust(44) + f"  # {unit or 'no unit'}, NaN where not measured")
        return v

    for p in plans:
        if p is None:
            continue
        name_of(p["y"])
        if not p["index"]:
            name_of(p["x"])
    for k, p in enumerate(plans, start=1):
        if p is None:
            continue
        y_label, y_unit = _label(run, p["y"], p["y_steps"], p["y_along"])
        x_label, x_unit = _label(run, p["x"], [], INDEX) if not p["index"] else (INDEX, None)
        body += ["", f"# Plot {k}: {y_label}{f' ({y_unit})' if y_unit else ''} against {x_label}{f' ({x_unit})' if x_unit else ''}"]
        if p["index"]:
            needs_np = True
            body.append(f"x{k} = np.arange(len({names[p['y']]}), dtype=float)")
        else:
            body.append(f"x{k} = {names[p['x']]}")
        body.append(f"y{k} = {names[p['y']]}")
        for step in _active(p["y_steps"]):                    # the plot's steps run against its x
            body.append(f"y{k} = {_call(step, f'y{k}', f'x{k}')}")
    if needs_np or any("np." in line for line in body):
        head.insert(0, "import numpy as np")
    from . import events as E
    imp, ev = E.python_lines(run_dir, _pystr(os.path.join(str(run_dir), E.FILE)))
    if imp:
        head.append(imp)
    if not any(re.search(r"\bP\.", line) for line in body):
        head.remove("from orchid.databrowser import process as P")   # no steps: zarro (or the reader) alone
    return "\n".join(head + [""] + body + ev) + "\n"


# ── preview.json ─────────────────────────────────────────────────────

def spec_for(run, plot: dict) -> dict:
    """The ``spec`` the Plot page writes for its Plot 1: the y quantity, its x, and the plot's steps with what they run
    against (its x, or the index). y may be the sweep axis (no readout then)."""
    p = _plan(run, plot)
    q = _q(run, p["y"])
    return {"kind": "line", "q": p["y"], "readout": q.get("readout"), "component": q.get("component"), "x": p["x"],
            "index": p["index"], "steps": _active(p["y_steps"]), "along": p["y_along"]}


def spec_thumb(run, spec: dict, points: int, scale) -> tuple[dict, str] | None:
    """The thumbnail of a Plot-page spec: y with its steps, in measurement order, reduced to ``points`` like the
    other line thumbnails (``scale`` is thumbs._scale). None if the spec doesn't fit this run."""
    try:
        y = raw(run, spec["q"])
        along = spec.get("along")
        x = np.arange(y.size, dtype=np.float64) if along in (INDEX, None) else raw(run, along)
        y = process.apply(spec.get("steps") or [], y, x)
    except (KeyError, ValueError, TypeError):
        return None
    stride = max(1, -(-y.size // points)) if y.size else 1
    y = y[::stride]
    v, lo, hi, vmin, vmax = scale(y)
    steps = _chip(spec.get("steps"), along or INDEX)
    label = spec["q"] + (f" · {', '.join(steps)}" if steps else "") + " (saved preview)"
    return {"type": "line", "v": v, "lo": lo, "hi": hi, "min": vmin, "max": vmax,
            "unit": _label(run, spec["q"], spec.get("steps"), along or INDEX)[1],
            "x": None, "y": None, "slice": None, "slices": []}, label
