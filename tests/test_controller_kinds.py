"""Toggles and choices (add_controller(kind=...)), the controllers' values saved with every run, and swept controllers
put back after a before_sweep hook."""

import asyncio
import enum
import warnings

import numpy as np
import pytest

from orchid import (
    Bench, ControllerKind, ExperimentRunner, GateArray, LimitPolicy, MonitorProcedure, MultiSweep, Procedure, Sweep,
    WriteMode, read_events, read_metadata,
)


class Source:
    """An instrument class that bench.load() can make again."""

    def __init__(self, address=""):
        self.output, self.mode, self.level = "OFF", 0, 0.0


@pytest.fixture
def box():
    """What the instruments hold."""
    return {"RF": "OFF", "coupling": 0, "x": 0.0, "y": 0.0, "z": 0.0}


@pytest.fixture
def bench(tmp_path, box):
    bench = Bench(data_root=tmp_path / "data", fridge="test")

    def add(name, **options):
        bench.add_controller(name, get_func=lambda: box[name], set_func=lambda v: box.update({name: v}), **options)

    add("RF", kind="toggle", choices={True: "ON", False: "OFF"})
    add("coupling", kind="choice", choices={"AC": 0, "DC": 1})
    for name in "xyz":
        add(name, unit="V")
    bench.add_readout("seen", kind="scalar", unit="V", get_func=lambda: box["x"])
    return bench


def single(**options):
    """A controller that keeps what its instrument was sent in ``.sent`` and answers with ``.answer``."""
    bench = Bench()
    held = {}
    bench.add_controller("c", get_func=lambda: held["answer"], set_func=lambda v: held.update(sent=v, answer=v), **options)
    ctrl = bench.controllers["c"]
    ctrl.held = held
    return ctrl


class TestToggle:
    @pytest.mark.parametrize("value,state", [
        (True, True), (False, False), ("on", True), ("OFF", False), (1, True), (0, False), (np.True_, True), (1.0, True)])
    def test_what_it_can_be_set_to(self, value, state):
        ctrl = single(kind="toggle")
        ctrl.set(value)
        assert ctrl.held["sent"] is state and ctrl.last_set is state and ctrl.get() is state

    @pytest.mark.parametrize("value", [2, 0.5, "maybe", None, float("nan"), [1]])
    def test_anything_else_is_refused_and_nothing_is_sent(self, value):
        ctrl = single(kind="toggle")
        with pytest.raises(ValueError, match="c is a toggle: set it to True or False"):
            ctrl.set(value)
        assert not ctrl.held and ctrl.last_set is None

    def test_the_instruments_own_words(self, bench, box):
        bench["RF"] = True
        assert box["RF"] == "ON" and bench["RF"] is True
        box["RF"] = "OFF\n"                                  # some instruments send the line end along
        assert bench["RF"] is False

    @pytest.mark.parametrize("answer,state", [(1, True), ("ON", True), ("0", False), (np.int64(0), False)])
    def test_usual_answers_are_understood_without_choices(self, answer, state):
        ctrl = single(kind="toggle")
        ctrl.held["answer"] = answer
        assert ctrl.get() is state

    def test_an_answer_that_is_neither_says_what_to_do(self):
        ctrl = single(kind="toggle")
        ctrl.held["answer"] = "STBY"
        with pytest.raises(ValueError, match="'STBY', which is neither on nor off.*choices="):
            ctrl.get()

    def test_async_is_the_same(self, bench, box):
        async def go():
            await bench.controllers["RF"].aset("on")
            return await bench.controllers["RF"].aget()
        assert asyncio.run(go()) is True and box["RF"] == "ON"


class TestChoice:
    def test_the_instrument_gets_what_the_dict_says(self, bench, box):
        bench["coupling"] = "DC"
        assert box["coupling"] == 1 and bench["coupling"] == "DC"

    def test_a_plain_list(self):
        ctrl = single(kind="choice", choices=["AC", "DC"])
        ctrl.set("DC")
        assert ctrl.held["sent"] == "DC" and ctrl.get() == "DC"

    def test_numbers_match_in_spite_of_rounding(self):
        ctrl = single(kind="choice", choices=np.array([0.001, 0.01, 0.1]))
        ctrl.set(0.1 + 1e-12)
        assert ctrl.held["sent"] == 0.1 and type(ctrl.held["sent"]) is float
        ctrl.held["answer"] = 0.0099999999
        assert ctrl.get() == 0.01

    def test_a_value_that_is_not_in_the_list(self, bench, box):
        with pytest.raises(ValueError, match="coupling can be 'AC', 'DC'; not 'GND'"):
            bench["coupling"] = "GND"
        assert box["coupling"] == 0

    def test_one_picked_at_the_instrument_is_returned_as_it_is(self, bench, box):
        box["coupling"] = 7
        assert bench["coupling"] == 7


class TestWrongArguments:
    @pytest.mark.parametrize("options,message", [
        ({"kind": "toggel"}, "kind must be 'number', 'toggle' or 'choice', not 'toggel'"),
        ({"choices": [1, 2]}, "c is a number: choices need kind="),
        ({"kind": "toggle", "limits": (0, 1)}, "c is a toggle: limits don't apply"),
        ({"kind": "choice", "choices": ["a"], "limit_policy": LimitPolicy.RAISE}, "c is a choice: limits don't apply"),
        ({"kind": "toggle", "unit": "V"}, "c is a toggle: it has no unit"),
        ({"kind": "toggle", "choices": ["ON", "OFF"]}, "c is a toggle: choices say what the instrument gets"),
        ({"kind": "toggle", "choices": {True: "ON"}}, "c is a toggle: choices say what the instrument gets"),
        ({"kind": "choice"}, "c is a choice: give the values"),
        ({"kind": "choice", "choices": "AC"}, "c is a choice: give the values"),
        ({"kind": "choice", "choices": ["AC", "AC"]}, "'AC' is in choices twice"),
        ({"kind": "choice", "choices": [None]}, "a choice must be text or a number"),
    ])
    def test_they_are_errors_and_nothing_is_added(self, options, message):
        bench = Bench()
        with pytest.raises(ValueError) as error:
            bench.add_controller("c", set_func=print, **options)
        assert message in str(error.value) and "c" not in bench.controllers

    @pytest.mark.parametrize("name", ["RF", "coupling"])
    def test_only_numbers_are_swept_and_combined(self, bench, name):
        with pytest.raises(ValueError, match=f"{name} is a .*: only numbers can be swept"):
            Procedure(name="p", bench=bench, sweeps=[Sweep(name, [0, 1])], readouts=["seen"])
        with pytest.raises(ValueError, match="only numbers can be swept"):
            Procedure(name="p", bench=bench, sweeps=[MultiSweep(["x", name], [[0, 1], [0, 1]])], readouts=["seen"])
        with pytest.raises(ValueError, match="a virtual controller can only move numbers"):
            bench.add_virtual_controller("V", binding={"x": 1.0, name: 1.0})
        with pytest.raises(ValueError, match="a gate array only takes numbers"):
            bench.add_gate_array("g", ["x", name])
        with pytest.raises(ValueError, match="a gate array only takes numbers"):
            GateArray(bench, [name])


class TestOnTheBench:
    def test_numbers_are_as_before(self, bench):
        assert bench.controllers["x"].kind == ControllerKind.NUMBER == "number"
        bench["x"] = 1
        assert bench["x"] == 1.0
        with pytest.raises(ValueError):
            bench["x"] = "AC"

    def test_snapshot_names_the_kind_and_the_choices(self, bench, capsys):
        bench.snapshot()
        text = capsys.readouterr().out
        assert "toggle" in text and "choice" in text and "AC | DC" in text

    def test_save_and_load(self, tmp_path):
        bench = Bench(save_controllers=False, fridge="test")
        bench.add_instrument("src", Source("addr"), class_path=f"{__name__}.Source", args=["addr"])
        bench.add_controller("out", kind="toggle", choices={True: "ON", False: "OFF"}, instrument="src", attr="output")
        bench.add_controller("mode", kind="choice", choices={"AC": 0, "DC": 1}, instrument="src", attr="mode")
        bench.add_controller("own", kind="choice", choices=["a", "b"], set_func=print)
        bench.save(tmp_path / "bench.yaml")
        again = Bench.load(tmp_path / "bench.yaml")
        assert again.save_controllers is False
        again["out"], again["mode"] = True, "DC"
        source = again.controllers["out"].instrument
        assert (source.get("output"), source.get("mode")) == ("ON", 1)
        assert again.stubs["own"]["controller_kind"] == "choice" and again.stubs["own"]["choices"] == ["a", "b"]
        again.show_stubs()

    def test_choices_yaml_cannot_hold_become_a_stub(self, tmp_path):
        Mode = enum.Enum("Mode", "AC DC")
        bench = Bench(fridge="test")
        bench.add_instrument("src", Source("addr"), class_path=f"{__name__}.Source", args=["addr"])
        bench.add_controller("mode", kind="choice", choices={"AC": Mode.AC, "DC": Mode.DC}, instrument="src", attr="mode")
        with pytest.warns(UserWarning, match="'mode' sends for its choices cannot be saved"):
            bench.save(tmp_path / "bench.yaml")
        stub = Bench.load(tmp_path / "bench.yaml").stubs["mode"]
        assert stub["choices"] == ["AC", "DC"] and stub["reason"] == "choices could not be saved"

    def test_a_monitor_records_them_as_events(self, bench):
        def change(sample, data):
            if sample == 0:
                bench["RF"], bench["coupling"] = "on", "DC"
        path = ExperimentRunner().run_monitor(MonitorProcedure(
            name="m", bench=bench, readouts=["seen"], interval=0.001, after_point=change, stop_condition=lambda d: bench["RF"]))
        assert [(e["param"], e["value"]) for e in read_events(path)] == [("RF", True), ("coupling", "DC")]


def scan(bench, **options):
    options = {"sweeps": [Sweep("x", [0.0, 0.5, 1.0]), Sweep("y", [0.0, 1.0])], **options}
    return Procedure(name="scan", bench=bench, readouts=["seen"], **options)


class TestValuesSavedWithARun:
    def values(self, path):
        return {name: entry["value"] for name, entry in read_metadata(path)["controllers"].items()}

    def test_a_sweep_saves_what_the_hook_prepared(self, bench):
        path = ExperimentRunner().run(scan(bench, before_experiment=lambda: bench.__setitem__("RF", True)))
        assert self.values(path) == {"RF": True, "coupling": "AC", "x": 0.0, "y": 0.0, "z": 0.0}
        assert read_metadata(path)["controllers"]["x"]["unit"] == "V"

    def test_a_monitor_too(self, bench):
        bench["coupling"] = "DC"
        path = ExperimentRunner().run_monitor(MonitorProcedure(name="m", bench=bench, readouts=["seen"], interval=0.001, duration=0.01))
        assert self.values(path)["coupling"] == "DC"

    def test_it_is_there_while_the_run_goes(self, bench, tmp_path):
        found = []

        def look(index):
            found.append("controllers" in read_metadata(next((tmp_path / "data").glob("*"))))
        ExperimentRunner().run(scan(bench, before_point=look))
        assert all(found) and found

    def test_what_cannot_be_read(self, bench):
        def fails():
            raise TimeoutError
        bench.add_controller("dead", get_func=fails, set_func=print)
        bench.add_controller("blind", set_func=lambda v: None)
        bench.add_controller("never", set_func=lambda v: None)
        bench["blind"] = 3.0
        values = self.values(ExperimentRunner().run(scan(bench)))
        assert (values["dead"], values["blind"], values["never"]) == (None, 3.0, None)

    def test_it_can_be_turned_off(self, bench):
        bench.save_controllers = False
        reads = []
        bench.add_controller("slow", get_func=lambda: reads.append(1), set_func=print)
        assert "controllers" not in read_metadata(ExperimentRunner().run(scan(bench))) and not reads

    def test_nothing_is_read_for_a_run_that_saves_nothing(self, bench):
        reads = []
        bench.add_controller("slow", get_func=lambda: reads.append(1), set_func=print)
        ExperimentRunner().run(scan(bench, write_mode=WriteMode.NONE))
        assert not reads

    def test_the_users_own_entry_wins(self, bench):
        assert read_metadata(ExperimentRunner().run(scan(bench, metadata={"controllers": "mine"})))["controllers"] == "mine"

    def test_a_procedure_run_twice_saves_each_runs_values(self, bench):
        proc = scan(bench)
        first = ExperimentRunner().run(proc)
        bench["z"] = 0.7
        assert (self.values(first)["z"], self.values(ExperimentRunner().run(proc))["z"]) == (0.0, 0.7)


MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]


class TestSweptControllersArePutBack:
    @pytest.fixture
    def measured(self, bench, box):
        seen = []
        bench.readouts["seen"].get_func = lambda: (seen.append(tuple(box[n] for n in "xyz")), box["x"])[1]
        return seen

    @staticmethod
    def at_axis(axis, action):
        return lambda a: action() if a == axis else None

    @pytest.mark.parametrize("snake", [False, True])
    @pytest.mark.parametrize("mode", MODES)
    def test_a_hook_that_leaves_the_outer_gate_elsewhere(self, bench, box, measured, mode, snake):
        """Loading electrons before each row moves the swept gate: the row is still measured where it says."""
        hook = self.at_axis(1, lambda: bench.__setitem__("x", 9.0))
        ExperimentRunner().run(scan(bench, before_sweep=hook, write_mode=mode, snake=snake))
        assert [x for x, _, _ in measured] == [0.0, 0.0, 0.5, 0.5, 1.0, 1.0]

    @pytest.mark.parametrize("mode", MODES)
    def test_three_axes(self, bench, measured, mode):
        def load():
            bench["x"], bench["y"] = 9.0, 9.0
        sweeps = [Sweep(n, [0.0, 1.0]) for n in "xyz"]
        ExperimentRunner().run(scan(bench, sweeps=sweeps, before_sweep=self.at_axis(2, load), write_mode=mode))
        assert measured == [(a, b, c) for a in (0.0, 1.0) for b in (0.0, 1.0) for c in (0.0, 1.0)]

    def test_a_gate_that_a_swept_virtual_controller_moves(self, bench, measured):
        bench.add_virtual_controller("V", binding={"x": 1.0, "z": -0.5})
        ExperimentRunner().run(scan(bench, sweeps=[Sweep("V", [0.0, 1.0]), Sweep("y", [0.0, 1.0])],
                                    before_sweep=self.at_axis(1, lambda: bench.__setitem__("z", 9.0))))
        assert [z for _, _, z in measured] == [0.0, 0.0, -0.5, -0.5]

    def test_multisweep_and_async_hook(self, bench, measured):
        async def load(axis):
            if axis == 1:
                await bench.controllers["z"].aset(9.0)
        ExperimentRunner().run(scan(bench, before_sweep=load, sweeps=[MultiSweep(["x", "z"], [[0, 1], [2, 3]]), Sweep("y", [0, 1])]))
        assert [z for _, _, z in measured] == [2.0, 2.0, 3.0, 3.0]

    def test_nothing_more_is_set_when_the_hook_leaves_it_alone(self, bench):
        sets = []
        bench.controllers["x"].set_func = sets.append
        ExperimentRunner().run(scan(bench, before_sweep=lambda axis: bench.__setitem__("z", 1.0)))
        assert sets == [0.0, 0.5, 1.0]

    def test_a_before_point_hook_may_move_a_swept_gate(self, bench, measured):
        """It runs after the point is set, so what it does is meant for that point."""
        ExperimentRunner().run(scan(bench, before_point=lambda index: bench.__setitem__("x", 9.0)))
        assert {x for x, _, _ in measured} == {9.0}
