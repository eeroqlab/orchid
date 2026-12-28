"""The control panel's page, asked the way a browser asks: values changed elsewhere, sweeps, read-only, refusals.
(How a panel and a run share the instruments is in test_bench_control.py.)"""

import json
import re
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from orchid import Bench, ControlPanel, ExperimentRunner, Procedure, Sweep
from orchid.bench_control import ControlRefused
from orchid.control_panel import _SetterQueue
from test_bench_control import Instrument, make_bench, wait_until


def key(cid):
    return cid if isinstance(cid, str) else json.dumps(cid, sort_keys=True, separators=(",", ":"))


def at(role, ch, **more):
    return {"role": role, "ch": ch, **more}


def at_action(role, name):
    return {"role": role, "action": name}


def walk(node):
    if isinstance(node, dict) and "props" in node:
        yield node["props"]
        for value in node["props"].values():
            yield from walk(value)
    elif isinstance(node, list):
        for child in node:
            yield from walk(child)


class Page:
    """One open page: its components' properties, and what the server answers to a change of one of them."""

    def __init__(self, panel):
        self.http = panel._wsgi_server.app.test_client()
        self.props = {key(p["id"]): p for p in walk(self.http.get("/_dash-layout").get_json()) if p.get("id")}
        self.callbacks = [d for d in self.http.get("/_dash-dependencies").get_json() if not d.get("clientside_function")]

    def __getitem__(self, cid_prop):
        cid, prop = cid_prop
        return self.props[key(cid)].get(prop)

    def _ids(self, pattern):
        pattern = json.loads(pattern) if pattern.startswith("{") else pattern
        if isinstance(pattern, str):
            return pattern
        if ["ALL"] not in pattern.values():
            return pattern
        return [p["id"] for p in self.props.values() if isinstance(p["id"], dict) and set(p["id"]) == set(pattern)
                and all(v == ["ALL"] or p["id"][k] == v for k, v in pattern.items())]

    def _fill(self, cid, prop, value=True):
        if isinstance(cid, list):
            return [self._fill(c, prop, value) for c in cid]
        return {"id": cid, "property": prop, **({"value": self[cid, prop]} if value else {})}

    def fire(self, cid, prop, value):
        """The user (or an interval) changes a property; the answers are put on the page. Returns how many answered."""
        self.props[key(cid)][prop] = value
        answered = 0
        for d in self.callbacks:
            inputs = [(self._ids(x["id"]), x["property"]) for x in d["inputs"]]
            if not any(prop == p and (cid in ids if isinstance(ids, list) else cid == ids) for ids, p in inputs):
                continue
            multi = d["output"].startswith("..")
            outs = [o.rsplit(".", 1) for o in (d["output"][2:-2].split("...") if multi else [d["output"]])]
            outs = [self._fill(self._ids(i), p.split("@")[0], value=False) for i, p in outs]
            reply = self.http.post("/_dash-update-component", json={
                "output": d["output"], "outputs": outs if multi else outs[0], "changedPropIds": [f"{key(cid)}.{prop}"],
                "inputs": [self._fill(i, p) for i, p in inputs], "state": [self._fill(self._ids(x["id"]), x["property"]) for x in d["state"]]})
            assert reply.status_code in (200, 204), reply.get_data(as_text=True)
            answered += 1
            changed = []
            for out_id, props in ((reply.get_json(silent=True) or {}).get("response") or {}).items():
                for name, new in props.items():
                    self.props[out_id][name] = new
                    if '"role":"real"' in out_id:
                        changed.append((json.loads(out_id), name, new))
            for out_id, name, new in changed:
                self.fire(out_id, name, new)
        return answered

    def click(self, cid, times=1):
        """Fast clicks come in one request."""
        return self.fire(cid, "n_clicks", (self[cid, "n_clicks"] or 0) + times)

    def tick(self):
        """Half a second later."""
        self.fire("status-interval", "n_intervals", 1)

    def shows(self, name):
        """What the slider, the field and the setpoint say."""
        text = self[at("input", name), "value"]
        return self[at("slider", name), "value"], float(text) if text else None, self[at("sp-text", name), "children"]


@pytest.fixture
def inst():
    return Instrument(Vgt=0.0, Vbg=0.0)


@pytest.fixture
def bench(tmp_path, inst):
    return make_bench(tmp_path, inst)


@pytest.fixture
def start(monkeypatch):
    panels = []
    monkeypatch.setattr("orchid.control_panel.time", SimpleNamespace(**{**vars(time), "sleep": lambda s: None}))   # no pause

    def start(bench, **options):
        panel = ControlPanel(bench, port=0, **options)
        panels.append(panel)
        panel.start()
        return panel

    yield start
    for panel in panels:
        panel.stop()


def settle(panel):
    wait_until(lambda: panel._queue.depth == 0)


class TestValues:
    def test_plus_and_minus_start_from_where_the_controller_is_not_from_what_the_page_shows(self, bench, inst, start):
        page = Page(start(bench, steps={"Vgt": 0.01}))
        assert page.shows("Vgt") == (0.0, 0.0, "+0.0000 V")
        bench["Vgt"] = 1.0                                              # the notebook moves the gate
        page.click(at("nudge", "Vgt", dir=1))
        assert inst.log == [("Vgt", 1.0), ("Vgt", 1.01)]
        assert page.shows("Vgt") == (1.01, 1.01, "+1.0100 V")
        page.click(at("nudge", "Vgt", dir=-1))
        assert inst.values["Vgt"] == 1.0

    def test_fast_clicks_that_come_in_one_request_all_count(self, bench, inst, start):
        page = Page(start(bench, steps={"Vgt": 0.01}))
        page.click(at("nudge", "Vgt", dir=1), times=3)
        assert inst.log == [("Vgt", 0.03)]
        page.click(at("nudge", "Vgt", dir=-1))
        page.click(at("nudge", "Vgt", dir=1))
        assert inst.values["Vgt"] == 0.03

    def test_clicks_refused_during_a_sweep_are_not_made_up_for_later(self, bench, inst, start):
        page = Page(start(bench, steps={"Vgt": 0.01}))
        with bench._control.sweep("scan"):
            page.click(at("nudge", "Vgt", dir=1), times=5)
        page.click(at("nudge", "Vgt", dir=1))
        assert inst.log == [("Vgt", 0.01)]

    def test_a_page_left_open_from_an_earlier_panel_steps_once_per_click(self, bench, inst, start):
        first, second = start(bench, steps={"Vgt": 0.01}), start(bench, steps={"Vgt": 0.01})
        page = Page(first)
        page.click(at("nudge", "Vgt", dir=1), times=8)
        page.click(at("nudge", "Vgt", dir=-1), times=2)
        page.http = second._wsgi_server.app.test_client()               # the notebook was started again
        page.click(at("nudge", "Vgt", dir=1))
        assert [v for _, v in inst.log] == [0.08, 0.06, 0.07]

    def test_a_slider_at_its_end_for_a_value_beyond_the_limits_sets_nothing(self, bench, inst, start):
        inst.values["Vgt"] = 3.0                                        # set on the instrument, beyond ±2
        panel = start(bench)
        page = Page(panel)
        assert page.shows("Vgt")[0] == 2.0
        page.fire(at("slider", "Vgt"), "value", 2.0)
        settle(panel)
        assert inst.log == []

    def test_the_slider_and_the_field_follow_a_value_changed_elsewhere(self, bench, inst, start):
        panel = start(bench)
        one, two = Page(panel), Page(panel)
        one.fire(at("slider", "Vgt"), "value", 0.8)
        settle(panel)
        two.tick()
        assert two.shows("Vgt") == (0.8, 0.8, "+0.8000 V")
        bench["Vgt"] = -0.3
        for page in (one, two):
            page.tick()
            assert page.shows("Vgt") == (-0.3, -0.3, "-0.3000 V".replace("-", "−"))
        assert inst.log == [("Vgt", 0.8), ("Vgt", -0.3)]                # following sets nothing

    def test_a_control_moved_by_the_page_sets_nothing(self, bench, inst, start):
        panel = start(bench)
        page = Page(panel)
        bench["Vgt"] = 0.5
        page.tick()
        page.fire(at("slider", "Vgt"), "value", 0.5)                    # the slider reports the value it was given
        settle(panel)
        assert inst.log == [("Vgt", 0.5)]

    def test_a_value_changed_on_the_instrument_is_shown(self, bench, inst, start):
        panel = start(bench, readback_interval=0)
        page = Page(panel)
        page.fire(at("input", "Vgt"), "value", "0.5")
        settle(panel)
        page.fire("readback-interval", "n_intervals", 1)
        assert page[at("lcd", "Vgt"), "children"] == "0.5"
        inst.values["Vgt"] = 1.25
        page.fire("readback-interval", "n_intervals", 2)
        page.tick()
        assert page[at("lcd", "Vgt"), "children"] == "1.25" and page.shows("Vgt")[0] == 1.25

    def test_a_page_opened_later_shows_the_values_of_then(self, bench, start):
        panel = start(bench)
        bench["Vgt"] = 1.5
        assert Page(panel).shows("Vgt") == (1.5, 1.5, "+1.5000 V")

    @pytest.mark.parametrize("text", ["", None, "abc", "nan"])
    def test_a_field_without_a_number_gets_its_value_back(self, bench, inst, start, text):
        panel = start(bench)
        page = Page(panel)
        page.fire(at("input", "Vgt"), "value", text)
        settle(panel)
        page.tick()
        assert page.shows("Vgt") == (0.0, 0.0, "+0.0000 V") and inst.log == []

    def test_the_field_has_no_steps_of_its_own(self, bench, start):
        """A number field has buttons and arrow keys that count from what the page shows."""
        page = Page(start(bench))
        assert page[at("input", "Vgt"), "type"] == "text"

    def test_a_value_that_cannot_be_read_is_not_shown_as_zero(self, tmp_path, start):
        bench = Bench(data_root=tmp_path)
        bench.add_controller("V", get_func=lambda: 1 / 0, set_func=lambda v: None, unit="V", limits=(-1, 1))
        page = Page(start(bench))
        assert page[at("input", "V"), "value"] == "" and page[at("sp-text", "V"), "children"] == "—"
        assert page[at("lcd", "V"), "children"] == "Err"

    def test_set_only_and_unlimited_controllers(self, tmp_path, start):
        got = []
        bench = Bench(data_root=tmp_path)
        bench.add_controller("A", set_func=lambda v: got.append(("A", v)), unit="V")
        bench.add_controller("B", set_func=lambda v: got.append(("B", v)), unit="V", limits=(0, 1))
        panel = start(bench)
        page = Page(panel)
        page.fire(at("input", "A"), "value", "3")
        page.click(at("nudge", "B", dir=1))                             # from where? nobody set it yet
        settle(panel)
        page.tick()
        assert got == [("A", 3.0)] and "not known yet" in page["panel-notice", "children"]
        assert page[at("lcd-sp", "A"), "children"] == "3" and page[at("lcd-sp", "B"), "children"] == "---"
        page.fire(at("slider", "B"), "value", 0.5)
        settle(panel)
        page.click(at("nudge", "B", dir=1))
        bench["A"] = 5.0
        page.click(at("nudge", "A", dir=-1))                            # no limits: − and + move by 1, or by steps=
        assert got.pop() == ("A", 4.0) and got.pop() == ("A", 5.0)
        assert got[1:] == [("B", 0.5), ("B", 0.6)] and page[at("lcd-sp", "B"), "children"] == "0.6"
        page.tick()
        assert page["panel-notice", "children"] == ""


class TestLocked:
    def test_during_a_sweep_the_page_is_locked_and_follows_it(self, bench, inst, start):
        panel = start(bench, readback_interval=0)
        page, seen = Page(panel), {}

        def during(index):
            if index != (2,):
                return
            page.tick()
            page.fire("readback-interval", "n_intervals", 1)
            seen.update(notice=page["panel-notice", "children"], rack=page["strip-rack", "className"], shows=page.shows("Vgt"),
                        lcd=page[at("lcd", "Vgt"), "children"])
            page.fire(at("slider", "Vgt"), "value", -1.5)               # a page that did not hear of the lock yet
            page.click(at("nudge", "Vbg", dir=1))
            seen["after"] = page.shows("Vgt")
            with pytest.raises(ControlRefused, match="Sweep ‘scan’"):
                panel.set("Vgt", -1.5)

        values = np.linspace(0, 1, 5)
        ExperimentRunner().run(Procedure(name="scan", bench=bench, readouts=["cur"], sweeps=[Sweep("Vgt", values)],
                                         before_point=during))
        assert "Sweep ‘scan’ is running" in seen["notice"] and "is-locked" in seen["rack"]
        assert seen["shows"][0] == seen["after"][0] == 0.5 and seen["lcd"] == "0.5"
        assert [v for n, v in inst.log if n == "Vgt"] == list(values) and not [n for n, _ in inst.log if n == "Vbg"]
        page.tick()
        assert page["panel-notice", "children"] == "" and "is-locked" not in page["strip-rack", "className"]
        page.fire(at("slider", "Vgt"), "value", 0.25)
        settle(panel)
        assert inst.values["Vgt"] == 0.25

    def test_read_only_refuses_changes_and_still_follows(self, bench, inst, start):
        panel = start(bench, read_only=True)
        page = Page(panel)
        assert key(at("slider", "Vgt")) not in page.props and key(at("input", "Vgt")) not in page.props
        inputs = json.dumps([d["inputs"] for d in page.callbacks])
        assert "nudge" not in inputs and "slider" not in inputs and '\\"input\\"' not in inputs   # nothing answers a change
        for change in (lambda: panel.set("Vgt", 0.5), lambda: panel.step("Vgt", 0.5)):
            with pytest.raises(ControlRefused, match="read-only"):
                change()
        assert inst.log == []
        bench["Vgt"] = 0.75
        page.tick()
        assert page[at("sp-text", "Vgt"), "children"] == "+0.7500 V"

    def test_a_change_that_fails_says_so_and_the_page_goes_back(self, tmp_path, start, capsys):
        def broken(value):
            raise OSError("no answer")

        bench = Bench(data_root=tmp_path)
        bench.add_controller("V", get_func=lambda: 0.2, set_func=broken, unit="V", limits=(0, 1))
        panel = start(bench)
        page = Page(panel)
        page.fire(at("slider", "V"), "value", 0.9)
        settle(panel)
        page.tick()
        page.tick()
        assert page["panel-notice", "children"] == "V was not changed: no answer" and "led-red" in page["led-fault", "className"]
        assert page.shows("V")[0] == 0.2


class TestTogglesAndChoices:
    @pytest.fixture
    def held(self):
        return {"RF": "OFF", "coupling": "AC"}

    @pytest.fixture
    def bench(self, tmp_path, held):
        bench = Bench(data_root=tmp_path, fridge="test")
        bench.add_controller("RF", kind="toggle", choices={True: "ON", False: "OFF"}, get_func=lambda: held["RF"],
                             set_func=lambda v: held.update(RF=v))
        bench.add_controller("coupling", kind="choice", choices=["AC", "DC"], get_func=lambda: held["coupling"],
                             set_func=lambda v: held.update(coupling=v))
        bench.add_controller("heater", kind="toggle", set_func=lambda v: held.update(heater=v))
        bench.add_controller("Vgt", set_func=lambda v: held.update(Vgt=v), unit="V")
        bench.add_readout("cur", kind="scalar", unit="nA", get_func=lambda: 0.0)
        return bench

    @staticmethod
    def shows(page, name):
        return page[at("pick", name), "value"], page[at("sp-text", name), "children"]

    def test_they_have_a_switch_or_a_list_and_nothing_to_step(self, bench, start):
        page = Page(start(bench))
        assert self.shows(page, "RF") == (False, "OFF") and page[at("lcd", "RF"), "children"] == "OFF"
        assert [o["value"] for o in page[at("pick", "coupling"), "options"]] == ["AC", "DC"]
        assert not [k for k in page.props if '"RF"' in k and ("nudge" in k or "slider" in k or '"input"' in k)]

    def test_picking_sets_the_instrument(self, bench, held, start):
        panel = start(bench)
        page = Page(panel)
        page.fire(at("pick", "RF"), "value", True)
        page.fire(at("pick", "coupling"), "value", "DC")
        settle(panel)
        page.tick()
        assert held == {"RF": "ON", "coupling": "DC"}
        assert self.shows(page, "RF") == (True, "ON") and self.shows(page, "coupling") == ("DC", "DC")

    def test_neither_side_is_lit_until_a_set_only_toggle_is_set(self, bench, held, start):
        panel = start(bench)
        page = Page(panel)
        assert page[at("pick", "heater"), "value"] is None and page[at("lcd-sp", "heater"), "children"] == "—"
        page.fire(at("pick", "heater"), "value", False)                 # off is a value too
        settle(panel)
        assert held["heater"] is False and page[at("lcd-sp", "heater"), "children"] == "OFF"

    def test_the_page_follows_the_notebook_and_the_instrument(self, bench, held, start):
        panel = start(bench, readback_interval=0)
        page = Page(panel)
        bench["RF"] = "on"
        page.tick()
        assert self.shows(page, "RF") == (True, "ON")
        page.fire("readback-interval", "n_intervals", 1)
        held["RF"], held["coupling"] = "OFF", "GND"                     # not one of the choices
        page.fire("readback-interval", "n_intervals", 2)
        page.tick()
        assert self.shows(page, "RF") == (False, "OFF") and page[at("lcd", "coupling"), "children"] == "GND"

    def test_locked_during_a_sweep(self, bench, held, start):
        panel = start(bench)
        page = Page(panel)

        def during(index):
            page.fire(at("pick", "RF"), "value", True)
        ExperimentRunner().run(Procedure(name="scan", bench=bench, readouts=["cur"], sweeps=[Sweep("Vgt", [0, 1])], before_point=during))
        settle(panel)
        assert held["RF"] == "OFF" and self.shows(page, "RF") == (False, "OFF")

    def test_read_only(self, bench, held, start):
        page = Page(start(bench, read_only=True))
        assert key(at("pick", "RF")) not in page.props
        bench["RF"] = True
        page.tick()
        assert page[at("sp-text", "RF"), "children"] == "ON"

    def test_from_python(self, bench, held, start):
        panel = start(bench)
        panel.set("RF", "on")
        settle(panel)
        assert held["RF"] == "ON"
        with pytest.raises(ValueError, match="coupling can be 'AC', 'DC'"):
            panel.set("coupling", "GND")
        with pytest.raises(ControlRefused, match="it is a toggle, which has no steps"):
            panel.step("RF", 1).result(timeout=2)


class TestActions:
    @staticmethod
    def state(page, name):
        return page[at_action("action-state", name), "children"]

    def test_a_button_runs_it_and_says_how_it_went(self, bench, inst, start):
        bench.add_action("load", lambda: bench.__setitem__("Vgt", 0.5))
        bench.add_action("bad", lambda: 1 / 0)
        panel = start(bench)
        page = Page(panel)
        assert self.state(page, "load") == ""
        page.fire(at_action("do", "load"), "n_clicks", 1)
        settle(panel)
        page.tick()
        assert inst.log == [("Vgt", 0.5)] and re.fullmatch(r"done \d\d:\d\d:\d\d", self.state(page, "load"))
        assert page.shows("Vgt")[0] == 0.5                              # the page follows what it set
        page.fire(at_action("do", "bad"), "n_clicks", 1)
        settle(panel)
        page.tick()
        assert self.state(page, "bad").startswith("failed ") and "is-failed" in page[at_action("action-state", "bad"), "className"]
        assert page["panel-notice", "children"] == "‘bad’ failed: division by zero"
        assert page[at_action("action-state", "bad"), "title"] == "ZeroDivisionError: division by zero"

    def test_while_one_runs_everything_else_is_locked(self, bench, inst, start):
        go = threading.Event()
        bench.add_action("slow", lambda: go.wait(5))
        ran = []
        bench.add_action("other", lambda: ran.append(1))
        panel = start(bench)
        page = Page(panel)
        page.fire(at_action("do", "slow"), "n_clicks", 1)
        wait_until(lambda: bench._control.running_actions)
        page.tick()
        assert self.state(page, "slow") == "running" and "is-locked" in page["action-bar", "className"]
        assert "‘slow’ is running" in page["panel-notice", "children"] and "is-locked" in page["strip-rack", "className"]
        page.fire(at("slider", "Vgt"), "value", 1.0)
        page.fire(at_action("do", "other"), "n_clicks", 1)
        page.fire(at_action("do", "slow"), "n_clicks", 2)
        go.set()
        settle(panel)
        page.tick()
        assert inst.log == [] and not ran and "is-locked" not in page["action-bar", "className"]

    def test_one_that_asks_first(self, bench, inst, start):
        bench.add_action("zero", lambda: bench.__setitem__("Vgt", 0.0), ask_first=True)
        panel = start(bench)
        page = Page(panel)
        assert key(at_action("do", "zero")) not in page.props and page[at_action("ask", "zero"), "message"] == "Run ‘zero’?"
        page.fire(at_action("ask", "zero"), "submit_n_clicks", 1)
        settle(panel)
        assert inst.log == [("Vgt", 0.0)]

    def test_new_buttons_when_the_notebook_defines_others(self, bench, start):
        panel = start(bench)
        page = Page(panel)
        assert not page["action-bar", "children"]
        bench.add_action("load", lambda: None)
        page.tick()
        assert "load" in json.dumps(page["action-bar", "children"])
        bench.remove_action("load")
        with pytest.raises(KeyError, match="No action named 'load'"):
            panel.do("load")

    def test_locked_during_a_sweep_and_none_when_read_only(self, bench, start):
        ran = []
        bench.add_action("load", lambda: ran.append(1))
        panel = start(bench)
        page = Page(panel)
        with bench._control.sweep("scan"):
            page.fire(at_action("do", "load"), "n_clicks", 1)
            with pytest.raises(ControlRefused, match="Sweep ‘scan’"):
                panel.do("load")
        read_only = start(bench, read_only=True)
        assert key(at_action("do", "load")) not in Page(read_only).props
        with pytest.raises(ControlRefused, match="read-only"):
            read_only.do("load")
        settle(panel)
        assert not ran


class TestQueue:
    def test_a_new_value_replaces_a_waiting_one_and_steps_add_up(self):
        queue = _SetterQueue()
        first, second = queue.put("V", 1.0), queue.put("V", 2.0)
        assert queue.step("V", 0.5) is first is second and queue.depth == 1
        queue.step("W", 0.1)
        queue.step("W", 0.1)
        name, change = queue.take()
        assert (name, change.kind, change.amount) == ("V", "set", 2.5) and queue.is_busy("V") and queue.is_busy("W")
        name, change = queue.take()
        assert (name, change.kind, change.amount) == ("W", "step", 0.2) and not queue.is_busy("V")
        queue.stop()
        assert queue.take() is None

    def test_fast_clicks_all_count(self, bench, inst, start):
        panel = start(bench, steps={"Vgt": 0.1})
        done = [panel.step("Vgt", 0.1) for _ in range(7)]
        assert done[-1].result(5) == pytest.approx(0.7) and inst.values["Vgt"] == pytest.approx(0.7)

    def test_an_unknown_controller_is_an_error(self, bench, start):
        with pytest.raises(KeyError, match="not in this panel"):
            start(bench, controllers=["Vgt"]).set("Vbg", 0.1)
