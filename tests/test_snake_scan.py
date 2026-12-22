"""Snake scans must store data, and show it live, aligned with the coordinate arrays.

The readouts ``rx``, ``ry`` and ``rz`` return the value that was actually set on
the controller, so every stored point can be checked against its coordinates.
"""

import numpy as np
import pytest
import yaml
import zarr

from orchid import (
    Bench, ExperimentRunner, PlotSpec, PlotterBase, Procedure, Sweep, WriteMode,
)
from orchid.vault import open_run

MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]
X2, X3 = np.array([1.0, 2.0]), np.array([1.0, 2.0, 3.0])
Y3, Y4 = np.array([10.0, 20.0, 30.0]), np.array([10.0, 20.0, 30.0, 40.0])
Z4 = np.array([100.0, 200.0, 300.0, 400.0])


class QuietPlotter(PlotterBase):
    """Builds figures and takes updates like DashPlotter, without a server."""

    def _start_server(self):
        pass

    def stop(self, _silent=False):
        pass

    @property
    def is_running(self):
        return True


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


def run(tmp_path, sweeps, readouts=("rx", "ry", "rz", "tr"), plotter=None, snake=True, **kwargs):
    proc = Procedure(
        name="s", bench=make_bench(tmp_path), sweeps=sweeps,
        readouts=list(readouts), snake=snake, **kwargs,
    )
    ExperimentRunner(use_experiment_id=False).run(proc, plotter=plotter, save_plot=False)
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
    assert yaml.safe_load((path / "procedure.yaml").read_text())["vault_layout"] == 2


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


@pytest.mark.parametrize(
    "mode, every",
    [
        (WriteMode.POINTWISE, "point"),
        (WriteMode.SWEEPWISE, "sweep"),
        (WriteMode.SWEEPWISE, "point"),
        (WriteMode.PLANEWISE, "sweep"),
        (WriteMode.ALL, "point"),
    ],
)
def test_live_heatmap_is_aligned_with_coordinates(tmp_path, mode, every):
    plotter = QuietPlotter([PlotSpec(x="y", y="x", z="ry", update_every=every)])
    run(tmp_path, [Sweep("x", X3), Sweep("y", Y4)], readouts=["ry"], plotter=plotter, write_mode=mode)

    z = np.array(plotter._sweep_data[0][0]["z"])
    np.testing.assert_array_equal(z, np.broadcast_to(Y4, (3, 4)))


def test_live_line_restarts_on_each_snake_row(tmp_path):
    plotter = QuietPlotter([PlotSpec(x="y", y="ry")])
    run(tmp_path, [Sweep("x", X2), Sweep("y", Y4)], readouts=["ry"], plotter=plotter)

    state = plotter._sweep_data[0][0]
    assert state["_n"] == 4
    np.testing.assert_array_equal(state["x"][:4], Y4[::-1])  # the last row runs backwards


def test_live_line_keeps_a_whole_hysteresis_sweep(tmp_path):
    plotter = QuietPlotter([PlotSpec(x="y", y="ry")])
    run(
        tmp_path, [Sweep("x", X2), Sweep("y", Y4, reverse=True)],
        readouts=["ry"], plotter=plotter, snake=False,
    )

    state = plotter._sweep_data[0][0]
    assert state["_n"] == 8
    np.testing.assert_array_equal(state["x"][:8], np.concatenate([Y4, Y4[::-1]]))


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

    assert reader.layout == 2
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
