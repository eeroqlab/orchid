"""The publisher: the experiment side of the endpoint, plugged into the runner through the plotter
interface. A viewer is simulated in-process: it polls a subscription and applies the messages it
gets (through the real codec) to its own LiveRun, which must end up equal to the saved vault.
"""

import threading
import time

import numpy as np
import pytest

from orchid import TrailingDim
from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, MultiSweep, Procedure, Sweep, WriteMode,
)
from orchid.endpoint.protocol import decode, encode_message
from orchid.endpoint.publisher import Publisher
from orchid.endpoint.state import LiveRun, StateError
from orchid.runner import _plotters
from orchid.vault import open_run

FREQ = np.linspace(4e9, 8e9, 5)
MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]


class Viewer:
    """What a viewer does with the messages of one subscription."""

    def __init__(self, publisher):
        self.subscription = publisher.subscribe()
        self.run = None
        self.started = []
        self.types = []

    def poll(self):
        for message in self.subscription.poll():
            frame = decode(encode_message(message))
            self.types.append(frame.type)
            if frame.type == "run_started":
                self.run = LiveRun.from_started(frame)
                self.started.append(frame)
            else:
                self.run.apply(frame)


def make_bench(root, publisher=None, fail_after=None):
    state = dict.fromkeys("xyzg", 0.0)
    reads = {"n": 0}
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v), unit="V",
        )

    def scalar():
        reads["n"] += 1
        if fail_after is not None and reads["n"] > fail_after:
            raise RuntimeError("instrument gone")
        return state["x"] * 100 + state["y"] + state["z"] * 0.25 + 1

    axis = [TrailingDim("freq", unit="Hz", values=FREQ)]
    bench.add_readout("s", kind="scalar", unit="A", get_func=scalar)
    bench.add_readout("tr", kind="trace", shape=(5,), unit="dB", trailing_dims=axis,
                      get_func=lambda: np.arange(5.0) + state["x"] * 10 + state["y"] + 1)
    bench.add_readout("img", kind="image", shape=(3, 5), unit="a.u.",
                      trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])] + axis, get_func=lambda: np.full((3, 5), state["x"] + state["y"] + 1.0))
    bench._publisher = publisher
    return bench


GRID = [Sweep("x", [1.0, 2.0, 3.0]), Sweep("y", [10.0, 20.0, 30.0, 40.0])]


def scan(tmp_path, publisher, viewer=None, every=1, sweeps=None, runner=None, stop_after=None,
         fail_after=None, interrupt_after=None, **options):
    """Run a scan, polling the viewer every ``every`` points; returns (vault, the stop calls' results)."""
    bench = make_bench(tmp_path, publisher, fail_after)
    runner = runner or ExperimentRunner(use_experiment_id=False)
    count = {"n": 0}
    stops = []

    def hook(index):
        count["n"] += 1
        if viewer is not None and every and count["n"] % every == 0:
            viewer.poll()
        if stop_after is not None and count["n"] == stop_after:
            stops.append(publisher.request_stop())
        if interrupt_after is not None and count["n"] == interrupt_after:
            raise KeyboardInterrupt

    proc = Procedure(name="p", bench=bench, sweeps=sweeps or GRID, readouts=["s", "tr", "img"],
                     after_point=hook, **options)
    runner.run(proc, save_plot=False)
    if viewer is not None:
        viewer.poll()
    return open_run(tmp_path / "p"), stops


def assert_same(viewer_run, vault):
    for name in viewer_run.readouts:
        np.testing.assert_array_equal(viewer_run.data(name), vault.values(name), err_msg=name)
    for name, axis in vault.axes.items():
        np.testing.assert_allclose(viewer_run.axes[name].values, axis.values, rtol=1e-6)
    assert viewer_run.shape == vault.shape and not viewer_run.out_of_sync


class TestIdleAndStates:
    def test_a_new_publisher_has_no_run(self):
        publisher = Publisher()

        assert publisher.run is None and publisher.state == "idle"
        assert publisher.hello_info()["run_state"] == "idle"
        assert publisher.subscribe().poll() == []
        assert publisher.request_stop() is False

    def test_states_follow_the_run(self, tmp_path):
        publisher = Publisher()
        seen = []

        def hook(index):
            seen.append(publisher.state)

        bench = make_bench(tmp_path, publisher)
        proc = Procedure(name="p", bench=bench, sweeps=GRID[:1], readouts=["s"], after_point=hook)
        ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)

        assert set(seen) == {"running"} and publisher.state == "finished"
        assert publisher.hello_info()["run_state"] == "finished"
        assert publisher.request_stop() is False


class TestRunsReachTheViewer:
    @pytest.mark.parametrize("every", [1, 5, 0])
    @pytest.mark.parametrize("snake", [False, True])
    @pytest.mark.parametrize("mode", MODES)
    def test_a_scan_is_identical_to_the_vault(self, tmp_path, mode, snake, every):
        publisher = Publisher()
        viewer = Viewer(publisher)

        vault, _ = scan(tmp_path, publisher, viewer, every=every, write_mode=mode, snake=snake)

        assert_same(viewer.run, vault)
        assert viewer.run.status == "completed" == vault.status and viewer.run.state == "finished"
        assert viewer.types[0] == "run_started" and viewer.types[-1] == "run_finished"

    def test_3d_scan(self, tmp_path):
        sweeps = [Sweep("x", [1.0, 2.0]), Sweep("y", [10.0, 20.0, 30.0]), Sweep("z", [100.0, 200.0, 300.0, 400.0])]
        publisher = Publisher()
        viewer = Viewer(publisher)

        vault, _ = scan(tmp_path, publisher, viewer, every=7, sweeps=sweeps, write_mode=WriteMode.PLANEWISE, snake=True)

        assert_same(viewer.run, vault)

    def test_run_information_is_in_the_start_message(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        before = time.time()

        scan(tmp_path, publisher, viewer, sweeps=[Sweep("x", [1.0, 2.0, 3.0]),
                                                  MultiSweep(["y", "z"], [[1.0, 2.0], [3.0, 4.0]])],
             settle_time=0.0, readout_time=0.5, snake=True, tags=["fridge"])

        started = viewer.started[0].fields
        assert started["name"] == "p" and started["kind"] == "sweep" and started["tags"] == ["fridge"]
        assert started["data_dir"] == str(tmp_path / "p")
        assert started["write_mode"] == "pointwise" and started["snake"] is True
        assert started["controllers_in_use"] == ["x", "y", "z"]
        assert started["estimated_duration"] == pytest.approx(3.0)
        assert before <= started["started"] <= time.time()
        assert started["shape"] == [3, 2]

    def test_a_run_that_is_not_saved_has_no_data_folder(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)

        bench = make_bench(tmp_path, publisher)
        proc = Procedure(name="p", bench=bench, sweeps=GRID, readouts=["s"], write_mode=WriteMode.NONE)
        ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
        viewer.poll()

        assert viewer.started[0].fields["data_dir"] is None
        assert viewer.run.done == 12 and viewer.run.status == "completed"


class TestHowRunsEnd:
    @pytest.mark.parametrize("mode", MODES)
    def test_stop_from_the_viewer(self, tmp_path, mode):
        publisher = Publisher()
        viewer = Viewer(publisher)

        vault, stops = scan(tmp_path, publisher, viewer, every=2, write_mode=mode, stop_after=7)

        assert stops == [True]
        assert vault.status == "stopped" and viewer.run.status == "stopped"
        assert viewer.run.done == 7
        assert_same(viewer.run, vault)

    @pytest.mark.parametrize("mode", MODES)
    def test_an_error_is_reported_and_the_measured_points_kept(self, tmp_path, mode):
        publisher = Publisher()
        viewer = Viewer(publisher)

        with pytest.raises(RuntimeError, match="instrument gone"):
            scan(tmp_path, publisher, viewer, every=3, write_mode=mode, fail_after=7)
        viewer.poll()
        vault = open_run(tmp_path / "p")

        assert vault.status == "error" and viewer.run.status == "error"
        assert viewer.run.done == 7
        assert_same(viewer.run, vault)

    @pytest.mark.parametrize("mode", MODES)
    def test_ctrl_c_is_reported_as_interrupted(self, tmp_path, mode):
        publisher = Publisher()
        viewer = Viewer(publisher)

        vault, _ = scan(tmp_path, publisher, viewer, every=3, write_mode=mode, interrupt_after=5)

        assert vault.status == "interrupted" and viewer.run.status == "interrupted"
        assert viewer.run.done == 5
        assert_same(viewer.run, vault)

    def test_a_failure_before_the_first_point_still_ends_the_run(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        bench = make_bench(tmp_path, publisher)

        def boom():
            raise RuntimeError("magnet failed")

        proc = Procedure(name="p", bench=bench, sweeps=GRID, readouts=["s"], before_experiment=boom)
        with pytest.raises(RuntimeError, match="magnet failed"):
            ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
        viewer.poll()

        assert viewer.run.status == "error" and viewer.run.done == 0


class TestMonitorRuns:
    def test_samples_and_controller_changes(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        bench = make_bench(tmp_path, publisher)

        def hook(sample_idx, data):
            if sample_idx % 3 == 1:
                bench["g"] = 0.1 * sample_idx
            if sample_idx % 2 == 0:
                viewer.poll()

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s", "tr"], interval=0.005, duration=0.1,
                                chunk_size=4, after_point=hook)
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)
        viewer.poll()
        vault = open_run(tmp_path / "p")

        live = viewer.run
        assert live.kind == "monitor" and live.status == "completed" and live.done == vault.shape[0] > 8
        np.testing.assert_allclose(live.time, vault.time)
        for name in live.readouts:
            np.testing.assert_array_equal(live.data(name), vault.values(name))
        assert [e["param"] for e in live.events] == ["g"] * len(live.events) and live.events
        assert viewer.started[0].fields["estimated_duration"] == 0.1

    def test_events_carry_the_unit_of_their_controller(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        bench = make_bench(tmp_path, publisher)
        bench.add_controller("rf", get_func=lambda: 0, set_func=lambda v: None)          # a controller without a unit

        def hook(sample_idx, data):
            if sample_idx == 1:
                bench["g"] = 0.5
                bench["rf"] = True
            if sample_idx == 2:
                viewer.poll()

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s"], interval=0.005, duration=0.1, after_point=hook)
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)
        viewer.poll()
        events = {e["param"]: e for e in viewer.run.events}
        assert events["g"]["unit"] == "V" and events["g"]["value"] == 0.5
        assert events["rf"]["value"] is True and "unit" not in events["rf"]

    def test_a_failing_hook_is_reported_as_an_error(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        bench = make_bench(tmp_path, publisher)

        def hook(sample_idx, data):
            if sample_idx == 5:
                raise RuntimeError("hook failed")

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s"], interval=0.001, duration=5.0,
                                chunk_size=4, after_point=hook)
        with pytest.raises(RuntimeError, match="hook failed"):
            ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)
        viewer.poll()

        assert viewer.run.status == "error" and viewer.run.done == 6

    def test_stop_from_the_viewer_ends_the_monitor(self, tmp_path):
        publisher = Publisher()
        bench = make_bench(tmp_path, publisher)
        stops = []

        def hook(sample_idx, data):
            if sample_idx == 4:
                stops.append(publisher.request_stop())

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s"], interval=0.005, duration=30.0,
                                after_point=hook)
        started = time.time()
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)

        assert stops == [True] and time.time() - started < 5
        assert publisher.state == "finished" and publisher.run.done == 5


class TestLateAndSeveralViewers:
    def test_a_viewer_that_joins_mid_run_catches_up(self, tmp_path):
        publisher = Publisher()
        late = {}

        def join(index):
            if index == (1, 1):
                late["viewer"] = Viewer(publisher)
                late["viewer"].poll()
                late["points"] = late["viewer"].run.done

        bench = make_bench(tmp_path, publisher)
        proc = Procedure(name="p", bench=bench, sweeps=GRID, readouts=["s", "tr", "img"], after_point=join)
        ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
        late["viewer"].poll()
        vault = open_run(tmp_path / "p")

        assert late["points"] == 6
        assert_same(late["viewer"].run, vault)
        assert late["viewer"].types[:2] == ["run_started", "snapshot"]

    def test_a_viewer_that_joins_after_the_end_gets_everything_at_once(self, tmp_path):
        publisher = Publisher()
        vault, _ = scan(tmp_path, publisher)

        viewer = Viewer(publisher)
        viewer.poll()

        assert viewer.types == ["run_started", "snapshot", "run_finished"]
        assert viewer.run.status == "completed"
        assert_same(viewer.run, vault)
        assert viewer.subscription.poll() == []

    def test_viewers_are_independent(self, tmp_path):
        publisher = Publisher()
        fast, slow = Viewer(publisher), Viewer(publisher)

        vault, _ = scan(tmp_path, publisher, fast, every=1)
        slow.poll()

        assert_same(fast.run, vault)
        assert_same(slow.run, vault)

    def test_a_second_run_replaces_the_first_in_every_viewer(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        scan(tmp_path, publisher, viewer)
        first = viewer.run.run_id

        (tmp_path / "p2").mkdir()
        bench = make_bench(tmp_path / "p2", publisher)
        proc = Procedure(name="q", bench=bench, sweeps=GRID[:1], readouts=["s"])
        ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
        viewer.poll()

        assert len(viewer.started) == 2 and viewer.run.run_id != first
        assert viewer.run.name == "q" and viewer.run.status == "completed" and viewer.run.shape == (3,)

    def test_a_viewer_waiting_before_any_run_gets_the_first_one(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        viewer.poll()
        assert viewer.run is None

        scan(tmp_path, publisher, viewer)

        assert viewer.run.status == "completed" and viewer.types[0] == "run_started"


class TestWaiting:
    def test_wait_times_out_when_nothing_happens(self):
        subscription = Publisher().subscribe()

        started = time.time()
        assert subscription.wait(0.05) is False
        assert time.time() - started >= 0.04

    def test_wait_returns_as_soon_as_something_is_written(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        woke = {}

        def waiter():
            started = time.time()
            woke["result"] = viewer.subscription.wait(10.0)
            woke["after"] = time.time() - started

        thread = threading.Thread(target=waiter)
        thread.start()
        time.sleep(0.05)
        scan(tmp_path, publisher)
        thread.join(5)

        assert woke["result"] is True and woke["after"] < 5

    def test_a_viewer_thread_following_a_running_scan_ends_up_identical(self, tmp_path):
        publisher = Publisher()
        viewer = Viewer(publisher)
        errors = []
        done = threading.Event()

        def follow():
            try:
                while not done.is_set():
                    viewer.subscription.wait(0.01)
                    viewer.poll()
                viewer.poll()
            except Exception as exc:   # pragma: no cover - reported below
                errors.append(exc)

        thread = threading.Thread(target=follow)
        thread.start()
        sweeps = [Sweep("x", list(np.arange(1.0, 11.0))), Sweep("y", list(np.arange(10.0, 30.0)))]
        vault, _ = scan(tmp_path, publisher, sweeps=sweeps, settle_time=0.001, write_mode=WriteMode.SWEEPWISE)
        done.set()
        thread.join(10)

        assert errors == []
        assert_same(viewer.run, vault)


class TestAlongsideAUsersPlotter:
    class Recorder:
        def __init__(self, prepared=False):
            self._prepared = prepared
            self.calls = []

        def setup(self, proc):
            self.calls.append("setup")

        def set_run_info(self, data_dir):
            self.calls.append("set_run_info")

        def set_stop_callback(self, fn):
            self.calls.append("set_stop_callback")

        def update_point(self, index, data, sweep_values):
            self.calls.append("point")

        def update_sweep(self, outer_index, data, sweep_values):
            self.calls.append("sweep")

        update_plane = update_sweep

        def finalize(self):
            self.calls.append("finalize")

    def test_both_receive_the_run(self, tmp_path):
        publisher, plotter = Publisher(), self.Recorder()
        viewer = Viewer(publisher)
        bench = make_bench(tmp_path, publisher)
        proc = Procedure(name="p", bench=bench, sweeps=GRID, readouts=["s"])

        ExperimentRunner(use_experiment_id=False).run(proc, plotter=plotter, save_plot=False)
        viewer.poll()

        assert plotter.calls[0] == "setup" and plotter.calls.count("point") == 12 and plotter.calls[-1] == "finalize"
        assert viewer.run.status == "completed" and viewer.run.done == 12

    def test_a_prepared_plotter_is_not_set_up_again(self, tmp_path):
        publisher, plotter = Publisher(), self.Recorder(prepared=True)
        bench = make_bench(tmp_path, publisher)
        proc = Procedure(name="p", bench=bench, sweeps=GRID[:1], readouts=["s"])

        ExperimentRunner(use_experiment_id=False).run(proc, plotter=plotter, save_plot=False)

        assert "setup" not in plotter.calls and plotter._prepared is False
        assert publisher.run.status == "completed"

    def test_without_a_publisher_the_plotter_is_passed_through_untouched(self, tmp_path):
        plotter = self.Recorder()
        proc = Procedure(name="p", bench=make_bench(tmp_path), sweeps=GRID[:1], readouts=["s"])

        assert _plotters(plotter, proc) is plotter
        assert _plotters(None, proc) is None


class TestTheExperimentIsNeverHarmed:
    def test_a_failure_inside_the_publisher_is_reported_once_and_the_run_carries_on(self, tmp_path, monkeypatch):
        publisher = Publisher()

        def broken(self, index, data):
            raise StateError("simulated bug")

        monkeypatch.setattr(LiveRun, "set_point", broken)
        with pytest.warns(UserWarning, match="simulated bug") as record:
            vault, _ = scan(tmp_path, publisher)

        assert len([w for w in record if "simulated bug" in str(w.message)]) == 1
        assert vault.status == "completed" and np.all(vault.read("s") != 0)
        assert isinstance(publisher.error, StateError)

    def test_the_next_run_publishes_again(self, tmp_path, monkeypatch):
        publisher = Publisher()
        with monkeypatch.context() as patch:
            patch.setattr(LiveRun, "set_point", lambda self, index, data: (_ for _ in ()).throw(StateError("x")))
            with pytest.warns(UserWarning):
                scan(tmp_path, publisher)
        (tmp_path / "again").mkdir()
        viewer = Viewer(publisher)

        scan(tmp_path / "again", publisher, viewer)

        assert publisher.error is None and viewer.run.status == "completed" and viewer.run.done == 12

    def test_a_run_that_cannot_be_described_is_skipped_with_a_warning(self, tmp_path, monkeypatch):
        publisher = Publisher()
        monkeypatch.setattr("orchid.endpoint.publisher.live_run_from_procedure",
                            lambda proc: (_ for _ in ()).throw(StateError("cannot describe")))

        with pytest.warns(UserWarning, match="cannot describe"):
            vault, _ = scan(tmp_path, publisher)

        assert vault.status == "completed" and publisher.run is None


class TestWaitingForNews:
    def test_a_new_viewer_is_woken_at_once_if_a_run_is_already_there(self, tmp_path):
        publisher = Publisher()
        scan(tmp_path, publisher)

        subscription = publisher.subscribe()

        assert subscription.wait(0.0) is True
        subscription.poll()
        assert subscription.wait(0.02) is False
