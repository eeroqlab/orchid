"""orchid.databrowser.process, the Plot page's processing steps (public API): each step on plain and gapped data,
labels and units, and the measurements against a direct numpy computation on the brief's fixture."""

import json
from pathlib import Path

import numpy as np
import pytest

from orchid.databrowser import process as P

REPO = Path(__file__).parents[1]
FIXTURE = REPO / "docs" / "design" / "briefs" / "plot-1d" / "sample-line-iceox-0001.json"
DATA = REPO / "docs" / "design" / "data"


# ── steps ──────────────────────────────────────────────────────────────

def test_smooth_is_a_moving_average_inside():
    y = np.arange(20, dtype=float) ** 2
    out = P.smooth(y, window=5)
    assert np.allclose(out[2:-2], np.convolve(y, np.ones(5) / 5, mode="valid"))


def test_smooth_does_not_bridge_a_gap():
    y = np.ones(11)
    y[5] = np.nan
    y[:5] = 0.0
    out = P.smooth(y, window=5)
    assert np.isnan(out[5]) and np.allclose(out[:5], 0) and np.allclose(out[6:], 1)


def test_background_linear_and_constant():
    x = np.linspace(-1, 1, 101)
    line = 2 * x + 3
    assert np.allclose(P.subtract_background(line, x, mode="linear", region=15), 0, atol=1e-12)
    bump = 5 + np.exp(-x ** 2 / 0.01)
    flat = P.subtract_background(bump, x, mode="constant", region=10)
    assert abs(flat[0]) < 1e-9 and abs(flat[50] - 1) < 1e-6


def test_background_with_nothing_in_the_region_leaves_the_data():
    x = np.linspace(0, 1, 11)
    y = np.full(11, np.nan)
    y[5] = 1.0
    assert np.array_equal(P.subtract_background(y, x, region=15), y, equal_nan=True)


def test_derivative_central_one_sided_and_gaps():
    x = np.linspace(0, 1, 11)
    y = 3 * x
    assert np.allclose(P.derivative(y, x), 3)
    y[4] = np.nan                                    # an isolated point between gaps is NaN
    y[6] = np.nan
    d = P.derivative(y, x)
    assert np.isnan(d[4]) and np.isnan(d[5]) and np.isnan(d[6]) and np.allclose(d[[0, 3, 7, 10]], 3)


def test_derivative_against_a_readout_is_a_ratio_and_gaps_where_x_barely_moves():
    t = np.linspace(-1, 1, 201)                      # the sweep
    x = np.tanh(t / 0.1) * 50                        # phase: moves near 0, flat at the ends
    y = t ** 2
    d = P.derivative(y, x)
    mid = 100
    assert abs(d[mid] - (2 * t[mid]) / (50 / 0.1)) < 1e-3        # dy/dt ÷ dx/dt
    assert np.isnan(d[0]) and np.isnan(d[-1]) and np.isfinite(d[mid])


def test_normalize_and_offset_scale():
    y = np.array([2.0, np.nan, 4.0, 3.0])
    assert np.allclose(P.normalize(y), [0, np.nan, 1, 0.5], equal_nan=True)
    assert np.allclose(P.offset_scale(y, a=2, b=-1), [3, np.nan, 7, 5], equal_nan=True)


def test_apply_skips_off_steps_and_keeps_order():
    x = np.linspace(0, 1, 21)
    y = x ** 2
    steps = [{"op": "derivative"}, {"op": "offset_scale", "a": 2, "b": 0, "on": False}, {"op": "normalize"}]
    assert np.allclose(P.apply(steps, y, x), P.normalize(P.derivative(y, x)))
    assert np.array_equal(P.apply([], y, x), y)


@pytest.mark.parametrize("steps, want", [
    ([], ("current", "nA")),
    ([{"op": "smooth"}], ("current", "nA")),
    ([{"op": "derivative"}], ("dcurrent/dVgt", "nA/V")),
    ([{"op": "derivative", "on": False}], ("current", "nA")),
    ([{"op": "normalize"}], ("current", "a.u.")),
    ([{"op": "normalize"}, {"op": "derivative"}], ("dcurrent/dVgt", "a.u.")),
])
def test_describe(steps, want):
    assert P.describe(steps, "current", "nA", "Vgt", "V") == want


def test_describe_against_a_readout_and_the_index():
    assert P.describe([{"op": "derivative"}], "current", "nA", "phase", "deg") == ("dcurrent/dphase", "nA/deg")
    assert P.describe([{"op": "derivative"}], "current", "nA", "index", None) == ("dcurrent/dindex", "nA/pt")


# ── measurements ───────────────────────────────────────────────────────

def numpy_measure(y, x):
    """The §6b definitions written out directly with numpy, for the fixture (no gaps)."""
    n = y.size
    k = int(round(n * 0.15))
    baseline = np.median(np.r_[y[:k], y[-k:]])
    p = int(np.argmax(np.abs(y - baseline)))
    level = baseline + (y[p] - baseline) / 2
    below = np.flatnonzero(y[:p] <= level)
    i = below[-1]
    left = np.interp(level, [y[i], y[i + 1]], [x[i], x[i + 1]])
    j = p + np.flatnonzero(y[p:] <= level)[0]
    right = np.interp(level, [y[j], y[j - 1]], [x[j], x[j - 1]])
    return {"at": x[p], "height": y[p] - baseline, "fwhm": right - left, "baseline": baseline}


@pytest.mark.skipif(not FIXTURE.is_file(), reason="the plot-1d fixture is not in this checkout")
@pytest.mark.parametrize("steps", [[], [{"op": "smooth", "window": 5}]])
def test_measurements_match_numpy_on_the_fixture(steps):
    f = json.loads(FIXTURE.read_text())
    x = np.array(f["x"], dtype=float)
    y = P.apply(steps, np.array(f["current"], dtype=float), x)
    got, want = P.measure(y, x), numpy_measure(y, x)
    assert got["dip"] is False
    for key in ("at", "height", "fwhm", "baseline"):
        assert abs(got[key] - want[key]) < 1e-6, key
    if not steps:
        assert abs(got["at"] - 0.31) < 1e-9


def test_a_dip_is_reported_with_a_positive_depth():
    x = np.linspace(-1, 1, 401)
    y = 2.0 - 1.5 / (1 + ((x - 0.2) / 0.05) ** 2)          # Lorentzian dip, HWHM 0.05
    m = P.measure(y, x)
    assert m["dip"] is True and abs(m["at"] - 0.2) < 1e-9 and m["height"] > 1.4
    assert abs(m["fwhm"] - 0.1) < 0.01


def test_fwhm_only_against_the_sweep_axis_and_gaps_are_skipped():
    x = np.linspace(-1, 1, 101)
    y = np.exp(-x ** 2 / 0.02)
    assert P.measure(y, x, sweep=False)["fwhm"] is None
    y[:20] = np.nan                                              # a run measured so far
    m = P.measure(y, x)
    assert m["at"] == pytest.approx(0.0) and m["baseline"] is not None
    assert P.measure(np.full(5, np.nan), np.arange(5.0))["at"] is None


@pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")
def test_vna_min_dip_on_the_sample_run():
    """vna_min in the sample run swings about as far above its baseline as below (+1.76 / -1.72 dB), so by the
    largest-deviation rule it is a peak; the same data turned over is reported as a dip at the same place."""
    from orchid.databrowser.runs import open_run
    run = open_run(DATA / "2026-12-04" / "iceox" / "0004")
    y, x = run.values("vna_min"), run.axes["Vgt"].values
    up, down = P.measure(y, x), P.measure(-y, x)
    assert up["dip"] is False and down["dip"] is True and down["at"] == up["at"]
    assert abs(down["height"] - up["height"]) < 1e-6


def test_find_peak_and_dip_pick_the_highest_and_lowest_point():
    """Auto takes the larger deviation (polish-03 R4); Peak and Dip take the highest and lowest point, measured in
    the same way, the dip's depth positive."""
    x = np.linspace(-1, 1, 601)
    y = np.exp(-x ** 2 / 0.01) - 0.6 * np.exp(-(x - 0.6) ** 2 / 0.002)
    auto, peak, dip = (P.measure(y, x, find=f) for f in ("auto", "peak", "dip"))
    assert auto["at"] == peak["at"] == pytest.approx(0.0, abs=1e-9) and peak["dip"] is False
    assert dip["dip"] is True and dip["at"] == pytest.approx(0.6, abs=1e-9)
    assert dip["height"] == pytest.approx(0.6, abs=0.01) and dip["fwhm"] is not None
    assert peak["height"] == pytest.approx(1.0, abs=0.01)


def test_measure_slope_zero_crossing_nearest_and_largest_slope():
    """On a derivative (polish-03 R5): the sign change nearest the raw peak, and the largest |dy/dx|, signed."""
    x = np.linspace(-1, 1, 401)
    raw = np.exp(-x ** 2 / 0.02)
    d = P.derivative(raw, x)
    m = P.measure_slope(d, x, near=0.0)
    assert m["zero"] == pytest.approx(0.0, abs=0.006)
    assert abs(m["slope_at"]) == pytest.approx(0.1, abs=0.006) and m["slope"] == pytest.approx(np.nanmax(np.abs(d)) * np.sign(m["slope"]))
    assert P.measure_slope(np.full(5, np.nan), np.arange(5.0), near=0)["zero"] is None


@pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")
def test_vna_min_measured_as_a_dip_when_asked():
    from orchid.databrowser.runs import open_run
    run = open_run(DATA / "2026-12-04" / "iceox" / "0004")
    y, x = run.values("vna_min"), run.axes["Vgt"].values
    m = P.measure(y, x, find="dip")
    assert m["dip"] is True and m["height"] > 0 and y[np.nanargmin(y)] == pytest.approx(m["baseline"] - m["height"])
