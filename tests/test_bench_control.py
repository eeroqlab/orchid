"""A control panel's way to the instruments (orchid.bench_control): locked during sweeps, taking turns with a monitor's
samples, and steps that start from where the controller really is."""

import asyncio
import math
import threading
import time

import numpy as np
import pytest

from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep
from orchid.bench_control import ControlRefused


class Instrument:
    """Holds values and notices when two threads talk to it at the same time."""

    def __init__(self, delay=0.001, **values):
        self.values, self.delay = dict(values), delay
        self.log, self.talking, self.clashes, self._lock = [], 0, 0, threading.Lock()

    def _talk(self, action):
        with self._lock:
            self.talking += 1
            self.clashes += self.talking > 1
        time.sleep(self.delay)
        try:
            return action()
        finally:
            with self._lock:
                self.talking -= 1

    def get(self, name):
        return self._talk(lambda: self.values[name])

    def set(self, name, value):
        self.log.append((name, value))
        self._talk(lambda: self.values.__setitem__(name, value))


def make_bench(tmp_path, inst, limits=(-2.0, 2.0), **delay):
    bench = Bench(data_root=tmp_path)
    for name in inst.values:
        bench.add_controller(name, get_func=lambda n=name: inst.get(n), set_func=lambda v, n=name: inst.set(n, v),
                             unit="V", limits=limits)
    bench.add_readout("cur", kind="scalar", unit="nA", get_func=lambda: inst.get("Vgt"))
    return bench


@pytest.fixture
def inst():
    return Instrument(Vgt=0.0, Vbg=0.0)


@pytest.fixture
def bench(tmp_path, inst):
    return make_bench(tmp_path, inst)


def wait_until(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)


class TestWhereAControllerIs:
    def test_every_way_of_setting_is_remembered(self, bench):
        ctrl = bench.controllers["Vgt"]
        assert ctrl.last_set is None
        bench["Vgt"] = 0.5
        assert ctrl.last_set == 0.5
        asyncio.run(ctrl.aset(0.7))
        assert ctrl.last_set == 0.7
        with pytest.warns(UserWarning, match="clamped"):
            bench["Vgt"] = 5.0
        assert ctrl.last_set == 2.0                                      # what it got, not what was asked for

    def test_a_failed_change_is_not_remembered(self, tmp_path):
        bench = Bench(data_root=tmp_path)
        bench.add_controller("V", set_func=lambda v: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            bench["V"] = 1.0
        assert bench.controllers["V"].last_set is None

    def test_a_virtual_controller_knows_its_initial_and_set_values(self, bench):
        bench.add_virtual_controller("P", binding={"Vgt": 0.5})
        bench.add_virtual_controller("Q", binding={"Vgt": 0.5}, initial=0.25)
        assert bench.controllers["P"].last_set is None and bench.controllers["Q"].last_set == 0.25
        bench["P"] = 1.0
        assert bench.controllers["P"].last_set == 1.0 and bench.controllers["Vgt"].last_set == 0.5

    def test_a_step_starts_from_the_value_a_notebook_set(self, bench, inst):
        control = bench._control
        control.read(["Vgt"])                                            # the panel saw 0 V
        bench["Vgt"] = 1.0
        assert control.step("Vgt", 0.01) == 1.01
        assert inst.log == [("Vgt", 1.0), ("Vgt", 1.01)]

    def test_a_step_starts_from_a_value_changed_on_the_instrument(self, bench, inst):
        control = bench._control
        control.set("Vgt", 0.5)
        control.read(["Vgt"])
        inst.values["Vgt"] = 1.0                                         # someone turned the knob
        assert control.step("Vgt", -0.1) == 0.9

    def test_noise_of_a_reading_does_not_creep_into_the_steps(self, bench, inst):
        control = bench._control
        control.set("Vgt", 0.5)
        for k in range(3):
            inst.values["Vgt"] += 0.0004                                 # reads a little off
            assert control.step("Vgt", 0.01) == pytest.approx(0.51 + 0.01 * k, abs=1e-12)

    def test_steps_of_a_controller_still_on_its_way_add_to_its_target(self, tmp_path):
        """A magnet: set to 1 T, it reads 0.3 T on the way there."""
        field = {"set": None}
        bench = Bench(data_root=tmp_path)
        bench.add_controller("B", get_func=lambda: 0.3, set_func=lambda v: field.update(set=v), unit="T", limits=(0, 2))
        bench["B"] = 1.0
        assert bench._control.step("B", 0.1) == 1.1 and field["set"] == 1.1

    def test_a_step_stays_within_the_limits_without_a_warning(self, bench, inst, recwarn):
        bench["Vgt"] = 1.95
        assert bench._control.step("Vgt", 0.1) == 2.0
        assert not recwarn.list and bench.controllers["Vgt"].limit_log == []

    def test_small_values_are_not_rounded_away(self, tmp_path):
        got = []
        bench = Bench(data_root=tmp_path)
        bench.add_controller("I", set_func=got.append, unit="A", limits=(0, 1e-9))
        bench["I"] = 2e-12
        assert bench._control.step("I", 1e-12) == pytest.approx(3e-12) and got[-1] == pytest.approx(3e-12)

    def test_a_step_from_an_unknown_value_is_refused(self, tmp_path):
        got = []
        bench = Bench(data_root=tmp_path)
        bench.add_controller("V", set_func=got.append, limits=(0, 1))
        with pytest.raises(ControlRefused, match="not known yet"):
            bench._control.step("V", 0.1)
        assert got == []

    def test_a_step_is_not_made_when_the_value_cannot_be_read(self, tmp_path):
        got = []
        bench = Bench(data_root=tmp_path)
        bench.add_controller("V", get_func=lambda: 1 / 0, set_func=got.append, limits=(0, 1))
        with pytest.raises(ZeroDivisionError):
            bench._control.step("V", 0.1)
        assert got == [] and bench._control.read(["V"]) == {"V": None}

    @pytest.mark.parametrize("value", [math.nan, math.inf])
    def test_only_numbers_are_set(self, bench, inst, value):
        with pytest.raises(ControlRefused):
            bench._control.set("Vgt", value)
        assert inst.log == []


class TestSweeps:
    def run_and(self, bench, during, **kwargs):
        """Run a sweep of Vgt and call ``during`` once, at its third point."""
        said = []

        def hook(index):
            if index == (2,):
                said.append(during())

        values = np.linspace(0, 1, 5)
        ExperimentRunner().run(Procedure(name="scan", bench=bench, readouts=["cur"], sweeps=[Sweep("Vgt", values)],
                                         before_point=hook, **kwargs))
        return said[0], values

    def test_a_panel_can_change_nothing_during_a_sweep(self, bench, inst):
        def attempt():
            for change in (lambda: bench._control.set("Vgt", -1.5), lambda: bench._control.step("Vbg", 0.1)):
                with pytest.raises(ControlRefused, match="Sweep ‘scan’ is running"):
                    change()
            return bench._control.read(["Vgt", "Vbg"]), bench._control.refusal()

        (readings, refusal), values = self.run_and(bench, attempt)
        assert readings == {} and "locked" in refusal
        assert [v for n, v in inst.log if n == "Vgt"] == list(values) and not [n for n, _ in inst.log if n == "Vbg"]

    def test_the_panel_works_again_after_the_sweep_and_knows_where_it_ended(self, bench):
        self.run_and(bench, lambda: None)
        assert bench._control.refusal() is None and bench._control.current("Vgt") == 1.0
        assert bench._control.step("Vgt", 0.1) == 1.1

    def test_the_panel_works_again_after_a_sweep_that_failed(self, bench):
        with pytest.raises(ZeroDivisionError):
            self.run_and(bench, lambda: 1 / 0)
        assert bench._control.refusal() is None

    def test_a_change_waiting_when_a_sweep_starts_is_refused(self, bench, inst):
        control, result = bench._control, []

        def change():
            try:
                result.append(control.set("Vgt", 1.5))
            except ControlRefused as exc:
                result.append(exc)

        async def scene():
            async with control.sample():
                thread = threading.Thread(target=change)
                thread.start()
                while not control._waiting["set"]:
                    await asyncio.sleep(0.001)
                control._sweeps.append("next")
                with control._turn:
                    control._turn.notify_all()
                while thread.is_alive():
                    await asyncio.sleep(0.001)

        asyncio.run(asyncio.wait_for(scene(), 5))
        assert isinstance(result[0], ControlRefused) and inst.log == []

    def test_a_sweep_starts_after_the_change_being_made(self, tmp_path):
        inst = Instrument(delay=0.1, Vgt=0.0)
        bench = make_bench(tmp_path, inst)
        thread = threading.Thread(target=lambda: bench._control.set("Vgt", 0.5))
        thread.start()
        wait_until(lambda: inst.talking)
        with bench._control.sweep("scan"):
            assert not inst.talking and inst.values["Vgt"] == 0.5
        thread.join()

    def test_a_sweep_interrupted_before_it_began_does_not_leave_the_panel_locked(self, bench, monkeypatch):
        def interrupted(*_):
            raise KeyboardInterrupt

        monkeypatch.setattr(bench._control._turn, "wait_for", interrupted)
        with pytest.raises(KeyboardInterrupt):
            with bench._control.sweep("scan"):
                pass
        assert bench._control.refusal() is None

    def test_record_locks_the_panel_too(self, bench):
        seen = []
        bench.add_readout("lock", kind="scalar", get_func=lambda: seen.append(bench._control.refusal()) or 0.0)
        ExperimentRunner().record(bench, "lock")
        assert "‘record’" in seen[0] and bench._control.refusal() is None


class TestMonitors:
    def monitor(self, bench, interval=0.0, readouts=("cur",)):
        runner = ExperimentRunner()
        runner.run_monitor(MonitorProcedure(name="mon", bench=bench, readouts=list(readouts), interval=interval), background=True)
        return runner

    def test_changes_and_readings_never_meet_a_sample(self, bench, inst):
        runner = self.monitor(bench)
        wait_until(lambda: bench._event_log is not None)
        try:
            for k in range(20):
                bench._control.set("Vbg", k / 20)
                assert set(bench._control.read(["Vgt", "Vbg"])) == {"Vgt", "Vbg"}
        finally:
            path = runner.stop_monitor()
        assert inst.clashes == 0
        assert (path / "events.yaml").read_text().count("Vbg") == 20       # every change is in the run's log

    def test_two_panels_and_a_monitor_all_get_on(self, bench, inst):
        """No one is left waiting, however busy the others are."""
        samples = []
        bench.add_readout("n", kind="scalar", get_func=lambda: samples.append(1) or inst.get("Vgt"))
        runner = self.monitor(bench, readouts=("n",))
        wait_until(lambda: samples)
        counts, stop = {"a": 0, "b": 0, "read": 0}, threading.Event()

        def work(key, action):
            while not stop.is_set():
                action()
                counts[key] += 1

        threads = [threading.Thread(target=work, args=a) for a in (
            ("a", lambda: bench._control.set("Vbg", 0.1)), ("b", lambda: bench._control.set("Vgt", 0.2)),
            ("read", lambda: bench._control.read(["Vgt", "Vbg"])))]
        before = len(samples)
        for t in threads:
            t.start()
        time.sleep(0.6)
        stop.set()
        for t in threads:
            t.join(5)
        runner.stop_monitor()
        assert inst.clashes == 0 and min(counts["a"], counts["b"]) > 5 and len(samples) - before > 10
        assert counts["read"] > 0

    def test_a_change_waits_for_the_sample_being_measured(self, tmp_path):
        inst = Instrument(delay=0.15, Vgt=0.0)
        bench = make_bench(tmp_path, inst)
        runner = self.monitor(bench, interval=0.05)
        try:
            wait_until(lambda: inst.talking)
            assert bench._control.set("Vgt", 0.5) == 0.5
        finally:
            runner.stop_monitor()
        assert inst.clashes == 0

    def test_hooks_and_a_readouts_setup_still_set_controllers_themselves(self, bench, inst):
        """They run inside the sample: if they had to wait for it, the run would stand still."""
        bench.add_virtual_readout("v", sources=["cur"], transform=lambda d: d["cur"],
                                  setup=lambda: bench.__setitem__("Vbg", 0.3))
        done = []
        proc = MonitorProcedure(name="mon", bench=bench, readouts=["v"], interval=0.0,
                                after_point=lambda i, d: done.append(bench.__setitem__("Vgt", 0.1)),
                                stop_condition=lambda d: len(done) > 3)
        thread = threading.Thread(target=lambda: ExperimentRunner().run_monitor(proc), daemon=True)
        thread.start()
        thread.join(5)
        assert not thread.is_alive() and ("Vbg", 0.3) in inst.log and ("Vgt", 0.1) in inst.log

    def test_a_cancelled_monitor_lets_go(self, bench):
        async def scene():
            proc = MonitorProcedure(name="mon", bench=bench, readouts=["cur"], interval=0.0)
            task = asyncio.create_task(ExperimentRunner().arun_monitor(proc))
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scene())
        assert not bench._control._busy and bench._control._waiting == {"run": 0, "set": 0, "read": 0}
        assert bench._control.set("Vgt", 0.4) == 0.4
