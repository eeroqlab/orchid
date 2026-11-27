"""A real run, fed through the runner's plotter interface into a LiveRun and streamed to a
viewer copy, must end up identical to the vault the runner saved.

``Recorder`` is the experiment-side glue (what the publisher will do): it turns the runner's
plotter calls into LiveRun writes, and sends updates to a viewer copy through the real codec.
"""

import numpy as np
import pytest
import yaml

from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, WriteMode,
)
from orchid.endpoint.protocol import decode, encode_message
from orchid.endpoint.state import AxisInfo, Cursor, LiveRun, ReadoutInfo, TrailingDim
from orchid.vault import open_run

FREQ = np.linspace(4e9, 8e9, 5)
MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]


def wire(message):
    """Through the real codec, as it would travel."""
    return decode(encode_message(message))


def live_run_from(proc) -> LiveRun:
    readouts = []
    for name in proc.readouts:
        rd = proc.bench.readouts[name]
        dims = tuple(
            TrailingDim(d["name"], d.get("unit"), d.get("units"), d.get("values"))
            for d in (rd.schema_trailing_dims() or [])
        )
        readouts.append(ReadoutInfo(name, rd.kind.value, tuple(rd.shape or ()), rd.unit, rd.contains, dims))
    if isinstance(proc, MonitorProcedure):
        return LiveRun(run_id="run", kind="monitor", name=proc.name, readouts=readouts)
    axes = []
    for dim, sweep in enumerate(proc.sweeps):
        if isinstance(sweep, MultiSweep):
            axes += [AxisInfo(c.name, dim, c.unit, v) for c, v in zip(sweep.controllers, sweep.all_values)]
        else:
            axes.append(AxisInfo(sweep.controller.name, dim, sweep.controller.unit, sweep.values))
    return LiveRun(run_id="run", kind="sweep", name=proc.name, axes=axes, readouts=readouts, snake=proc.snake)


class Recorder:
    """The plotter interface the runner calls; ``every`` = send an update every N calls (0: only at the end)."""

    def __init__(self, every=1):
        self.every, self.calls = every, 0
        self.run = self.viewer = None
        self.cursor = Cursor()

    def setup(self, proc):
        self.run = live_run_from(proc)
        self.viewer = LiveRun.from_started(wire(self.run.to_started_message()))

    def set_run_info(self, data_dir): ...
    def set_stop_callback(self, fn): ...

    def _tick(self):
        self.calls += 1
        if self.every and self.calls % self.every == 0:
            messages, self.cursor = self.run.updates_since(self.cursor, max_points=50)
            for message in messages:
                self.viewer.apply(wire(message))

    def update_point(self, index, data, sweep_values):
        self.run.set_point(index, data)
        self._tick()

    def update_sweep(self, outer_index, data, sweep_values):
        self.run.set_block(outer_index, data)
        self._tick()

    update_plane = update_sweep

    def update_monitor(self, sample_idx, data, timestamp):
        self.run.append(timestamp, data)
        self._tick()

    def notify_event(self, timestamp, param, value):
        self.run.add_event(timestamp, param, value)
        self._tick()

    def finalize(self, status="completed"):
        self.run.finish(status)
        messages, self.cursor = self.run.finish_messages(self.cursor)
        for message in messages:
            self.viewer.apply(wire(message))


def make_bench(root):
    state = dict.fromkeys("xyzg", 0.0)
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v), unit="V",
        )
    axis = [{"name": "freq", "unit": "Hz", "values": FREQ}]
    # never exactly zero, so a point that was written cannot be mistaken for one that was not
    bench.add_readout("s", kind="scalar", unit="A",
                      get_func=lambda: state["x"] * 100 + state["y"] + state["z"] * 0.25 + 1)
    bench.add_readout("tr", kind="trace", shape=(5,), unit="dB", trailing_dims=axis,
                      get_func=lambda: np.arange(5.0) + state["x"] * 10 + state["y"] + 1)
    bench.add_readout("img", kind="image", shape=(3, 5), unit="a.u.", contains=["f", "mag", "phase"],
                      trailing_dims=axis, get_func=lambda: np.full((3, 5), state["x"] + state["y"] + 1.0))
    return bench


def go(tmp_path, sweeps, every=1, runner=None, **options):
    bench = make_bench(tmp_path)
    proc = Procedure(name="p", bench=bench, sweeps=sweeps, readouts=["s", "tr", "img"], **options)
    recorder = Recorder(every)
    (runner or ExperimentRunner(use_experiment_id=False)).run(proc, plotter=recorder, save_plot=False)
    return recorder, open_run(tmp_path / "p")


def assert_matches_vault(recorder, vault):
    live, viewer = recorder.run, recorder.viewer
    for name in live.readouts:
        np.testing.assert_array_equal(live.data(name), vault.values(name), err_msg=f"live {name}")
        np.testing.assert_array_equal(viewer.data(name), vault.values(name), err_msg=f"viewer {name}")
    for name, axis in vault.axes.items():
        np.testing.assert_allclose(live.axes[name].values, axis.values, rtol=1e-6)
        assert live.axes[name].dim == axis.dim
    assert viewer.shape == live.shape == vault.shape
    assert viewer.state == "finished" and not viewer.out_of_sync
    assert viewer.done == live.done == live.total


@pytest.mark.parametrize("every", [1, 9, 0])
@pytest.mark.parametrize("snake", [False, True])
@pytest.mark.parametrize("mode", MODES)
def test_2d_scan(tmp_path, mode, snake, every):
    recorder, vault = go(tmp_path, [Sweep("x", [1.0, 2.0, 3.0]), Sweep("y", [10.0, 20.0, 30.0, 40.0])],
                         every=every, write_mode=mode, snake=snake)

    assert_matches_vault(recorder, vault)
    assert recorder.run.data("s")[1, 3] == 2 * 100 + 40 + 1  # the right value in the right place


@pytest.mark.parametrize("mode", MODES)
def test_3d_snake_scan(tmp_path, mode):
    sweeps = [Sweep("x", [1.0, 2.0]), Sweep("y", [10.0, 20.0, 30.0]), Sweep("z", [100.0, 200.0, 300.0, 400.0])]

    recorder, vault = go(tmp_path, sweeps, every=7, write_mode=mode, snake=True)

    assert_matches_vault(recorder, vault)


@pytest.mark.parametrize("mode", [WriteMode.POINTWISE, WriteMode.SWEEPWISE])
def test_variables_swept_together(tmp_path, mode):
    sweeps = [Sweep("x", [1.0, 2.0]), MultiSweep(["y", "z"], [[10.0, 20.0, 30.0], [1.0, 2.0, 3.0]])]

    recorder, vault = go(tmp_path, sweeps, write_mode=mode)

    assert_matches_vault(recorder, vault)
    assert recorder.viewer.axes["z"].dim == recorder.viewer.axes["y"].dim == 1


def test_hysteresis_sweep(tmp_path):
    recorder, vault = go(tmp_path, [Sweep("x", [1.0, 2.0]), Sweep("y", [10.0, 20.0, 30.0], reverse=True)])

    assert_matches_vault(recorder, vault)
    assert recorder.run.shape == (2, 6)


@pytest.mark.parametrize("mode", [WriteMode.POINTWISE, WriteMode.SWEEPWISE])
def test_a_run_stopped_half_way_keeps_its_partial_data(tmp_path, mode):
    runner = ExperimentRunner(use_experiment_id=False)
    stop_at = (1, 2) if mode == WriteMode.POINTWISE else (1, 3)

    def stop(index):
        if index == stop_at:
            runner.stop()

    recorder, vault = go(
        tmp_path, [Sweep("x", [1.0, 2.0, 3.0]), Sweep("y", [10.0, 20.0, 30.0, 40.0])],
        every=3, runner=runner, write_mode=mode, after_point=stop,
    )

    assert vault.status == "stopped"
    live, viewer = recorder.run, recorder.viewer
    assert 0 < live.done < live.total
    np.testing.assert_array_equal(viewer.written, live.written)
    for name in live.readouts:
        np.testing.assert_array_equal(viewer.data(name), live.data(name), err_msg=name)
        saved = vault.values(name)
        if mode == WriteMode.POINTWISE:
            np.testing.assert_array_equal(live.data(name), saved, err_msg=name)
        else:
            # The runner buffers a row before writing it, so Stop drops the row in progress from
            # the vault; the live view still has every point that was measured.
            kept = ~np.isnan(saved)
            np.testing.assert_array_equal(live.data(name)[kept], saved[kept], err_msg=name)
            assert np.count_nonzero(kept) < np.count_nonzero(~np.isnan(live.data(name)))


@pytest.mark.parametrize("every", [1, 4, 0])
def test_monitor_run_with_controller_changes(tmp_path, every):
    bench = make_bench(tmp_path)
    runner = ExperimentRunner(use_experiment_id=False)

    def change(sample_idx, data):
        if sample_idx % 3 == 1:
            bench["g"] = 0.1 * sample_idx

    proc = MonitorProcedure(name="p", bench=bench, readouts=["s", "tr"], interval=0.005, duration=0.12,
                            chunk_size=4, after_point=change)
    recorder = Recorder(every)
    runner.run_monitor(proc, plotter=recorder, save_plot=False)
    vault = open_run(tmp_path / "p")

    live, viewer = recorder.run, recorder.viewer
    assert live.done == vault.shape[0] > 8
    np.testing.assert_allclose(live.time, vault.time)
    np.testing.assert_allclose(viewer.time, vault.time)
    for name in live.readouts:
        np.testing.assert_array_equal(live.data(name), vault.values(name))
        np.testing.assert_array_equal(viewer.data(name), vault.values(name))
    saved_events = yaml.safe_load((tmp_path / "p" / "events.yaml").read_text())
    assert [e["param"] for e in live.events] == [e["param"] for e in saved_events] == ["g"] * len(saved_events)
    assert [e["value"] for e in viewer.events] == pytest.approx([e["value"] for e in saved_events])
    assert viewer.state == "finished" and not viewer.out_of_sync


def test_the_run_without_saving_still_streams(tmp_path):
    bench = make_bench(tmp_path)
    proc = Procedure(name="p", bench=bench, sweeps=[Sweep("x", [1.0, 2.0]), Sweep("y", [10.0, 20.0, 30.0])],
                     readouts=["s", "tr"], write_mode=WriteMode.NONE)
    recorder = Recorder(2)

    ExperimentRunner(use_experiment_id=False).run(proc, plotter=recorder, save_plot=False)

    assert recorder.run.done == 6 and recorder.viewer.done == 6
    np.testing.assert_array_equal(recorder.viewer.data("s"), recorder.run.data("s"))
    assert recorder.viewer.data("s")[1, 2] == 2 * 100 + 30 + 1
    assert not (tmp_path / "p").exists()
