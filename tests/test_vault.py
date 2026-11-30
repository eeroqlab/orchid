"""Tests for the vault reader, using real runs written by the orchid runner."""

import numpy as np
import pytest

from orchid import TrailingDim
from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, WriteMode,
)
from orchid.vault import VaultError, open_run


def make_bench(root):
    state = dict.fromkeys("xyz", 0.0)
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name,
            get_func=lambda n=name: state[n],
            set_func=lambda v, n=name: state.__setitem__(n, v),
            unit="V",
        )
    # s is exactly 0.0 at (x=0, y=0): a written point that looks unwritten
    bench.add_readout("s", kind="scalar", get_func=lambda: state["x"] * 10 + state["y"], unit="A")
    # trace and image values are never all-zero, so the shard heuristic can see them
    bench.add_readout(
        "tr", kind="trace", get_func=lambda: np.arange(8.0) + 1 + state["x"],
        shape=(8,), unit="dB",
    )
    bench.add_readout(
        "img", kind="image", get_func=lambda: np.ones((3, 5)) * (1 + state["y"]),
        shape=(3, 5), trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])],
    )
    return bench


def run_sweep(tmp_path, sweeps=None, **kwargs):
    bench = make_bench(tmp_path)
    proc = Procedure(
        name="run",
        bench=bench,
        sweeps=sweeps or [Sweep("x", np.linspace(0, 1, 4)), Sweep("y", np.linspace(0, 1, 3))],
        readouts=["s", "tr", "img"],
        **kwargs,
    )
    ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
    return tmp_path / "run"


def test_completed_2d_sweep(tmp_path):
    run = open_run(run_sweep(tmp_path))

    assert run.kind == "sweep" and run.name == "run"
    assert run.status == "completed" and run.is_complete
    assert run.shape == (4, 3)
    assert list(run.axes) == ["x", "y"]
    assert [a.length for a in run.axes.values()] == [4, 3]
    np.testing.assert_allclose(run.axes["x"].values, np.linspace(0, 1, 4))
    assert {n: a.dim for n, a in run.axes.items()} == {"x": 0, "y": 1}
    assert run.control_units == {"x": "V", "y": "V"}

    assert run.readouts["s"].kind == "scalar" and run.readouts["s"].shape == ()
    assert run.readouts["tr"].kind == "trace" and run.readouts["tr"].shape == (8,)
    assert run.readouts["tr"].unit == "dB" and run.readouts["tr"].trailing_dims == ()
    assert run.readouts["img"].kind == "image" and run.readouts["img"].shape == (3, 5)
    assert run.readouts["img"].trailing_dims == ("component",)
    assert list(run.trailing_coords["img"]["component"]) == ["f", "mag", "phase"]

    s = run.values("s")
    assert s.shape == (4, 3) and not np.isnan(s).any()
    assert s[3, 2] == pytest.approx(10.0 + 1.0)
    assert run.values("tr").shape == (4, 3, 8)
    assert run.read("img", (1, 2)).shape == (3, 5)
    assert run.written_mask("tr").all()


def test_multisweep_axis_shares_one_dimension(tmp_path):
    sweeps = [
        Sweep("x", np.linspace(0, 1, 4)),
        MultiSweep(["y", "z"], [np.linspace(0, 1, 3), np.linspace(0, 2, 3)]),
    ]
    run = open_run(run_sweep(tmp_path, sweeps=sweeps))

    assert run.shape == (4, 3)
    assert {n: a.dim for n, a in run.axes.items()} == {"x": 0, "y": 1, "z": 1}
    assert run.axes["z"].values[-1] == pytest.approx(2.0)
    assert run.control_units["z"] == "V"


def test_run_still_in_progress(tmp_path):
    seen = {}

    def peek(index):
        if index == (2, 1):
            run = open_run(tmp_path / "run")
            seen["status"] = run.status
            seen["mask_s"] = run.written_mask("s")
            seen["s"] = run.values("s")
            seen["mask_tr"] = run.written_mask("tr")

    run_sweep(tmp_path, after_point=peek)

    written = np.zeros((4, 3), dtype=bool)
    written[:2, :] = True
    written[2, :2] = True
    assert seen["status"] is None
    np.testing.assert_array_equal(seen["mask_s"], written)
    np.testing.assert_array_equal(seen["mask_tr"], written)
    assert seen["mask_s"][0, 0] and seen["s"][0, 0] == 0.0  # a real zero before the frontier stays visible
    assert np.isnan(seen["s"][~written]).all() and not np.isnan(seen["s"][written]).any()


def test_failed_run_keeps_its_partial_data(tmp_path):
    def fail(index):
        if index == (2, 1):
            raise RuntimeError("instrument gone")

    with pytest.raises(RuntimeError):
        run_sweep(tmp_path, after_point=fail)
    run = open_run(tmp_path / "run")

    assert run.status == "error" and not run.is_complete
    assert run.written_mask("s").sum() == 8
    assert np.isnan(run.values("s")).sum() == 4
    assert np.isnan(run.values("tr")).any(axis=-1).sum() == 4


def test_unwritten_run_is_all_nan(tmp_path):
    seen = {}

    def peek(index):
        run = open_run(tmp_path / "run")
        seen["s"] = run.values("s")

    run_sweep(tmp_path, write_mode=WriteMode.ALL, before_experiment=lambda: peek(None))

    assert np.isnan(seen["s"]).all()


def test_monitor_run(tmp_path):
    bench = make_bench(tmp_path)
    proc = MonitorProcedure(
        name="mon", bench=bench, readouts=["s", "tr"], interval=0.01, duration=0.15, chunk_size=4
    )
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)
    run = open_run(tmp_path / "mon")

    n = run.shape[0]
    assert run.kind == "monitor" and run.status == "completed" and n > 4
    assert run.axes == {}
    assert run.time.shape == (n,) and (np.diff(run.time) > 0).all()
    assert run.readouts["s"].shape == () and run.readouts["tr"].shape == (8,)
    assert run.readouts["s"].unit == "A" and run.readouts["tr"].unit == "dB"
    assert run.values("s").shape == (n,) and run.values("tr").shape == (n, 8)
    assert run.written_mask("s").all()


def test_reads_structure_from_zarr_when_yaml_is_missing(tmp_path):
    path = run_sweep(tmp_path)
    (path / "procedure.yaml").unlink()
    (path / "metadata.yaml").unlink()
    run = open_run(path)

    assert run.name == "run" and run.shape == (4, 3)
    assert set(run.readouts) == {"s", "tr", "img"}
    assert run.status == "completed"


def test_directory_without_a_vault_is_rejected(tmp_path):
    with pytest.raises(VaultError):
        open_run(tmp_path)
