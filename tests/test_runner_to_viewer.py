"""orchid's runner writes runs the Data Browser reads: the package orchid-databrowser, installed separately
(``pip install orchid[data]``; without it these tests are skipped). The run folder is described in its
docs/data-format.md, and its own tests write their runs without orchid.

Real runs of every kind go through the runner here, and the Data Browser's pages and its reader
(``orchid_databrowser.runs``) must read them, the reader exactly as ``orchid.vault`` does.
"""

from __future__ import annotations

import shutil

import numpy as np
import pytest
import yaml
import zarr
import zarro

from orchid import Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, vault

pytest.importorskip("orchid_databrowser", reason="orchid-databrowser is not installed (pip install orchid[data])")
from orchid_databrowser import create_app, runs  # noqa: E402
from orchid_databrowser.index import RootIndex  # noqa: E402
from orchid_databrowser.store import Store  # noqa: E402

GATE, FREQ = np.linspace(-1.0, 1.0, 4), np.linspace(4e9, 8e9, 6)
X = (1.0, 2.0, 3.0, 4.0, 5.0)
SHAPES = {   # one readout of every kind, against x
    "s": dict(kind="scalar", unit="nA", get=lambda x: x * 2),
    "fr": dict(kind="image", shape=(4, 6), unit="V", get=lambda x: x * 1000 + np.arange(24.0).reshape(4, 6),
               trailing_dims=[zarro.TrailingDim("gate", values=GATE), zarro.TrailingDim("freq", unit="Hz", values=FREQ)]),
    "iq": dict(kind="trace", shape=(2,), get=lambda x: np.array([x, -x]),
               trailing_dims=[zarro.TrailingDim("quad", data_units=["V", "mV"], values=["I", "Q"])]),
    "tr": dict(kind="trace", shape=(6,), get=lambda x: x + np.arange(6.0), trailing_dims=[zarro.TrailingDim("freq", unit="Hz")]),
    "raw": dict(kind="trace", shape=(3,), get=lambda x: x * np.ones(3)),
}
KINDS, SNAKE, PAIR = "2026-12-10/iceox/0001", "2026-12-10/iceox/0002", "2026-12-10/iceox/0003"
STOPPED, OLD_SNAKE = "2026-12-10/iceox/0004", "2026-12-10/iceox/0005"
VGT, MONITOR = "2026-12-04/bluefors/0001", "2026-12-04/bluefors/0009"
RUNS = [KINDS, SNAKE, PAIR, STOPPED, OLD_SNAKE, VGT, MONITOR]


def make_bench(tmp, fridge="iceox"):
    """Controllers x, y (V) and Vgt (V), RF (no unit); readouts are added by the caller."""
    state = {"x": 0.0, "y": 0.0, "Vgt": 0.0, "RF": False}
    bench = Bench(data_root=tmp, fridge=fridge)
    for name in state:
        bench.add_controller(name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v),
                             **({} if name == "RF" else {"unit": "V"}))
    return bench, state


def place(path, root, rel):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(path, root / rel)


def sweep(root, rel, sweeps, readouts=None, **kw):
    """A sweep by orchid's runner, moved to ``root / rel``; the default readout is ``s = x + 10 y`` (nA)."""
    bench, state = make_bench(root / "_written")
    if readouts is None:
        bench.add_readout("s", kind="scalar", unit="nA", get_func=lambda: state["x"] + 10 * state["y"] + state["Vgt"])
    for name, spec in (readouts or {}).items():
        spec = dict(spec)
        bench.add_readout(name, get_func=lambda g=spec.pop("get"): g(state["x"]), **spec)
    proc = Procedure(name="p", bench=bench, sweeps=sweeps, readouts=list(readouts or ["s"]), **kw)
    path = ExperimentRunner().run(proc, plotter=None, save_plot=False)
    place(path, root, rel)
    shutil.rmtree(root / "_written")


def monitor(root, rel):
    """A monitor of one scalar whose hook sets Vgt (V) every 6 samples and toggles RF every 9."""
    bench, state = make_bench(root / "_written", fridge="bluefors")
    bench.add_readout("current", kind="scalar", unit="nA", get_func=lambda: state["Vgt"] + 0.5)

    def step(i, data):
        if i and i % 6 == 0:
            bench["Vgt"] = 0.1 * (i // 6)
        if i and i % 9 == 0:
            bench["RF"] = not state["RF"]

    proc = MonitorProcedure(name="mon", bench=bench, readouts=["current"], interval=0.005, duration=0.25, chunk_size=8,
                            after_point=step)
    place(ExperimentRunner().run_monitor(proc, plotter=None, save_plot=False), root, rel)
    shutil.rmtree(root / "_written")


def make_old_snake(run):
    """As orchid stored snake scans before ``vault_layout: 2``: odd rows reversed, no scan in the manifest."""
    group = zarr.open_group(str(run / "vault.zarr"), mode="r+")
    data = group["s"][:]
    data[1::2] = data[1::2, ::-1]
    group["s"][:] = data
    group.attrs["zarro"] = {k: v for k, v in group.attrs["zarro"].items() if k != "scan"}
    procedure = yaml.safe_load((run / "procedure.yaml").read_text())
    del procedure["vault_layout"]
    (run / "procedure.yaml").write_text(yaml.safe_dump(procedure))


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = tmp_path_factory.mktemp("runner") / "data"

    def grid():                                                     # new ones each time: a Sweep stays with its first bench
        return [Sweep("x", [1.0, 2.0, 3.0]), Sweep("y", [0.0, 0.1, 0.2, 0.3])]

    def stop(i):
        if i == (1, 1):
            raise RuntimeError("instrument gone")

    sweep(root, KINDS, [Sweep("x", list(X))], SHAPES)
    sweep(root, SNAKE, grid(), snake=True)
    sweep(root, PAIR, [MultiSweep(["x", "y"], [[1.0, 2.0, 3.0], [0.0, 0.1, 0.2]])])
    sweep(root, OLD_SNAKE, grid(), snake=True)
    make_old_snake(root / OLD_SNAKE)
    sweep(root, VGT, [Sweep("Vgt", [0.0, 0.5, 1.0])])
    monitor(root, MONITOR)
    with pytest.raises(RuntimeError):
        sweep(root, STOPPED, grid(), after_point=stop)
    place(next(p.parent for p in (root / "_written").rglob("vault.zarr")), root, STOPPED)
    shutil.rmtree(root / "_written")
    return root


@pytest.fixture(scope="module")
def client(root, tmp_path_factory):
    return create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1).test_client()


def describe(client, path):
    r = client.get(f"/api/plot/run?root=0&path={path}")
    assert r.status_code == 200, r.data
    return r.get_json()


def test_browse_lists_them(root):
    cards = {r["path"]: r for r in RootIndex(root).snapshot()["runs"]}
    assert set(cards) == set(RUNS)
    assert {p: c["status"] for p, c in cards.items()} == {p: "error" if p == STOPPED else "completed" for p in RUNS}
    assert {p: c["kind"] for p, c in cards.items()} == {p: "monitor" if p == MONITOR else "sweep" for p in RUNS}
    assert cards[SNAKE]["grid"] == "x 3 × y 4 · snake" and cards[KINDS]["grid"] == "x 5"


def test_every_kind_of_readout_plots(client):
    d = describe(client, KINDS)
    assert d["two_d"] and [(x["id"], x["n"]) for x in d["dims"]][:1] == [("x", 5)]
    assert {q["id"]: (q["dims"], q["plot"]) for q in d["quantities"]} == {
        "s": (["x"], True), "fr": (["x", "gate", "freq"], True), "iq.I": (["x"], True), "iq.Q": (["x"], True),
        "tr": (["x", "freq·tr"], True), "raw": (["x", "dim0"], True)}


def test_the_monitor_opens_with_its_events(client):
    d = describe(client, MONITOR)
    assert d["one_d"] and d["along"] == "time" and [(q["id"], q["unit"]) for q in d["quantities"]] == [("current", "nA")]
    ev = d["events"]
    assert [p["name"] for p in ev["params"]] == ["Vgt", "RF"] and all(e["t"] >= 0 for e in ev["list"])
    assert (ev["params"][0]["unit"], ev["params"][0]["unit_from"]) == ("V", VGT)          # not in the run: from the sweep
    assert ev["params"][1]["kind"] == "bool"


@pytest.mark.parametrize("rel", RUNS)
def test_its_reader_reads_them_as_orchid_does(root, rel):
    mine, theirs = runs.open_run(root / rel), vault.open_run(root / rel)
    for key in ("kind", "shape", "name", "fridge", "status", "started", "finished", "duration", "control_units",
                "snake", "layout", "is_complete", "readouts"):
        assert getattr(mine, key) == getattr(theirs, key), key
    assert mine.plain is (rel != OLD_SNAKE) and list(mine.axes) == list(theirs.axes)
    for name in mine.readouts:
        assert np.array_equal(mine.written_mask(name), theirs.written_mask(name)), name
        assert np.array_equal(mine.values(name), theirs.values(name), equal_nan=True), name


def test_the_old_snake_run_reads_as_the_new_one(root):
    assert runs.open_run(root / OLD_SNAKE).layout == 1
    assert np.array_equal(runs.open_run(root / OLD_SNAKE).values("s"), runs.open_run(root / SNAKE).values("s"))
    assert runs.open_run(root / SNAKE).values("s")[1].tolist() == [2.0, 3.0, 4.0, 5.0]
