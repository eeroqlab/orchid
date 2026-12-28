"""Gate arrays: the ramp speed, and presets that bench.save() and Bench.load() keep."""

import asyncio
import time

import numpy as np
import pytest
import yaml

from orchid import Bench, ExperimentRunner, MonitorProcedure, read_events
from orchid import gate_array as module


class DAC:
    """An importable instrument, so that Bench.load() can make it again."""

    p1 = p2 = 0.0


@pytest.fixture
def bench(tmp_path):
    bench = Bench(data_root=tmp_path / "data", fridge="test")
    bench.add_instrument("dac", DAC())
    for name in ("P1", "P2"):
        bench.add_controller(name, instrument="dac", attr=name.lower(), unit="V", limits=(-2, 2))
    return bench


@pytest.fixture
def clock(monkeypatch):
    """A clock that only sleeping moves (and ``clock.round``, the time one round of the instruments takes)."""
    class Clock:
        now, round, slept = 0.0, 0.0, []

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.slept.append(seconds)
            self.now += seconds
    clock = Clock()
    clock.slept = []
    monkeypatch.setattr(module, "time", clock)
    return clock


def path_of(bench, action, *names):
    """The values each controller was set to while ``action`` ran."""
    seen = {name: [] for name in names}
    originals = {name: bench.controllers[name].set for name in names}
    for name in names:
        bench.controllers[name].set = lambda v, n=name: (seen[n].append(v), originals[n](v))[1]
    try:
        action()
    finally:
        for name in names:
            del bench.controllers[name].set
    return [seen[name] for name in names]


class TestRampSpeed:
    def test_the_channel_that_moves_furthest_sets_the_time(self, bench, clock):
        gates = bench.add_gate_array("gates", ["P1", "P2"], ramp=0.1)
        gates.add_preset("a", {"P1": 1.0, "P2": -0.5})
        p1, p2 = path_of(bench, lambda: gates.apply_preset("a"), "P1", "P2")
        assert clock.now == pytest.approx(10.0)                                  # 1 V at 0.1 V/s
        assert np.diff([0.0, *p1]).max() <= 0.1 * module.RAMP_STEP * (1 + 1e-9)
        assert np.allclose(p2, -0.5 * np.array(p1))                              # they stay in proportion
        assert (p1[-1], p2[-1]) == (1.0, -0.5)

    def test_the_instruments_time_is_part_of_the_step(self, bench, clock):
        gates = bench.add_gate_array("gates", ["P1"], ramp=0.1)
        original = bench.controllers["P1"].set

        def slow(value):
            clock.now += clock.round
            original(value)
        bench.controllers["P1"].set = slow
        clock.round = 0.03
        gates.ramp({"P1": 0.5})
        assert clock.now == pytest.approx(5.0)
        clock.now, clock.round = 0.0, 0.2                                        # slower than a step: slower, never faster
        gates.ramp({"P1": 0.0})
        assert clock.now == pytest.approx(100 * 0.2)

    def test_what_ramps_and_what_jumps(self, bench, clock):
        gates = bench.add_gate_array("gates", ["P1", "P2"], ramp=0.1)
        gates.add_preset("a", {"P1": 0.1})
        gates.add_preset("b", {"P1": 0.0})
        steps = lambda call: len(path_of(bench, call, "P1")[0])
        assert steps(lambda: gates.apply_preset("a")) == 20
        assert steps(lambda: gates.apply_preset("b", ramp=False)) == 1
        assert steps(lambda: gates.ramp_to_preset("a")) == 20
        assert steps(lambda: gates.ramp({"P1": 0.0})) == 20
        assert steps(lambda: gates.ramp({"P1": 0.1}, steps=7)) == 7              # as written, not at the speed
        assert steps(lambda: gates.ramp({"P1": 0.0}, dt=0.001)) == 100
        assert steps(lambda: gates.set({"P1": 0.1})) == 1
        assert steps(lambda: bench.__setitem__("P1", 0.0)) == 1
        gates.ramp_speed = None
        assert steps(lambda: gates.apply_preset("a")) == 1

    def test_without_a_speed_nothing_changes(self, bench, clock):
        gates = bench.add_gate_array("gates", ["P1"])
        gates.add_preset("a", {"P1": 1.0})
        gates.ramp_to_preset("a")
        assert clock.slept == [0.01] * 100

    def test_already_there(self, bench, clock):
        gates = bench.add_gate_array("gates", ["P1"], ramp=0.1)
        gates.ramp({"P1": 0.0})
        assert len(clock.slept) == 1
        gates.ramp({})

    def test_async(self, bench):
        gates = bench.add_gate_array("gates", ["P1"], ramp=2.0)
        began = time.monotonic()
        asyncio.run(gates.aramp({"P1": 0.4}))
        assert bench["P1"] == 0.4 and 0.15 < time.monotonic() - began < 2

    @pytest.mark.parametrize("speed", [0, -1, float("nan"), float("inf"), "fast", True])
    def test_a_speed_that_is_none(self, bench, speed):
        with pytest.raises(ValueError, match="speed in units per second"):
            bench.add_gate_array("gates", ["P1"], ramp=speed)

    def test_nothing_moves_if_it_cannot_ramp(self, bench, clock):
        bench.add_virtual_controller("V", binding={"P2": 1.0})
        gates = bench.add_gate_array("gates", ["P1", "V"], ramp=0.1)
        gates.add_preset("a", {"P1": 1.0, "V": 1.0})
        gates.add_preset("far", {"P1": 1.0, "V": 0.0})
        with pytest.warns(UserWarning), pytest.raises(ValueError, match="the present value of V is not known"):
            gates.apply_preset("a")
        with pytest.raises(ValueError, match="limit violation"):
            gates.ramp({"P1": 3.0})
        assert bench["P1"] == 0.0 and bench["P2"] == 0.0
        bench["V"] = 0.0
        gates.apply_preset("a")
        assert bench["P2"] == 1.0

    def test_in_an_action_during_a_monitor(self, bench):
        gates = bench.add_gate_array("gates", ["P1", "P2"], ramp=10.0)
        gates.add_preset("loading", {"P1": 1.0, "P2": 0.3})
        bench.add_action("load", lambda: gates.apply_preset("loading"))
        bench.add_readout("r", kind="scalar", get_func=lambda: 0.0)
        path = ExperimentRunner().run_monitor(MonitorProcedure(
            name="m", bench=bench, readouts=["r"], interval=0.001, duration=0.01, before_experiment=lambda: bench.do("load")))
        (event,) = read_events(path)
        assert event["set"] == [["P1", 1.0], ["P2", 0.3]]


class TestSavedWithTheBench:
    @pytest.fixture
    def gates(self, bench):
        gates = bench.add_gate_array("gates", ["P1", "P2"], ramp=0.1)
        bench["P1"] = np.float64(0.25)
        gates.add_preset("now")
        gates.add_preset("loading", {"P1": np.linspace(0, 1, 3)[1]})
        return gates

    def test_there_and_back(self, bench, gates, tmp_path):
        bench.save(tmp_path / "bench.yaml")
        again = Bench.load(tmp_path / "bench.yaml").gate_arrays["gates"]
        assert again.ramp_speed == 0.1 and again.list_presets() == ["now", "loading"]
        assert again.get_preset("now") == {"P1": 0.25, "P2": 0.0} and again.get_preset("loading") == {"P1": 0.5}

    def test_a_file_from_before(self, bench, gates, tmp_path):
        file = tmp_path / "bench.yaml"
        bench.save(file)
        config = yaml.safe_load(file.read_text())
        config["gate_arrays"] = {"gates": {"channels": ["P1", "P2"]}}
        file.write_text(yaml.safe_dump(config))
        again = Bench.load(file).gate_arrays["gates"]
        assert again.list_presets() == [] and again.ramp_speed is None

    def test_adding_the_array_again_keeps_them(self, bench, gates, capsys):
        """A notebook cell that is run a second time."""
        again = bench.add_gate_array("gates", ["P1", "P2"])
        assert again.list_presets() == ["now", "loading"] and again.ramp_speed is None
        assert "kept its 2 preset(s)" in capsys.readouterr().out

    @pytest.mark.parametrize("custom", [("P1", "P2"), ("P2",)])
    def test_controllers_that_have_to_be_added_again(self, bench, gates, tmp_path, capsys, custom):
        """Their array can't be restored at once; its presets wait for it, also in a file saved meanwhile."""
        box = {}
        for name in custom:
            bench.controllers[name].instrument = bench.controllers[name].attr = None
            bench.controllers[name].get_func, bench.controllers[name].set_func = lambda: 0.0, lambda v: None
        bench.save(tmp_path / "bench.yaml")
        again = Bench.load(tmp_path / "bench.yaml")
        again.show_stubs()
        out = capsys.readouterr().out
        assert "2 preset(s)" in out and "ramp=0.1" in out
        again.save(tmp_path / "bench.yaml")
        again = Bench.load(tmp_path / "bench.yaml")
        for name in custom:
            again.add_controller(name, get_func=lambda n=name: box.get(n, 0.0), set_func=lambda v, n=name: box.update({n: v}))
        gates = again.add_gate_array("gates", ["P1", "P2"])
        assert gates.get_preset("now") == {"P1": 0.25, "P2": 0.0}
        gates.apply_preset("loading")
        assert again["P1"] == 0.5
