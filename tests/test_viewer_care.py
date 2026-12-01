"""Care for the person at the viewer: a removed plot can be brought back for a few seconds, a plot says why it is empty
(no data yet, a slice not measured yet, a plot that cannot show this run, a plot that failed to draw) and a failing plot
never stops the others, every control the keyboard reaches shows a focus ring, and touch screens get 44 px targets."""

import json
from pathlib import Path

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.plotting._themes import THEMES
from orchid.viewer import app as viewer_app
from orchid.viewer.app import create_app
from orchid.viewer.figures import figure_for
from orchid.viewer.layout import LayoutStore
from orchid.viewer.model import TIME, PanelSpec
from orchid.viewer.state import ViewerState

THEME = THEMES["orchid"]
CSS = (Path(viewer_app.__file__).resolve().parent.parent / "assets" / "viewer.css").read_text()
S = ReadoutInfo("s", "scalar", unit="A")


def sweep(points=((0, 0),)):
    run = LiveRun(run_id="r1", kind="sweep", name="scan", readouts=[S], started=1.0,
                  axes=[AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 1, "V", np.arange(4.0))])
    for point in points:
        run.set_point(point, {"s": 1.0})
    return run


class Client:
    def __init__(self, run=None, connection="connected"):
        self.run, self.connection, self.error, self.version, self.last_update = run, connection, None, 0, None

    def send_stop(self):
        return True


def notes(fig):
    return [a["text"] for a in fig["layout"].get("annotations", []) if a.get("name") in ("empty-note", "message", "hint")]


class TestUndo:
    def make(self, tmp_path, run=None):
        state = ViewerState(Client(run or sweep()), LayoutStore(tmp_path))
        state.sync()
        state.add("line", "s", "axis:y")
        state.add("line", "s", "axis:x")
        return state

    def test_a_removed_plot_comes_back_where_it_was(self, tmp_path):
        state = self.make(tmp_path)
        order = [p.id for p in state.panels]
        victim = order[1]
        state.remove(victim)
        assert state.recently_removed().id == victim
        restored = state.undo_remove()
        assert restored.id == victim and [p.id for p in state.panels] == order
        assert [p.id for p in LayoutStore(tmp_path).load("scan").panels] == order           # saved again
        assert state.recently_removed() is None and state.undo_remove() is None             # once

    def test_the_chance_lasts_a_few_seconds(self, tmp_path):
        state = self.make(tmp_path)
        state.remove(state.panels[0].id)
        removed_at = state._removed[3]
        assert state.recently_removed(now=removed_at + state.UNDO_SECONDS - 0.1) is not None
        assert state.recently_removed(now=removed_at + state.UNDO_SECONDS + 0.1) is None

    def test_an_id_taken_since_gets_a_new_one(self, tmp_path):
        state = self.make(tmp_path)
        last = state.panels[-1].id                                       # the highest pN
        state.remove(last)
        again = state.add("line", "s", "axis:y")                         # takes the same pN
        assert again.id == last
        restored = state.undo_remove()
        assert restored.id != last and len({p.id for p in state.panels}) == len(state.panels)

    def test_a_new_run_or_a_reset_forgets_it(self, tmp_path):
        state = self.make(tmp_path)
        state.remove(state.panels[0].id)
        state.reset()
        assert state.recently_removed() is None and state.undo_remove() is None
        state.remove(state.panels[0].id)
        state.client.run = sweep()
        state.client.run.run_id = "r2"
        state.sync()
        assert state.recently_removed() is None

    def test_the_page_offers_undo_and_it_works(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
        app = create_app(Client(sweep()))
        state = app.orchid_state
        state.sync()
        victim = state.panels[0]
        state.remove(victim.id)
        toast = next(k for k in app.callback_map if "lp-toast-text" in k)
        reply = app.server.test_client().post("/_dash-update-component", json={
            "output": toast, "outputs": [{"id": "lp-toast", "property": "className"}, {"id": "lp-toast-text", "property": "children"}],
            "inputs": [{"id": "lp-poll", "property": "n_intervals", "value": 1}, {"id": "lp-tick", "property": "data", "value": 1}],
            "state": [{"id": "lp-toast", "property": "className", "value": "lp-toast vev-hidden"}], "changedPropIds": ["lp-poll.n_intervals"],
        }).get_json()["response"]
        assert reply["lp-toast"]["className"] == "lp-toast" and reply["lp-toast-text"]["children"] == f"Removed {victim.title}"
        undo = next(k for k in app.callback_map if "lp-undo-btn" not in k and "lp-tick.data@" in k)
        reply = app.server.test_client().post("/_dash-update-component", json={
            "output": undo, "outputs": [{"id": "lp-tick", "property": "data"}, {"id": "lp-toast", "property": "className"}],
            "inputs": [{"id": "lp-undo-btn", "property": "n_clicks", "value": 1}],
            "state": [{"id": "lp-tick", "property": "data", "value": 4}], "changedPropIds": ["lp-undo-btn.n_clicks"],
        }).get_json()["response"]
        assert reply["lp-tick"]["data"] == 5 and [p.id for p in state.panels][0] == victim.id


class TestPlotStates:
    def test_a_plot_with_data_has_no_note(self):
        assert notes(figure_for(sweep(), PanelSpec("p", "heatmap", "t", "s", "axis:y", "axis:x"), THEME)) == []

    def test_before_the_first_point(self):
        assert notes(figure_for(sweep(points=()), PanelSpec("p", "line", "t", "s", "axis:y"), THEME)) == ["Waiting for the first point"]

    def test_a_slice_not_measured_yet(self):
        pinned = PanelSpec("p", "line", "t", "s", "axis:y", slices={"axis:x": 2})
        assert notes(figure_for(sweep(), pinned, THEME)) == ["Not measured yet at this slice"]

    def test_a_monitor_before_its_first_sample(self):
        run = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S], started=1.0)
        assert notes(figure_for(run, PanelSpec("p", "line", "t", "s", TIME), THEME)) == ["Waiting for the first sample"]

    def test_a_plot_that_cannot_show_this_run_says_what_to_do(self):
        assert notes(figure_for(sweep(), PanelSpec("p", "line", "t", "ghost", "axis:y"), THEME)) == [
            "readout 'ghost' is not in this run", "Edit the plot, or remove it."]

    def test_a_plot_that_fails_to_draw_does_not_stop_the_others(self, monkeypatch):
        app = create_app(Client(sweep()))
        app.orchid_state.sync()
        app.orchid_state.add("line", "s", "axis:y")
        panels = app.orchid_state.panels
        real = viewer_app.figure_for

        def flaky(run, panel, theme, view=None):
            if panel.id == panels[0].id:
                raise RuntimeError("boom")
            return real(run, panel, theme, view)

        monkeypatch.setattr(viewer_app, "figure_for", flaky)
        key = next(k for k in app.callback_map if "lp-seen" in k and "lp-graph" in k)
        graphs = [{"type": "lp-graph", "index": p.id} for p in panels]
        reply = app.server.test_client().post("/_dash-update-component", json={
            "output": key, "outputs": [[{"id": g, "property": "figure"} for g in graphs], {"id": "lp-seen", "property": "data"}],
            "inputs": [{"id": "lp-poll", "property": "n_intervals", "value": 1}, {"id": "lp-structure", "property": "data", "value": "x"},
                       {"id": "lp-theme-radio", "property": "value", "value": "orchid"}, {"id": "vev-selection", "property": "data", "value": None},
                       {"id": "lp-plot-width", "property": "data", "value": None}],
            "state": [{"id": "lp-seen", "property": "data", "value": None}], "changedPropIds": ["lp-poll.n_intervals"],
        })
        assert reply.status_code == 200
        response = reply.get_json()["response"]
        figures = [response[json.dumps(g, sort_keys=True, separators=(",", ":"))]["figure"] for g in graphs]
        assert notes(figures[0])[0] == "Could not draw this plot: RuntimeError: boom"
        assert figures[1]["data"][0]["type"] == "scatter"


class TestKeyboardAndTouch:
    def test_segmented_radios_are_hidden_from_sight_not_from_the_keyboard(self):
        app = create_app(Client(sweep()))
        layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json())
        assert '"inputStyle"' not in layout and layout.count('"inputClassName": "lp-sr-radio"') >= 3
        assert ".vev-seg-radio, .lp-sr-radio" in CSS and "clip-path: inset(50%)" in CSS

    def test_one_themed_focus_ring_and_touch_sized_targets(self):
        assert ":focus-visible {\n  outline: 2px solid var(--accent)" in CSS
        assert ".dash-options-list-option:has(input:focus-visible)" in CSS
        assert "@media (pointer: coarse)" in CSS and "inset: -13px -3px" in CSS        # 18 + 2 x 13 = 44 px
