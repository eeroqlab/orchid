"""The Plot page for a gridded run (brief plot-2d): the run's swept dimensions and readouts, map planes, line cuts,
independent lines, their processing along an axis, measurements, Copy Python and the map preview.

Dimensions (``dims``): the run's grid dimensions, outer to inner, each named by its first controller (``B``,
``Vsd``, ``Vgt``), then a trace's own dimension (``freq``). Coordinates are in the unit shown on the page: Hz becomes
GHz (or MHz, kHz) when the values are that large, and everything here (processing, derivative units, measurements)
uses those coordinates, as Copy Python does.

Readout ids are as in 1D: ``current``, one component as ``s21.mag``. A readout's ``dims`` are the grid dimensions,
plus its trace dimension for a trace. A readout can be a map with 2 or more dimensions; a trace in a sweep of 2 or
more axes (4+ dimensions) and images wait for a later round.

Plots (as the page keeps them)::

    heat: {"type": "heat", "z": id, "x": dim, "y": dim, "at": {dim: index}, "steps": [...]}
    line: {"type": "line", "y": id, "x": dim | id, "cut": bool, "map": index, "at": {dim: index}, "steps": [...]}

``at`` holds a slider position (an index) for every dimension the plot isn't drawn against; a missing one is the
middle. A cut belongs to a map (``"map"``: the heatmap's index in the plot list, else the first heatmap); it shows that
map's readout along the map's X or Y, and takes its position along the other map axis from the map cursor.

Steps belong to a plot. A heatmap's steps name the map axis they run along (``"along": "Vgt"``, its X or Y);
Normalize runs over the map. A cut has no steps of its own: it is a row or column of its map, so it shows the map's
steps. An independent plot's steps run against its x, as in 1D.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict

import numpy as np

from . import process
from .plotdata import RESERVED, SLOTS, _clean, _ident, _pystr, _unit

__all__ = ["describe", "dims", "is_two_d", "plot_series", "python_text", "readouts", "spec_for", "spec_thumb"]

SCALES = [(1e9, "G"), (1e6, "M"), (1e3, "k")]
FREQ_NAMES = ("freq", "frequency", "f")
LINE_OPS = ("smooth", "background", "derivative")
CHIP = {"smooth": "smoothed along {a}", "background": "background off along {a}", "derivative": "d/d{a}",
        "normalize": "normalized", "offset_scale": "a·y + b"}


# ── the run's dimensions and readouts ────────────────────────────────

def _scaled(values: np.ndarray, unit: str | None) -> tuple[np.ndarray, str | None, float]:
    """Hz coordinates in GHz / MHz / kHz when the values are that large: (values, unit, factor)."""
    if unit == "Hz" and values.size:
        big = float(np.nanmax(np.abs(values)))
        for k, prefix in SCALES:
            if big >= k:
                return values / k, f"{prefix}Hz", k
    return values, unit, 1.0


def dims(run) -> dict[str, dict]:
    """Every swept dimension of a gridded run, by id: ``{"id", "name", "unit", "values", "n", "source", "factor"}``.
    ``source`` says where Copy Python reads the coordinates: ``("axis", controller)`` or
    ``("trailing", readout, name)``."""
    if run.kind == "monitor":
        return {}
    out: dict[str, dict] = {}
    by_dim: dict[int, object] = {}
    for a in run.axes.values():
        by_dim.setdefault(a.dim, a)
    for d in sorted(by_dim):
        a = by_dim[d]
        unit = _unit(run.control_units.get(a.name, a.unit))
        values, unit, k = _scaled(np.asarray(a.values, dtype=np.float64), unit)
        out[a.name] = {"id": a.name, "name": a.name, "unit": unit, "values": values, "n": int(values.size),
                       "source": ("axis", a.name), "factor": k, "grid": d}
    for r in run.readouts.values():
        for name, coords in (run.trailing_coords.get(r.name) or {}).items():
            if name == "component":
                continue
            raw = np.asarray(coords, dtype=np.float64)
            units = (run.trailing_units.get(r.name) or {}).get(name)
            unit = _unit(units if isinstance(units, str) else None)
            if unit is None and name.lower() in FREQ_NAMES and raw.size and np.nanmax(np.abs(raw)) >= 1e3:
                unit = "Hz"                    # the vault keeps no unit for a trace's freq; it is in Hz
            values, unit, k = _scaled(raw, unit)
            ident = name
            if ident in out and not (out[ident]["n"] == values.size and np.allclose(out[ident]["values"], values)):
                ident = f"{name}·{r.name}"
            out.setdefault(ident, {"id": ident, "name": ident, "unit": unit, "values": values, "n": int(values.size),
                                   "source": ("trailing", r.name, name), "factor": k, "grid": None})
    return out


def _trace_dim(run, D: dict, readout: str, name: str) -> str | None:
    for d in D.values():
        if d["source"] == ("trailing", readout, name) or (d["source"][0] == "trailing" and d["source"][2] == name
                                                           and d["id"] == name):
            return d["id"]
    return None


def readouts(run, D: dict | None = None) -> list[dict]:
    """Every readout as the 2D page lists it, with its ``dims`` (outer to inner) and whether it can be plotted
    (``plot``) or mapped (``map``); ``why`` when not."""
    D = dims(run) if D is None else D
    grid = [d["id"] for d in sorted((d for d in D.values() if d["grid"] is not None), key=lambda d: d["grid"])]
    out = []
    for order, r in enumerate(run.readouts.values()):
        colour = SLOTS[order % len(SLOTS)]
        trailing = tuple(r.trailing_dims or ())
        own = [t for t in trailing if t != "component"]
        labels = [None]
        units = [_unit(r.unit) if isinstance(r.unit, str) else None]
        if "component" in trailing:
            labels = [str(v) for v in (run.trailing_coords.get(r.name) or {}).get("component", [])]
            cu = (run.trailing_units.get(r.name) or {}).get("component") or []
            units = [_unit(cu[i]) if i < len(cu) else None for i in range(len(labels))]
        base = {"readout": r.name, "color": colour}
        if len(own) >= 2:
            entry = {"plot": False, "map": False, "why": "image · next round", "dims": grid}
        elif len(own) == 1:
            t = _trace_dim(run, D, r.name, own[0])
            ds = grid + ([t] if t else [])
            ok = len(grid) <= 2 and t is not None
            entry = {"plot": ok, "map": ok and len(ds) >= 2, "why": None if ok else "trace · next round", "dims": ds}
        else:
            entry = {"plot": bool(grid), "map": len(grid) >= 2, "why": None, "dims": grid}
        for label, unit in zip(labels, units):
            ident = r.name if label is None else f"{r.name}.{label}"
            out.append({"id": ident, "name": ident, "component": label, "unit": unit, **base, **entry})
    return out


def is_two_d(run) -> bool:
    """A sweep where some readout has 2 or more swept dimensions."""
    if run.kind == "monitor":
        return False
    return any(q["map"] for q in readouts(run))


def describe(run) -> dict:
    """The 2D part of ``/api/plot/run``."""
    D = dims(run)
    return {"two_d": True,
            "dims": [{"id": d["id"], "name": d["name"], "unit": d["unit"], "n": d["n"],
                      "values": [float(v) for v in d["values"]]} for d in D.values()],
            "quantities": readouts(run, D)}


# ── reading and processing ───────────────────────────────────────────

#: Raw readout arrays kept between requests, by (run folder, data version, readout): a slider drag on the VNA run
#: (21 × 41 × 801) would otherwise reread the vault every time.
CACHE_ITEMS = 8
_cache: OrderedDict = OrderedDict()
_cache_lock = threading.Lock()


class _Ctx:
    """One request's view of the run: dimensions, readouts and their raw values (read once; with ``key``, the run
    folder and data version, kept for the next request too)."""

    def __init__(self, run, key=None):
        self.run = run
        self.key = key
        self.D = dims(run)
        self.R = {q["id"]: q for q in readouts(run, self.D)}
        self._raw: dict[str, np.ndarray] = {}

    def readout(self, rid) -> dict:
        q = self.R.get(rid)
        if q is None or not q["plot"]:
            raise KeyError(f"{rid!r} is not a readout this page can plot")
        return q

    def raw(self, rid) -> np.ndarray:
        if rid not in self._raw:
            q = self.readout(rid)
            hit = None
            if self.key is not None:
                with _cache_lock:
                    hit = _cache.get((*self.key, rid))
                    if hit is not None:
                        _cache.move_to_end((*self.key, rid))
            if hit is None:
                v = self.run.values(q["readout"], component=q["component"]) if q["component"] is not None \
                    else self.run.values(q["readout"])
                hit = np.asarray(v, dtype=np.float64).reshape([self.D[d]["n"] for d in q["dims"]])
                hit.setflags(write=False)
                if self.key is not None:
                    with _cache_lock:
                        _cache[(*self.key, rid)] = hit
                        while len(_cache) > CACHE_ITEMS:
                            _cache.popitem(last=False)
            self._raw[rid] = hit
        return self._raw[rid]

    def coords(self, dim) -> np.ndarray:
        return self.D[dim]["values"]

    def index(self, at: dict, dim: str) -> int:
        n = self.D[dim]["n"]
        try:
            i = int((at or {}).get(dim, n // 2))
        except (TypeError, ValueError):
            i = n // 2
        return max(0, min(n - 1, i))


def _active(steps) -> list[dict]:
    return [dict(s) for s in (steps or []) if isinstance(s, dict) and s.get("op") in process.OPS and s.get("on", True)]


def plane_of(rid: str, q: dict, plots: list) -> tuple[str, ...]:
    """A readout's plane: (X, Y) of its first heatmap, else its two innermost dimensions (one for a 1-dim readout)."""
    for p in plots or []:
        if isinstance(p, dict) and p.get("type") == "heat" and p.get("z") == rid and p.get("x") in q["dims"] \
                and p.get("y") in q["dims"] and p.get("x") != p.get("y"):
            return p["x"], p["y"]
    return tuple(reversed(q["dims"][-2:]))


def resolve(steps, q: dict, default: str, allowed=None) -> list[dict]:
    """The active steps, each with the dimension it runs along: its own ``along`` when that is one of ``allowed``
    (a map's two axes; the readout's dimensions when None), else ``default``."""
    allowed = q["dims"] if allowed is None else allowed
    out = []
    for s in _active(steps):
        if s["op"] in LINE_OPS:
            s["along"] = s.get("along") if s.get("along") in allowed else default
        else:
            s.pop("along", None)
        out.append(s)
    return out


def block_plan(q: dict, keep: list[str], steps: list[dict], plane: tuple[str, ...]) -> list[str]:
    """The dimensions a block needs, in the readout's order: what is kept, what steps run along, and the plane for
    Normalize."""
    need = set(keep) | {s["along"] for s in steps if s["op"] in LINE_OPS}
    if any(s["op"] == "normalize" for s in steps):
        need |= set(plane)
    return [d for d in q["dims"] if d in need]


def processed(ctx: _Ctx, rid: str, keep: list[str], at: dict, steps: list[dict], plane: tuple[str, ...]) -> np.ndarray:
    """``rid`` with its (resolved) steps, as an array over ``keep`` (in that order) at the slider positions ``at``.
    Steps run on the smallest block that holds what they need, so a line picked from it matches the plane."""
    q = ctx.readout(rid)
    order = block_plan(q, keep, steps, plane)
    a = ctx.raw(rid)[tuple(slice(None) if d in order else ctx.index(at, d) for d in q["dims"])]
    if steps:
        axes = {d: (order.index(d), ctx.coords(d)) for d in order}
        pl = tuple(order.index(d) for d in plane if d in order) or None
        a = process.apply(steps, a, axes=axes, plane=pl)
    a = np.asarray(a, dtype=np.float64)
    a = a[tuple(slice(None) if d in keep else ctx.index(at, d) for d in order)]
    left = [d for d in order if d in keep]
    return np.transpose(a, [left.index(d) for d in keep]) if keep != left else a


def _label(ctx: _Ctx, q: dict, steps: list[dict], default: str) -> tuple[str, str | None]:
    units = {d: ctx.D[d]["unit"] for d in q["dims"]}
    return process.describe(steps, q["name"], q["unit"], default, units.get(default), units)


def _chip(steps: list[dict]) -> list[str]:
    return [CHIP[s["op"]].format(a=s.get("along", "")) for s in steps]


def _at_text(ctx: _Ctx, at: dict, which: list[str]) -> str:
    return ", ".join(f"{d} = {_num(ctx.coords(d)[ctx.index(at, d)])}{_u(ctx.D[d]['unit'])}" for d in which)


def _num(v: float) -> str:
    return f"{float(v):.4g}".replace("-", "−")


def _u(unit) -> str:
    return f" {unit}" if unit else ""


def _range(*arrays) -> list[float] | None:
    vals = [a[np.isfinite(a)] for a in arrays if a is not None]
    vals = [v for v in vals if v.size]
    if not vals:
        return None
    lo, hi = min(float(v.min()) for v in vals), max(float(v.max()) for v in vals)
    pad = (hi - lo) * 0.06 or abs(hi) * 0.1 or 1.0
    return [lo - pad, hi + pad]


# ── the plots ────────────────────────────────────────────────────────

def _is_map(ctx: _Ctx, p) -> bool:
    if not isinstance(p, dict) or p.get("type") != "heat":
        return False
    try:
        q = ctx.readout(p.get("z"))
    except KeyError:
        return False
    return p.get("x") in q["dims"] and p.get("y") in q["dims"] and p.get("x") != p.get("y")


def first_map(ctx: _Ctx, plots: list) -> dict | None:
    return next((p for p in plots or [] if _is_map(ctx, p)), None)


def map_for(ctx: _Ctx, plots: list, plot: dict) -> dict | None:
    """The map a cut belongs to: the heatmap at index ``plot["map"]`` in ``plots``, else the first map."""
    i = plot.get("map")
    if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(plots or []) and _is_map(ctx, plots[i]):
        return plots[i]
    return first_map(ctx, plots)


def line_steps(steps) -> list[dict]:
    """An independent plot's active steps, which run against its x (no ``along``)."""
    out = _active(steps)
    for s in out:
        s.pop("along", None)
    return out


def plan(ctx: _Ctx, plot: dict, plots: list) -> dict:
    """What one plot is made of; KeyError (with why) when it doesn't fit the run."""
    kind = plot.get("type", "line")
    if kind == "heat":
        rid = plot.get("z")
        q = ctx.readout(rid)
        x, y = plot.get("x"), plot.get("y")
        if x not in q["dims"] or y not in q["dims"] or x == y:
            raise KeyError(f"{rid} has no {x} × {y} plane")
        steps = resolve(plot.get("steps"), q, x, (x, y))
        hidden = [d for d in q["dims"] if d not in (x, y)]
        return {"type": "heat", "rid": rid, "q": q, "x": x, "y": y, "steps": steps, "plane": (x, y), "hidden": hidden}
    x = plot.get("x")
    if plot.get("cut"):
        m = map_for(ctx, plots, plot)
        if m is None:
            raise KeyError("a line cut needs a heatmap")
        rid = m["z"]                                                 # a cut is a row of its map: the map's readout
        q = ctx.readout(rid)
        mx, my = m["x"], m["y"]
        if mx not in q["dims"] or my not in q["dims"]:
            raise KeyError(f"{rid} isn't on the map's {mx} × {my} axes")
        if x not in (mx, my):
            raise KeyError(f"a cut runs along {mx} or {my}")
        steps = resolve(m.get("steps"), q, mx, (mx, my))            # the map's steps: a cut is a row of the map
        hidden = [d for d in q["dims"] if d not in (mx, my)]
        return {"type": "cut", "rid": rid, "q": q, "x": x, "mx": mx, "my": my, "steps": steps, "plane": (mx, my),
                "hidden": hidden}
    rid = plot.get("y")
    q = ctx.readout(rid)
    # independent: along a dimension (x itself, or for a readout x the map's X / the innermost dimension)
    m = first_map(ctx, plots)
    if x in ctx.D:
        if x not in q["dims"]:
            raise KeyError(f"{rid} doesn't run along {x}")
        line, xq = x, None
    else:
        xq = ctx.readout(x)
        if xq["dims"] != q["dims"]:
            raise KeyError(f"{x} and {rid} aren't on the same axes")
        line = m["x"] if m and m["x"] in q["dims"] else q["dims"][-1]
    return {"type": "line", "rid": rid, "q": q, "x": x, "xq": xq, "line": line, "steps": line_steps(plot.get("steps")),
            "plane": (), "hidden": [d for d in q["dims"] if d != line]}


def plot_series(run, plots: list, selected: int | None = None, *, measure: bool = True,
                key=None) -> tuple[dict, list[np.ndarray]]:
    """The arrays of every plot of a 2D page, deduplicated, and a header saying which is which.

    - ``heat``: ``z`` (the processed plane, rows along y, ``ny`` × ``nx``), ``raw`` (raw plane), ``xs``/``ys``
      (coordinates), labels and units, the steps chip, ``stats`` (process.map_stats of the plane) and, when
      selected, ``map_measure`` (process.measure_map).
    - ``cut``: the processed and raw plane of its readout over the map's axes, at its own sliders (the page takes
      the row or column at the map cursor), ``dir`` (``x``: rows, ``y``: columns), ``xs`` (coordinates along the
      cut), a fixed ``y_range`` over the plane (and ``y_range_raw`` with raw), and, when selected, ``cut_measure``:
      the measurements of every row (or column), in the 1D form.
    - ``line`` (independent): ``x``, ``y``, ``raw`` and the 1D entry fields, measured when selected."""
    ctx = _Ctx(run, key)
    arrays: list[np.ndarray] = []
    keys: dict[str, int] = {}

    def put(key, make):
        if key not in keys:
            keys[key] = len(arrays)
            arrays.append(np.asarray(make(), dtype=np.float64).reshape(-1))
        return keys[key]

    def coords(d):
        return put(f"dim|{d}", lambda: ctx.coords(d))

    out = []
    for i, plot in enumerate(plots or []):
        try:
            p = plan(ctx, plot if isinstance(plot, dict) else {}, plots)
        except KeyError as exc:
            out.append({"ok": False, "why": str(exc).strip("'\"")})
            continue
        at = plot.get("at") or {}
        q, rid, steps = p["q"], p["rid"], p["steps"]
        hid = {d: ctx.index(at, d) for d in p["hidden"]}
        sel = selected == i and measure
        if p["type"] in ("heat", "cut"):
            ax, ay = (p["x"], p["y"]) if p["type"] == "heat" else (p["mx"], p["my"])
            key = f"{rid}|{ay},{ax}|{json.dumps(hid, sort_keys=True)}"
            zi = put(f"{key}|{json.dumps(steps)}|{p['plane']}", lambda: processed(ctx, rid, [ay, ax], hid, steps, p["plane"]))
            ri = put(f"{key}|raw", lambda: processed(ctx, rid, [ay, ax], hid, [], p["plane"]))
            z, zr = arrays[zi].reshape(ctx.D[ay]["n"], ctx.D[ax]["n"]), arrays[ri].reshape(ctx.D[ay]["n"], ctx.D[ax]["n"])
            label, unit = _label(ctx, q, steps, ax)
            changed = any(s["op"] in ("derivative", "normalize") for s in steps)
            entry = {"ok": True, "type": p["type"], "z": zi, "raw": ri, "nx": ctx.D[ax]["n"], "ny": ctx.D[ay]["n"],
                     "xs": coords(ax), "ys": coords(ay), "ax": ax, "ay": ay,
                     "z_label": label, "z_unit": unit, "chip": _chip(steps), "has_steps": bool(steps),
                     "unit_changed": changed, "deriv": any(s["op"] == "derivative" for s in steps),
                     "at_text": _at_text(ctx, hid, p["hidden"]), "hidden": p["hidden"]}
            if p["type"] == "heat":
                entry.update(stats=_clean(process.map_stats(z)), raw_stats=_clean(process.map_stats(zr)),
                             x_label=ax, x_unit=ctx.D[ax]["unit"], y_label=ay, y_unit=ctx.D[ay]["unit"])
                if sel:
                    entry["map_measure"] = _clean(process.measure_map(z, ctx.coords(ax), ctx.coords(ay)))
            else:
                along_x = p["x"] == ax
                entry.update(dir="x" if along_x else "y", x=coords(p["x"]), x_label=p["x"], x_unit=ctx.D[p["x"]]["unit"],
                             y_label=label, y_unit=unit, sweep_x=True, other=ay if along_x else ax,
                             y_range=_range(z), y_range_raw=_range(z, zr) if not changed else _range(z))
                if sel:
                    entry["cut_measure"] = _cut_measures(z if along_x else z.T, zr if along_x else zr.T,
                                                         ctx.coords(p["x"]), entry["deriv"], plot.get("find"))
            out.append(entry)
            continue
        # independent line
        line = p["line"]
        key = f"{rid}|{line}|{json.dumps(hid, sort_keys=True)}"
        ri = put(f"{key}|raw", lambda: processed(ctx, rid, [line], hid, [], ()))
        if p["xq"] is None:
            xi = coords(line)
        else:
            xi = put(f"{p['x']}|{line}|{json.dumps(hid, sort_keys=True)}", lambda: processed(ctx, p["x"], [line], hid, [], ()))
        xs = arrays[xi]
        y_steps = steps                                              # the plot's own, against its x
        yi = put(f"{key}|{p['x']}|{json.dumps(y_steps)}",
                 lambda: process.apply(y_steps, arrays[ri], xs) if y_steps else arrays[ri])
        x_name = p["x"] if p["xq"] is None else p["xq"]["name"]
        label, unit = process.describe(y_steps, q["name"], q["unit"], x_name, ctx.D[line]["unit"] if p["xq"] is None else p["xq"]["unit"])
        chip = [CHIP[s["op"]].format(a=x_name) if s["op"] != "smooth" else "smoothed" for s in y_steps]
        changed = any(s["op"] in ("derivative", "normalize") for s in y_steps)
        x_label = p["x"] if p["xq"] is None else p["xq"]["name"]
        x_unit = ctx.D[line]["unit"] if p["xq"] is None else p["xq"]["unit"]
        entry = {"ok": True, "type": "line", "x": xi, "y": yi, "raw": ri, "y_label": label, "y_unit": unit,
                 "x_label": x_label, "x_unit": x_unit, "chip": chip, "unit_changed": changed,
                 "has_steps": bool(y_steps), "y_range": None, "sweep_x": p["xq"] is None,
                 "deriv": any(s["op"] == "derivative" for s in y_steps), "line": line, "hidden": p["hidden"],
                 "at_text": _at_text(ctx, hid, p["hidden"])}
        if sel:
            find = plot.get("find") if plot.get("find") in process.FINDS else "auto"
            entry.update(_measure_entry(arrays[yi], arrays[ri], xs, entry["deriv"], find, entry["sweep_x"]))
        out.append(entry)
    return {"plots": out, "ranges": {}}, arrays


def _measure_entry(y, raw_y, x, deriv: bool, find: str, sweep: bool = True) -> dict:
    m_raw = process.measure(raw_y, x, sweep=sweep, find=find)
    if deriv:
        return {"measure_raw": _clean(m_raw), "slope": _clean({**process.measure_slope(y, x, near=m_raw["at"]),
                                                                "near_dip": m_raw["dip"]})}
    return {"measure_raw": _clean(m_raw), "measure": _clean(process.measure(y, x, sweep=sweep, find=find))}


def _cut_measures(rows: np.ndarray, raw_rows: np.ndarray, x: np.ndarray, deriv: bool, find) -> list[dict]:
    """The 1D measurements of every row (a cut at each position of the other map axis)."""
    find = find if find in process.FINDS else "auto"
    return [_measure_entry(rows[k], raw_rows[k], x, deriv, find) for k in range(rows.shape[0])]


# ── Copy Python ──────────────────────────────────────────────────────

def _coord_line(ctx: _Ctx, d: str, var: str) -> str:
    info = ctx.D[d]
    k = info["factor"]
    div = "" if k == 1 else f" / {k:.0e}".replace("e+0", "e")
    if info["source"][0] == "axis":
        expr = f"run.axes[{info['source'][1]!r}].values{div}"
    else:
        expr = f"np.asarray(run.trailing_coords[{info['source'][1]!r}][{info['source'][2]!r}]){div}"
    return f"{var} = {expr}".ljust(52) + f"  # {d}{f' ({info['unit']})' if info['unit'] else ''}"


def _step_call(s: dict, var: str, axis: int | None, coord_var: str | None, plane_axes) -> str:
    op = s["op"]
    ax = f", axis={axis}" if axis is not None else ""
    if op == "smooth":
        return f"P.smooth({var}, window={int(s.get('window', 5))}{ax})"
    if op == "background":
        return (f"P.subtract_background({var}, {coord_var}, mode={s.get('mode', 'linear')!r}, "
                f"region={float(s.get('region', 15))!r}{ax})")
    if op == "derivative":
        return f"P.derivative({var}, {coord_var}{ax})"
    if op == "normalize":
        return f"P.normalize({var}, axis={tuple(plane_axes)!r})" if plane_axes else f"P.normalize({var})"
    return f"P.offset_scale({var}, a={float(s.get('a', 1.0))!r}, b={float(s.get('b', 0.0))!r})"


def python_text(run_dir: str, run, plots: list, cursor: dict | None = None) -> str:
    """Python that reproduces each plot's plane or line with the same steps: ``z1`` for a map (rows along its y),
    ``x2``/``y2`` for a line. A cut takes the row or column at ``cursor`` ({dim: index}, the map cursor)."""
    ctx = _Ctx(run)
    cursor = cursor or {}
    taken: set = set(RESERVED)
    names: dict[str, str] = {}
    head = ["import numpy as np", "from orchid.vault import open_run", "from orchid.databrowser import process as P"]
    defs = [f"run = open_run({_pystr(str(run_dir))})"]
    body: list[str] = []

    def var(key: str, line_of) -> str:
        if key not in names:
            v = names[key] = _ident(key, taken)
            taken.add(v)
            defs.append(line_of(v))
        return names[key]

    def readout_var(rid: str) -> str:
        q = ctx.readout(rid)
        call = f"run.values({q['readout']!r}, component={q['component']!r})" if q["component"] is not None \
            else f"run.values({rid!r})"
        return var(rid, lambda v: f"{v} = {call}".ljust(52) + f"  # {q['unit'] or 'no unit'}; {' × '.join(q['dims'])}")

    def dim_var(d: str) -> str:
        return var(d, lambda v: _coord_line(ctx, d, v))

    def block(k: int, rid: str, keep: list[str], at: dict, steps: list[dict], plane, out: str) -> list[str]:
        """Lines making ``out`` (dims ``keep``) from the readout, as :func:`processed` does."""
        q = ctx.readout(rid)
        src = readout_var(rid)
        order = block_plan(q, keep, steps, plane)
        for s in steps:
            if s["op"] in ("background", "derivative"):
                dim_var(s["along"])
        lines = []
        idx = ", ".join(":" if d in order else str(ctx.index(at, d)) for d in q["dims"])
        fixed = [d for d in q["dims"] if d not in order]
        note = f"{' × '.join(order)}" + (f" at {_at_text(ctx, at, fixed)}" if fixed else "")
        lines.append(f"{out} = {src}[{idx}]".ljust(52) + f"  # {note}")
        pl = [order.index(d) for d in plane if d in order]
        for s in steps:
            axis = order.index(s["along"]) if s["op"] in LINE_OPS else None
            call = _step_call(s, out, axis, names.get(s.get("along")), pl)
            lines.append(f"{out} = {call}".ljust(52) + (f"  # along {s['along']}" if axis is not None else ""))
        picks = [d for d in order if d not in keep]
        if picks:
            idx = ", ".join(":" if d in keep else str(ctx.index(at, d)) for d in order)
            lines.append(f"{out} = {out}[{idx}]".ljust(52) + f"  # at {_at_text(ctx, at, picks)}")
        left = [d for d in order if d in keep]
        if left != keep:
            lines.append(f"{out} = {out}.T".ljust(52) + f"  # rows {keep[0]}")
        return lines

    for k, plot in enumerate(plots or [], start=1):
        try:
            p = plan(ctx, plot if isinstance(plot, dict) else {}, plots)
        except KeyError:
            continue
        at = plot.get("at") or {}
        hid = {d: ctx.index(at, d) for d in p["hidden"]}
        q = p["q"]
        if p["type"] == "heat":
            label, unit = _label(ctx, q, p["steps"], p["x"])
            dim_var(p["x"]), dim_var(p["y"])
            lines = block(k, p["rid"], [p["y"], p["x"]], hid, p["steps"], p["plane"], f"z{k}")
            body += ["", f"# Plot {k}: {label}{_u(unit)} over {p['x']} × {p['y']}; rows {p['y']}, columns {p['x']}"] + lines
        elif p["type"] == "cut":
            label, unit = _label(ctx, q, p["steps"], p["mx"])
            dim_var(p["x"])
            lines = block(k, p["rid"], [p["my"], p["mx"]], hid, p["steps"], p["plane"], f"z{k}")
            other = p["my"] if p["x"] == p["mx"] else p["mx"]
            j = ctx.index(cursor, other)
            where = f"{other} = {_num(ctx.coords(other)[j])}{_u(ctx.D[other]['unit'])}"
            pick = f"z{k}[{j}, :]" if p["x"] == p["mx"] else f"z{k}[:, {j}]"
            body += ["", f"# Plot {k}: {label}{_u(unit)} against {p['x']}, the cut at the map cursor ({where})"] + lines
            body += [f"x{k} = {names[p['x']]}", f"y{k} = {pick}"]
        else:
            line = p["line"]
            lines = block(k, p["rid"], [line], hid, [], (), f"y{k}")
            if p["xq"] is None:
                xline = [f"x{k} = {dim_var(line)}"]
            else:
                xline = block(k, p["x"], [line], hid, [], (), f"x{k}")
            x_unit = ctx.D[line]["unit"] if p["xq"] is None else p["xq"]["unit"]
            label, unit = process.describe(p["steps"], q["name"], q["unit"], p["x"] if p["xq"] is None else p["xq"]["name"], x_unit)
            body += ["", f"# Plot {k}: {label}{_u(unit)} against {p['x']}" + (f" at {_at_text(ctx, hid, p['hidden'])}" if p["hidden"] else "")] + lines + xline
            for s in p["steps"]:                                    # the plot's steps, against its x
                body.append(f"y{k} = {_step_call(s, f'y{k}', None, f'x{k}', None)}")
    return "\n".join(head + [""] + defs + body) + "\n"


# ── preview.json ─────────────────────────────────────────────────────

def spec_for(run, plot: dict, plots: list) -> dict:
    """The ``spec`` "Use selected plot" writes for a 2D page: a map (readout, axes, sliders, resolved steps) or a
    line (the dimension it runs along, the steps and what they run ``against``: its x)."""
    ctx = _Ctx(run)
    p = plan(ctx, plot, plots)
    hid = {d: ctx.index(plot.get("at") or {}, d) for d in p["hidden"]}
    q = p["q"]
    base = {"q": p["rid"], "readout": q["readout"], "component": q["component"], "at": hid, "plane": list(p["plane"])}
    if p["type"] == "heat":
        return {"kind": "map", **base, "x": p["x"], "y": p["y"], "steps": p["steps"]}
    if p["type"] == "cut":
        return {"kind": "map", **base, "x": p["mx"], "y": p["my"], "steps": p["steps"]}
    return {"kind": "line2d", **base, "x": p["line"], "steps": p["steps"], "against": p["x"]}


MAP_COLS, MAP_ROWS = 96, 48


def spec_thumb(run, spec: dict, points: int) -> tuple[dict, str] | None:
    """The thumbnail of a 2D spec: a map coloured by the Auto rule (``cmap``), or a line. None if it doesn't fit."""
    try:
        ctx = _Ctx(run)
        q = ctx.readout(spec["q"])
        steps = resolve(spec.get("steps"), q, spec.get("x"))
        at = spec.get("at") or {}
        plane = tuple(spec.get("plane") or plane_of(spec["q"], q, []))
        against = None
        if spec.get("kind") == "map":
            z = processed(ctx, spec["q"], [spec["y"], spec["x"]], at, steps, plane)
        elif "against" in spec:                                      # a line's steps run against its x
            steps = line_steps(spec.get("steps"))
            ag = spec["against"]
            xv = ctx.coords(ag) if ag in ctx.D else processed(ctx, ag, [spec["x"]], at, [], ())
            z = process.apply(steps, processed(ctx, spec["q"], [spec["x"]], at, [], ()), xv)
            against = (ag, ctx.D[ag]["unit"]) if ag in ctx.D else (ctx.readout(ag)["name"], ctx.readout(ag)["unit"])
        else:                                                        # saved before steps were per plot
            z = processed(ctx, spec["q"], [spec["x"]], at, steps, plane)
    except (KeyError, ValueError, TypeError, IndexError):
        return None
    if against:                                                      # as the page labels an independent plot
        chip = [CHIP[s["op"]].format(a=against[0]) if s["op"] != "smooth" else "smoothed" for s in steps]
        unit = process.describe(steps, q["name"], q["unit"], *against)[1]
    else:
        chip = _chip(steps)
        unit = _label(ctx, q, steps, spec.get("x"))[1]
    label = spec["q"] + (f" · {', '.join(chip)}" if chip else "") + " (saved preview)"
    finite = z[np.isfinite(z)]
    if spec.get("kind") == "map":
        z = z[::max(1, -(-z.shape[0] // MAP_ROWS)), ::max(1, -(-z.shape[1] // MAP_COLS))]
        v, cmap, lo, hi = process.auto_cells(z)
        axis = lambda d: {"label": d, "unit": ctx.D[d]["unit"], "min": float(ctx.coords(d).min()),
                          "max": float(ctx.coords(d).max()), "n": ctx.D[d]["n"]}
        return {"type": "map", "cmap": cmap, "v": v.tolist(), "lo": lo, "hi": hi,
                "min": float(finite.min()) if finite.size else None, "max": float(finite.max()) if finite.size else None,
                "unit": unit, "x": axis(spec["x"]), "y": axis(spec["y"]), "slice": None, "slices": []}, label
    z = z[::max(1, -(-z.size // points))]
    if finite.size:
        lo, hi = (float(t) for t in np.percentile(finite, [1, 99]))
        scaled = np.clip(np.rint((z - lo) / (hi - lo) * 99), 0, 99) if hi > lo else np.full(z.shape, 50.0)
        v = np.where(np.isfinite(z), scaled, -1).astype(int).tolist()
    else:
        lo = hi = None
        v = [-1] * z.size
    return {"type": "line", "v": v, "lo": lo, "hi": hi, "min": float(finite.min()) if finite.size else None,
            "max": float(finite.max()) if finite.size else None, "unit": unit, "x": None, "y": None,
            "slice": None, "slices": []}, label

