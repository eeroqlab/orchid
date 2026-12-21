"""The Plot page's server side (brief plot-1d): the run description, the binary plot data, processing per readout
(entangled) or per plot, the preview spec and its thumbnail, and Copy Python run as copied giving the page's
arrays."""

import json
import shutil
import struct
from pathlib import Path

import numpy as np
import pytest

from orchid.databrowser import create_app, plotdata, process as P, thumbs
from orchid.databrowser.store import Store
from orchid.databrowser.runs import open_run

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
pytestmark = pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")
LINE = "2026-12-03/iceox/0001"


@pytest.fixture
def root(tmp_path):
    for day in ("2026-12-03", "2026-12-04"):
        shutil.copytree(DATA / day, tmp_path / "data" / day, ignore=shutil.ignore_patterns(".orchid"))
    return tmp_path / "data"


@pytest.fixture
def client(root, tmp_path):
    return create_app([root], store=Store(tmp_path / "home"), workers=1).test_client()


def describe(client, path):
    r = client.get(f"/api/plot/run?root=0&path={path}")
    assert r.status_code == 200, r.data
    return r.get_json()


def data(client, plots, sel=0, path=LINE, v=None):
    r = client.post("/api/plot/data", json={"root": 0, "path": path, "plots": plots, "sel": sel, "v": v})
    assert r.status_code == 200, r.data
    if r.is_json:
        return r.get_json(), []
    body = r.data
    n = struct.unpack("<I", body[:4])[0]
    head = json.loads(body[4:4 + n])
    flat = np.frombuffer(body[4 + n:], dtype="<f4")
    return head, [flat[a["offset"]:a["offset"] + a["n"]] for a in head["arrays"]]


# ── the page and the run description ───────────────────────────────────

def test_the_page_and_plotly_are_served(client):
    page = client.get(f"/plot?root=0&run={LINE}").data
    assert b'src="/assets/js/plot/main.js"' in page and b'src="/vendor/plotly.min.js"' in page
    for asset in ("main", "model", "left", "center", "right"):
        assert client.get(f"/assets/js/plot/{asset}.js").status_code == 200
    js = client.get("/vendor/plotly.min.js")
    assert js.status_code == 200 and len(js.data) > 1_000_000


def test_a_line_run(client):
    d = describe(client, LINE)
    assert d["one_d"] and d["id"] == "0001" and d["day"] == "2026-12-03" and d["fridge"] == "iceox"
    assert d["controllers"] == [{"id": "Vgt", "name": "Vgt", "unit": "V", "n": 201}] and d["along"] == "Vgt"
    assert [(q["id"], q["unit"], q["color"], q["plot"]) for q in d["quantities"]] == [
        ("current", "nA", "#0072B2", True), ("phase", "deg", "#E69F00", True)]


def test_a_trace_is_a_2d_readout_over_any_number_of_axes(client):
    # plot-2d: a trace in a 1-axis sweep is a map (Vgt × freq), its components named `vna.mag` / `vna.phase`;
    # a trace in a 2+-axis sweep (the cube's spectrum: B × Vsd × Vgt × freq) too, with sliders for the rest.
    d = describe(client, "2026-12-04/iceox/0004")
    q = {x["id"]: x for x in d["quantities"]}
    assert d["two_d"] and d["one_d"] is False
    assert q["vna.mag"]["map"] and q["vna.phase"]["map"] and q["vna_min"]["plot"] and not q["vna_min"]["map"]
    s = {x["id"]: x for x in describe(client, "2026-12-04/iceox/0001")["quantities"]}["spectrum"]
    assert s["plot"] and s["map"] and s["why"] is None and s["dims"] == ["B", "Vsd", "Vgt", "freq"]


def scalar_monitor(root):
    """A monitor with scalar readouts only, written by zarro into the root as 2026-12-04/bluefors/0009."""
    from orchid import Bench, ExperimentRunner, MonitorProcedure
    state = {"n": 0}
    bench = Bench(data_root=root / "_written")

    def reading():
        state["n"] += 1
        return 1.0 + 0.01 * state["n"]

    bench.add_readout("temp", kind="scalar", unit="K", get_func=reading)
    proc = MonitorProcedure(name="mon", bench=bench, readouts=["temp"], interval=0.005, duration=0.1, chunk_size=4)
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, plotter=None, save_plot=False)
    shutil.move(root / "_written" / "mon", root / "2026-12-04" / "bluefors" / "0009")
    shutil.rmtree(root / "_written")
    return "2026-12-04/bluefors/0009"


def test_a_monitor_of_scalars_offers_time(client, root):
    path = scalar_monitor(root)
    d = describe(client, path)
    assert d["one_d"] and not d["two_d"] and d["along"] == "time" and d["controllers"][0]["id"] == "time"
    assert [(q["id"], q["plot"]) for q in d["quantities"]] == [("temp", True)]
    head, arrays = data(client, [{"y": "temp", "x": "time"}], path=path)
    t = arrays[head["plots"][0]["x"]]
    assert t[0] == 0 and np.all(np.diff(t) > 0) and head["plots"][0]["x_label"] == "time"


def test_a_monitor_with_a_trace_opens_in_2d_with_time_as_its_axis(client):
    # 2026-12-04/bluefors/0002: current and phase per sample, spectrum (61 freq) per sample. The spectrum used to be
    # greyed "trace · in 2D" on a page that never offered 2D for a monitor.
    d = describe(client, "2026-12-04/bluefors/0002")
    assert d["two_d"] and d["one_d"] is False and d["note"] is None
    assert [(x["id"], x["n"], x["unit"]) for x in d["dims"]] == [("time", 5252, "s"), ("freq", 61, "GHz")]
    assert [(q["id"], q["plot"], q["map"], q["dims"]) for q in d["quantities"]] == [
        ("current", True, False, ["time"]), ("phase", True, False, ["time"]), ("spectrum", True, True, ["time", "freq"])]


def test_a_three_axis_run_opens_in_the_2d_workspace(client):
    d = describe(client, "2026-12-04/iceox/0001")
    assert d["one_d"] is False and d["two_d"] and d["axes"] == 3 and d["note"] is None
    assert [(x["id"], x["n"], x["unit"]) for x in d["dims"]] == [("B", 5, "T"), ("Vsd", 21, "mV"), ("Vgt", 41, "V"), ("freq", 61, "GHz")]


# ── data ───────────────────────────────────────────────────────────────

def test_binary_data_and_unchanged(client, root):
    head, arrays = data(client, [{"y": "current", "x": "Vgt"}, {"y": "phase", "x": "Vgt"}])
    run = open_run(root / LINE)
    p1, p2 = head["plots"]
    assert p1["x"] == p2["x"]                                    # the same array is sent once
    assert np.allclose(arrays[p1["y"]], run.values("current").astype("f4"))
    assert np.allclose(arrays[p1["x"]], run.axes["Vgt"].values)
    assert (p1["y_label"], p1["y_unit"], p1["x_label"], p1["x_unit"]) == ("current", "nA", "Vgt", "V")
    assert p1["measure"]["at"] == pytest.approx(0.31) and "measure" not in p2
    assert head["status"] == "completed" and head["written"] == head["total"] == 201
    again, _ = data(client, [], v=head["version"])
    assert again == {"unchanged": True, "version": head["version"]}


def test_steps_belong_to_the_plot_and_never_touch_x(client, root):
    """A plot's steps apply to its y against its x; another plot of the same readout, or one with it on x, is raw."""
    steps = [{"op": "smooth", "on": True, "window": 5}, {"op": "derivative", "on": True}]
    head, arrays = data(client, [{"y": "current", "x": "Vgt", "steps": steps}, {"y": "current", "x": "Vgt"},
                                 {"y": "phase", "x": "current"}])
    p1, p2, p3 = head["plots"]
    assert (p1["y_label"], p1["y_unit"]) == ("dcurrent/dVgt", "nA/V") and p1["unit_changed"]
    assert p1["chip"] == ["smoothed", "d/dVgt"] and p2["chip"] == [] and p3["chip"] == []
    run = open_run(root / LINE)
    want = P.derivative(P.smooth(run.values("current"), 5), run.axes["Vgt"].values)
    assert np.allclose(arrays[p1["y"]], want, rtol=1e-5, equal_nan=True)
    assert np.allclose(arrays[p2["y"]], run.values("current"), rtol=1e-6)
    assert np.allclose(arrays[p3["x"]], run.values("current"), rtol=1e-6)
    assert np.allclose(arrays[p1["raw"]], run.values("current"), rtol=1e-6)


def test_steps_against_a_readout_x(client):
    plots = [{"y": "current", "x": "Vgt", "steps": [{"op": "smooth", "window": 5}]},
             {"y": "current", "x": "phase", "steps": [{"op": "derivative", "on": True}]}]
    head, arrays = data(client, plots, sel=1)
    p1, p2 = head["plots"]
    assert p1["chip"] == ["smoothed"] and p2["chip"] == ["d/dphase"]
    assert p1["deriv"] is False and p2["deriv"] is True               # points only, no faint line (polish-01 P10)
    assert (p2["y_label"], p2["y_unit"]) == ("dcurrent/dphase", "nA/deg")
    y = arrays[p2["y"]]
    assert 0 < np.isnan(y).sum() < y.size                         # gaps where phase barely moves
    lo, hi = p2["y_range"]
    assert lo < np.nanpercentile(y, 3) and hi > np.nanpercentile(y, 97)
    # on a derivative: zero crossing and max slope, no peak rows (polish-03 R5)
    assert "measure" not in p2 and set(p2["slope"]) == {"zero", "slope_at", "slope", "baseline", "near_dip"}
    assert p2["measure_raw"]["at"] is not None


def test_find_mode_and_measuring_off(client):
    """Peak / Dip per plot measures raw and processed the same way (R4); collapsed, nothing is measured (R3)."""
    head, _ = data(client, [{"y": "current", "x": "Vgt", "find": "dip", "steps": [{"op": "smooth", "window": 5}]}])
    p = head["plots"][0]
    assert p["measure"]["dip"] is True and p["measure_raw"]["dip"] is True
    r = client.post("/api/plot/data", json={"root": 0, "path": LINE, "plots": [{"y": "current", "x": "Vgt"}],
                                           "sel": 0, "measure": False})
    n = struct.unpack("<I", r.data[:4])[0]
    p = json.loads(r.data[4:4 + n])["plots"][0]
    assert p["ok"] and not {"measure", "measure_raw", "slope"} & set(p)


def test_a_bad_quantity_fails_only_its_plot(client):
    head, _ = data(client, [{"y": "nope", "x": "Vgt"}, {"y": "phase", "x": "Vgt"}])
    assert head["plots"][0]["ok"] is False and head["plots"][1]["ok"] is True


# ── preview, Copy Python ───────────────────────────────────────────────

def test_use_selected_plot_writes_the_spec_and_browse_draws_it(client, root):
    plot = {"y": "current", "x": "Vgt", "index": False, "steps": [{"op": "smooth", "on": True, "window": 5},
                                                                   {"op": "derivative", "on": True}, {"op": "normalize", "on": False}]}
    r = client.post("/api/plot/preview", json={"root": 0, "path": LINE, "plot": plot})
    assert r.status_code == 200 and r.get_json()["kept"] == "run folder"
    f = root / LINE / ".orchid" / "preview.json"
    assert f.stat().st_mode & 0o044 == 0o044                             # others opening the run can read it
    spec = json.loads(f.read_text())["spec"]
    assert spec["q"] == "current" and spec["along"] == "Vgt" and [s["op"] for s in spec["steps"]] == ["smooth", "derivative"]
    record = thumbs.compute(str(root / LINE))
    assert record["source"]["rule"] == "spec" and record["thumb"]["unit"] == "nA/V"
    against = {**plot, "x": "phase", "steps": [{"op": "derivative"}]}
    client.post("/api/plot/preview", json={"root": 0, "path": LINE, "plot": against})
    spec = json.loads((root / LINE / ".orchid" / "preview.json").read_text())["spec"]
    assert spec["along"] == "phase" and spec["steps"] == [{"op": "derivative"}]
    # y may be the sweep axis (Swap x and y, polish-01 P3): no readout, and Browse still draws it
    swapped = {"y": "Vgt", "x": "current", "index": False}
    r = client.post("/api/plot/preview", json={"root": 0, "path": LINE, "plot": swapped})
    assert r.status_code == 200 and r.get_json()["spec"]["readout"] is None
    assert thumbs.compute(str(root / LINE))["source"]["rule"] == "spec"


def test_copy_python_runs_as_copied_and_matches_the_page(client, root):
    steps = [{"op": "smooth", "on": True, "window": 7}, {"op": "background", "mode": "linear", "region": 15}]
    plots = [{"y": "current", "x": "Vgt", "steps": steps}, {"y": "current", "x": "phase", "steps": [{"op": "derivative"}]},
             {"y": "phase", "x": "current", "steps": steps}, {"y": "phase", "x": "Vgt", "index": True, "steps": steps}]
    text = client.post("/api/plot/python", json={"root": 0, "path": LINE, "plots": plots}).get_json()["text"]
    assert text.startswith("import numpy as np\nfrom zarro import open_vault\n")       # zarro reads this run as the page does
    scope: dict = {}
    exec(compile(text, "<copied>", "exec"), scope)
    head, arrays = data(client, plots)
    for k, p in enumerate(head["plots"], start=1):
        assert np.allclose(scope[f"x{k}"].astype("f4"), arrays[p["x"]], rtol=1e-6, equal_nan=True), f"x{k}"
        assert np.allclose(scope[f"y{k}"].astype("f4"), arrays[p["y"]], rtol=1e-6, equal_nan=True), f"y{k}"


def test_pack_layout():
    body = plotdata.pack({"a": 1}, [np.array([1.0, np.nan]), np.array([3.0])])
    n = struct.unpack("<I", body[:4])[0]
    assert n % 4 == 0
    head = json.loads(body[4:4 + n])
    flat = np.frombuffer(body[4 + n:], dtype="<f4")
    assert head["arrays"] == [{"offset": 0, "n": 2}, {"offset": 2, "n": 1}] and np.isnan(flat[1]) and flat[2] == 3


# ── the workspace saved with the run (polish-03 R6) ────────────────────

WS = {"version": 1, "plots": [{"type": "line", "y": "current", "x": "Vgt", "find": "dip"}], "stacks": {"current": [{"op": "smooth", "on": True, "window": 5}]},
      "layout": "single", "hover": True, "outline": False, "raw": True, "meas": False, "sel": 0}


def save(client, ws, path=LINE):
    r = client.post("/api/plot/workspace", json={"root": 0, "path": path, "workspace": ws})
    assert r.status_code == 200, r.data
    return r.get_json()


def test_the_workspace_is_saved_with_the_run_and_read_back(client, root):
    assert describe(client, LINE)["workspace"] is None
    assert save(client, WS) == {"saved": True, "why": None}
    f = root / LINE / ".orchid" / "workspace.json"
    assert json.loads(f.read_text()) == WS and f.stat().st_mode & 0o044 == 0o044   # others can read it
    assert describe(client, LINE)["workspace"] == WS
    assert [p.name for p in f.parent.iterdir() if p.name.startswith(".workspace-")] == []   # no temp file left
    before = data(client, [{"y": "current", "x": "Vgt"}])[0]["version"]
    save(client, {**WS, "sel": 0, "layout": "stack2"})
    assert data(client, [{"y": "current", "x": "Vgt"}])[0]["version"] == before           # not a data change


def test_a_bad_workspace_is_refused_and_a_broken_file_is_ignored(client, root):
    assert save(client, {"version": 4, "plots": []})["saved"] is False       # 1 (1D), 2 (plot-2d), 3 (steps per plot) only
    assert save(client, {"version": 1, "plots": "x"})["saved"] is False
    f = root / LINE / ".orchid" / "workspace.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text("{not json")
    assert describe(client, LINE)["workspace"] is None


def test_a_read_only_run_folder_is_not_an_error(client, root):
    folder = root / LINE / ".orchid"
    folder.mkdir(exist_ok=True)
    folder.chmod(0o555)
    try:
        got = save(client, WS)
        assert got["saved"] is False and got["why"]
    finally:
        folder.chmod(0o755)
