"""Panel specs: what a panel may show for a run (validation), which axes are free (sliders), which point
of the grid a slice selects (pinned or following the latest point), and building a spec from the builder's fields."""

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.viewer.model import (
    PanelSpec, default_panels, free_axes, grid_axes, kinds_for, make_spec, panel_title, readouts_for,
    panel_summary, resolve_index, slice_notes, validate,
)

Z = AxisInfo("z", 0, "T", np.arange(3.0))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
T = ReadoutInfo("tr", "trace", shape=(6,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(6.0)),))
IMG = ReadoutInfo("img", "image", shape=(2, 2))


def parametric_run():
    """Axes a and b move together on dimension 0; y is dimension 1."""
    return LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[
        AxisInfo("a", 0, None, np.arange(3.0)), AxisInfo("b", 0, None, np.arange(3.0) * 2), AxisInfo("y", 1, None, np.arange(5.0)),
    ])


def cube(readouts=(S, T)):
    return LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=list(readouts), started=1.0)


def line_scan():
    return LiveRun(run_id="r", kind="sweep", name="line", axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[S, T], started=1.0)


def monitor():
    return LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S, T])


def spec(kind, readout, axes=(), **kwargs):
    return PanelSpec("p", kind, "t", readout, tuple(axes), **kwargs)


class TestAxesAndKinds:
    def test_grid_axes_are_one_per_dimension_in_order(self):
        parametric = parametric_run()
        assert [a.name for a in grid_axes(cube())] == ["z", "x", "y"]
        assert [a.name for a in grid_axes(parametric)] == ["a", "y"]

    def test_kinds_depend_on_the_run(self):
        assert kinds_for(cube()) == ["line", "heatmap", "trace", "trace_map"]
        assert kinds_for(line_scan()) == ["line", "trace", "trace_map"]
        assert kinds_for(monitor()) == ["monitor"]
        assert kinds_for(None) == []

    def test_a_line_scan_cannot_have_heatmaps(self):
        assert "heatmap" not in kinds_for(line_scan())

    def test_readouts_offered_by_kind(self):
        run = cube([S, T, IMG])
        assert [r.name for r in readouts_for(run, "line")] == ["s"]
        assert [r.name for r in readouts_for(run, "heatmap")] == ["s"]
        assert [r.name for r in readouts_for(run, "trace")] == ["tr"]
        assert [r.name for r in readouts_for(run, "trace_map")] == ["tr"]
        assert readouts_for(monitor(), "monitor")[0].name == "s"


class TestValidate:
    @pytest.mark.parametrize("panel", [
        spec("line", "s", ["x"]), spec("heatmap", "s", ["y", "x"]), spec("heatmap", "s", ["x", "z"]),
        spec("trace", "tr"), spec("trace_map", "tr", ["z"]),
    ])
    def test_good_panels_on_a_cube(self, panel):
        assert validate(cube(), panel) is None

    def test_good_monitor_panels(self):
        assert validate(monitor(), spec("monitor", "s")) is None
        assert validate(monitor(), spec("monitor", "s", window=30.0)) is None

    @pytest.mark.parametrize("panel,message", [
        (spec("line", "nope", ["x"]), "readout 'nope' is not in this run"),
        (spec("line", "s", ["q"]), "axis 'q' is not in this run"),
        (spec("line", "s", []), "needs 1 axis"),
        (spec("line", "s", ["x", "y"]), "needs 1 axis"),
        (spec("heatmap", "s", ["x"]), "needs 2 axes"),
        (spec("heatmap", "s", ["x", "x"]), "different"),
        (spec("line", "tr", ["x"]), "needs a scalar readout"),
        (spec("trace", "s"), "needs a trace readout"),
        (spec("trace_map", "s", ["x"]), "needs a trace readout"),
        (spec("line", "img", ["x"]), "image"),
        (spec("sparkle", "s", ["x"]), "unknown plot type"),
        (spec("monitor", "s"), "monitor run"),
        (spec("trace", "tr", ["x"]), "takes no axes"),
    ])
    def test_bad_panels_say_why(self, panel, message):
        run = cube([S, T, IMG])
        assert message in validate(run, panel)

    def test_a_sweep_panel_in_a_monitor_run_and_back(self):
        assert "monitor" in validate(monitor(), spec("line", "s", ["x"]))
        assert validate(cube(), spec("monitor", "s")) is not None

    def test_two_axes_on_the_same_dimension_cannot_make_a_heatmap(self):
        parametric = parametric_run()
        assert "same dimension" in validate(parametric, spec("heatmap", "s", ["a", "b"]))

    def test_a_window_is_for_monitors_and_must_be_positive(self):
        assert "window" in validate(cube(), spec("line", "s", ["x"], window=5.0))
        assert "window" in validate(monitor(), spec("monitor", "s", window=0.0))
        assert "window" in validate(monitor(), spec("monitor", "s", window=-3.0))


class TestSlices:
    def test_free_axes_are_the_dimensions_not_plotted(self):
        run = cube()
        assert [a.name for a in free_axes(run, spec("line", "s", ["x"]))] == ["z", "y"]
        assert [a.name for a in free_axes(run, spec("heatmap", "s", ["y", "x"]))] == ["z"]
        assert [a.name for a in free_axes(run, spec("trace", "tr"))] == ["z", "x", "y"]
        assert [a.name for a in free_axes(run, spec("trace_map", "tr", ["x"]))] == ["z", "y"]
        assert free_axes(line_scan(), spec("line", "s", ["x"])) == []

    def test_without_a_pin_a_free_axis_follows_the_latest_point(self):
        run = cube()
        run.set_point((2, 1, 3), {"s": 1.0, "tr": np.zeros(6)})
        index = resolve_index(run, spec("line", "s", ["x"]))
        assert index == (2, slice(None), 3)
        notes = {a.name: (i, follows) for a, i, follows in slice_notes(run, spec("line", "s", ["x"]))}
        assert notes == {"z": (2, True), "y": (3, True)}

    def test_before_any_point_following_means_the_first_index(self):
        assert resolve_index(cube(), spec("line", "s", ["x"])) == (0, slice(None), 0)

    def test_a_pin_holds_while_the_others_follow(self):
        run = cube()
        run.set_point((2, 1, 3), {"s": 1.0, "tr": np.zeros(6)})
        panel = spec("line", "s", ["x"], slices={"z": 0})
        assert resolve_index(run, panel) == (0, slice(None), 3)
        notes = {a.name: (i, follows) for a, i, follows in slice_notes(run, panel)}
        assert notes == {"z": (0, False), "y": (3, True)}

    def test_a_pin_outside_the_axis_is_clamped(self):
        run = cube()
        assert resolve_index(run, spec("line", "s", ["x"], slices={"z": 99, "y": -4})) == (2, slice(None), 0)

    def test_a_pin_on_a_plotted_axis_is_ignored(self):
        assert resolve_index(cube(), spec("line", "s", ["x"], slices={"x": 2})) == (0, slice(None), 0)

    def test_a_trace_panel_has_no_plotted_dimension(self):
        run = cube()
        run.set_point((1, 2, 3), {"s": 1.0, "tr": np.zeros(6)})
        assert resolve_index(run, spec("trace", "tr")) == (1, 2, 3)

    def test_axes_that_share_a_dimension_are_one_slider(self):
        parametric = parametric_run()
        assert [a.name for a in free_axes(parametric, spec("line", "s", ["y"]))] == ["a"]


class TestMakeSpec:
    def test_builds_a_valid_spec_with_title_and_fresh_id(self):
        run = cube()
        panel = make_spec(run, "heatmap", "s", ("y", "x"), existing_ids=["p1", "p2"])
        assert (panel.kind, panel.readout, panel.axes, panel.id) == ("heatmap", "s", ("y", "x"), "p3")
        assert panel.title == "s (A)" and validate(run, panel) is None

    def test_ids_never_reuse_a_removed_one_while_it_is_the_highest(self):
        assert make_spec(cube(), "trace", "tr", existing_ids=["p7", "line:s"]).id == "p8"
        assert make_spec(cube(), "trace", "tr").id == "p1"

    def test_a_given_id_is_kept_for_edits(self):
        assert make_spec(cube(), "trace", "tr", id="p4").id == "p4"

    def test_a_trace_map_names_its_axis_in_the_title(self):
        assert make_spec(cube(), "trace_map", "tr", ("z",)).title == "tr (dB) vs z"

    def test_only_pins_on_free_axes_survive(self):
        panel = make_spec(cube(), "line", "s", ("x",), slices={"z": 1, "x": 3, "ghost": 2, "y": "latest"})
        assert panel.slices == {"z": 1}

    def test_invalid_requests_raise_value_error_with_the_reason(self):
        with pytest.raises(ValueError, match="needs 2 axes"):
            make_spec(cube(), "heatmap", "s", ("x",))
        with pytest.raises(ValueError, match="not in this run"):
            make_spec(cube(), "line", "ghost", ("x",))

    def test_the_monitor_window_is_kept(self):
        panel = make_spec(monitor(), "monitor", "s", window=60)
        assert panel.window == 60.0 and panel.title == "s (A)"


class TestDefaultsStillWork:
    def test_default_panels_are_valid_for_their_run(self):
        for run in (cube(), line_scan(), monitor()):
            for panel in default_panels(run):
                assert validate(run, panel) is None, panel
                assert panel.title == panel_title(run, panel)


class TestPanelSummary:
    @pytest.mark.parametrize("panel,text", [
        (spec("line", "s", ["x"]), "Line · x"),
        (spec("heatmap", "s", ["y", "x"]), "Heatmap · y × x"),
        (spec("trace", "tr"), "Current trace"),
        (spec("trace_map", "tr", ["z"]), "Trace map · z"),
        (spec("monitor", "s"), "Time series"),
        (spec("monitor", "s", window=30.0), "Time series · last 30 s"),
        (spec("monitor", "s", window=60.0), "Time series · last 1 min"),
        (spec("monitor", "s", window=1800.0), "Time series · last 30 min"),
        (spec("monitor", "s", window=90.0), "Time series · last 90 s"),
        (spec("sparkle", "s"), "sparkle"),
    ])
    def test_one_line_per_kind(self, panel, text):
        assert panel_summary(panel) == text
