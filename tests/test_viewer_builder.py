"""The plot builder's form logic: which fields a plot type has, sensible defaults, and what changing a
field does to the others. No web code."""

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.viewer.builder import (
    WINDOWS, change_field, draft_args, draft_for, field_names, new_draft, options,
)
from orchid.viewer.model import PanelSpec, make_spec, validate

Z = AxisInfo("z", 0, "T", np.arange(3.0))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
U = ReadoutInfo("u", "scalar")
T = ReadoutInfo("tr", "trace", shape=(6,))
IMG = ReadoutInfo("img", "image", shape=(2, 2))


def cube(readouts=(S, U, T, IMG)):
    return LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=list(readouts))


def line_scan():
    return LiveRun(run_id="r", kind="sweep", name="l", axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[S, T])


def monitor():
    return LiveRun(run_id="m", kind="monitor", name="m", readouts=[S, T])


def valid(run, draft):
    kind, readout, axes, window = draft_args(draft)
    return validate(run, PanelSpec("p", kind, "", readout, axes, {}, window))


class TestFields:
    @pytest.mark.parametrize("kind,fields", [
        ("line", ["kind", "readout", "x"]), ("heatmap", ["kind", "readout", "x", "y"]), ("trace", ["kind", "readout"]),
        ("trace_map", ["kind", "readout", "x"]), ("monitor", ["kind", "readout", "window"]),
    ])
    def test_each_type_shows_the_fields_it_needs(self, kind, fields):
        assert field_names(kind) == fields


class TestNewDraft:
    def test_the_first_plot_type_of_a_run_with_defaults_that_are_valid(self):
        run = cube()
        draft = new_draft(run)
        assert draft["target"] == "new" and draft["kind"] == "line" and draft["readout"] == "s"
        assert valid(run, draft) is None

    def test_a_given_kind_gets_a_matching_readout_and_axes(self):
        run = cube()
        for kind in ("line", "heatmap", "trace", "trace_map"):
            draft = new_draft(run, kind)
            assert valid(run, draft) is None, kind
        assert new_draft(run, "trace")["readout"] == "tr"
        heat = new_draft(run, "heatmap")
        assert (heat["x"], heat["y"]) == ("y", "x")                  # the two innermost axes, as the default panels

    def test_monitor_runs_get_time_series(self):
        draft = new_draft(monitor())
        assert draft["kind"] == "monitor" and valid(monitor(), draft) is None and draft_args(draft)[3] is None

    def test_no_run_no_draft(self):
        assert new_draft(None) is None


class TestChangingFields:
    def test_changing_the_type_keeps_what_still_fits_and_fixes_the_rest(self):
        run = cube()
        draft = new_draft(run, "line")
        draft = change_field(run, draft, "readout", "u")
        draft = change_field(run, draft, "x", "z")
        heat = change_field(run, draft, "kind", "heatmap")
        assert heat["readout"] == "u" and heat["x"] == "z" and valid(run, heat) is None
        trace = change_field(run, heat, "kind", "trace")
        assert trace["readout"] == "tr" and valid(run, trace) is None          # u is not a trace readout

    def test_choosing_the_other_axis_of_a_heatmap_swaps_the_two(self):
        run = cube()
        draft = new_draft(run, "heatmap")                                      # x=y, y=x
        swapped = change_field(run, draft, "x", "x")
        assert (swapped["x"], swapped["y"]) == ("x", "y") and valid(run, swapped) is None
        again = change_field(run, swapped, "y", "x")
        assert (again["x"], again["y"]) == ("y", "x")

    def test_axes_on_the_same_dimension_never_both_chosen(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[
            AxisInfo("a", 0, None, np.arange(3.0)), AxisInfo("b", 0, None, np.arange(3.0)), AxisInfo("c", 1, None, np.arange(4.0)),
            AxisInfo("d", 2, None, np.arange(2.0)),
        ])
        draft = change_field(run, new_draft(run, "heatmap"), "x", "a")
        assert valid(run, draft) is None and draft["y"] in ("c", "d")

    def test_unknown_values_are_ignored_rather_than_stored(self):
        run = cube()
        draft = new_draft(run)
        assert change_field(run, draft, "readout", "ghost")["readout"] == "s"
        assert change_field(run, draft, "x", "ghost")["x"] == draft["x"]
        assert change_field(run, draft, "kind", "sparkle")["kind"] == "line"

    def test_a_change_clears_the_error(self):
        run = cube()
        draft = dict(new_draft(run), error="oops")
        assert change_field(run, draft, "readout", "u").get("error") is None

    def test_the_window_is_a_known_choice(self):
        run = monitor()
        draft = change_field(run, new_draft(run), "window", 60)
        assert draft_args(draft)[3] == 60.0
        assert draft_args(change_field(run, draft, "window", 0))[3] is None
        assert draft_args(change_field(run, draft, "window", 7))[3] == 60.0      # not a choice: unchanged

    def test_the_original_draft_is_not_modified(self):
        run = cube()
        draft = new_draft(run)
        before = dict(draft)
        change_field(run, draft, "kind", "heatmap")
        assert draft == before


class TestEditingAnExistingPanel:
    def test_the_draft_of_a_panel_has_its_values_and_target(self):
        run = cube()
        panel = make_spec(run, "heatmap", "u", ("x", "z"), id="p3")
        draft = draft_for(run, panel)
        assert (draft["target"], draft["kind"], draft["readout"], draft["x"], draft["y"]) == ("p3", "heatmap", "u", "x", "z")
        assert draft_args(draft) == ("heatmap", "u", ("x", "z"), None)

    def test_a_monitor_panel_keeps_its_window(self):
        run = monitor()
        panel = make_spec(run, "monitor", "s", window=300)
        assert draft_args(draft_for(run, panel))[3] == 300.0


class TestOptions:
    def test_choices_follow_the_draft(self):
        run = cube()
        choices = options(run, new_draft(run, "line"))
        assert [o["value"] for o in choices["kind"]] == ["line", "heatmap", "trace", "trace_map"]
        assert [o["value"] for o in choices["readout"]] == ["s", "u"]
        assert [o["value"] for o in choices["x"]] == ["z", "x", "y"]
        assert choices["x"][0]["label"] == "z (T)" and choices["x"][2]["label"] == "y"
        assert choices["readout"][0]["label"] == "s (A)"
        assert [o["value"] for o in options(run, new_draft(run, "trace"))["readout"]] == ["tr"]

    def test_windows(self):
        assert [v for v, _ in WINDOWS][0] == 0 and options(monitor(), new_draft(monitor()))["window"][0]["label"] == "All samples"

    def test_a_line_scan_offers_no_heatmap(self):
        assert "heatmap" not in [o["value"] for o in options(line_scan(), new_draft(line_scan()))["kind"]]
