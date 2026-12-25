"""Snake scans must store data, and show it live, aligned with the coordinate arrays.

The readouts ``rx``, ``ry`` and ``rz`` return the value that was actually set on
the controller, so every stored point can be checked against its coordinates.
"""

import numpy as np
import pytest
import yaml
import zarr

from orchid import (
    Bench, ExperimentRunner, MultiSweep, Procedure, Sweep, WriteMode,
)
from orchid.bench_publisher import BenchPublisher
from orchid.vault import open_run

MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]
X2, X3 = np.array([1.0, 2.0]), np.array([1.0, 2.0, 3.0])
Y3, Y4 = np.array([10.0, 20.0, 30.0]), np.array([10.0, 20.0, 30.0, 40.0])
Z4 = np.array([100.0, 200.0, 300.0, 400.0])


def make_bench(root):
    state = dict.fromkeys("xyz", 0.0)
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name,
            get_func=lambda n=name: state[n],
            set_func=lambda v, n=name: state.__setitem__(n, v),
        )
        bench.add_readout("r" + name, kind="scalar", get_func=lambda n=name: state[n])
    bench.add_readout("tr", kind="trace", get_func=lambda: np.full(3, state["y"]), shape=(3,))
    return bench


def run(tmp_path, sweeps, readouts=("rx", "ry", "rz", "tr"), publisher=None, snake=True, **kwargs):
    bench = make_bench(tmp_path)
    bench._publisher = publisher
    proc = Procedure(
        name="s", bench=bench, sweeps=sweeps,
        readouts=list(readouts), snake=snake, **kwargs,
    )
    ExperimentRunner(use_experiment_id=False).run(proc)
    return tmp_path / "s"


def vault(path):
    return zarr.open_group(str(path / "vault.zarr"), mode="r")


@pytest.mark.parametrize("mode", MODES)
def test_2d_snake_is_stored_aligned_with_coordinates(tmp_path, mode):
    path = run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], write_mode=mode)
    v = vault(path)

    np.testing.assert_array_equal(v["ry"][:], np.broadcast_to(Y4, (3, 4)))
    np.testing.assert_array_equal(v["rx"][:], np.broadcast_to(X3[:, None], (3, 4)))
    np.testing.assert_array_equal(v["tr"][:], np.broadcast_to(Y4[None, :, None], (3, 4, 3)))
    assert yaml.safe_load((path / "procedure.yaml").read_text())["vault_layout"] == 3


@pytest.mark.parametrize("mode", MODES)
def test_3d_snake_is_stored_aligned_with_coordinates(tmp_path, mode):
    path = run(tmp_path, [Sweep("x", X2), Sweep("y", Y3), Sweep("z", Z4)], write_mode=mode)
    v = vault(path)

    np.testing.assert_array_equal(v["rz"][:], np.broadcast_to(Z4, (2, 3, 4)))
    np.testing.assert_array_equal(v["ry"][:], np.broadcast_to(Y3[None, :, None], (2, 3, 4)))
    np.testing.assert_array_equal(v["rx"][:], np.broadcast_to(X2[:, None, None], (2, 3, 4)))


def test_without_snake_nothing_changes(tmp_path):
    path = run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], snake=False)

    np.testing.assert_array_equal(vault(path)["ry"][:], np.broadcast_to(Y4, (3, 4)))


def test_hooks_still_get_loop_counters(tmp_path):
    seen = []
    run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], after_point=seen.append)

    assert seen == list(np.ndindex(3, 4))


@pytest.mark.parametrize("mode", [*MODES, WriteMode.NONE])
def test_live_data_is_aligned_with_coordinates(tmp_path, mode):
    publisher = BenchPublisher()
    run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], publisher=publisher, write_mode=mode)

    np.testing.assert_array_equal(publisher.run.data("ry"), np.broadcast_to(Y4, (3, 4)))
    np.testing.assert_array_equal(publisher.run.data("rx"), np.broadcast_to(X3[:, None], (3, 4)))
    np.testing.assert_array_equal(publisher.run.data("tr"), np.broadcast_to(Y4[None, :, None], (3, 4, 3)))


def test_live_data_keeps_a_whole_hysteresis_sweep(tmp_path):
    publisher = BenchPublisher()
    run(tmp_path, [Sweep("x", X2), Sweep("y", Y4, reverse=True)], publisher=publisher, snake=False)

    there_and_back = np.concatenate([Y4, Y4[::-1]])
    np.testing.assert_array_equal(publisher.run.data("ry"), np.broadcast_to(there_and_back, (2, 8)))


# ── reader ────────────────────────────────────────────────────────────


def make_legacy(path, grid):
    """Rewrite a run the way older orchid stored snake scans, and drop the layout marker."""
    store = zarr.open_group(str(path / "vault.zarr"), mode="r+")
    for name in ("rx", "ry", "rz", "tr"):
        if name not in store:
            continue
        aligned = store[name][:]
        stored = np.empty_like(aligned)
        for idx in np.ndindex(*grid):
            pos = tuple(
                n - 1 - i if k > 0 and idx[k - 1] % 2 == 1 else i
                for k, (n, i) in enumerate(zip(grid, idx))
            )
            stored[idx] = aligned[pos]
        store[name][:] = stored
    procedure = yaml.safe_load((path / "procedure.yaml").read_text())
    procedure.pop("vault_layout")
    (path / "procedure.yaml").write_text(yaml.safe_dump(procedure))


def test_reader_aligns_snake_runs_written_by_older_versions(tmp_path):
    path = run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)])
    make_legacy(path, (3, 4))
    assert not np.array_equal(vault(path)["ry"][:], np.broadcast_to(Y4, (3, 4)))  # really legacy now

    reader = open_run(path)

    assert reader.layout == 1 and reader.snake
    np.testing.assert_array_equal(reader.values("ry"), np.broadcast_to(Y4, (3, 4)))
    np.testing.assert_array_equal(reader.values("tr"), np.broadcast_to(Y4[None, :, None], (3, 4, 3)))
    np.testing.assert_array_equal(reader.read("ry", (1, slice(None))), Y4)


def test_to_xarray_aligns_snake_runs_written_by_older_versions(tmp_path):
    """The Data Browser's Copy Python snippet loads a readout with open_run(...).to_xarray(...)."""
    path = run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)])
    make_legacy(path, (3, 4))

    da = open_run(path).to_xarray("ry")

    assert da.dims[:2] == ("x", "y")
    np.testing.assert_array_equal(da.values, np.broadcast_to(Y4, (3, 4)))
    np.testing.assert_array_equal(da["y"].values, Y4)


def test_reader_aligns_3d_snake_runs_written_by_older_versions(tmp_path):
    path = run(tmp_path, [Sweep("x", X2), Sweep("y", Y3), Sweep("z", Z4)])
    make_legacy(path, (2, 3, 4))

    reader = open_run(path)

    np.testing.assert_array_equal(reader.values("rz"), np.broadcast_to(Z4, (2, 3, 4)))
    np.testing.assert_array_equal(reader.values("ry"), np.broadcast_to(Y3[None, :, None], (2, 3, 4)))


def test_reader_does_not_realign_current_runs(tmp_path):
    reader = open_run(run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)]))

    assert reader.layout == 3
    np.testing.assert_array_equal(reader.values("ry"), np.broadcast_to(Y4, (3, 4)))


def test_mask_follows_the_snake_path_mid_run(tmp_path):
    seen = {}

    def peek(index):
        if index == (1, 1):  # second point of the reversed row: columns 3 and 2 are written
            reader = open_run(tmp_path / "s")
            seen["mask"] = reader.written_mask("ry")
            seen["values"] = reader.values("ry")

    run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], after_point=peek)

    expected = np.zeros((3, 4), dtype=bool)
    expected[0, :] = True
    expected[1, 2:] = True
    np.testing.assert_array_equal(seen["mask"], expected)
    np.testing.assert_array_equal(seen["values"][1, 2:], Y4[2:])
    assert np.isnan(seen["values"][~expected]).all()


def with_zero_fill(store, name):
    """Recreate an array with fill value 0.0, as zarro wrote float readouts before it switched to NaN."""
    old = store[name]
    data, attrs = old[:], dict(old.attrs)
    chunks, shards, dims = old.chunks, old.shards, old.metadata.dimension_names
    del store[name]
    new = store.create_array(name, shape=data.shape, dtype=data.dtype, chunks=chunks, shards=shards,
                             fill_value=0.0, attributes=attrs, dimension_names=dims)
    new[:] = data
    return new


def test_mask_follows_the_snake_path_mid_run_for_older_runs(tmp_path):
    path = run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)])
    make_legacy(path, (3, 4))
    store = zarr.open_group(str(path / "vault.zarr"), mode="r+")
    ry = with_zero_fill(store, "ry")
    ry[1, 2:] = 0.0  # as if the run had stopped after two points of row 1 (zarr drops chunks equal to the fill)
    ry[2, :] = 0.0
    (path / "metadata.yaml").write_text("status: error\n")  # overrides the status in the zarr attributes

    reader = open_run(path)

    expected = np.zeros((3, 4), dtype=bool)
    expected[0, :] = True
    expected[1, 2:] = True
    np.testing.assert_array_equal(reader.written_mask("ry"), expected)


# ── a sweep that comes back by itself (reverse=True) is not turned around ─────

THERE_AND_BACK = np.concatenate([Y3, Y3[::-1]])


def run_there_and_back(root, sweeps=None, snake=True, **kwargs):
    """A run whose readout ``n`` counts the points in the order they are measured. Returns its folder, the visited
    (x, y) and the live run."""
    state, visited, publisher = {"x": 0.0, "y": 0.0, "z": 0.0}, [], BenchPublisher()
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v))

    def count():
        visited.append(tuple(state.values()))
        return float(len(visited))

    bench.add_readout("n", kind="scalar", get_func=count)
    bench._publisher = publisher
    sweeps = sweeps or [Sweep("x", X3), Sweep("y", Y3, reverse=True)]
    proc = Procedure(name="s", bench=bench, sweeps=sweeps, readouts=["n"], snake=snake, **kwargs)
    ExperimentRunner(use_experiment_id=False).run(proc)
    return root / "s", visited, publisher.run


def as_layout_2(path):
    """Rewrite a 2D run the way vault_layout 2 stored it: odd rows turned around although they come back."""
    store = zarr.open_group(str(path / "vault.zarr"), mode="r+")
    data = store["n"][:]
    data[1::2] = data[1::2, ::-1]
    store["n"][:] = data
    store.attrs["zarro"] = {**store.attrs["zarro"], "scan": "snake"}
    procedure = yaml.safe_load((path / "procedure.yaml").read_text())
    (path / "procedure.yaml").write_text(yaml.safe_dump({**procedure, "vault_layout": 2}))


@pytest.mark.parametrize("mode", MODES)
def test_there_and_back_rows_all_go_there_first(tmp_path, mode):
    path, visited, live = run_there_and_back(tmp_path, write_mode=mode)

    in_order = np.arange(1.0, 19.0).reshape(3, 6)                                  # as without snake
    np.testing.assert_array_equal(vault(path)["n"][:], in_order)
    np.testing.assert_array_equal(live.data("n"), in_order)
    np.testing.assert_array_equal(open_run(path).values("n"), in_order)
    assert [y for _, y, _ in visited] == [*THERE_AND_BACK] * 3                     # the instrument moves as before


def test_a_scan_with_only_such_rows_is_recorded_as_raster(tmp_path):
    reader = open_run(run_there_and_back(tmp_path)[0])
    assert reader.snake and reader.scan == "raster"
    np.testing.assert_array_equal(reader.scan_order(), np.arange(18).reshape(3, 6))


@pytest.mark.parametrize("sweep", [
    MultiSweep(["y", "z"], [Y3, Y3 * 2], reverse=True), Sweep("y", [10.0, 20.0, 30.0, 20.0, 10.0]),      # made by hand, one turning point
])
def test_other_ways_to_go_there_and_back(tmp_path, sweep):
    path, _, _ = run_there_and_back(tmp_path, [Sweep("x", X2), sweep])
    np.testing.assert_array_equal(vault(path)["n"][:], np.arange(1.0, 2 * sweep.length + 1).reshape(2, -1))


def test_controllers_that_do_not_all_come_back_are_turned_around(tmp_path):
    path, _, _ = run_there_and_back(tmp_path, [Sweep("x", X2), MultiSweep(["y", "z"], [[1.0, 2.0, 1.0], [1.0, 2.0, 3.0]])])
    np.testing.assert_array_equal(vault(path)["n"][:], [[1, 2, 3], [6, 5, 4]])


def test_in_3d_only_the_axes_that_do_not_come_back_are_turned_around(tmp_path):
    path, visited, _ = run_there_and_back(tmp_path, [Sweep("x", X2), Sweep("y", Y3), Sweep("z", X2, reverse=True)])
    stored = vault(path)["n"][:]
    in_order = np.arange(1.0, 25.0).reshape(2, 3, 4)
    np.testing.assert_array_equal(stored[0], in_order[0])
    np.testing.assert_array_equal(stored[1], in_order[1][::-1])                    # y backwards, z still there first
    assert [v[1] for v in visited[::4]] == [10, 20, 30, 30, 20, 10]
    np.testing.assert_array_equal(open_run(path)._scan_order(open_run(path)._turned), stored - 1)


def test_the_reader_puts_layout_2_runs_right(tmp_path):
    path, _, _ = run_there_and_back(tmp_path)
    in_order = vault(path)["n"][:]
    as_layout_2(path)
    assert not np.array_equal(vault(path)["n"][:], in_order)

    reader = open_run(path)
    np.testing.assert_array_equal(reader.values("n"), in_order)
    np.testing.assert_array_equal(reader.to_xarray("n").values, in_order)
    np.testing.assert_array_equal(reader.read("n", (1, slice(None))), in_order[1])


def test_layout_1_runs_were_already_there_first(tmp_path):
    """They stored the visiting order, which is the right one for rows that come back."""
    path, _, _ = run_there_and_back(tmp_path)
    in_order = vault(path)["n"][:]
    procedure = yaml.safe_load((path / "procedure.yaml").read_text())
    procedure.pop("vault_layout")
    (path / "procedure.yaml").write_text(yaml.safe_dump(procedure))
    np.testing.assert_array_equal(open_run(path).values("n"), in_order)


@pytest.mark.parametrize("old", [False, True])
def test_the_mask_of_a_stopped_there_and_back_run(tmp_path, old):
    path, _, _ = run_there_and_back(tmp_path)
    store = zarr.open_group(str(path / "vault.zarr"), mode="r+")
    data = store["n"][:]
    data[1, 2:], data[2] = np.nan, np.nan                                            # stopped after two points of row 1
    store["n"][:] = data
    if old:
        as_layout_2(path)
    (path / "metadata.yaml").write_text("status: stopped\n")

    expected = np.zeros((3, 6), dtype=bool)
    expected[0], expected[1, :2] = True, True
    np.testing.assert_array_equal(open_run(path).written_mask("n"), expected)


@pytest.mark.parametrize("sweep, start, end", [
    (Sweep("y", Y3), 10, 30), (Sweep("y", Y3[::-1]), 30, 10), (Sweep("y", Y3, reverse=True), 10, 30),
    (Sweep("y", [0.0, 2.0, 0.0]), 0, 2), (Sweep("y", [5.0]), 5, 5),
])
def test_procedure_yaml_records_where_a_sweep_starts_and_where_it_turns(tmp_path, sweep, start, end):
    described = Procedure(name="s", bench=make_bench(tmp_path), sweeps=[sweep], readouts=["ry"]).to_dict()["sweeps"][0]
    assert (described["min"], described["max"]) == (start, end)
    both = MultiSweep(["x", "y"], [sweep.values, sweep.values * 2])
    controllers = Procedure(name="s", bench=make_bench(tmp_path), sweeps=[both], readouts=["ry"]).to_dict()["sweeps"][0]["controllers"]
    assert [(c["min"], c["max"]) for c in controllers] == [(start, end), (2 * start, 2 * end)]
