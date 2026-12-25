"""Panel specs: what can go on a plot's axes (sweep controllers, a readout's own dimensions, time), what a panel may
show for a run (validation), which dimensions get sliders, which point a slice selects (pinned or following the
latest point), and building a spec from the builder's fields."""

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.model import (
    TIME, PanelSpec, default_panels, dims_for, grid_axes, kinds_for, make_spec, panel_summary, panel_title, readouts_for,
    slice_notes, slider_dims, validate,
)

Z = AxisInfo("z", 0, "T", np.arange(3.0))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
T = ReadoutInfo("tr", "trace", shape=(6,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(6.0)),))
IMG = ReadoutInfo("img", "image", shape=(2, 3))


def parametric_run():
    """Axes a and b move together on dimension 0; y is dimension 1."""
    return LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[
        AxisInfo("a", 0, None, np.arange(3.0)), AxisInfo("b", 0, None, np.arange(3.0) * 2), AxisInfo("y", 1, None, np.arange(5.0)),
    ])


def cube(readouts=(S, T)):
    return LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=list(readouts), started=1.0)


def line_scan(readouts=(S, T)):
    return LiveRun(run_id="r", kind="sweep", name="line", axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=list(readouts), started=1.0)


def monitor():
    return LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S, T])


def spec(kind, readout, x=None, y=None, **kwargs):
    return PanelSpec("p", kind, "t", readout, x, y, **kwargs)


def ids(dims):
    return [d.id for d in dims]


class TestDimensionsAndKinds:
    def test_grid_axes_are_one_per_dimension_in_order(self):
        assert [a.name for a in grid_axes(cube())] == ["z", "x", "y"]
        assert [a.name for a in grid_axes(parametric_run())] == ["a", "y"]

    def test_a_sweep_offers_every_controller_the_readouts_own_dimensions_then_stacked_pairs(self):
        stacks = ["stack:z,x", "stack:z,y", "stack:x,z", "stack:x,y", "stack:y,z", "stack:y,x"]
        assert ids(dims_for(cube(), S)) == ["axis:z", "axis:x", "axis:y"] + stacks
        assert ids(dims_for(cube(), T)) == ["axis:z", "axis:x", "axis:y", "dim:freq"] + stacks
        assert ids(dims_for(parametric_run(), S)) == [                  # a and b move together: never stacked
            "axis:a", "axis:b", "axis:y", "stack:a,y", "stack:b,y", "stack:y,a", "stack:y,b"]

    def test_a_monitor_offers_time_then_the_readouts_own_dimensions(self):
        assert ids(dims_for(monitor(), S)) == [TIME]
        assert ids(dims_for(monitor(), T)) == [TIME, "dim:freq"]

    def test_unnamed_dimensions_get_a_position_id_and_a_plain_name(self):
        dims = dims_for(line_scan([IMG]), IMG)
        assert [(d.id, d.name) for d in dims] == [("axis:x", "x"), ("dim:#0", "row"), ("dim:#1", "column")]

    def test_labels_show_units(self):
        assert [d.label for d in dims_for(monitor(), T)] == ["time (s)", "freq (Hz)"]

    def test_kinds_need_one_dimension_for_a_line_and_two_for_a_multiline_or_a_heatmap(self):
        assert kinds_for(cube()) == ["line", "multiline", "heatmap"]
        assert kinds_for(line_scan([S])) == ["line"]
        assert kinds_for(line_scan()) == ["line", "multiline", "heatmap"]   # the trace against x
        assert kinds_for(monitor()) == ["line", "multiline", "heatmap"]     # the trace against time
        assert kinds_for(None) == []

    def test_readouts_offered_by_kind(self):
        assert [r.name for r in readouts_for(line_scan([S, T, IMG]), "line")] == ["s", "tr", "img"]
        assert [r.name for r in readouts_for(line_scan([S, T, IMG]), "heatmap")] == ["tr", "img"]
        assert [r.name for r in readouts_for(monitor(), "heatmap")] == ["tr"]
        assert readouts_for(cube(), "sparkle") == []


class TestValidate:
    @pytest.mark.parametrize("panel", [
        spec("line", "s", "axis:x"), spec("heatmap", "s", "axis:y", "axis:x"), spec("heatmap", "s", "axis:x", "axis:z"),
        spec("line", "tr", "dim:freq"), spec("heatmap", "tr", "dim:freq", "axis:z"), spec("line", "tr", "axis:x"),
        spec("heatmap", "tr", "axis:x", "dim:freq"), spec("line", "s", "axis:x", index_axes=("x",)),
        spec("heatmap", "tr", "dim:freq", "axis:z", index_axes=("x", "y")),
    ])
    def test_good_panels_on_a_cube(self, panel):
        assert validate(cube(), panel) is None

    def test_good_monitor_panels(self):
        for panel in (spec("line", "s", TIME), spec("line", "s", TIME, window=30.0), spec("line", "tr", "dim:freq"),
                      spec("heatmap", "tr", "dim:freq", TIME, window=60.0), spec("heatmap", "tr", TIME, "dim:freq")):
            assert validate(monitor(), panel) is None, panel

    @pytest.mark.parametrize("panel,message", [
        (spec("line", "nope", "axis:x"), "readout 'nope' is not in this run"),
        (spec("line", "s", "axis:q"), "'q' is not an axis of 's' in this run"),
        (spec("line", "s", "dim:freq"), "'freq' is not an axis of 's'"),
        (spec("line", "s"), "choose an x axis"),
        (spec("line", "s", "axis:x", "axis:y"), "a line plot has no y axis"),
        (spec("heatmap", "s", "axis:x"), "a heatmap needs a y axis"),
        (spec("heatmap", "s", "axis:x", "axis:x"), "x and y must be different"),
        (spec("sparkle", "s", "axis:x"), "unknown plot type"),
        (spec("line", "s", TIME), "'time' is not an axis"),
        (spec("line", "s", "axis:x", index_axes=("y",)), "has no y axis to show as an index"),
        (spec("line", "s", "axis:x", window=5.0), "window"),
        (spec("line", "s", "axis:x", component="mag"), "has no components"),
    ])
    def test_bad_panels_say_why(self, panel, message):
        assert message in validate(cube([S, T, IMG]), panel)

    def test_sweep_axes_are_not_in_a_monitor(self):
        assert "not an axis" in validate(monitor(), spec("line", "s", "axis:x"))

    def test_two_axes_on_the_same_dimension_cannot_make_a_heatmap(self):
        assert "same dimension" in validate(parametric_run(), spec("heatmap", "s", "axis:a", "axis:b"))

    def test_a_window_needs_time_on_an_axis_and_must_be_positive(self):
        assert "window" in validate(monitor(), spec("line", "tr", "dim:freq", window=30.0))
        assert "window" in validate(monitor(), spec("line", "s", TIME, window=0.0))
        assert "window" in validate(monitor(), spec("line", "s", TIME, window=-3.0))

    def test_time_cannot_be_an_index(self):
        assert "time cannot be shown as an index" in validate(monitor(), spec("line", "s", TIME, index_axes=("x",)))


class TestSliders:
    def test_every_dimension_not_on_an_axis_gets_one(self):
        run = cube()
        assert ids(slider_dims(run, spec("line", "s", "axis:x"))) == ["axis:z", "axis:y"]
        assert ids(slider_dims(run, spec("heatmap", "s", "axis:y", "axis:x"))) == ["axis:z"]
        assert ids(slider_dims(run, spec("line", "tr", "dim:freq"))) == ["axis:z", "axis:x", "axis:y"]
        assert ids(slider_dims(run, spec("line", "tr", "axis:x"))) == ["axis:z", "axis:y", "dim:freq"]
        assert slider_dims(line_scan(), spec("line", "s", "axis:x")) == []

    def test_a_monitor_has_a_time_slider_when_time_is_not_on_an_axis(self):
        assert ids(slider_dims(monitor(), spec("line", "tr", "dim:freq"))) == [TIME]
        assert ids(slider_dims(monitor(), spec("line", "tr", TIME))) == ["dim:freq"]
        assert slider_dims(monitor(), spec("line", "s", TIME)) == []

    def test_axes_that_share_a_dimension_are_one_slider(self):
        assert ids(slider_dims(parametric_run(), spec("line", "s", "axis:y"))) == ["axis:a"]
        assert ids(slider_dims(parametric_run(), spec("line", "s", "axis:b"))) == ["axis:y"]       # b moves a too

    def test_without_a_pin_a_sweep_axis_follows_the_latest_point(self):
        run = cube()
        run.set_point((2, 1, 3), {"s": 1.0, "tr": np.zeros(6)})
        notes = {d.id: (i, follows) for d, i, follows in slice_notes(run, spec("line", "s", "axis:x"))}
        assert notes == {"axis:z": (2, True), "axis:y": (3, True)}

    def test_before_any_point_following_means_the_first_index(self):
        assert [i for _, i, _ in slice_notes(cube(), spec("line", "s", "axis:x"))] == [0, 0]

    def test_a_pin_holds_while_the_others_follow(self):
        run = cube()
        run.set_point((2, 1, 3), {"s": 1.0, "tr": np.zeros(6)})
        notes = {d.id: (i, f) for d, i, f in slice_notes(run, spec("line", "s", "axis:x", slices={"axis:z": 0}))}
        assert notes == {"axis:z": (0, False), "axis:y": (3, True)}

    def test_a_pin_outside_the_axis_is_clamped(self):
        notes = slice_notes(cube(), spec("line", "s", "axis:x", slices={"axis:z": 99, "axis:y": -4}))
        assert [i for _, i, _ in notes] == [2, 0]

    def test_a_readouts_own_dimension_starts_at_its_first_point_and_never_follows(self):
        notes = slice_notes(cube(), spec("line", "tr", "axis:x"))
        assert [(d.id, i, f) for d, i, f in notes][-1] == ("dim:freq", 0, False)
        notes = slice_notes(cube(), spec("line", "tr", "axis:x", slices={"dim:freq": 4}))
        assert [(d.id, i, f) for d, i, f in notes][-1] == ("dim:freq", 4, False)

    def test_the_time_slider_follows_the_latest_sample(self):
        run = monitor()
        for i in range(3):
            run.append(100.0 + i, {"s": 1.0, "tr": np.zeros(6)})
        assert [(d.id, i, f) for d, i, f in slice_notes(run, spec("line", "tr", "dim:freq"))] == [(TIME, 2, True)]
        pinned = spec("line", "tr", "dim:freq", slices={TIME: 0})
        assert [(i, f) for _, i, f in slice_notes(run, pinned)] == [(0, False)]


class TestMakeSpec:
    def test_builds_a_valid_spec_with_title_and_fresh_id(self):
        run = cube()
        panel = make_spec(run, "heatmap", "s", "axis:y", "axis:x", existing_ids=["p1", "p2"])
        assert (panel.kind, panel.readout, panel.x, panel.y, panel.id) == ("heatmap", "s", "axis:y", "axis:x", "p3")
        assert panel.title == "S map" and validate(run, panel) is None

    def test_ids_never_reuse_a_removed_one_while_it_is_the_highest(self):
        assert make_spec(cube(), "line", "tr", "dim:freq", existing_ids=["p7", "line:s"]).id == "p8"
        assert make_spec(cube(), "line", "tr", "dim:freq").id == "p1"

    def test_a_given_id_is_kept_for_edits(self):
        assert make_spec(cube(), "line", "tr", "dim:freq", id="p4").id == "p4"

    def test_only_pins_on_sliders_survive(self):
        panel = make_spec(cube(), "line", "tr", "axis:x",
                          slices={"axis:z": 1, "axis:x": 3, "ghost": 2, "axis:y": "latest", "dim:freq": 5})
        assert panel.slices == {"axis:z": 1, "dim:freq": 5}

    def test_invalid_requests_raise_value_error_with_the_reason(self):
        with pytest.raises(ValueError, match="needs a y axis"):
            make_spec(cube(), "heatmap", "s", "axis:x")
        with pytest.raises(ValueError, match="not in this run"):
            make_spec(cube(), "line", "ghost", "axis:x")

    def test_the_window_and_index_are_kept(self):
        panel = make_spec(monitor(), "line", "s", TIME, window=60)
        assert panel.window == 60.0 and panel.title == "S vs time"
        assert make_spec(cube(), "heatmap", "s", "axis:y", "axis:x", index_axes=["y", "x", "y"]).index_axes == ("x", "y")


class TestDefaultsStillWork:
    def test_default_panels_are_valid_for_their_run(self):
        for run in (cube(), line_scan(), monitor(), line_scan([S, T, IMG])):
            for panel in default_panels(run):
                assert validate(run, panel) is None, panel
                assert panel.title == panel_title(run, panel)


class TestPanelSummary:
    @pytest.mark.parametrize("panel,text", [
        (spec("line", "s", "axis:x"), "Line · x"),
        (spec("heatmap", "s", "axis:y", "axis:x"), "Heatmap · y × x"),
        (spec("line", "tr", "dim:freq"), "Line · freq"),
        (spec("heatmap", "tr", "dim:freq", "axis:z"), "Heatmap · freq × z"),
        (spec("line", "s", TIME), "Line · time"),
        (spec("line", "s", TIME, window=30.0), "Line · time · last 30 s"),
        (spec("line", "s", TIME, window=60.0), "Line · time · last 1 min"),
        (spec("line", "s", TIME, window=1800.0), "Line · time · last 30 min"),
        (spec("line", "s", TIME, window=90.0), "Line · time · last 90 s"),
        (spec("heatmap", "tr", "dim:freq", "axis:z", index_axes=("x",)), "Heatmap · freq × z · x as index"),
        (spec("sparkle", "s"), "sparkle"),
    ])
    def test_one_line_per_plot(self, panel, text):
        assert panel_summary(panel) == text
