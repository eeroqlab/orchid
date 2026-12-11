"""Processing steps for the Data Viewer's Plot page: lines (1D) and planes or blocks of a gridded run (2D).

Plain numpy, one function per step. The Plot page, its **Copy Python** snippet and the Browse thumbnail all
call these, so a snippet gives exactly the arrays the page draws::

    from orchid.vault import open_run
    from orchid.databrowser import process as P

    run = open_run(r"/data/2026-12-03/iceox/0001")
    Vgt = run.axes["Vgt"].values
    current = run.values("current")            # NaN where not written yet
    y = P.smooth(current, window=5)
    y = P.derivative(y, Vgt)                   # nA/V

NaN marks a point that wasn't measured. No step bridges a gap: smoothing and derivatives use only neighbours in
the same unbroken run of measured points, fits and ranges use measured points only.

A step list (what the page sends, and ``preview.json`` keeps) is a list of dicts such as
``{"op": "smooth", "window": 5}``; ``"on": False`` skips a step. :func:`apply` runs one against ``x``: the sweep
axis for a readout's shared steps, or a plot's own x for a plot with its own steps.

On a plane or block (a 2D run), Smooth, Subtract background and Derivative run along one axis, line by line
(``axis=``; each line exactly as the 1D function would do it), Normalize over a plane (``axis=(0, 1)``), and a
step names its axis with ``"along": "Vgt"``::

    current = run.values("current")            # B × Vsd × Vgt
    z = current[2]                             # the plane at B = 0.5 T: rows Vsd, columns Vgt
    z = P.smooth(z, window=3, axis=1)          # along Vgt
    z = P.derivative(z, Vsd, axis=0)           # along Vsd: nA/mV
"""

from __future__ import annotations

import numpy as np

__all__ = [
    "FINDS", "OPS", "apply", "auto_colours", "auto_cells", "derivative", "describe", "measure", "measure_map", "measure_slope",
    "map_stats", "normalize", "offset_scale", "smooth", "subtract_background",
]

#: The steps, in the order of the page's "Add transform" menu: op -> (name, default settings).
OPS = {
    "smooth": ("Smooth", {"window": 5}),
    "background": ("Subtract background", {"mode": "linear", "region": 15}),
    "derivative": ("Derivative", {}),
    "normalize": ("Normalize", {}),
    "offset_scale": ("Offset / scale", {"a": 1.0, "b": 0.0}),
}

#: A derivative against an x that barely moves (``|Δx|`` under this fraction of x's range) is a gap, not a spike.
FLAT_X = 0.01


def _f(values) -> np.ndarray:
    return np.array(values, dtype=np.float64, copy=True).reshape(-1)


def _lines(values, axis: int) -> tuple[np.ndarray, tuple, int]:
    """``values`` as float64 rows along ``axis`` (one row per line), with what :func:`_unlines` needs to put them
    back."""
    a = np.array(values, dtype=np.float64, copy=True)
    if a.ndim == 0:
        a = a.reshape(1)
    axis = axis % a.ndim
    moved = np.moveaxis(a, axis, -1)
    return moved.reshape(-1, moved.shape[-1]), moved.shape, axis


def _unlines(rows: np.ndarray, shape: tuple, axis: int) -> np.ndarray:
    return np.moveaxis(rows.reshape(shape), -1, axis)


def _runs(finite: np.ndarray) -> list[tuple[int, int]]:
    """``(start, stop)`` of each unbroken run of True."""
    edges = np.diff(np.concatenate([[0], finite.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)))


def smooth(y, window: int = 5, axis: int = -1) -> np.ndarray:
    """Moving average over ``window`` points (odd, 3 or more), centred; near a gap or an end it averages the
    measured points it has. NaN stays NaN. On a plane or block, along ``axis``, line by line."""
    rows, shape, axis = _lines(y, axis)
    window = max(1, int(window))
    half = window // 2
    if np.isfinite(rows).all():                  # no gaps: every line at once
        n = rows.shape[1]
        csum = np.concatenate([np.zeros((rows.shape[0], 1)), np.cumsum(rows, axis=1)], axis=1)
        i = np.arange(n)
        lo, hi = np.maximum(i - half, 0), np.minimum(i + half + 1, n)
        return _unlines((csum[:, hi] - csum[:, lo]) / (hi - lo), shape, axis)
    return _unlines(np.stack([_smooth1(r, half) for r in rows]), shape, axis)


def _smooth1(y: np.ndarray, half: int) -> np.ndarray:
    out = np.full_like(y, np.nan)
    for start, stop in _runs(np.isfinite(y)):
        seg = y[start:stop]
        csum = np.concatenate([[0.0], np.cumsum(seg)])
        i = np.arange(seg.size)
        lo, hi = np.maximum(i - half, 0), np.minimum(i + half + 1, seg.size)
        out[start:stop] = (csum[hi] - csum[lo]) / (hi - lo)
    return out


def _region(x: np.ndarray, region: float) -> np.ndarray:
    """The points whose x lies in the outer ``region`` % of x's range, at each end."""
    finite = np.isfinite(x)
    if not finite.any():
        return np.zeros(x.shape, bool)
    lo, hi = np.nanmin(x), np.nanmax(x)
    edge = (hi - lo) * float(region) / 100.0
    return finite & ((x <= lo + edge) | (x >= hi - edge))


def subtract_background(y, x, mode: str = "linear", region: float = 15, axis: int = -1) -> np.ndarray:
    """Subtract a constant (the mean) or a straight line fitted in ``x`` to the points whose x lies in the outer
    ``region`` % of x's range at each end. With no measured point there, ``y`` is returned unchanged. On a plane or
    block, along ``axis`` (``x`` its coordinates), line by line."""
    rows, shape, axis = _lines(y, axis)
    x = _f(x)
    if rows.shape[0] > 1 and np.isfinite(rows).all():          # no gaps: one fit for every line
        use = _region(x, region)
        if not use.any():
            return _unlines(rows, shape, axis)
        if mode == "constant" or use.sum() < 2 or np.ptp(x[use]) == 0:
            return _unlines(rows - rows[:, use].mean(axis=1, keepdims=True), shape, axis)
        slope, offset = np.polyfit(x[use], rows[:, use].T, 1)
        return _unlines(rows - (slope[:, None] * x[None, :] + offset[:, None]), shape, axis)
    return _unlines(np.stack([_background1(r, x, mode, region) for r in rows]), shape, axis)


def _background1(y: np.ndarray, x: np.ndarray, mode: str, region: float) -> np.ndarray:
    use = _region(x, region) & np.isfinite(y)
    if not use.any():
        return y
    if mode == "constant" or use.sum() < 2 or np.ptp(x[use]) == 0:
        return y - float(np.mean(y[use]))
    slope, offset = np.polyfit(x[use], y[use], 1)
    return y - (slope * x + offset)


def derivative(y, x, axis: int = -1) -> np.ndarray:
    """dy/dx by central differences in measurement order, ``(y[i+1] - y[i-1]) / (x[i+1] - x[i-1])``, one-sided at the
    ends of a measured run; NaN for an isolated point and where x barely moves: ``|Δx|`` under 1 % of x's range
    *and* under half of x's typical step (so an evenly stepped sweep axis never counts as flat, however many points
    it has). Against a readout x this is dy/d(sweep) ÷ dx/d(sweep). On a plane or block, along ``axis`` (``x`` its
    coordinates), line by line."""
    rows, shape, axis = _lines(y, axis)
    x = _f(x)
    if rows.shape[0] > 1 and np.isfinite(rows).all() and np.isfinite(x).all() and x.size >= 2:
        return _unlines(_derivative_rows(rows, x), shape, axis)       # no gaps: every line at once
    return _unlines(np.stack([_derivative1(r, x) for r in rows]), shape, axis)


def _derivative_rows(rows: np.ndarray, x: np.ndarray) -> np.ndarray:
    """:func:`_derivative1` for lines without gaps that share ``x``: the same numbers, all lines at once."""
    span = float(x.max() - x.min())
    dy, dx, steps = np.empty_like(rows), np.empty_like(x), np.full(x.shape, 2.0)
    dy[:, 1:-1], dx[1:-1] = rows[:, 2:] - rows[:, :-2], x[2:] - x[:-2]
    dy[:, 0], dx[0] = rows[:, 1] - rows[:, 0], x[1] - x[0]
    dy[:, -1], dx[-1] = rows[:, -1] - rows[:, -2], x[-1] - x[-2]
    steps[0] = steps[-1] = 1.0
    rate = np.abs(dx) / steps
    typical = float(np.median(rate))
    flat = (rate == 0) | ((np.abs(dx) < FLAT_X * span) & (rate < 0.5 * typical))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(flat[None, :], np.nan, dy / dx[None, :])


def _derivative1(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    out = np.full_like(y, np.nan)
    finite = np.isfinite(y) & np.isfinite(x)
    span = float(np.nanmax(x) - np.nanmin(x)) if finite.any() else 0.0
    pieces = []
    for start, stop in _runs(finite):
        if stop - start < 2:
            continue
        ys, xs = y[start:stop], x[start:stop]
        dy, dx, steps = np.empty_like(ys), np.empty_like(xs), np.full(xs.shape, 2.0)
        dy[1:-1], dx[1:-1] = ys[2:] - ys[:-2], xs[2:] - xs[:-2]
        dy[0], dx[0] = ys[1] - ys[0], xs[1] - xs[0]
        dy[-1], dx[-1] = ys[-1] - ys[-2], xs[-1] - xs[-2]
        steps[0] = steps[-1] = 1.0
        pieces.append((start, stop, dy, dx, steps))
    rates = np.concatenate([np.abs(dx) / steps for _, _, _, dx, steps in pieces]) if pieces else np.array([])
    typical = float(np.median(rates)) if rates.size else 0.0
    for start, stop, dy, dx, steps in pieces:
        rate = np.abs(dx) / steps
        flat = (rate == 0) | ((np.abs(dx) < FLAT_X * span) & (rate < 0.5 * typical))
        with np.errstate(divide="ignore", invalid="ignore"):
            out[start:stop] = np.where(flat, np.nan, dy / dx)
    return out


def normalize(y, axis=None) -> np.ndarray:
    """Rescale so the smallest measured value is 0 and the largest 1: over everything, or with ``axis`` (an axis
    or a tuple of axes, e.g. ``(0, 1)`` for each plane of a block) separately over each part."""
    if axis is not None:
        a = np.array(y, dtype=np.float64, copy=True)
        with np.errstate(invalid="ignore"), _quiet():
            lo, hi = np.nanmin(a, axis=axis, keepdims=True), np.nanmax(a, axis=axis, keepdims=True)
            span = hi - lo
            return np.where(span > 0, (a - lo) / np.where(span > 0, span, 1.0), np.where(np.isfinite(a), 0.0, np.nan))
    y = np.array(y, dtype=np.float64, copy=True)
    finite = y[np.isfinite(y)]
    if not finite.size:
        return y
    lo, hi = finite.min(), finite.max()
    return (y - lo) / (hi - lo) if hi > lo else np.where(np.isfinite(y), 0.0, np.nan)


def offset_scale(y, a: float = 1.0, b: float = 0.0) -> np.ndarray:
    """``a * y + b``."""
    return float(a) * np.asarray(y, dtype=np.float64) + float(b)


class _quiet:
    """No "All-NaN slice" warnings: an unmeasured line or plane just stays NaN."""

    def __enter__(self):
        import warnings
        self._w = warnings.catch_warnings()
        self._w.__enter__()
        warnings.simplefilter("ignore", RuntimeWarning)

    def __exit__(self, *exc):
        return self._w.__exit__(*exc)


def _active(steps) -> list[dict]:
    return [s for s in (steps or []) if isinstance(s, dict) and s.get("op") in OPS and s.get("on", True)]


def apply(steps, y, x=None, *, axes: dict | None = None, plane=None) -> np.ndarray:
    """Run a step list. Unknown and switched-off steps are skipped.

    - A line: ``apply(steps, y, x)``, every step against ``x`` (the sweep axis, or a plot's x).
    - A plane or block: ``apply(steps, a, axes={"Vgt": (1, Vgt), "Vsd": (0, Vsd)}, plane=(0, 1))``. Each step runs
      along the axis its ``"along"`` names (the first of ``axes`` when it names none of them); Normalize over
      ``plane`` (array axes), or over everything when ``plane`` is None."""
    if axes is None:
        out, x = _f(y), _f(x)
        for step in _active(steps):
            out = _step(step, out, x, -1, None)
        return out
    out = np.array(y, dtype=np.float64, copy=True)
    first = next(iter(axes))
    for step in _active(steps):
        axis, coords = axes.get(step.get("along"), axes[first])
        out = _step(step, out, _f(coords), axis, tuple(plane) if plane is not None else None)
    return out


def _step(step: dict, out: np.ndarray, x: np.ndarray, axis: int, plane) -> np.ndarray:
    op = step["op"]
    if op == "smooth":
        return smooth(out, int(step.get("window", 5)), axis=axis)
    if op == "background":
        return subtract_background(out, x, step.get("mode", "linear"), float(step.get("region", 15)), axis=axis)
    if op == "derivative":
        return derivative(out, x, axis=axis)
    if op == "normalize":
        return normalize(out, axis=plane) if out.ndim > 1 else normalize(out)
    if op == "offset_scale":
        return offset_scale(out, float(step.get("a", 1.0)), float(step.get("b", 0.0)))
    return out


def describe(steps, name: str, unit: str | None, along: str, along_unit: str | None,
             units: dict | None = None) -> tuple[str, str | None]:
    """The label and unit of ``name`` after the steps, against ``along``: ``("dcurrent/dVgt", "nA/V")``,
    ``("current", "a.u.")`` after Normalize. ``along_unit`` None means the point index (``pt``). ``units`` (axis
    name -> unit): a step whose ``"along"`` names one of them runs along that axis instead (a plane's steps)."""
    label = name
    for step in _active(steps):
        if step["op"] == "derivative":
            a, a_unit = along, along_unit
            if units and step.get("along") in units:
                a, a_unit = step["along"], units[step["along"]]
            label = f"d{label}/d{a}"
            if unit != "a.u.":
                per = a_unit or ("pt" if a == "index" else "")
                unit = f"{unit or '1'}/{per}" if per else unit
        elif step["op"] == "normalize":
            unit = "a.u."
    return label, unit


def _crossing(x, y, start: int, step: int, level: float, above: bool):
    """Walk from ``start`` in direction ``step`` to where ``y`` crosses ``level``; the x of the crossing (linear
    interpolation), or None if it never does."""
    i = start
    while 0 <= i + step < len(y):
        j = i + step
        if not (np.isfinite(y[j]) and np.isfinite(x[j])):
            return None
        if (y[j] <= level) if above else (y[j] >= level):
            t = (level - y[i]) / (y[j] - y[i]) if y[j] != y[i] else 0.0
            return float(x[i] + t * (x[j] - x[i]))
        i = j
    return None


FINDS = ("auto", "peak", "dip")


def _baseline(y, finite, baseline_region: float) -> float:
    """The median of the outer ``baseline_region`` % of measured points by index, at each end."""
    idx = np.flatnonzero(finite)
    k = max(1, int(round(idx.size * baseline_region / 100.0)))
    edge = np.concatenate([idx[:k], idx[-k:]]) if idx.size > 2 * k else idx
    return float(np.median(y[edge]))


def measure(y, x, *, sweep: bool = True, baseline_region: float = 15, find: str = "auto") -> dict:
    """Peak (or dip), its height (or depth), FWHM and baseline of a measured line.

    - baseline: the median of the outer ``baseline_region`` % of points by index, at each end;
    - ``find``: ``"auto"`` takes the measured point furthest from the baseline, either sign (``dip`` True below
      it); ``"peak"`` the highest point; ``"dip"`` the lowest. ``at`` is its x, ``height`` its distance from the
      baseline (positive for a peak and for a dip's depth; a peak below the baseline is negative);
    - ``fwhm``: the width at half height between baseline and peak, by linear interpolation, only when x is the
      sweep axis (``sweep``) and the half level is crossed on both sides; else None.
    Values are None when there's nothing measured."""
    if find not in FINDS:
        raise ValueError(f"find must be one of {FINDS}, not {find!r}")
    y, x = _f(y), _f(x)
    finite = np.isfinite(y) & np.isfinite(x)
    out = {"at": None, "height": None, "fwhm": None, "baseline": None, "dip": False}
    if not finite.any():
        return out
    baseline = _baseline(y, finite, baseline_region)
    if find == "auto":
        dev = np.where(finite, y - baseline, 0.0)
        p = int(np.argmax(np.abs(dev)))
        dip = bool(dev[p] < 0)
    else:
        dip = find == "dip"
        p = int(np.argmin(np.where(finite, y, np.inf)) if dip else np.argmax(np.where(finite, y, -np.inf)))
    height = float(baseline - y[p] if dip else y[p] - baseline)
    out.update(at=float(x[p]), height=height, baseline=baseline, dip=dip)
    if sweep and height > 0:
        level = (baseline + y[p]) / 2
        left = _crossing(x, y, p, -1, level, not dip)
        right = _crossing(x, y, p, +1, level, not dip)
        if left is not None and right is not None:
            out["fwhm"] = float(abs(right - left))
    return out


def measure_slope(y, x, *, near: float | None, baseline_region: float = 15) -> dict:
    """What to read on a derivative, in measurement order:

    - ``zero``: the x where it changes sign (linear interpolation between neighbouring measured points) nearest
      ``near`` (the raw peak or dip), or None if it never does or ``near`` is None;
    - ``slope_at`` and ``slope``: the x and the value (signed) of the largest ``|dy/dx|``;
    - ``baseline``: the median of the outer ``baseline_region`` % of points."""
    y, x = _f(y), _f(x)
    finite = np.isfinite(y) & np.isfinite(x)
    out = {"zero": None, "slope_at": None, "slope": None, "baseline": None}
    if not finite.any():
        return out
    p = int(np.argmax(np.where(finite, np.abs(y), -1.0)))
    out.update(slope_at=float(x[p]), slope=float(y[p]), baseline=_baseline(y, finite, baseline_region))
    if near is None:
        return out
    a, b = y[:-1], y[1:]
    both = finite[:-1] & finite[1:]
    with np.errstate(invalid="ignore"):
        cross = np.flatnonzero(both & (a * b < 0))
    if cross.size:
        t = a[cross] / (a[cross] - b[cross])
        xs = x[cross] + t * (x[cross + 1] - x[cross])
        out["zero"] = float(xs[int(np.argmin(np.abs(xs - near)))])
    return out


# ── maps ─────────────────────────────────────────────────────────────

def measure_map(z, x, y) -> dict:
    """The largest and smallest measured value of a plane (rows along ``y``, columns along ``x``) and where they
    are: ``{"max", "max_x", "max_y", "min", "min_x", "min_y"}``, all None when nothing is measured."""
    z = np.asarray(z, dtype=np.float64)
    out = dict.fromkeys(("max", "max_x", "max_y", "min", "min_x", "min_y"))
    finite = np.isfinite(z)
    if not finite.any():
        return out
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    hi = np.unravel_index(int(np.argmax(np.where(finite, z, -np.inf))), z.shape)
    lo = np.unravel_index(int(np.argmin(np.where(finite, z, np.inf))), z.shape)
    out.update(max=float(z[hi]), max_x=float(x[hi[1]]), max_y=float(y[hi[0]]),
               min=float(z[lo]), min_x=float(x[lo[1]]), min_y=float(y[lo[0]]))
    return out


#: Both signs count when the smaller side reaches this fraction of the larger (colour.md, the Auto map).
SIGNED = 0.1


def auto_colours(values) -> dict:
    """The Auto colour map of a plane (colour.md, "Maps and thumbnails"), which the Plot page and the Browse
    thumbnail both use:

    - both signs substantial (``min(-min, max) > 0.1 · max(|min|, |max|)``): ``"signed"``, symmetric around 0;
    - mostly negative (``max <= 0.1 · |min|``, e.g. a magnitude in dB): ``"mag-r"``, the magnitude map reversed,
      so values near zero stay light and a deep resonance is dark;
    - otherwise ``"mag"``, light → dark over the data's range.

    Returns ``{"map", "lo", "hi"}``; ``lo``/``hi`` None when nothing is measured."""
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if not v.size:
        return {"map": "mag", "lo": None, "hi": None}
    lo, hi = float(v.min()), float(v.max())
    big = max(abs(lo), abs(hi))
    if min(-lo, hi) > SIGNED * big:
        return {"map": "signed", "lo": -big, "hi": big}
    if lo < 0 and hi <= SIGNED * abs(lo):
        return {"map": "mag-r", "lo": lo, "hi": hi}
    return {"map": "mag", "lo": lo, "hi": hi}


def auto_cells(z) -> tuple[np.ndarray, str, float | None, float | None]:
    """A map's cells as integers 0–99 for a thumbnail, coloured by the Auto rule: ``(cells, cmap, lo, hi)`` with
    -1 for unwritten cells and ``cmap`` ``"signed"`` or ``"mag"``. A mostly negative map (``mag-r``) is flipped
    onto the magnitude scale, so near zero stays light. Shared by the Browse default thumbnail and saved 2D
    previews, so both agree with the Plot page."""
    z = np.asarray(z, dtype=np.float64)
    auto = auto_colours(z)
    lo, hi = auto["lo"], auto["hi"]
    if lo is None:
        return np.full(z.shape, -1, dtype=int), "mag", None, None
    with _quiet():
        scaled = np.clip(np.rint((z - lo) / (hi - lo) * 99), 0, 99) if hi > lo else np.full(z.shape, 50.0)
    if auto["map"] == "mag-r":
        scaled = 99 - scaled
    cells = np.where(np.isfinite(z), scaled, -1).astype(int)
    return cells, "signed" if auto["map"] == "signed" else "mag", lo, hi


def map_stats(values) -> dict:
    """What the Plot page needs to set a map's colour range without asking again: min, max, the 1 % and 99 %
    values, whether every value is positive (Log), and the Auto map."""
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if not v.size:
        return {"min": None, "max": None, "p1": None, "p99": None, "positive": False, "auto": auto_colours(v)}
    p1, p99 = (float(t) for t in np.percentile(v, [1, 99]))
    return {"min": float(v.min()), "max": float(v.max()), "p1": p1, "p99": p99, "positive": bool(v.min() > 0),
            "auto": auto_colours(v)}
