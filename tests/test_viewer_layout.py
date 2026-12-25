"""Saved layouts (per procedure name, under ~/.orchid/viewer/) and the viewer's state: which panels are
on screen, what happens when a run starts, edits, and what is saved."""

import json
import os

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import TIME, PanelSpec, default_panels, validate
from orchid.live.viewer.state import ViewerState

Z = AxisInfo("z", 0, "T", np.arange(3.0))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
U = ReadoutInfo("u", "scalar")


class FakeClient:
    def __init__(self, run=None):
        self.run = run
        self.connected, self.stops = True, 0

    def send_stop(self):
        if self.connected:
            self.stops += 1
        return self.connected


def cube(name="cube", run_id="r1", readouts=(S, U), axes=(Z, X, Y)):
    return LiveRun(run_id=run_id, kind="sweep", name=name, axes=list(axes), readouts=list(readouts), started=1.0)


def spec(kind, readout, x=None, y=None, **kwargs):
    return PanelSpec(kwargs.pop("id", "p1"), kind, "", readout, x, y, **kwargs)


@pytest.fixture
def store(tmp_path):
    return LayoutStore(tmp_path / "viewer")


class TestStore:
    def test_a_layout_survives_a_round_trip(self, store):
        layout = Layout([spec("line", "s", "axis:x", slices={"axis:z": 1}), spec("heatmap", "u", "axis:y", "axis:x", id="p2")],
                        arrangement="g2x2")
        assert store.save("my scan", layout) is None
        loaded = store.load("my scan")
        assert loaded.arrangement == "g2x2"
        assert [(p.id, p.kind, p.readout, p.x, p.y, p.slices) for p in loaded.panels] == [
            ("p1", "line", "s", "axis:x", None, {"axis:z": 1}), ("p2", "heatmap", "u", "axis:y", "axis:x", {}),
        ]

    def test_the_monitor_window_is_saved(self, store):
        store.save("m", Layout([spec("line", "s", TIME, window=30.0)]))
        assert store.load("m").panels[0].window == 30.0

    def test_an_unknown_name_has_no_layout(self, store):
        assert store.load("never saved") is None

    def test_layouts_of_different_names_are_independent(self, store):
        store.save("a", Layout([spec("line", "s", "axis:x")]))
        store.save("b", Layout([]))
        assert len(store.load("a").panels) == 1 and store.load("b").panels == []

    @pytest.mark.parametrize("content", ["not json", "[]", "{}", '{"version": 99, "panels": []}', '{"version": 1}'])
    def test_a_damaged_or_foreign_file_is_no_layout(self, store, content):
        store.save("x", Layout([]))
        store.path_for("x").write_text(content)
        assert store.load("x") is None

    def test_a_bad_entry_is_skipped_and_the_rest_kept(self, store):
        store.save("x", Layout([]))
        good = {"id": "p1", "kind": "line", "readout": "s", "axes": ["x"], "slices": {"z": 1}}
        store.path_for("x").write_text(json.dumps({"version": 1, "columns": 2, "panels": [
            good, {"id": "p2"}, "junk", {**good, "id": "p3", "axes": "x"}, {**good, "id": "p4", "slices": {"z": "latest"}},
            {**good, "id": "p5", "window": "soon"},
        ]}))
        assert [p.id for p in store.load("x").panels] == ["p1"]

    def test_an_unknown_or_missing_layout_falls_back_to_main_plus_two_right(self, store):
        store.save("x", Layout([]))
        store.path_for("x").write_text(json.dumps({"version": 2, "layout": "nine-by-nine", "panels": []}))
        assert store.load("x").arrangement == "main2r"
        store.path_for("x").write_text(json.dumps({"version": 1, "columns": 1, "panels": []}))     # before the layout picker
        assert store.load("x").arrangement == "main2r"

    def test_names_cannot_escape_the_folder_or_collide(self, store):
        for name in ["../escape", "a/b", "a b", "a_b", "", "x" * 500, "é ü"]:
            path = store.path_for(name)
            assert path.parent == store.directory and path.suffix == ".json"
            assert len(path.name) < 100
        assert store.path_for("a b") != store.path_for("a_b")
        assert store.path_for("a b") == store.path_for("a b")

    def test_saving_leaves_no_temporary_files(self, store):
        store.save("x", Layout([spec("line", "s", "axis:x")]))
        store.save("x", Layout([]))
        assert [p.suffix for p in store.directory.iterdir()] == [".json"]

    def test_a_folder_that_cannot_be_written_gives_a_message_not_an_error(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("in the way")
        message = LayoutStore(blocker / "viewer").save("x", Layout([]))
        assert message and "layout" in message

    def test_the_default_folder_is_under_the_orchid_home(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
        LayoutStore().save("x", Layout([]))
        assert (tmp_path / "home" / "viewer").is_dir()


class TestStateWhenARunStarts:
    def test_no_run_no_panels(self, store):
        state = ViewerState(FakeClient(), store)
        state.sync()
        assert state.panels == [] and state.notes == []

    def test_a_new_run_without_a_saved_layout_gets_the_defaults(self, store):
        run = cube()
        state = ViewerState(FakeClient(run), store)
        assert state.sync() is True
        assert [p.id for p in state.panels] == [p.id for p in default_panels(run)] and state.arrangement == "main2r"

    def test_syncing_again_changes_nothing(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        version = (state.version, state.structure_version)
        assert state.sync() is False and (state.version, state.structure_version) == version

    def test_the_same_run_arriving_again_keeps_the_panels(self, store):
        client = FakeClient(cube())
        state = ViewerState(client, store)
        state.sync()
        state.remove(state.panels[0].id)
        client.run = cube()                             # a resync replaces the object, not the run
        assert state.sync() is False and len(state.panels) == 1

    def test_a_saved_layout_is_used_for_the_next_run_of_that_name(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        state.update(state.panels[0].id, "line", "s", "axis:x")
        state.set_layout("cols3")
        client.run = cube(run_id="r2")
        assert state.sync() is True
        assert [(p.kind, p.readout, p.x) for p in state.panels][0] == ("line", "s", "axis:x")
        assert state.arrangement == "cols3" and state.notes == []

    def test_a_fresh_state_object_finds_the_layout_a_previous_viewer_saved(self, store):
        first = ViewerState(FakeClient(cube()), store)
        first.sync()
        first.remove(first.panels[0].id)
        second = ViewerState(FakeClient(cube(run_id="other")), store)
        second.sync()
        assert len(second.panels) == len(first.panels)

    def test_other_names_have_their_own_layouts(self, store):
        client = FakeClient(cube("one"))
        state = ViewerState(client, store)
        state.sync()
        state.remove(state.panels[0].id)
        client.run = cube("two", run_id="r2")
        state.sync()
        assert len(state.panels) == len(default_panels(client.run))

    def test_panels_that_do_not_fit_the_new_run_are_left_out_with_a_note(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        state.add("line", "u", "axis:x")
        state.add("line", "s", "axis:x")
        client.run = cube(run_id="r2", readouts=(S,))               # u is gone
        state.sync()
        assert "u" not in [p.readout for p in state.panels]
        assert all(validate(client.run, p) is None for p in state.panels)
        assert any("'u'" in note for note in state.notes)

    def test_if_nothing_fits_the_defaults_are_used_with_a_note(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        for p in list(state.panels):
            state.remove(p.id)
        state.add("heatmap", "u", "axis:y", "axis:x")
        client.run = cube(run_id="r2", readouts=(S,))
        state.sync()
        assert [p.id for p in state.panels] == [p.id for p in default_panels(client.run)]
        assert state.notes and "default" in state.notes[-1]

    def test_a_layout_with_no_panels_stays_empty(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        for p in list(state.panels):
            state.remove(p.id)
        client.run = cube(run_id="r2")
        state.sync()
        assert state.panels == [] and state.notes == []

    def test_the_notes_belong_to_one_run(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        state.add("line", "u", "axis:x")
        client.run = cube(run_id="r2", readouts=(S,))
        state.sync()
        assert state.notes
        client.run = cube(run_id="r3", readouts=(S, U))
        state.sync()
        assert state.notes == []

    def test_a_pin_the_new_run_cannot_honour_is_dropped_silently(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        state.add("line", "s", "axis:x")
        state.set_slice(state.panels[-1].id, "axis:z", 2)
        smaller = AxisInfo("z", 0, "T", np.arange(2.0))
        client.run = cube(run_id="r2", axes=(smaller, X, Y))
        state.sync()
        panel = state.panels[-1]
        assert validate(client.run, panel) is None and "axis:z" not in panel.slices


class TestEditing:
    def make(self, store, run=None):
        client = FakeClient(run or cube())
        state = ViewerState(client, store)
        state.sync()
        return state, client

    def test_add_gives_a_valid_panel_with_a_fresh_id_and_saves(self, store):
        state, client = self.make(store)
        before = {p.id for p in state.panels}
        panel = state.add("line", "s", "axis:x")
        assert panel.id not in before and state.panels[-1] == panel
        assert store.load("cube").panels[-1].id == panel.id

    def test_add_with_a_bad_request_raises_and_changes_nothing(self, store):
        state, _ = self.make(store)
        version = state.version
        with pytest.raises(ValueError, match="needs a y axis"):
            state.add("heatmap", "s", "axis:x")
        assert state.version == version

    def test_update_keeps_the_id_and_position_and_compatible_pins(self, store):
        state, _ = self.make(store)
        first = state.add("line", "s", "axis:x")
        state.add("heatmap", "u", "axis:y", "axis:x")
        state.set_slice(first.id, "axis:z", 2)
        state.set_slice(first.id, "axis:y", 1)
        changed = state.update(first.id, "line", "u", "axis:y")           # y is shown now, z stays free
        assert changed.id == first.id and changed.readout == "u"
        assert changed.slices == {"axis:z": 2}
        assert [p.id for p in state.panels].index(first.id) == len(default_panels(cube()))

    def test_update_of_an_unknown_panel_is_an_error(self, store):
        state, _ = self.make(store)
        with pytest.raises(KeyError):
            state.update("nope", "line", "s", "axis:x")

    def test_remove(self, store):
        state, _ = self.make(store)
        victim = state.panels[0].id
        state.remove(victim)
        assert victim not in [p.id for p in state.panels]
        assert victim not in [p.id for p in store.load("cube").panels]
        state.remove("already gone")                                 # harmless

    def test_the_layout_is_one_of_the_nine_and_is_saved_without_redrawing(self, store):
        state, _ = self.make(store)
        versions = (state.version, state.structure_version)
        assert state.set_layout("g3x2") is True and state.set_layout("g3x2") is False
        assert state.arrangement == "g3x2" and store.load("cube").arrangement == "g3x2"
        assert (state.version, state.structure_version) == versions        # only the cards move
        with pytest.raises(ValueError, match="unknown layout"):
            state.set_layout("4x4")

    def test_duplicate_puts_a_copy_right_after_the_plot(self, store):
        state, _ = self.make(store)
        first = state.panels[0]
        copy = state.duplicate(first.id)
        ids = [p.id for p in state.panels]
        assert ids[1] == copy.id and copy.id not in [first.id] and (copy.kind, copy.x, copy.y) == (first.kind, first.x, first.y)
        assert [p.id for p in store.load("cube").panels] == ids

    def test_reset_brings_back_the_defaults_and_saves_them(self, store):
        state, client = self.make(store)
        state.remove(state.panels[0].id)
        state.add("line", "s", "axis:x")
        state.reset()
        assert [p.id for p in state.panels] == [p.id for p in default_panels(client.run)]
        assert [p.id for p in store.load("cube").panels] == [p.id for p in state.panels]

    def test_editing_without_a_run_is_refused(self, store):
        state = ViewerState(FakeClient(), store)
        with pytest.raises(ValueError, match="no run"):
            state.add("line", "s", "axis:x")

    def test_a_failing_save_is_reported_not_raised(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("x")
        state = ViewerState(FakeClient(cube()), LayoutStore(blocker / "v"))
        state.sync()
        state.set_layout("single")
        assert state.arrangement == "single" and state.error


class TestSlicesAndVersions:
    def make(self, store):
        client = FakeClient(cube())
        state = ViewerState(client, store)
        state.sync()
        panel = state.add("line", "s", "axis:x")
        return state, panel

    def test_pinning_and_following_again(self, store):
        state, panel = self.make(store)
        assert state.set_slice(panel.id, "axis:z", 1) is True
        assert state.panel(panel.id).slices == {"axis:z": 1}
        assert store.load("cube").panels[-1].slices == {"axis:z": 1}
        assert state.set_slice(panel.id, "axis:z", None) is True
        assert state.panel(panel.id).slices == {}

    def test_setting_the_same_slice_again_changes_nothing(self, store):
        state, panel = self.make(store)
        state.set_slice(panel.id, "axis:z", 1)
        version = state.version
        assert state.set_slice(panel.id, "axis:z", 1) is False and state.version == version
        assert state.set_slice(panel.id, "axis:y", None) is False

    def test_a_pin_is_clamped_to_the_axis(self, store):
        state, panel = self.make(store)
        state.set_slice(panel.id, "axis:z", 99)
        assert state.panel(panel.id).slices == {"axis:z": 2}
        state.set_slice(panel.id, "axis:z", -5)
        assert state.panel(panel.id).slices == {"axis:z": 0}

    @pytest.mark.parametrize("axis", ["axis:x", "ghost"])
    def test_only_free_axes_can_be_pinned(self, store, axis):
        state, panel = self.make(store)
        with pytest.raises(ValueError, match="slider"):
            state.set_slice(panel.id, axis, 1)

    def test_a_slice_changes_the_data_version_but_not_the_structure(self, store):
        state, panel = self.make(store)
        structure, version = state.structure_version, state.version
        state.set_slice(panel.id, "axis:z", 1)
        assert state.structure_version == structure and state.version > version

    def test_edits_change_both_versions(self, store):
        state, panel = self.make(store)
        structure, version = state.structure_version, state.version
        state.add("line", "s", "axis:x")
        assert state.structure_version > structure and state.version > version

    def test_panels_are_returned_as_copies(self, store):
        state, _ = self.make(store)
        state.panels.clear()
        assert state.panels


class TestHiddenReadouts:
    def test_the_hidden_list_survives_a_round_trip_and_defaults_to_empty(self, store):
        store.save("x", Layout([], hidden=["u", "s"]))
        assert store.load("x").hidden == ["u", "s"]
        store.save("y", Layout([]))
        assert store.load("y").hidden == []

    @pytest.mark.parametrize("bad", ["s", [1, 2], {"a": 1}, None, ["s", 3]])
    def test_a_damaged_hidden_entry_is_ignored(self, store, bad):
        store.save("x", Layout([spec("line", "s", "axis:x")], hidden="axis:s"))
        data = json.loads(store.path_for("x").read_text())
        data["rail_hidden"] = bad
        store.path_for("x").write_text(json.dumps(data))
        loaded = store.load("x")
        assert loaded.hidden == [] and len(loaded.panels) == 1

    def test_state_starts_with_nothing_hidden(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        assert state.hidden_readouts == []

    def test_hiding_saves_and_bumps_only_the_data_version(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        structure, version = state.structure_version, state.version
        assert state.set_rail_hidden(["u"]) is True
        assert state.hidden_readouts == ["u"] and store.load("cube").hidden == ["u"]
        assert state.structure_version == structure and state.version > version
        assert state.set_rail_hidden(["u"]) is False

    def test_names_are_kept_once_and_in_order_and_junk_is_dropped(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        state.set_rail_hidden(["u", "s", "u", "", None, 3])
        assert state.hidden_readouts == ["u", "s"]

    def test_the_next_run_of_that_name_keeps_them_hidden(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        state.sync()
        state.set_rail_hidden(["u"])
        client.run = cube(run_id="r2")
        state.sync()
        assert state.hidden_readouts == ["u"]

    def test_another_name_starts_with_everything_shown(self, store):
        client = FakeClient(cube("one"))
        state = ViewerState(client, store)
        state.sync()
        state.set_rail_hidden(["u"])
        client.run = cube("two", run_id="r2")
        state.sync()
        assert state.hidden_readouts == []

    def test_editing_plots_keeps_the_hidden_readouts_in_the_file(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        state.set_rail_hidden(["u"])
        state.add("line", "s", "axis:x")
        assert store.load("cube").hidden == ["u"]

    def test_resetting_the_plots_does_not_touch_the_rail(self, store):
        state = ViewerState(FakeClient(cube()), store)
        state.sync()
        state.set_rail_hidden(["u"])
        state.reset()
        assert state.hidden_readouts == ["u"]

    def test_hiding_without_a_run_is_refused(self, store):
        with pytest.raises(ValueError, match="no run"):
            ViewerState(FakeClient(), store).set_rail_hidden(["u"])


class TestStopRequests:
    def test_a_request_is_sent_and_remembered_for_that_run(self, store):
        client = FakeClient(cube(run_id="r1"))
        state = ViewerState(client, store)
        assert state.request_stop() is True
        assert client.stops == 1 and state.stop_requested == "r1"

    def test_a_request_that_cannot_be_sent_is_not_remembered(self, store):
        client = FakeClient(cube())
        client.connected = False
        state = ViewerState(client, store)
        assert state.request_stop() is False and state.stop_requested is None

    def test_no_run_nothing_to_stop(self, store):
        client = FakeClient()
        state = ViewerState(client, store)
        assert state.request_stop() is False and client.stops == 0

    def test_a_finished_run_is_not_stopped_again(self, store):
        run = cube()
        run.finish("completed")
        client = FakeClient(run)
        assert ViewerState(client, store).request_stop() is False and client.stops == 0
