"""orchid's runner and the Data Browser agree on the run folder (docs/data-format.md).

The viewer's own tests write their runs without orchid (tests/databrowser_data.py: the demo runs, ``write_sweep``,
``write_monitor``). These tests run the real runner and check that the viewer reads what it writes the same way,
that those helpers write what the runner writes, and that the viewer's reader (``orchid.databrowser.runs``) reads
every run as ``orchid.vault`` does. When the viewer is a package of its own, this file stays with orchid.
"""

from __future__ import annotations

import shutil

import numpy as np
import pytest
import zarro

from databrowser_data import DATA, write_monitor, write_sweep
from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, vault
from orchid.databrowser import create_app
from orchid.databrowser import runs
from orchid.databrowser.index import RootIndex
from orchid.databrowser.store import Store

DEMO = sorted(p for p in DATA.glob("*/*/*") if (p / "vault.zarr" / "zarr.json").is_file())
SWEPT_VGT = "2026-12-04/bluefors/0001"            # a demo run that sweeps Vgt (V): where the events' unit comes from


def runner_sweep(root, rel, readouts, sweep=(1.0, 2.0, 3.0, 4.0, 5.0)):
    """A 1-axis sweep over ``x`` run by orchid's runner into ``root / rel``; ``readouts``: {name: add_readout kwargs
    with ``get(x)``}."""
    state = {"x": 0.0}
    bench = Bench(data_root=root / "_written")
    bench.add_controller("x", get_func=lambda: state["x"], set_func=lambda v: state.__setitem__("x", v), unit="V")
    for name, kw in readouts.items():
        kw = dict(kw)
        get = kw.pop("get")
        bench.add_readout(name, get_func=lambda g=get: g(state["x"]), **kw)
    ExperimentRunner(use_experiment_id=False).run(Procedure(name="p", bench=bench, sweeps=[Sweep("x", list(sweep))],
                                                            readouts=list(readouts)), plotter=None, save_plot=False)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(root / "_written" / "p", root / rel)
    shutil.rmtree(root / "_written")
    return rel


def runner_monitor(root, rel):
    """A monitor of one scalar whose hook sets Vgt (V) every 6 samples and toggles RF every 9, by orchid's runner."""
    bench = Bench(data_root=root / "_written")
    state = {"Vgt": 0.0, "RF": False, "n": 0}
    bench.add_controller("Vgt", get_func=lambda: state["Vgt"], set_func=lambda v: state.update(Vgt=v), unit="V")
    bench.add_controller("RF", get_func=lambda: state["RF"], set_func=lambda v: state.update(RF=v))

    def reading():
        state["n"] += 1
        return state["Vgt"] + 0.001 * state["n"]

    bench.add_readout("current", kind="scalar", unit="nA", get_func=reading)

    def step(i, data):
        if i and i % 6 == 0:
            bench["Vgt"] = 0.1 * (i // 6)
        if i and i % 9 == 0:
            bench["RF"] = not state["RF"]

    proc = MonitorProcedure(name="mon", bench=bench, readouts=["current"], interval=0.005, duration=0.25, chunk_size=8,
                            after_point=step)
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, plotter=None, save_plot=False)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.move(root / "_written" / "mon", root / rel)
    shutil.rmtree(root / "_written")
    return rel


GATE, FREQ = np.linspace(-1.0, 1.0, 4), np.linspace(4e9, 8e9, 6)
SHAPES = {   # the readouts of every kind the viewer's tests write with write_sweep
    "fr": dict(kind="image", shape=(4, 6), unit="V", get=lambda x: x * 1000 + np.arange(24.0).reshape(4, 6),
               trailing_dims=[zarro.TrailingDim("gate", values=GATE), zarro.TrailingDim("freq", unit="Hz", values=FREQ)]),
    "iq": dict(kind="trace", shape=(2,), get=lambda x: np.array([x, -x]),
               trailing_dims=[zarro.TrailingDim("quad", data_units=["V", "mV"], values=["I", "Q"])]),
    "tr": dict(kind="trace", shape=(6,), get=lambda x: x + np.arange(6.0), trailing_dims=[zarro.TrailingDim("freq", unit="Hz")]),
    "raw": dict(kind="trace", shape=(3,), get=lambda x: x * np.ones(3)),
}


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = tmp_path_factory.mktemp("runner") / "data"
    shutil.copytree(DATA / SWEPT_VGT, root / SWEPT_VGT)
    runner_sweep(root, "2026-12-10/runner/0001", SHAPES)
    sweep = (1.0, 2.0, 3.0, 4.0, 5.0)
    write_sweep(root / "2026-12-10/helper/0001", sweep,
                {n: {**{k: v for k, v in kw.items() if k != "get"}, "values": [kw["get"](x) for x in sweep]} for n, kw in SHAPES.items()})
    runner_monitor(root, "2026-12-04/bluefors/0009")
    n = np.arange(50)
    write_monitor(root / "2026-12-04/bluefors/0010", 0.005 * n, {"current": {"unit": "nA", "values": 0.1 * (n // 6)}},
                  events=[(0.03, "Vgt", 0.1), (0.045, "RF", True)])
    return root


@pytest.fixture(scope="module")
def client(root, tmp_path_factory):
    return create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1).test_client()


def describe(client, path):
    r = client.get(f"/api/plot/run?root=0&path={path}")
    assert r.status_code == 200, r.data
    return r.get_json()


def test_the_helper_writes_sweeps_as_the_runner_does(client, root):
    ran, wrote = describe(client, "2026-12-10/runner/0001"), describe(client, "2026-12-10/helper/0001")
    for key in ("one_d", "two_d", "dims", "quantities", "note"):
        assert ran[key] == wrote[key], key
    a, b = runs.open_run(root / "2026-12-10/runner/0001"), runs.open_run(root / "2026-12-10/helper/0001")
    assert a.readouts == b.readouts and {k: v.unit for k, v in a.axes.items()} == {k: v.unit for k, v in b.axes.items()}
    for name in SHAPES:
        assert np.allclose(a.values(name), b.values(name)), name
    card = {r["path"]: r for r in RootIndex(root).snapshot()["runs"]}
    for key in ("kind", "status", "grid", "readouts", "settings", "axes"):
        assert card["2026-12-10/runner/0001"][key] == card["2026-12-10/helper/0001"][key], key


def test_the_viewer_reads_the_runners_events(client):
    ev = describe(client, "2026-12-04/bluefors/0009")["events"]
    assert [p["name"] for p in ev["params"]] == ["Vgt", "RF"]
    assert (ev["params"][0]["unit"], ev["params"][0]["unit_from"]) == ("V", SWEPT_VGT)    # not in the run (E6)
    assert ev["params"][1]["kind"] == "bool" and all(e["t"] >= 0 for e in ev["list"])
    mine = describe(client, "2026-12-04/bluefors/0010")["events"]                        # written by write_monitor
    assert [(p["name"], p["kind"], p["unit"]) for p in mine["params"]] == [(p["name"], p["kind"], p["unit"]) for p in ev["params"]]


def test_the_runners_monitor_offers_time_as_the_helpers_does(client):
    ran, wrote = describe(client, "2026-12-04/bluefors/0009"), describe(client, "2026-12-04/bluefors/0010")
    for key in ("one_d", "two_d", "along", "controllers", "note"):
        assert (ran[key] if key != "controllers" else [c["id"] for c in ran[key]]) == \
               (wrote[key] if key != "controllers" else [c["id"] for c in wrote[key]]), key
    assert [(q["id"], q["plot"]) for q in ran["quantities"]] == [(q["id"], q["plot"]) for q in wrote["quantities"]]


@pytest.mark.parametrize("path", DEMO, ids=lambda p: "/".join(p.parts[-3:]))
def test_the_viewers_reader_reads_every_demo_run_as_orchid_does(path):
    mine, theirs = runs.open_run(path), vault.open_run(path)
    for key in ("kind", "shape", "name", "fridge", "status", "started", "finished", "duration", "control_units",
                "snake", "layout", "is_complete"):
        assert getattr(mine, key) == getattr(theirs, key), key
    assert list(mine.readouts) == list(theirs.readouts) and list(mine.axes) == list(theirs.axes)
    for name in mine.readouts:
        assert np.array_equal(mine.written_mask(name), theirs.written_mask(name))
        assert np.array_equal(mine.values(name), theirs.values(name), equal_nan=True)


def test_the_viewers_reader_reads_the_runners_runs_as_orchid_does(root):
    for rel in ("2026-12-10/runner/0001", "2026-12-04/bluefors/0009"):
        mine, theirs = runs.open_run(root / rel), vault.open_run(root / rel)
        assert (mine.kind, mine.shape, mine.status, mine.plain) == (theirs.kind, theirs.shape, theirs.status, True)
        for name in mine.readouts:
            assert np.array_equal(mine.values(name), theirs.values(name), equal_nan=True)
