"""A run that ends early (Stop, an error, Ctrl+C) must save everything it measured.

Before, only ``WriteMode.POINTWISE`` did: the other write modes buffer a row, a plane or the whole
run and dropped the buffer when the run did not reach its end.
"""

import numpy as np
import pytest
import yaml
import zarr

from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, TrailingDim, WriteMode,
)
from orchid.vault import open_run

MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]
X, Y, Z = [1.0, 2.0, 3.0], [10.0, 20.0, 30.0, 40.0], [100.0, 200.0, 300.0, 400.0]


def make_bench(root, fail_after=None):
    """Readouts that are never exactly zero, and one that can fail after a number of reads."""
    state = dict.fromkeys("xyz", 0.0)
    reads = {"n": 0}
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v),
        )

    def scalar():
        reads["n"] += 1
        if fail_after is not None and reads["n"] > fail_after:
            raise RuntimeError("instrument gone")
        return state["x"] * 100 + state["y"] + state["z"] * 0.25 + 1

    bench.add_readout("s", kind="scalar", get_func=scalar)
    bench.add_readout("tr", kind="trace", shape=(5,),
                      get_func=lambda: np.arange(5.0) + state["x"] * 10 + state["y"] + 1)
    bench.add_readout("img", kind="image", shape=(3, 5), trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])],
                      get_func=lambda: np.full((3, 5), state["x"] + state["y"] + 1.0))
    return bench


def position(index, shape, snake):
    """Where the runner stores the point visited at these loop counters."""
    return tuple(
        n - 1 - i if snake and k > 0 and index[k - 1] % 2 == 1 else i
        for k, (i, n) in enumerate(zip(index, shape))
    )


def run_until(tmp_path, mode, *, snake=False, grid=(X, Y), after=7, how="stop", fail_after=None):
    """Run a scan that ends after ``after`` points; returns the loop-counter indices measured."""
    bench = make_bench(tmp_path, fail_after)
    runner = ExperimentRunner(use_experiment_id=False)
    visited = []

    def hook(index):
        visited.append(tuple(index))
        if len(visited) == after:
            if how == "stop":
                runner.stop()
            elif how == "interrupt":
                raise KeyboardInterrupt

    proc = Procedure(
        name="p", bench=bench, sweeps=[Sweep(n, v) for n, v in zip("xyz", grid)],
        readouts=["s", "tr", "img"], write_mode=mode, snake=snake, after_point=hook,
    )
    runner.run(proc, save_plot=False)
    return visited


def check_saved(tmp_path, visited, grid, snake):
    """Every measured point is in the vault, at its coordinate position, and nothing else is."""
    shape = tuple(len(v) for v in grid)
    vault = zarr.open_group(str(tmp_path / "p" / "vault.zarr"), mode="r")
    measured = np.zeros(shape, dtype=bool)
    coords = [np.asarray(v) for v in grid]
    for index in visited:
        pos = position(index, shape, snake)
        measured[pos] = True
        x, y = coords[0][pos[0]], coords[1][pos[1]]
        z = coords[2][pos[2]] if len(coords) > 2 else 0.0
        assert vault["s"][pos] == pytest.approx(x * 100 + y + z * 0.25 + 1), pos
        np.testing.assert_allclose(vault["tr"][pos], np.arange(5.0) + x * 10 + y + 1)
        np.testing.assert_allclose(vault["img"][pos], np.full((3, 5), x + y + 1.0))
    for name in ("s", "tr", "img"):
        rest = vault[name][:][~measured]
        assert np.all((rest == 0) | np.isnan(rest)), f"{name}: unmeasured points hold stray values"
    assert np.count_nonzero(np.isfinite(vault["s"][:]) & (vault["s"][:] != 0)) == measured.sum()


@pytest.mark.parametrize("snake", [False, True])
@pytest.mark.parametrize("mode", MODES)
def test_stop_keeps_every_measured_point(tmp_path, mode, snake):
    visited = run_until(tmp_path, mode, snake=snake, after=7, how="stop")

    assert len(visited) == 7
    check_saved(tmp_path, visited, (X, Y), snake)
    assert open_run(tmp_path / "p").status == "stopped"


@pytest.mark.parametrize("mode", MODES)
def test_stop_in_a_3d_scan_keeps_the_partial_plane(tmp_path, mode):
    visited = run_until(tmp_path, mode, snake=True, grid=(X[:2], Y[:3], Z), after=15, how="stop")

    assert len(visited) == 15
    check_saved(tmp_path, visited, (X[:2], Y[:3], Z), snake=True)


@pytest.mark.parametrize("mode", MODES)
def test_an_error_keeps_what_was_measured_before_it(tmp_path, mode):
    with pytest.raises(RuntimeError, match="instrument gone"):
        run_until(tmp_path, mode, snake=True, after=99, how="none", fail_after=7)

    vault = open_run(tmp_path / "p")
    assert vault.status == "error"
    measured = [(i, j) for i in range(3) for j in range(4)][:7]   # the loop counters that were measured
    check_saved(tmp_path, measured, (X, Y), snake=True)


@pytest.mark.parametrize("mode", MODES)
def test_ctrl_c_keeps_what_was_measured(tmp_path, mode):
    visited = run_until(tmp_path, mode, after=5, how="interrupt")

    assert len(visited) == 5
    check_saved(tmp_path, visited, (X, Y), snake=False)
    assert open_run(tmp_path / "p").status == "interrupted"


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_reaches_its_end_is_unchanged(tmp_path, mode):
    visited = run_until(tmp_path, mode, after=999, how="none")

    assert len(visited) == 12
    vault = zarr.open_group(str(tmp_path / "p" / "vault.zarr"), mode="r")
    assert not np.isnan(vault["s"][:]).any() and (vault["s"][:] != 0).all()
    assert open_run(tmp_path / "p").status == "completed"


def test_nothing_is_written_for_a_buffer_with_no_measured_point(tmp_path):
    """A row whose very first read failed was never measured: nothing is written there, so it reads as the fill value
    (NaN for float readouts), the same as a row the run never reached."""
    with pytest.raises(RuntimeError, match="instrument gone"):
        run_until(tmp_path, WriteMode.SWEEPWISE, after=99, how="none", fail_after=4)   # 4 points per row

    vault = zarr.open_group(str(tmp_path / "p" / "vault.zarr"), mode="r")
    assert (vault["s"][0] != 0).all() and not np.isnan(vault["s"][0]).any()   # row 0 is complete
    rows = zarr.open_array(str(tmp_path / "p" / "vault.zarr" / "s"), mode="r")
    assert rows.chunks == (1, 4) and rows.nchunks_initialized == 1                     # one chunk per row: only row 0's
    assert np.isnan(rows.fill_value)
    assert np.isnan(vault["s"][1]).all() and np.isnan(vault["s"][2]).all()            # rows 1 and 2 untouched


def test_a_monitor_run_saves_its_samples_when_a_hook_fails(tmp_path):
    bench = make_bench(tmp_path)
    seen = []

    def hook(sample_idx, data):
        seen.append(sample_idx)
        if sample_idx == 5:
            raise RuntimeError("hook failed")

    proc = MonitorProcedure(name="p", bench=bench, readouts=["s", "tr"], interval=0.001, duration=5.0,
                            chunk_size=4, after_point=hook)

    with pytest.raises(RuntimeError, match="hook failed"):
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)

    vault = open_run(tmp_path / "p")
    assert vault.shape == (6,) and vault.status == "error"
    assert np.all(vault.read("s") != 0)
    assert yaml.safe_load((tmp_path / "p" / "metadata.yaml").read_text())["status"] == "error"


def run_monitor_with(tmp_path, **options):
    bench = make_bench(tmp_path)
    runner = ExperimentRunner(use_experiment_id=False)
    seen = {"n": 0}
    stop_at = options.pop("stop_at", None)

    def after_point(index, data):
        seen["n"] += 1
        if stop_at is not None and seen["n"] == stop_at:
            runner.stop_monitor()

    proc = MonitorProcedure(name="p", bench=bench, readouts=["s"], interval=0.001, chunk_size=4,
                            after_point=after_point, **options)
    runner.run_monitor(proc, save_plot=False)
    return open_run(tmp_path / "p")


def test_a_monitor_that_is_stopped_ends_as_stopped_and_keeps_its_samples(tmp_path):
    vault = run_monitor_with(tmp_path, duration=30.0, stop_at=6)
    assert vault.status == "stopped" and vault.shape == (6,)
    assert np.all(vault.read("s") != 0)


def test_a_monitor_that_reaches_its_duration_is_completed(tmp_path):
    vault = run_monitor_with(tmp_path, duration=0.05)
    assert vault.status == "completed" and vault.shape[0] > 1


def test_a_monitor_that_meets_its_stop_condition_is_completed(tmp_path):
    seen = {"n": 0}

    def condition(data):
        seen["n"] += 1
        return seen["n"] >= 4

    vault = run_monitor_with(tmp_path, duration=30.0, stop_condition=condition)
    assert vault.status == "completed" and vault.shape == (4,)
