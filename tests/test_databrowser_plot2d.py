"""The Plot page's 2D workspace (brief plot-2d): processing along an axis of a plane, the Auto colour rule shared
by the page and the Browse thumbnail, map measurements against the fixtures, the run description and plot data of
the cube and VNA runs, workspace.json versions 1 and 2, and Copy Python run as copied giving the page's arrays."""

import json
import shutil
import struct
from pathlib import Path

import numpy as np
import pytest

from orchid.databrowser import create_app, plot2d, process as P, thumbs
from orchid.databrowser.store import Store
from orchid.databrowser.runs import open_run

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
BRIEF = REPO / "docs" / "design" / "briefs" / "plot-2d"
pytestmark = pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")
CUBE = "2026-12-04/iceox/0001"
VNA = "2026-12-04/bluefors/0001"
MON = "2026-12-04/bluefors/0002"        # a monitor: current, phase, spectrum (61 freq) per sample
MON2 = "2026-12-03/bluefors/0001"       # a monitor with spectrum (61 freq) and vna (41 freq, mag and phase)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("plot2d")
    for run in (CUBE, VNA, "2026-12-03/iceox/0001", MON, MON2):
        shutil.copytree(DATA / run, tmp / "data" / run, ignore=shutil.ignore_patterns(".orchid"))
    return tmp / "data"


@pytest.fixture(scope="module")
def client(root, tmp_path_factory):
    return create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1).test_client()


@pytest.fixture(scope="module")
def cube():
    return json.loads((BRIEF / "sample-cube-iceox-0001.json").read_text())


@pytest.fixture(scope="module")
def vna():
    return json.loads((BRIEF / "sample-vna-bluefors-0001.json").read_text())


def describe(client, path):
    r = client.get(f"/api/plot/run?root=0&path={path}")
    assert r.status_code == 200, r.data
    return r.get_json()


def data(client, plots, sel=0, path=CUBE):
    r = client.post("/api/plot/data", json={"root": 0, "path": path, "plots": plots, "sel": sel})
    assert r.status_code == 200, r.data
    assert not r.is_json, r.get_json()
    body = r.data
    n = struct.unpack("<I", body[:4])[0]
    head = json.loads(body[4:4 + n])
    flat = np.frombuffer(body[4 + n:], dtype="<f4")
    return head, [flat[a["offset"]:a["offset"] + a["n"]] for a in head["arrays"]]


def plane(arrays, e, key="z"):
    return arrays[e[key]].reshape(e["ny"], e["nx"])


# ── processing along an axis ──────────────────────────────────────────

RNG = np.random.default_rng(7)
X = np.linspace(-1, 1, 41)
Y = np.linspace(-5, 5, 21)
Z = np.sin(3 * X)[None, :] * np.cos(Y)[:, None] + 0.05 * RNG.standard_normal((21, 41))


def by_line(fn, z, axis):
    """The reference: the 1D function run on each line along ``axis``."""
    z = np.moveaxis(z, axis, -1)
    return np.moveaxis(np.stack([fn(row) for row in z.reshape(-1, z.shape[-1])]).reshape(z.shape), -1, axis)


@pytest.mark.parametrize("gaps", [False, True])
@pytest.mark.parametrize("axis", [0, 1])
def test_each_step_along_an_axis_is_the_1d_step_on_every_line(axis, gaps):
    z = Z.copy()
    if gaps:
        z[3, 5:9] = np.nan
        z[10:13, 20] = np.nan
    c = (Y, X)[axis]
    for fast, slow in [
        (P.smooth(z, 5, axis=axis), by_line(lambda r: P.smooth(r, 5), z, axis)),
        (P.derivative(z, c, axis=axis), by_line(lambda r: P.derivative(r, c), z, axis)),
        (P.subtract_background(z, c, "linear", 15, axis=axis), by_line(lambda r: P.subtract_background(r, c, "linear", 15), z, axis)),
        (P.subtract_background(z, c, "constant", 20, axis=axis), by_line(lambda r: P.subtract_background(r, c, "constant", 20), z, axis)),
    ]:
        assert np.allclose(fast, slow, equal_nan=True)


def test_apply_runs_each_step_along_its_own_axis_and_normalize_per_plane():
    steps = [{"op": "smooth", "on": True, "window": 3, "along": "Vgt"}, {"op": "derivative", "on": True, "along": "Vsd"},
             {"op": "smooth", "on": False, "window": 9, "along": "Vsd"}]                       # switched off
    got = P.apply(steps, Z, axes={"Vgt": (1, X), "Vsd": (0, Y)}, plane=(0, 1))
    assert np.allclose(got, P.derivative(P.smooth(Z, 3, axis=1), Y, axis=0), equal_nan=True)
    block = np.stack([Z, 2 * Z + 1])                                                         # B × Vsd × Vgt
    norm = P.apply([{"op": "normalize", "on": True}], block, axes={"Vgt": (2, X), "Vsd": (1, Y)}, plane=(1, 2))
    assert np.allclose([np.nanmin(norm[i]) for i in (0, 1)], 0) and np.allclose([np.nanmax(norm[i]) for i in (0, 1)], 1)
    # A step naming no axis of the block runs along the first one given (the map's X).
    assert np.allclose(P.apply([{"op": "smooth", "on": True, "window": 3}], Z, axes={"Vgt": (1, X), "Vsd": (0, Y)}),
                       P.smooth(Z, 3, axis=1), equal_nan=True)


def test_derivative_units_follow_the_axis_it_runs_along():
    units = {"Vgt": "V", "Vsd": "mV"}
    assert P.describe([{"op": "derivative", "on": True, "along": "Vsd"}], "current", "nA", "Vgt", "V", units) == ("dcurrent/dVsd", "nA/mV")
    assert P.describe([{"op": "derivative", "on": True, "along": "Vgt"}], "current", "nA", "Vgt", "V", units) == ("dcurrent/dVgt", "nA/V")
    assert P.describe([{"op": "derivative", "on": True}], "current", "nA", "Vgt", "V", units) == ("dcurrent/dVgt", "nA/V")


# ── the Auto colour rule ──────────────────────────────────────────────

@pytest.mark.parametrize("values, want", [
    ([-1.29, 2.96], ("signed", -2.96, 2.96)),            # the cube: both signs substantial, symmetric
    ([-20.2, 0.41], ("mag-r", -20.2, 0.41)),             # |S21| in dB: mostly negative, reversed magnitude
    ([0.0, 5.0], ("mag", 0.0, 5.0)),                     # positive only
    ([-0.4, 5.0], ("mag", -0.4, 5.0)),                   # a small negative dip (8 % of the top) isn't signed
    ([-5.0, 0.6], ("signed", -5.0, 5.0)),                # 12 % on the other side is
    ([-3.0, -1.0], ("mag-r", -3.0, -1.0)),               # all negative
])
def test_the_auto_colour_rule(values, want):
    a = P.auto_colours(np.array(values + [np.nan]))
    assert (a["map"], a["lo"], a["hi"]) == pytest.approx(want)


def test_auto_cells_put_the_thumbnail_on_the_same_scale():
    cells, cmap, lo, hi = P.auto_cells(np.array([[-2.0, 0.0, 4.0, np.nan]]))
    assert cmap == "signed" and (lo, hi) == (-4.0, 4.0) and cells.tolist() == [[25, 50, 99, -1]]
    cells, cmap, *_ = P.auto_cells(np.array([[-20.0, -10.0, 0.0]]))                      # mag-r: near 0 stays light
    assert cmap == "mag" and cells.tolist() == [[99, 49, 0]]                                  # 49.5 rounds to even, then flips
    assert P.auto_colours(np.full(3, np.nan))["map"] == "mag" and P.auto_cells(np.full(2, np.nan))[0].tolist() == [-1, -1]


def test_map_stats_give_the_page_every_range():
    s = P.map_stats(np.r_[np.arange(100.0), np.nan])
    assert (s["min"], s["max"], s["positive"], s["auto"]["map"]) == (0.0, 99.0, False, "mag")
    assert s["p1"] == pytest.approx(0.99) and s["p99"] == pytest.approx(98.01)
    assert P.map_stats(np.arange(1.0, 5.0))["positive"] is True


# ── maps on the fixtures ──────────────────────────────────────────────

def where(z, x, y, fn):
    i = np.unravel_index(fn(z), z.shape)
    return z[i], x[i[1]], y[i[0]]


@pytest.mark.parametrize("b", [0, 2, 4])
def test_cube_map_and_its_measurements_match_numpy_on_the_fixture(client, cube, b):
    head, arrays = data(client, [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": b}}])
    e = head["plots"][0]
    want = np.array(cube["current"], dtype=float)[b]                                    # Vsd × Vgt
    assert (e["ax"], e["ay"], e["nx"], e["ny"]) == ("Vgt", "Vsd", 41, 21)
    assert np.allclose(plane(arrays, e), want, atol=1e-4)                               # the fixture is rounded
    assert np.allclose(arrays[e["xs"]], cube["Vgt"]) and np.allclose(arrays[e["ys"]], cube["Vsd"])
    m = e["map_measure"]
    hi, hx, hy = where(want, np.array(cube["Vgt"]), np.array(cube["Vsd"]), np.argmax)
    lo, lx, ly = where(want, np.array(cube["Vgt"]), np.array(cube["Vsd"]), np.argmin)
    assert m["max"] == pytest.approx(hi, abs=1e-4) and (m["max_x"], m["max_y"]) == pytest.approx((hx, hy))
    assert m["min"] == pytest.approx(lo, abs=1e-4) and (m["min_x"], m["min_y"]) == pytest.approx((lx, ly))
    assert e["stats"]["auto"]["map"] == "signed" and e["at_text"] == f"B = {cube['B'][b]:g} T"


def test_vna_map_is_freq_in_ghz_with_reversed_magnitude_and_matches_the_fixture(client, vna):
    k = 2                                                                                # Vsd = 0 mV in the fixture
    vsd = describe(client, VNA)["dims"]
    n_vsd = next(d for d in vsd if d["id"] == "Vsd")
    i = int(np.argmin(np.abs(np.array(n_vsd["values"]) - vna["Vsd"][k])))
    head, arrays = data(client, [{"type": "heat", "z": "s21.mag", "x": "freq", "y": "Vgt", "at": {"Vsd": i}}], path=VNA)
    e = head["plots"][0]
    want = np.array(vna["mag"], dtype=float)[k]                                          # Vgt × freq
    assert (e["x_unit"], e["z_unit"], e["nx"], e["ny"]) == ("GHz", "dB", 801, 41)
    assert np.allclose(arrays[e["xs"]], vna["freq"]) and np.allclose(plane(arrays, e), want, atol=0.006)
    assert e["stats"]["auto"]["map"] == "mag-r"
    m = e["map_measure"]
    lo, lx, ly = where(want, np.array(vna["freq"]), np.array(vna["Vgt"]), np.argmin)
    assert m["min"] == pytest.approx(lo, abs=0.006) and (m["min_x"], m["min_y"]) == pytest.approx((lx, ly))
    head, arrays = data(client, [{"type": "heat", "z": "s21.phase", "x": "freq", "y": "Vgt", "at": {"Vsd": i}}], path=VNA)
    assert np.allclose(plane(arrays, head["plots"][0]), np.array(vna["phase"], dtype=float)[k], atol=0.051)   # phase: 0.1° in the fixture


def test_swapping_a_maps_axes_sends_the_transposed_plane_under_the_same_array_index(client):
    # The page must redraw from the new array: entry.z and the run's version stay the same across a swap.
    heat = {"type": "heat", "z": "s21.mag", "x": "freq", "y": "Vgt", "at": {"Vsd": 10}}
    head, arrays = data(client, [heat], path=VNA)
    head2, arrays2 = data(client, [{**heat, "x": "Vgt", "y": "freq"}], path=VNA)
    a, b = head["plots"][0], head2["plots"][0]
    assert (a["nx"], a["ny"], b["nx"], b["ny"]) == (801, 41, 41, 801) and a["z"] == b["z"]
    assert np.allclose(plane(arrays2, b), plane(arrays, a).T, equal_nan=True)
    assert np.allclose(arrays2[b["xs"]], arrays[a["ys"]]) and np.allclose(arrays2[b["ys"]], arrays[a["xs"]])


# ── the run description and the plot kinds ────────────────────────────

def test_the_two_runs_describe_their_dims_and_readouts(client):
    d = describe(client, CUBE)
    assert d["two_d"] and [(x["id"], x["n"]) for x in d["dims"]] == [("B", 5), ("Vsd", 21), ("Vgt", 41), ("freq", 61)]
    q = {x["id"]: x for x in d["quantities"]}
    assert q["current"]["map"] and q["current"]["dims"] == ["B", "Vsd", "Vgt"]
    d = describe(client, VNA)
    assert [(x["id"], x["n"], x["unit"]) for x in d["dims"]] == [("Vsd", 21, "mV"), ("Vgt", 41, "V"), ("freq", 801, "GHz")]
    assert {x["id"]: x["map"] for x in d["quantities"]} == {"s21.mag": True, "s21.phase": True}
    assert describe(client, "2026-12-03/iceox/0001")["two_d"] is False                 # a 1D sweep stays 1D


def test_cuts_are_rows_or_columns_of_the_processed_plane_and_measure_every_one(client):
    # A cut has no steps of its own: it shows the map's (its own `steps`, if sent, are ignored).
    plots = [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": 1},
              "steps": [{"op": "smooth", "on": True, "window": 3, "along": "Vgt"}]},
             {"type": "line", "y": "current", "x": "Vgt", "cut": True, "at": {"B": 1}, "steps": [{"op": "normalize"}]},
             {"type": "line", "y": "current", "x": "Vsd", "cut": True, "at": {"B": 1}}]
    head, arrays = data(client, plots, sel=1)
    m, cx, cy = head["plots"]
    assert np.allclose(plane(arrays, cx), plane(arrays, m)) and cx["dir"] == "x" and cx["other"] == "Vsd"
    assert cy["dir"] == "y" and cy["other"] == "Vgt" and np.allclose(arrays[cy["x"]], arrays[m["ys"]])
    assert len(cx["cut_measure"]) == 21                                                  # one per Vsd row
    z = plane(arrays, m)
    lo, hi = cx["y_range"]
    assert lo <= np.nanmin(z) and hi >= np.nanmax(z)                                     # fixed over the plane
    assert m["chip"] == ["smoothed along Vgt"]


def test_a_cut_follows_the_map_it_names_and_takes_that_maps_readout(client):
    # Two maps of the VNA: a cut naming map 1 (its index in `plots`) is a row of the phase plane, with the phase map's
    # steps, whatever readout it sends; one naming no map, or a plot that isn't a map, belongs to the first map.
    heat = {"type": "heat", "x": "freq", "y": "Vgt", "at": {"Vsd": 10}}
    plots = [{**heat, "z": "s21.mag"},
             {**heat, "z": "s21.phase", "steps": [{"op": "offset", "on": True, "value": 5}]},
             {"type": "line", "y": "s21.mag", "x": "freq", "cut": True, "map": 1, "at": {"Vsd": 10}},
             {"type": "line", "y": "s21.mag", "x": "freq", "cut": True, "at": {"Vsd": 10}},
             {"type": "line", "y": "s21.mag", "x": "freq", "cut": True, "map": 3, "at": {"Vsd": 10}}]
    head, arrays = data(client, plots, sel=2, path=VNA)
    mag, phase, on_phase, first, bad = head["plots"]
    assert np.allclose(plane(arrays, on_phase), plane(arrays, phase)) and on_phase["y_label"] == phase["z_label"]
    assert np.allclose(plane(arrays, first), plane(arrays, mag)) and np.allclose(plane(arrays, bad), plane(arrays, mag))
    assert not np.allclose(plane(arrays, phase), plane(arrays, mag))


def test_an_independent_plot_is_its_own_line_at_its_own_sliders(client, cube):
    plots = [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": 2}},
             {"type": "line", "y": "current", "x": "Vsd", "at": {"B": 4, "Vgt": 30}}]
    head, arrays = data(client, plots, sel=1)
    e = head["plots"][1]
    assert e["type"] == "line" and e["at_text"] == "B = 1 T, Vgt = 0.5 V"
    assert np.allclose(arrays[e["y"]], np.array(cube["current"])[4, :, 30], atol=1e-4)
    assert np.allclose(arrays[e["x"]], cube["Vsd"])
    # The map's steps don't touch it; its own are 1D steps on its line, against its x (an `along` is ignored).
    plots[0]["steps"] = [{"op": "normalize", "on": True}]
    plots[1]["steps"] = [{"op": "derivative", "on": True, "along": "Vgt"}]
    head, arrays = data(client, plots, sel=1)
    e = head["plots"][1]
    assert np.allclose(arrays[e["y"]], P.derivative(np.array(cube["current"], dtype=float)[4, :, 30], np.array(cube["Vsd"])), atol=1e-3)
    assert (e["y_label"], e["y_unit"]) == ("dcurrent/dVsd", "nA/mV")


def test_a_derivative_along_vsd_changes_the_map_label_and_unit(client):
    steps = [{"op": "derivative", "on": True, "along": "Vsd"}]
    head, _ = data(client, [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {}, "steps": steps}])
    e = head["plots"][0]
    assert (e["z_label"], e["z_unit"], e["chip"]) == ("dcurrent/dVsd", "nA/mV", ["d/dVsd"])


# ── workspace.json ────────────────────────────────────────────────────

def save(client, ws, path=CUBE):
    r = client.post("/api/plot/workspace", json={"root": 0, "path": path, "workspace": ws})
    assert r.status_code == 200, r.data
    return r.get_json()


WS1 = {"version": 1, "plots": [{"type": "line", "y": "current", "x": "Vgt", "b": 2, "fix": {"Vsd": 4}}], "stacks": {},
       "layout": "single", "hover": True, "outline": True, "raw": True, "meas": True, "sel": 0}
WS2 = {"version": 2, "plots": [
    {"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": 3}, "cmap": "auto", "rev": False, "range": "clip",
     "crange": None, "pins": [{"c": "#AD7E00", "Vgt": 0.25, "Vsd": -1.0, "h": True, "v": False}], "own": None},
    {"type": "line", "y": "current", "x": "Vgt", "cut": True, "at": {"B": 3}, "index": False, "draw": "auto", "color": None, "own": None, "find": "auto"}],
    "stacks": {"current": [{"op": "smooth", "on": True, "window": 3, "along": "Vsd"}]}, "layout": "over2",
    "hover": True, "outline": True, "raw": True, "meas": True, "sel": 0}


WS3 = {"version": 3, "plots": [
    {**WS2["plots"][0], "steps": [{"op": "smooth", "on": True, "window": 3, "along": "Vsd"}]},
    {**WS2["plots"][1], "steps": []}], "layout": "over2", "hover": True, "outline": True, "raw": True, "meas": True, "sel": 0}
for _p in WS3["plots"]:
    _p.pop("own")


def test_workspace_versions_1_to_3_are_saved_and_read_back_as_written(client):
    # The server keeps the page's words; the page migrates 1D (`b`/`fix` -> `at`) and the shared stacks of
    # versions 1 and 2 (copied into each plot's `steps`) when it reads them.
    for ws in (WS1, WS2, WS3):
        assert save(client, ws) == {"saved": True, "why": None}
        assert describe(client, CUBE)["workspace"] == ws
    assert save(client, {**WS3, "version": 4})["saved"] is False


# ── stacked axes and multi-line plots ─────────────────────────────────

def test_the_run_lists_both_orders_of_every_stacked_pair_of_grid_axes(client):
    st = {d["id"]: d for d in describe(client, CUBE)["stacks"]}
    assert set(st) == {f"stack:{a},{b}" for a in ("B", "Vsd", "Vgt") for b in ("B", "Vsd", "Vgt") if a != b}
    assert st["stack:Vsd,Vgt"] == {"id": "stack:Vsd,Vgt", "name": "Vsd ▸ Vgt", "n": 21 * 41, "parts": ["Vsd", "Vgt"]}
    assert [d["id"] for d in describe(client, VNA)["stacks"]] == ["stack:Vsd,Vgt", "stack:Vgt,Vsd"]   # never freq


def test_a_stacked_map_is_the_plane_joined_after_its_steps_run_on_each_block(client):
    # current over (B ▸ Vsd) × Vgt: rows are Vsd within each B, and a derivative along Vgt runs before the join
    deriv = [{"op": "derivative", "on": True, "along": "Vgt"}]
    stacked = {"type": "heat", "z": "current", "x": "Vgt", "y": "stack:B,Vsd", "steps": deriv}
    head, arrays = data(client, [stacked])
    e = head["plots"][0]
    assert (e["nx"], e["ny"], e["y_label"], e["y_unit"]) == (41, 5 * 21, "B ▸ Vsd", None)
    assert np.allclose(arrays[e["ys"]], np.arange(105))
    z = plane(arrays, e)
    for b in (0, 3):
        h2, a2 = data(client, [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": b}, "steps": deriv}])
        assert np.allclose(z[b * 21:(b + 1) * 21], plane(a2, h2["plots"][0]), equal_nan=True)
    assert e["z_label"] == "dcurrent/dVgt"
    # a step runs along a part of the stacked axis; naming the stacked axis itself falls back to the map's X
    head, arrays = data(client, [{**stacked, "steps": [{"op": "derivative", "on": True, "along": "Vsd"}]}])
    assert head["plots"][0]["z_label"] == "dcurrent/dVsd"
    head, arrays = data(client, [{**stacked, "steps": [{"op": "derivative", "on": True, "along": "stack:B,Vsd"}]}])
    assert head["plots"][0]["z_label"] == "dcurrent/dVgt"


def test_a_line_along_a_stacked_axis_runs_its_steps_per_block_and_measures_each_block(client):
    steps = [{"op": "derivative", "on": True}]
    plots = [{"type": "line", "y": "current", "x": "stack:Vsd,Vgt", "at": {"B": 2}, "steps": steps}]
    head, arrays = data(client, plots, sel=0)
    e = head["plots"][0]
    assert e["stacked"] and e["x_label"] == "Vsd ▸ Vgt" and e["hidden"] == ["B"] and e["y_label"] == "dcurrent/dVgt"
    y = arrays[e["y"]].reshape(21, 41)
    h2, a2 = data(client, [{"type": "line", "y": "current", "x": "Vgt", "at": {"B": 2, "Vsd": 7}, "steps": steps}])
    assert np.allclose(y[7], a2[h2["plots"][0]["y"]], equal_nan=True)                       # block 7 = Vsd index 7
    assert len(e["block_measure"]) == 21 and "measure_raw" in e["block_measure"][0]


def test_a_cut_of_a_stacked_map_is_a_row_of_the_joined_plane(client):
    plots = [{"type": "heat", "z": "s21.mag", "x": "stack:Vsd,Vgt", "y": "freq"},
             {"type": "line", "y": "s21.mag", "x": "stack:Vsd,Vgt", "cut": True, "map": 0},
             {"type": "line", "y": "s21.mag", "x": "freq", "cut": True, "map": 0}]
    head, arrays = data(client, plots, sel=2, path=VNA)
    m, along, across = head["plots"]
    assert (m["nx"], m["ny"]) == (21 * 41, 801) and along["dir"] == "x" and along["other"] == "freq"
    assert across["dir"] == "y" and across["other"] == "stack:Vsd,Vgt" and len(across["cut_measure"]) == 861
    assert "cut_measure" not in along                                  # along the stacked axis: not measured
    assert m["hidden"] == [] and m["x_label"] == "Vsd ▸ Vgt"


def test_a_multi_line_plot_is_the_plane_of_its_lines_measured_line_by_line(client):
    multi = {"type": "multi", "y": "s21.mag", "x": "freq", "per": "Vgt", "at": {"Vsd": 4},
             "steps": [{"op": "smooth", "on": True, "window": 5, "along": "Vgt"}]}       # its steps run along x
    head, arrays = data(client, [multi], sel=0, path=VNA)
    e = head["plots"][0]
    assert (e["type"], e["nx"], e["ny"], e["per"], e["x_unit"]) == ("multi", 801, 41, "Vgt", "GHz")
    h2, a2 = data(client, [{"type": "heat", "z": "s21.mag", "x": "freq", "y": "Vgt", "at": {"Vsd": 4},
                            "steps": [{"op": "smooth", "on": True, "window": 5, "along": "freq"}]}], path=VNA)
    assert np.allclose(plane(arrays, e), plane(a2, h2["plots"][0]), equal_nan=True)
    assert len(e["row_measure"]) == 41 and e["hidden"] == ["Vsd"] and e["chip"] == ["smoothed along freq"]
    assert data(client, [{**multi, "per": "freq"}], path=VNA)[0]["plots"][0]["ok"] is False   # per must differ from x


# ── Copy Python ───────────────────────────────────────────────────────

def run_copied(client, path, plots, cursor, opener="from zarro import open_vault"):
    text = client.post("/api/plot/python", json={"root": 0, "path": path, "plots": plots, "cursor": cursor}).get_json()["text"]
    assert text.startswith(f"import numpy as np\n{opener}\n"), text
    scope: dict = {}
    exec(compile(text, "<copied>", "exec"), scope)
    return text, scope


def test_copy_python_runs_as_copied_and_gives_the_page_planes_and_lines(client):
    steps = [{"op": "smooth", "on": True, "window": 3, "along": "Vgt"},
             {"op": "background", "on": True, "mode": "linear", "region": 15, "along": "Vsd"},
             {"op": "derivative", "on": True, "along": "Vsd"}]
    plots = [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": 3}, "steps": steps},
             {"type": "line", "y": "current", "x": "Vgt", "cut": True, "at": {"B": 3}},
             {"type": "line", "y": "current", "x": "Vsd", "cut": True, "at": {"B": 1}},
             {"type": "line", "y": "current", "x": "Vsd", "at": {"B": 4, "Vgt": 30}},
             {"type": "line", "y": "current", "x": "Vgt", "at": {"B": 0, "Vsd": 2},
              "steps": [{"op": "smooth", "on": True, "window": 5}, {"op": "derivative", "on": True}]}]
    cursor = {"Vgt": 12, "Vsd": 15}
    text, s = run_copied(client, CUBE, plots, cursor)
    head, arrays = data(client, plots)
    m, c1, c2, l1, l2 = head["plots"]
    close = lambda a, b: np.allclose(np.asarray(a, dtype="f4"), b, rtol=1e-5, atol=1e-6, equal_nan=True)
    assert close(s["z1"], plane(arrays, m))
    assert close(s["x2"], arrays[c1["x"]]) and close(s["y2"], plane(arrays, c1)[cursor["Vsd"], :])
    assert close(s["x3"], arrays[c2["x"]]) and close(s["y3"], plane(arrays, c2)[:, cursor["Vgt"]])
    assert close(s["x4"], arrays[l1["x"]]) and close(s["y4"], arrays[l1["y"]])
    assert close(s["x5"], arrays[l2["x"]]) and close(s["y5"], arrays[l2["y"]])
    assert "axis=0" in text and "# along Vsd" in text


def test_copy_python_joins_stacked_axes_and_gives_a_multi_line_plane(client):
    plots = [{"type": "heat", "z": "current", "x": "Vgt", "y": "stack:B,Vsd",
              "steps": [{"op": "derivative", "on": True, "along": "Vgt"}]},
             {"type": "line", "y": "current", "x": "stack:Vsd,Vgt", "at": {"B": 2},
              "steps": [{"op": "smooth", "on": True, "window": 3}]},
             {"type": "multi", "y": "current", "x": "Vgt", "per": "Vsd", "at": {"B": 1}}]
    text, s = run_copied(client, CUBE, plots, {})
    head, arrays = data(client, plots)
    m, line, multi = head["plots"]
    close = lambda a, b: np.allclose(np.asarray(a, dtype="f4"), b, rtol=1e-5, atol=1e-6, equal_nan=True)
    assert close(s["z1"], plane(arrays, m)) and close(s["y2"], arrays[line["y"]]) and close(s["x2"], arrays[line["x"]])
    assert close(s["z3"], plane(arrays, multi)) and close(s["Vsd3"], arrays[multi["ys"]])
    assert "reshape(105, 41)" in text and "# B ▸ Vsd joined" in text


def test_a_trace_over_three_axes_plots_and_copies_like_any_readout(client):
    # The cube's spectrum (B × Vsd × Vgt × freq): a map of freq × Vgt with sliders for B and Vsd, its cut, a map over
    # two sweep axes at one freq, and Multi-line with one line per Vgt; Copy Python gives the page's arrays.
    deriv = [{"op": "derivative", "on": True, "along": "freq"}]
    plots = [{"type": "heat", "z": "spectrum", "x": "freq", "y": "Vgt", "at": {"B": 1, "Vsd": 4}, "steps": deriv},
             {"type": "line", "y": "spectrum", "x": "freq", "cut": True, "at": {"B": 1, "Vsd": 4}},
             {"type": "heat", "z": "spectrum", "x": "Vgt", "y": "Vsd", "at": {"B": 3, "freq": 30}},
             {"type": "multi", "y": "spectrum", "x": "freq", "per": "Vgt", "at": {"B": 2, "Vsd": 10}}]
    text, s = run_copied(client, CUBE, plots, {"freq": 12, "Vgt": 7})
    head, arrays = data(client, plots)
    m, c, flat, multi = head["plots"]
    assert all(e["ok"] for e in head["plots"]) and (m["nx"], m["ny"]) == (61, 41) and (flat["nx"], flat["ny"]) == (41, 21)
    close = lambda a, b: np.allclose(np.asarray(a, dtype="f4"), b, rtol=1e-4, atol=1e-4, equal_nan=True)
    assert close(s["z1"], plane(arrays, m)) and close(s["y2"], plane(arrays, c)[7, :])
    assert close(s["z3"], plane(arrays, flat)) and close(s["z4"], plane(arrays, multi))


def test_copy_python_on_the_vna_scales_freq_to_ghz_like_the_page(client):
    plots = [{"type": "heat", "z": "s21.mag", "x": "freq", "y": "Vgt", "at": {"Vsd": 10},
              "steps": [{"op": "derivative", "on": True, "along": "freq"}]},
             {"type": "line", "y": "s21.mag", "x": "freq", "cut": True, "at": {"Vsd": 10}}]
    text, s = run_copied(client, VNA, plots, {"freq": 400, "Vgt": 20})
    head, arrays = data(client, plots, path=VNA)
    m, c = head["plots"]
    assert "1e9" in text and m["z_unit"] == "dB/GHz"
    assert np.allclose(np.asarray(s["z1"], dtype="f4"), plane(arrays, m), rtol=1e-4, atol=1e-4, equal_nan=True)
    assert np.allclose(np.asarray(s["y2"], dtype="f4"), plane(arrays, c)[20, :], rtol=1e-4, atol=1e-4, equal_nan=True)


# ── the preview (Browse thumbnail) ────────────────────────────────────

def test_a_saved_map_preview_and_the_default_thumbnail_use_the_auto_colours(root):
    run = open_run(str(root / CUBE))
    spec = plot2d.spec_for(run, {"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {"B": 2}}, [])
    thumb, label = plot2d.spec_thumb(run, spec, thumbs.LINE_POINTS)
    assert thumb["type"] == "map" and thumb["cmap"] == "signed" and thumb["lo"] == -thumb["hi"]
    assert label == "current (saved preview)"
    vna = open_run(str(root / VNA))
    spec = plot2d.spec_for(vna, {"type": "heat", "z": "s21.mag", "x": "freq", "y": "Vgt", "at": {}}, [])
    thumb, _ = plot2d.spec_thumb(vna, spec, thumbs.LINE_POINTS)
    cells = np.array(thumb["v"])
    assert thumb["cmap"] == "mag" and np.median(cells) < 10 and cells.max() > 90         # light background, dark dip
    rec = thumbs.compute(str(root / CUBE))                                               # no preview chosen yet
    assert rec["thumb"]["type"] == "map" and rec["thumb"]["cmap"] == "signed"


def test_a_saved_line_preview_runs_its_steps_against_its_x(root, cube):
    run = open_run(str(root / CUBE))
    plot = {"type": "line", "y": "current", "x": "Vsd", "at": {"B": 4, "Vgt": 30},
            "steps": [{"op": "derivative", "on": True, "along": "Vgt"}]}                 # a line's steps have no axis
    spec = plot2d.spec_for(run, plot, [])
    assert spec["kind"] == "line2d" and spec["against"] == "Vsd" and spec["steps"] == [{"op": "derivative", "on": True}]
    thumb, label = plot2d.spec_thumb(run, spec, thumbs.LINE_POINTS)
    assert thumb["unit"] == "nA/mV" and "d/dVsd" in label
    want = P.derivative(np.array(cube["current"], dtype=float)[4, :, 30], np.array(cube["Vsd"]))
    v = np.array(thumb["v"])
    assert len(v) == len(want) and np.argmax(v) == np.argmax(want)


def test_a_monitors_trace_is_a_map_over_time_with_cuts_lines_and_copy_python(client, root):
    # A spectrogram (freq × time) with a background step along freq, its cut at one time, the spectrum against
    # time at one freq, and current against time; Copy Python gives the page's arrays.
    run = open_run(root / MON)
    t = np.asarray(run.time, dtype=np.float64) - run.time[0]
    raw = np.asarray(run.values("spectrum"), dtype=np.float64)
    plots = [{"type": "heat", "z": "spectrum", "x": "freq", "y": "time",
              "steps": [{"op": "background", "on": True, "mode": "linear", "region": 15, "along": "freq"}]},
             {"type": "line", "y": "spectrum", "x": "freq", "cut": True, "map": 0},
             {"type": "line", "y": "spectrum", "x": "time", "at": {"freq": 30}},
             {"type": "line", "y": "current", "x": "time", "steps": [{"op": "smooth", "on": True, "window": 5}]}]
    head, arrays = data(client, plots, path=MON)
    m, cut, along_t, cur = head["plots"]
    assert all(e["ok"] for e in head["plots"]) and (m["nx"], m["ny"]) == (61, 5252)
    assert np.allclose(arrays[along_t["x"]], t, rtol=1e-5) and np.allclose(arrays[along_t["y"]], raw[:, 30], rtol=1e-5)
    z = plane(arrays, m)
    assert z.shape in ((5252, 61), (61, 5252)) and not np.allclose(z if z.shape == raw.shape else z.T, raw, atol=1e-3)
    text, s = run_copied(client, MON, plots, {"time": 100})
    close = lambda a, b: np.allclose(np.asarray(a, dtype="f4"), b, rtol=1e-4, atol=1e-4, equal_nan=True)
    assert "run.time - run.time[0]" in text
    assert close(s["z1"], plane(arrays, m)) and close(s["y2"], plane(arrays, cut)[100, :])
    assert close(s["y3"], arrays[along_t["y"]]) and close(s["x4"], arrays[cur["x"]]) and close(s["y4"], arrays[cur["y"]])


def test_two_traces_on_their_own_freq_grids_keep_their_own_axis(client):
    # MON2's spectrum runs over freq (61 points), its vna over freq·vna (41): each readout takes its own trace axis,
    # not the first one with the same name.
    d = describe(client, MON2)
    q = {x["id"]: x["dims"] for x in d["quantities"]}
    assert q["spectrum"] == ["time", "freq"] and q["vna.mag"] == q["vna.phase"] == ["time", "freq·vna"]
    assert {x["id"]: x["n"] for x in d["dims"]} == {"time": 4539, "freq": 61, "freq·vna": 41}
    head, _ = data(client, [{"type": "heat", "z": "vna.mag", "x": "freq·vna", "y": "time"}], path=MON2)
    assert head["plots"][0]["ok"] and (head["plots"][0]["nx"], head["plots"][0]["ny"]) == (41, 4539)


def test_a_monitor_still_recording_reads_as_many_samples_as_times():
    a = np.arange(12.0).reshape(4, 3)
    assert plot2d._samples(a, 4) is a and plot2d._samples(a, 3).shape == (3, 3)
    padded = plot2d._samples(a, 6)
    assert padded.shape == (6, 3) and np.isnan(padded[4:]).all() and (padded[:4] == a).all()


# ── readouts of any shape (step 1 of the "image" round): 2-D traces per point, label axes, axes without values ──

FREQ = np.linspace(4e9, 8e9, 6)
GATE = np.linspace(-1.0, 1.0, 4)


def write_run(root, rel, readouts, sweep=(1.0, 2.0, 3.0, 4.0, 5.0)):
    """A 1-axis sweep over ``x`` written by zarro into the root at ``rel``; ``readouts``: {name: add_readout kwargs
    with ``get(x)``}. Values depend on x and on the position in the readout, so planes can be checked."""
    import zarro  # noqa: F401  - TrailingDim comes from the callers
    from orchid import Bench, ExperimentRunner, Procedure, Sweep
    target = root / rel
    if target.exists():
        return rel
    state = {"x": 0.0}
    bench = Bench(data_root=root / "_written")
    bench.add_controller("x", get_func=lambda: state["x"], set_func=lambda v: state.__setitem__("x", v), unit="V")
    for name, kw in readouts.items():
        get = kw.pop("get")
        bench.add_readout(name, get_func=lambda g=get: g(state["x"]), **kw)
    ExperimentRunner(use_experiment_id=False).run(Procedure(name="p", bench=bench, sweeps=[Sweep("x", list(sweep))],
                                                            readouts=list(readouts)), plotter=None, save_plot=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(root / "_written" / "p", target)
    shutil.rmtree(root / "_written")
    return rel


def grid_value(x, shape):
    return x * 1000 + np.arange(int(np.prod(shape)), dtype=np.float64).reshape(shape)


def test_a_2d_trace_per_point_maps_any_two_of_its_axes_and_copies(client, root):
    # A fast readout giving gate × freq (4 × 6) at each of 5 sweep points: a map of gate × freq at one point, of
    # x × freq at one gate, its cut, Multi-line per gate; Copy Python gives the page's arrays.
    import zarro
    rel = write_run(root, "2026-12-10/fast/0001", {"fr": dict(
        kind="image", shape=(4, 6), unit="V", get=lambda x: grid_value(x, (4, 6)),
        trailing_dims=[zarro.TrailingDim("gate", unit="V", values=GATE), zarro.TrailingDim("freq", unit="Hz", values=FREQ)])})
    d = describe(client, rel)
    assert d["two_d"] and [(x["id"], x["n"], x["unit"]) for x in d["dims"]] == [("x", 5, "V"), ("gate", 4, "V"), ("freq", 6, "GHz")]
    assert [(q["id"], q["plot"], q["map"], q["dims"], q["why"]) for q in d["quantities"]] == [("fr", True, True, ["x", "gate", "freq"], None)]
    plots = [{"type": "heat", "z": "fr", "x": "freq", "y": "gate", "at": {"x": 3}},
             {"type": "heat", "z": "fr", "x": "freq", "y": "x", "at": {"gate": 1}},
             {"type": "line", "y": "fr", "x": "freq", "cut": True, "map": 0, "at": {"x": 3}},
             {"type": "multi", "y": "fr", "x": "freq", "per": "gate", "at": {"x": 0}}]
    head, arrays = data(client, plots, path=rel)
    m1, m2, cut, multi = head["plots"]
    assert all(e["ok"] for e in head["plots"])
    raw = np.stack([grid_value(x, (4, 6)) for x in (1.0, 2.0, 3.0, 4.0, 5.0)])
    assert np.allclose(plane(arrays, m1), raw[3]) and np.allclose(plane(arrays, m2), raw[:, 1, :])
    assert np.allclose(plane(arrays, multi), raw[0])
    text, s = run_copied(client, rel, plots, {"gate": 2, "freq": 4})
    close = lambda a, b: np.allclose(np.asarray(a, dtype="f4"), b, rtol=1e-5, atol=1e-3, equal_nan=True)
    assert close(s["z1"], plane(arrays, m1)) and close(s["z2"], plane(arrays, m2))
    assert close(s["y3"], plane(arrays, cut)[2, :]) and close(s["z4"], plane(arrays, multi))


def test_text_labels_are_components_on_both_pages(client, root):
    # An axis of text labels that isn't called `component` (I/Q, re/im) gives one quantity per label: on the 1D page
    # for a pair of numbers per point, in 2D for a re/im trace per point (shape (2, 6)). The run used to fail to open.
    import zarro
    iq = write_run(root, "2026-12-10/iq/0001", {"iq": dict(
        kind="trace", shape=(2,), get=lambda x: np.array([x, -x]),
        trailing_dims=[zarro.TrailingDim("quad", data_units=["V", "mV"], values=["I", "Q"])])})
    d = describe(client, iq)
    assert d["one_d"] and not d["two_d"]
    assert [(q["id"], q["unit"], q["plot"]) for q in d["quantities"]] == [("iq.I", "V", True), ("iq.Q", "mV", True)]
    r = client.post("/api/plot/data", json={"root": 0, "path": iq, "plots": [{"y": "iq.Q", "x": "x"}], "sel": 0})
    body = r.data
    n = struct.unpack("<I", body[:4])[0]
    head = json.loads(body[4:4 + n])
    flat = np.frombuffer(body[4 + n:], dtype="<f4")
    y = head["plots"][0]["y"]
    assert np.allclose(flat[head["arrays"][y]["offset"]:][:5], [-1, -2, -3, -4, -5])
    text = client.post("/api/plot/python", json={"root": 0, "path": iq, "plots": [{"y": "iq.Q", "x": "x"}]}).get_json()["text"]
    scope: dict = {}
    exec(compile(text, "<copied>", "exec"), scope)
    assert "np.take(run.values('iq'), 1, axis=-1)" in text and text.startswith("import numpy as np")

    reim = write_run(root, "2026-12-10/vna/0001", {"s21": dict(
        kind="image", shape=(2, 6), get=lambda x: np.stack([np.full(6, x), -np.arange(6.0)]),
        trailing_dims=[zarro.TrailingDim("part", data_units=["V", "V"], values=["re", "im"]),
                       zarro.TrailingDim("freq", unit="Hz", values=FREQ)])})
    d = describe(client, reim)
    assert d["two_d"] and [(q["id"], q["dims"]) for q in d["quantities"]] == [("s21.re", ["x", "freq"]), ("s21.im", ["x", "freq"])]
    plots = [{"type": "heat", "z": "s21.im", "x": "freq", "y": "x"}]
    head, arrays = data(client, plots, path=reim)
    assert np.allclose(plane(arrays, head["plots"][0]), np.tile(-np.arange(6.0), (5, 1)))
    text, s = run_copied(client, reim, plots, {})
    assert "np.take(run.values('s21'), 1, axis=-2)" in text and np.allclose(s["z1"], plane(arrays, head["plots"][0]))


def test_an_axis_stored_without_values_runs_over_the_point_index(client, root):
    # A trace axis declared without values (`freq`) and a trace declared with no axis at all (`dim0`).
    import zarro
    rel = write_run(root, "2026-12-10/bare/0001", {
        "tr": dict(kind="trace", shape=(6,), get=lambda x: x + np.arange(6.0), trailing_dims=[zarro.TrailingDim("freq", unit="Hz")]),
        "raw": dict(kind="trace", shape=(3,), get=lambda x: x * np.ones(3))})
    d = describe(client, rel)
    assert d["two_d"] and [(x["id"], x["n"], x["unit"], x["values"]) for x in d["dims"]][1:] == [
        ("freq", 6, None, [0, 1, 2, 3, 4, 5]), ("dim0", 3, None, [0, 1, 2])]
    assert [(q["id"], q["dims"]) for q in d["quantities"]] == [("tr", ["x", "freq"]), ("raw", ["x", "dim0"])]
    plots = [{"type": "heat", "z": "tr", "x": "freq", "y": "x"}, {"type": "heat", "z": "raw", "x": "dim0", "y": "x"}]
    head, arrays = data(client, plots, path=rel)
    assert all(e["ok"] for e in head["plots"]) and np.allclose(plane(arrays, head["plots"][1]), np.repeat(np.arange(1.0, 6.0), 3).reshape(5, 3))
    text, s = run_copied(client, rel, plots, {})
    assert "freq = np.arange(6)" in text and "stored without values" in text and np.allclose(s["z1"], plane(arrays, head["plots"][0]))


def test_a_readout_over_the_limit_is_listed_as_too_large(client, root, monkeypatch):
    # The page reads a readout whole; past MAX_VALUES it says so on both pages instead of "image · next round", and a
    # run with nothing else says why it can't plot anything.
    import zarro
    rel = write_run(root, "2026-12-10/fast/0002", {"fr": dict(
        kind="image", shape=(4, 6), unit="V", get=lambda x: grid_value(x, (4, 6)),
        trailing_dims=[zarro.TrailingDim("gate", values=GATE), zarro.TrailingDim("freq", unit="Hz", values=FREQ)])})
    monkeypatch.setattr(plot2d, "MAX_VALUES", 100)                     # the readout has 5 × 4 × 6 = 120
    d = describe(client, rel)
    assert not d["two_d"] and not d["one_d"]                            # nothing to plot: the reason, not empty plots
    assert [(q["id"], q["plot"], q["why"]) for q in d["quantities"]] == [("fr", False, "too large · 120 values")]
    assert d["note"] == "Nothing here can be plotted yet: fr (too large, 120 values)."
    monkeypatch.setattr(plot2d, "MAX_VALUES", 120)                     # at the limit: plotted
    assert describe(client, rel)["two_d"]


def test_the_sample_camera_opens_in_2d_as_frames_with_sweep_sliders(client, root):
    shutil.copytree(DATA / "2026-12-04/iceox/0003", root / "2026-12-04/iceox/0003", ignore=shutil.ignore_patterns(".orchid"),
                    dirs_exist_ok=True)
    d = describe(client, "2026-12-04/iceox/0003")
    assert d["two_d"] and d["note"] is None
    assert [(q["id"], q["plot"], q["map"], q["dims"]) for q in d["quantities"]] == [("camera", True, True, ["B", "Vgt", "y", "x"])]
    head, arrays = data(client, [{"type": "heat", "z": "camera", "x": "x", "y": "y", "at": {"B": 2, "Vgt": 20}}], path="2026-12-04/iceox/0003")
    frame = open_run(root / "2026-12-04/iceox/0003").values("camera")[2, 20]
    assert np.allclose(plane(arrays, head["plots"][0]), frame, equal_nan=True)


def test_the_raw_cache_is_bounded_by_memory(monkeypatch):
    monkeypatch.setattr(plot2d, "CACHE_BYTES", 3000)
    monkeypatch.setattr(plot2d, "_cache", plot2d.OrderedDict())
    for k in range(5):
        plot2d._cache[("run", "v", k)] = np.zeros(125)                    # 1000 bytes each
        plot2d._trim_cache()
    assert list(plot2d._cache) == [("run", "v", 2), ("run", "v", 3), ("run", "v", 4)]
    plot2d._cache[("run", "v", "big")] = np.zeros(1000)                 # one array over the budget stays alone
    plot2d._trim_cache()
    assert list(plot2d._cache) == [("run", "v", "big")]
