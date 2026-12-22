"""A Sweep or MultiSweep names its controllers; each Procedure looks them up in its own bench. The same sweep objects
can be used again with another bench: the procedure used to write the first bench's controllers into them, and the
next run then moved the old bench's instruments without a word."""

import numpy as np
import pytest

from orchid import Bench, ExperimentRunner, MultiSweep, Procedure, Sweep
from orchid.vault import open_run


def make_bench(root):
    bench, state = Bench(data_root=root, fridge="iceox"), {"x": 0.0, "y": 0.0}
    for name in state:
        bench.add_controller(name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v), unit="V")
    bench.add_readout("s", kind="scalar", get_func=lambda: state["x"] + 10 * state["y"])
    return bench, state


@pytest.mark.parametrize("sweeps, expected", [
    ([Sweep("x", [1.0, 2.0]), Sweep("y", [0.1, 0.2])], [[2.0, 3.0], [3.0, 4.0]]),
    ([MultiSweep(["x", "y"], [[1.0, 2.0], [0.1, 0.2]])], [2.0, 4.0]),
], ids=["sweep", "multisweep"])
def test_reused_sweeps_drive_the_bench_they_are_run_on(tmp_path, sweeps, expected):
    first, first_state = make_bench(tmp_path / "first")
    second, _ = make_bench(tmp_path / "second")
    for bench in (first, second):
        proc = Procedure(name="p", bench=bench, sweeps=sweeps, readouts=["s"])
        first_state.update(x=-1.0, y=-1.0)
        path = ExperimentRunner().run(proc, plotter=None, save_plot=False)
        assert np.allclose(open_run(path).values("s"), expected)
    assert first_state == {"x": -1.0, "y": -1.0}                       # the second run left the first bench alone


def test_a_controller_added_again_under_its_name_is_the_one_used(tmp_path):
    bench, _ = make_bench(tmp_path)
    sweep = Sweep("x", [1.0, 2.0])
    Procedure(name="p", bench=bench, sweeps=[sweep], readouts=["s"])
    bench.add_controller("x", get_func=lambda: 0.0, set_func=lambda v: None, unit="mV")
    assert Procedure(name="p", bench=bench, sweeps=[sweep], readouts=["s"]).sweeps[0].controller is bench.controllers["x"]


def test_the_users_sweeps_are_left_as_they_were(tmp_path):
    bench, _ = make_bench(tmp_path)
    single, multi = Sweep("x", [1.0, 2.0], reverse=True), MultiSweep(["x", "y"], [[1.0, 2.0], [0.1, 0.2]], reverse=True)
    proc = Procedure(name="p", bench=bench, sweeps=[single, multi], readouts=["s"])
    assert single.controller == "x" and multi.controllers == ["x", "y"]
    assert [s.length for s in proc.sweeps] == [4, 4]                   # reversed once, not again in the copy


def test_a_controller_given_as_an_object_is_kept(tmp_path):
    bench, _ = make_bench(tmp_path)
    x = bench.controllers["x"]
    proc = Procedure(name="p", bench=bench, sweeps=[Sweep(x, [1.0]), MultiSweep([x, "y"], [[1.0], [2.0]])], readouts=["s"])
    assert proc.sweeps[0].controller is x and proc.sweeps[1].controllers == [x, bench.controllers["y"]]
