"""A run that starts without bench.serve() prints one hint per process, and nothing when serving."""

import numpy as np
import pytest

from orchid import Bench, ExperimentRunner, Procedure, Sweep
from orchid import runner as runner_module


@pytest.fixture(autouse=True)
def fresh_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(runner_module, "_hint_shown", False)
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))


def run_once(bench, name):
    proc = Procedure(name=name, bench=bench, sweeps=[Sweep("x", [0.0, 1.0])], readouts=["s"])
    ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)


def make_bench(root):
    state = {"x": 0.0}
    bench = Bench(data_root=root)
    bench.add_controller("x", get_func=lambda: state["x"], set_func=lambda v: state.__setitem__("x", v))
    bench.add_readout("s", kind="scalar", get_func=lambda: state["x"] * 2.0)
    return bench


def test_the_first_run_without_serve_prints_the_hint_once(tmp_path, capsys):
    bench = make_bench(tmp_path)
    run_once(bench, "a")
    run_once(bench, "b")
    out = capsys.readouterr().out
    assert out.count("bench.serve()") == 1 and "orchid-viewer" in out


def test_no_hint_while_serving(tmp_path, capsys):
    bench = make_bench(tmp_path)
    bench.serve(port=0)
    try:
        run_once(bench, "a")
    finally:
        bench.stop_serving()
    assert "bench.serve()" not in capsys.readouterr().out


def test_the_hint_is_not_used_up_by_a_served_run(tmp_path, capsys):
    served = make_bench(tmp_path / "s")
    served.serve(port=0)
    try:
        run_once(served, "a")
    finally:
        served.stop_serving()
    run_once(make_bench(tmp_path / "plain"), "b")
    assert capsys.readouterr().out.count("bench.serve()") == 1
