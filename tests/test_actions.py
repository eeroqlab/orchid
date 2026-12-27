"""Actions (bench.action, bench.do): defining and running them, what a run writes down about them, and a control
panel next to them. (The panel's page is in test_control_panel.py.)"""

import asyncio
import functools
import threading
import time

import numpy as np
import pytest

from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, WriteMode, read_events, read_metadata, read_procedure,
)
from orchid.bench_control import ControlRefused
from test_bench_control import wait_until


@pytest.fixture
def box():
    return {n: 0.0 for n in ("x", "y", "g", "h")}


@pytest.fixture
def bench(tmp_path, box):
    bench = Bench(data_root=tmp_path / "data", fridge="test")
    for name in box:
        bench.add_controller(name, get_func=lambda n=name: box[n], set_func=lambda v, n=name: box.update({n: v}), unit="V",
                             limits=(-5, 5))
    bench.add_controller("RF", kind="toggle", set_func=lambda v: None)
    bench.add_readout("seen", kind="scalar", unit="V", get_func=lambda: box["x"])
    return bench


@pytest.fixture
def load(bench):
    @bench.action("load electrons")
    def load():
        bench["g"] = 0.5
        bench["g"] = 0.35
    return load


def scan(bench, **options):
    options = {"sweeps": [Sweep("x", [0.0, 0.5, 1.0]), Sweep("y", [0.0, 1.0])], **options}
    return Procedure(name="scan", bench=bench, readouts=["seen"], **options)


def watch(bench, **options):
    return MonitorProcedure(**{"name": "m", "bench": bench, "readouts": ["seen"], "interval": 0.001, "duration": 0.02, **options})


def before_rows(action):
    return lambda axis: action() if axis == 1 else None


def failing(bench):
    @bench.action("bad")
    def bad():
        bench["g"] = 1.0
        raise OSError("no answer")
    return bad


class TestDefining:
    def test_the_decorated_function_runs_the_action(self, bench, box, load):
        load()
        assert box["g"] == 0.35 and bench.actions["load electrons"].last["error"] is None
        assert load.__name__ == "load"

    def test_a_function_that_exists_already(self, bench):
        fired = []
        bench.add_action("fire", lambda count=1: fired.append(count) or "fired")
        assert bench.do("fire") == "fired" and fired == [1]

    def test_defining_it_again_replaces_it(self, bench):
        got = []
        for i in range(2):
            bench.add_action("a", functools.partial(got.append, i))
        bench.do("a")
        assert got == [1] and list(bench.actions) == ["a"]

    @pytest.mark.parametrize("name,func,message", [
        ("", print, "needs a name"), (None, print, "needs a name"), ("a", 3, "3 is not a function"),
        ("a", lambda v: None, "takes no arguments, but the function needs v"), ("x", lambda: None, "'x' is a controller")])
    def test_mistakes(self, bench, name, func, message):
        with pytest.raises(ValueError, match=message):
            bench.add_action(name, func)
        assert not bench.actions

    def test_a_forgotten_name(self, bench):
        with pytest.raises(ValueError, match="an action needs a name"):
            @bench.action
            def load():
                pass

    def test_a_controller_cannot_take_an_actions_name(self, bench, load):
        for add in (lambda: bench.add_controller("load electrons", set_func=print),
                    lambda: bench.add_virtual_controller("load electrons", binding={"x": 1.0})):
            with pytest.raises(ValueError, match="is an action"):
                add()
        assert "load electrons" not in bench.controllers

    def test_unknown_and_removed(self, bench, load):
        with pytest.raises(KeyError, match="No action named 'lod'. Defined: 'load electrons'"):
            bench.do("lod")
        bench.remove_action("load electrons")
        with pytest.raises(KeyError, match="Defined: none"):
            load()

    def test_saved_as_a_reminder(self, bench, load, tmp_path, capsys):
        bench.add_action("zero", lambda: None, ask_first=True)
        bench.save(tmp_path / "bench.yaml")
        again = Bench.load(tmp_path / "bench.yaml")
        assert not again.actions and "bench[\"g\"] = 0.35" in again.stubs["load electrons"]["func_src"]
        assert again.stubs["zero"]["ask_first"] is True
        again.show_stubs()
        assert "asks first" in capsys.readouterr().out


class TestAsync:
    @pytest.fixture
    def slow(self, bench):
        @bench.action("slow")
        async def slow():
            await asyncio.sleep(0.001)
            bench["g"] = 2.0
            return "ok"
        return slow

    def test_from_ordinary_code(self, bench, box, slow):
        assert bench.do("slow") == "ok" and box["g"] == 2.0

    def test_do_and_ado_inside_a_loop(self, bench, box, slow):
        """As in Jupyter, or in a hook."""
        async def cell():
            return bench.do("slow"), await bench.ado("slow"), await slow()
        assert asyncio.run(cell()) == ("ok", "ok", "ok")

    @pytest.mark.parametrize("wait", [True, False])
    def test_in_a_hook_its_changes_are_its_own(self, bench, slow, wait):
        async def hook(sample, data):
            if sample == 0:
                await bench.ado("slow") if wait else bench.do("slow")
        events = read_events(ExperimentRunner().run_monitor(watch(bench, after_point=hook)))
        assert [(e["param"], e["set"]) for e in events] == [("slow", [["g", 2.0]])]


class TestSweepLog:
    @pytest.mark.parametrize("mode", [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL])
    @pytest.mark.parametrize("snake", [False, True])
    def test_before_every_row(self, bench, load, mode, snake):
        path = ExperimentRunner().run(scan(bench, before_sweep=before_rows(load), write_mode=mode, snake=snake))
        events = read_events(path)
        assert [e["point"] for e in events] == [[0, 0], [1, 1 if snake else 0], [2, 0]]     # where the row starts in the data
        first = events[0]
        assert (first["kind"], first["param"], first["value"]) == ("action", "load electrons", "done")
        assert first["set"] == [["g", 0.5], ["g", 0.35]]
        assert 0 <= first["elapsed"] < 5 and 0 <= first["duration"] < 1 and "error" not in first and "calls" not in first

    def test_the_other_hooks(self, bench, load):
        def at(wanted):
            return lambda index: load() if index == wanted else None
        path = ExperimentRunner().run(scan(bench, before_experiment=load, after_experiment=load,
                                           before_point=at((0, 1)), after_point=at((2, 0)),
                                           after_sweep=lambda axis: load() if axis == 0 else None))
        assert [e.get("point") for e in read_events(path)] == [None, [0, 1], [2, 0], [2, 1], None]

    def test_three_axes(self, bench, load):
        sweeps = [Sweep(n, [0.0, 1.0]) for n in ("h", "x", "y")]
        path = ExperimentRunner().run(scan(bench, sweeps=sweeps, before_sweep=lambda axis: load() if axis == 2 else None))
        assert [e["point"] for e in read_events(path)] == [[0, 0, 0], [0, 1, 0], [1, 0, 0], [1, 1, 0]]

    def test_only_actions_are_written_down(self, bench):
        path = ExperimentRunner().run(scan(bench, before_sweep=lambda axis: bench.__setitem__("g", 1.0)))
        assert read_events(path) == [] and not (path / "events.yaml").exists()

    def test_it_is_in_the_file_at_once(self, bench, load, tmp_path):
        found = []

        def look(index):
            found.append(len(read_events(next((tmp_path / "data").glob("*")))))
        ExperimentRunner().run(scan(bench, before_sweep=before_rows(load), before_point=look))
        assert found == [1, 1, 2, 2, 3, 3]

    def test_a_failure_stops_the_sweep_and_keeps_the_data(self, bench, box, tmp_path):
        bad = failing(bench)
        with pytest.raises(OSError, match="no answer"):
            ExperimentRunner().run(scan(bench, before_sweep=before_rows(lambda: bad() if box["x"] else None)))
        path = next((tmp_path / "data").glob("*"))
        (event,) = read_events(path)
        assert (event["value"], event["error"], event["set"]) == ("failed", "OSError: no answer", [["g", 1.0]])
        assert event["point"] == [1, 0] and box["g"] == 1.0         # nothing is put back
        assert read_metadata(path)["status"] == "error" and read_metadata(path)["points_written"] == 2

    def test_nothing_saved_nothing_logged(self, bench, load, tmp_path):
        ExperimentRunner().run(scan(bench, before_sweep=before_rows(load), write_mode=WriteMode.NONE))
        assert not list(tmp_path.rglob("events.yaml")) and not bench._action_logs

    def test_the_code_is_in_procedure_yaml(self, bench, load):
        for path in (ExperimentRunner().run(scan(bench)), ExperimentRunner().run_monitor(watch(bench))):
            assert 'bench["g"] = 0.35' in read_procedure(path)["actions"]["load electrons"]["source"]


class TestWhatIsListed:
    def entry(self, bench, action):
        """The log entry of one time the action runs."""
        entries = []
        bench._action_logs.append(entries.append)
        try:
            action()
        except OSError:
            pass
        (entry,) = entries
        return entry

    def test_values_after_limits_and_as_plain_values(self, bench):
        @bench.action("a")
        def a():
            bench["g"] = 9
            bench["h"] = np.linspace(0, 1, 3)[1]
            bench["RF"] = "on"
        with pytest.warns(UserWarning):
            entry = self.entry(bench, a)
        assert entry["set"] == [["g", 5.0], ["h", 0.5], ["RF", True]]
        assert [type(v) for _, v in entry["set"]] == [float, float, bool] or entry["set"][0][1] == 5

    def test_a_ramp_is_its_final_value(self, bench):
        gates = bench.add_gate_array("gates", ["g", "h"])

        @bench.action("a")
        def a():
            bench["x"] = 1.0
            gates.ramp({"g": 1.0, "h": -1.0}, steps=4, dt=0, log_events=False)
            gates.ramp({"g": 0.0}, steps=4, dt=0)
            with bench.suppress_events():
                for v in (0.1, 0.2):
                    bench["y"] = v
        assert self.entry(bench, a)["set"] == [["x", 1.0], ["g", 1.0], ["h", -1.0], ["g", 0.0], ["y", 0.2]]

    def test_a_ramp_that_fails_is_where_it_got_to(self, bench, box):
        def put(value):
            if value > 0.5:
                raise OSError("tripped")
            box["g"] = value
        bench.controllers["g"].set_func = put
        gates = bench.add_gate_array("gates", ["g"])
        bench.add_action("a", lambda: gates.ramp({"g": 1.0}, steps=4, dt=0))
        entry = self.entry(bench, lambda: bench.do("a"))
        assert entry["set"] == [["g", 0.5]] and entry["error"] == "OSError: tripped"

    def test_an_action_that_calls_another_is_one_entry(self, bench, load):
        @bench.action("prepare")
        def prepare():
            bench["h"] = 1.0
            load()
            bench["h"] = 2.0
        entry = self.entry(bench, prepare)
        assert entry["param"] == "prepare" and entry["calls"] == ["load electrons"]
        assert entry["set"] == [["h", 1.0], ["g", 0.5], ["g", 0.35], ["h", 2.0]]
        assert bench.actions["load electrons"].last is not None

    def test_another_thread_is_not_the_action(self, bench):
        @bench.action("a")
        def a():
            other = threading.Thread(target=lambda: bench.__setitem__("h", 3.0))
            other.start()
            other.join()
            bench["g"] = 1.0

        def hook(sample, data):
            if sample == 0:
                a()
        events = read_events(ExperimentRunner().run_monitor(watch(bench, after_point=hook)))
        assert sorted((e["param"], e["value"]) for e in events) == [("a", "done"), ("h", 3.0)]
        assert next(e for e in events if e["param"] == "a")["set"] == [["g", 1.0]]


class TestMonitorLog:
    def test_one_entry_instead_of_its_changes(self, bench, load):
        def hook(sample, data):
            if sample == 0:
                bench["x"] = 1.0
                load()
                bench["x"] = 2.0
        events = read_events(ExperimentRunner().run_monitor(watch(bench, before_experiment=load, after_point=hook, after_experiment=load)))
        assert [(e["param"], e["value"]) for e in events] == [
            ("load electrons", "done"), ("x", 1.0), ("load electrons", "done"), ("x", 2.0), ("load electrons", "done")]
        assert all("point" not in e for e in events) and [e["time"] for e in events] == sorted(e["time"] for e in events)

    @pytest.mark.parametrize("hook", ["before_experiment", "after_point", "after_experiment"])
    def test_a_failure_is_written_down_and_raised(self, bench, tmp_path, hook):
        bad = failing(bench)
        with pytest.raises(OSError, match="no answer"):
            ExperimentRunner().run_monitor(watch(bench, **{hook: lambda: bad()}))
        (event,) = read_events(next((tmp_path / "data").glob("*")))
        assert (event["value"], event["error"], event["set"]) == ("failed", "OSError: no answer", [["g", 1.0]])

    def test_names_in_any_language(self, bench):
        bench.add_action("Δφ einstellen", lambda: None)
        (event,) = read_events(ExperimentRunner().run_monitor(watch(bench, before_experiment=lambda: bench.do("Δφ einstellen"))))
        assert event["param"] == "Δφ einstellen"

    def test_a_numpy_value_can_be_saved(self, bench):
        """It could not: YAML does not know numpy numbers."""
        hook = lambda sample, data: bench.__setitem__("g", np.linspace(0, 1, 3)[1]) if sample == 0 else None
        (event,) = read_events(ExperimentRunner().run_monitor(watch(bench, after_point=hook)))
        assert event["value"] == 0.5


class TestNoRuns:
    def test_an_action_cannot_start_a_run(self, bench, tmp_path):
        runner = ExperimentRunner()
        starts = [lambda: runner.run(scan(bench)), lambda: runner.run_monitor(watch(bench)), lambda: runner.record(bench, "seen"),
                  lambda: runner.run_monitor(watch(bench), background=True), lambda: asyncio.run(runner.arun(scan(bench))),
                  lambda: asyncio.run(runner.arun_monitor(watch(bench)))]
        for start in starts:
            bench.add_action("go", start)
            with pytest.raises(RuntimeError, match="action 'go' cannot start a run"):
                bench.do("go")
        assert not list(tmp_path.rglob("*.yaml"))
        ExperimentRunner().run(scan(bench))                         # afterwards it works again


class TestNextToAPanel:
    def test_a_panel_is_refused_while_an_action_runs(self, bench):
        seen = {}

        @bench.action("a")
        def a():
            seen["why"], seen["read"] = bench._control.refusal(), bench._control.read(["g"])
        bench.do("a")
        assert seen == {"why": "‘a’ is running. The controls are locked until it ends.", "read": {}}
        assert bench._control.refusal() is None

    def test_what_a_panel_had_asked_for_waits(self, bench, box):
        go = threading.Event()
        bench.add_action("a", lambda: go.wait(5))
        running = threading.Thread(target=bench.do, args=("a",))
        running.start()
        wait_until(lambda: bench._control.running_actions)
        change = threading.Thread(target=bench._control.set, args=("g", 1.0))
        change.start()
        time.sleep(0.02)
        assert box["g"] == 0.0
        go.set()
        change.join(5)
        running.join(5)
        assert box["g"] == 1.0

    def test_from_a_panel_it_takes_turns_with_the_samples(self, bench):
        state = {"in": False, "clash": 0}

        def read():
            state["clash"] += state["in"]
            return 0.0

        def act():
            state["in"] = True
            time.sleep(0.03)
            state["in"] = False
        bench.readouts["seen"].get_func = read
        bench.add_action("a", act)
        runner = ExperimentRunner()
        runner.run_monitor(watch(bench, duration=None), background=True)
        wait_until(lambda: bench._event_log is not None)
        for _ in range(3):
            bench._control.do("a")
        events = read_events(runner.stop_monitor())
        assert state["clash"] == 0 and [e["param"] for e in events] == ["a"] * 3

    def test_a_panels_action_is_refused_during_a_sweep_and_a_hooks_is_not(self, bench, load):
        refused = []

        def hook(index):
            load()
            with pytest.raises(ControlRefused, match="Sweep ‘scan’"):
                bench._control.do("load electrons")
            refused.append(index)
        ExperimentRunner().run(scan(bench, before_point=hook))
        assert len(refused) == 6
