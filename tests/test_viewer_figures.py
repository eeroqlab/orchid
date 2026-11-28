"""Figures of panels with slices, the trace map and the monitor window."""

import base64

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.plotting._themes import THEMES
from orchid.viewer.figures import figure_for
from orchid.viewer.model import PanelSpec

THEME = THEMES["orchid"]
Z = AxisInfo("z", 0, "T", np.array([10.0, 20.0, 30.0]))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
FREQ = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
T = ReadoutInfo("tr", "trace", shape=(6,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=FREQ),))


def arr(value):
    if isinstance(value, dict):
        out = np.frombuffer(base64.b64decode(value["bdata"]), dtype=np.dtype(value["dtype"]))
        if "shape" in value:
            out = out.reshape([int(n) for n in str(value["shape"]).split(",")])
        return out.astype(float)
    return np.asarray(value, dtype=float)


def cube():
    """A 3x4x5 scan where s = 100 z_index + 10 x_index + y_index, and tr = s + trailing index."""
    run = LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=[S, T], started=1.0)
    for iz in range(3):
        for ix in range(4):
            for iy in range(5):
                value = 100.0 * iz + 10 * ix + iy
                run.set_point((iz, ix, iy), {"s": value, "tr": value + np.arange(6.0)})
    return run


def panel(kind, readout, axes=(), **kwargs):
    return PanelSpec("p", kind, "t", readout, tuple(axes), **kwargs)


def title(fig):
    return fig["layout"].get("title", {}).get("text")


class TestLineAndHeatmapSlices:
    def test_a_line_follows_the_latest_point_in_the_other_axes(self):
        fig = figure_for(cube(), panel("line", "s", ["x"]), THEME)          # latest point is (2, 3, 4)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), X.values)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 10 * np.arange(4) + 4)

    def test_a_pinned_slice_stays_put(self):
        fig = figure_for(cube(), panel("line", "s", ["x"], slices={"z": 0, "y": 2}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 10 * np.arange(4) + 2)

    def test_a_line_along_another_axis(self):
        fig = figure_for(cube(), panel("line", "s", ["z"], slices={"x": 1, "y": 3}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), Z.values)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 100 * np.arange(3) + 13)
        assert fig["layout"]["xaxis"]["title"]["text"] == "z (T)"

    def test_the_title_says_where_the_slice_is(self):
        fig = figure_for(cube(), panel("line", "s", ["x"], slices={"z": 1}), THEME)
        assert title(fig) == "z = 20 T · y = 4 (latest)"

    def test_following_axes_are_marked_latest_and_pinned_ones_are_not(self):
        assert title(figure_for(cube(), panel("line", "s", ["x"], slices={"z": 0, "y": 0}), THEME)) == "z = 10 T · y = 0"
        assert "(latest)" in title(figure_for(cube(), panel("line", "s", ["x"]), THEME))

    def test_no_title_when_there_is_nothing_to_slice(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[S])
        assert title(figure_for(run, panel("line", "s", ["x"]), THEME)) is None

    def test_heatmap_with_the_axes_either_way_round(self):
        run = cube()
        a = figure_for(run, panel("heatmap", "s", ["y", "x"], slices={"z": 1}), THEME)     # y across, x down
        za = arr(a["data"][0]["z"])
        assert za.shape == (4, 5) and za[2, 3] == 100 + 20 + 3
        b = figure_for(run, panel("heatmap", "s", ["x", "y"], slices={"z": 1}), THEME)     # x across, y down (transposed)
        zb = arr(b["data"][0]["z"])
        assert zb.shape == (5, 4) and zb[3, 2] == 100 + 20 + 3
        np.testing.assert_allclose(arr(b["data"][0]["x"]), X.values)
        np.testing.assert_allclose(arr(b["data"][0]["y"]), Y.values)

    def test_heatmap_over_the_outer_and_middle_axes_with_y_slice_following(self):
        fig = figure_for(cube(), panel("heatmap", "s", ["x", "z"]), THEME)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (3, 4) and z[1, 2] == 100 + 20 + 4          # y follows the latest point: index 4

    def test_a_pin_beyond_the_axis_is_clamped_not_an_error(self):
        fig = figure_for(cube(), panel("line", "s", ["x"], slices={"z": 99}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 10 * np.arange(4) + 4)


class TestTraces:
    def test_the_current_trace_follows_the_latest_point(self):
        fig = figure_for(cube(), panel("trace", "tr"), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 34 + np.arange(6.0))
        assert title(fig) == "z = 30 T (latest) · x = 3 V (latest) · y = 4 (latest)"

    def test_a_pinned_trace_shows_that_point_even_if_the_run_moved_on(self):
        fig = figure_for(cube(), panel("trace", "tr", slices={"z": 0, "x": 1, "y": 2}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 12 + np.arange(6.0))

    def test_a_pinned_point_that_is_not_measured_yet_is_an_empty_trace(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[T])
        fig = figure_for(run, panel("trace", "tr", slices={"x": 2}), THEME)
        assert np.isnan(arr(fig["data"][0]["y"])).all()

    def test_trace_map_shows_the_trace_against_a_sweep_axis(self):
        fig = figure_for(cube(), panel("trace_map", "tr", ["x"], slices={"z": 1}), THEME)      # y follows: 4
        (trace,) = fig["data"]
        z = arr(trace["z"])
        assert trace["type"] == "heatmap" and z.shape == (4, 6)
        np.testing.assert_allclose(z[2], 100 + 20 + 4 + np.arange(6.0))
        np.testing.assert_allclose(arr(trace["x"]), FREQ)
        np.testing.assert_allclose(arr(trace["y"]), X.values)
        assert fig["layout"]["xaxis"]["title"]["text"] == "freq (Hz)"
        assert fig["layout"]["yaxis"]["title"]["text"] == "x (V)"
        assert title(fig) == "z = 20 T · y = 4 (latest)"

    def test_trace_map_of_a_line_scan_has_no_slice_title_and_nan_where_not_measured(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[T])
        run.set_point((0,), {"tr": np.ones(6)})
        fig = figure_for(run, panel("trace_map", "tr", ["x"]), THEME)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (3, 6) and (z[0] == 1).all() and np.isnan(z[1:]).all()
        assert title(fig) is None

    def test_a_trace_map_without_axis_values_uses_the_index(self):
        bare = ReadoutInfo("tr", "trace", shape=(3,))
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(2.0))], readouts=[bare])
        fig = figure_for(run, panel("trace_map", "tr", ["x"]), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), [0, 1, 2])
        assert fig["layout"]["xaxis"]["title"]["text"] == "index"


class TestMonitorWindow:
    @staticmethod
    def monitor(n=101):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        for i in range(n):
            run.append(1000.0 + i, {"s": float(i)})
        return run

    def test_all_samples_without_a_window(self):
        fig = figure_for(self.monitor(), panel("monitor", "s"), THEME)
        assert len(arr(fig["data"][0]["x"])) == 101

    def test_a_window_shows_only_the_last_seconds_on_the_same_time_scale(self):
        fig = figure_for(self.monitor(), panel("monitor", "s", window=30.0), THEME)
        x, y = arr(fig["data"][0]["x"]), arr(fig["data"][0]["y"])
        assert x[0] == 70.0 and x[-1] == 100.0 and y[0] == 70.0 and y[-1] == 100.0

    def test_a_window_longer_than_the_run_shows_everything(self):
        fig = figure_for(self.monitor(10), panel("monitor", "s", window=3600.0), THEME)
        assert len(arr(fig["data"][0]["x"])) == 10

    def test_a_window_on_an_empty_monitor(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S])
        assert len(arr(figure_for(run, panel("monitor", "s", window=30.0), THEME)["data"][0]["x"])) == 0


class TestInvalidPanels:
    def test_a_panel_the_run_cannot_show_gives_the_reason(self):
        fig = figure_for(cube(), panel("heatmap", "s", ["x"]), THEME)
        assert "needs 2 axes" in fig["layout"]["annotations"][0]["text"]
        fig = figure_for(cube(), panel("line", "ghost", ["x"]), THEME)
        assert fig["layout"]["annotations"][0]["text"] == "readout 'ghost' is not in this run"


class TestEventMarkers:
    @staticmethod
    def monitor(events):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        for i in range(101):
            run.append(1000.0 + i, {"s": float(i)})
        for t, param, value in events:
            run.add_event(t, param, value)
        return run

    @staticmethod
    def lines(fig):
        return sorted(shape["x0"] for shape in fig["layout"].get("shapes", []) if shape["type"] == "line")

    def test_a_controller_change_is_a_vertical_marker_at_its_time(self):
        run = self.monitor([(1010.0, "Vgt", 0.25), (1050.0, "Vgt", 0.5)])
        fig = figure_for(run, panel("monitor", "s"), THEME)
        assert self.lines(fig) == [10.0, 50.0]
        assert [a["text"] for a in fig["layout"]["annotations"]] == ["Vgt → 0.25", "Vgt → 0.5"]
        assert all(a["x"] in (10.0, 50.0) for a in fig["layout"]["annotations"])

    def test_events_before_the_first_sample_are_not_shown(self):
        fig = figure_for(self.monitor([(990.0, "Vgt", 0.0), (1005.0, "Vgt", 1.0)]), panel("monitor", "s"), THEME)
        assert self.lines(fig) == [5.0]

    def test_a_window_hides_older_markers(self):
        run = self.monitor([(1010.0, "Vgt", 0.25), (1090.0, "Vgt", 0.5)])
        fig = figure_for(run, panel("monitor", "s", window=30.0), THEME)
        assert self.lines(fig) == [90.0]

    def test_values_that_are_not_numbers_are_shown_as_text(self):
        fig = figure_for(self.monitor([(1010.0, "RF", True), (1020.0, "mode", "fast")]), panel("monitor", "s"), THEME)
        assert [a["text"] for a in fig["layout"]["annotations"]] == ["RF → True", "mode → fast"]

    def test_with_very_many_events_the_lines_stay_but_the_labels_go(self):
        run = self.monitor([(1000.0 + i * 0.5, "Vgt", float(i)) for i in range(100)])
        fig = figure_for(run, panel("monitor", "s"), THEME)
        assert len(self.lines(fig)) == 100 and not fig["layout"].get("annotations")

    def test_no_events_no_markers(self):
        fig = figure_for(self.monitor([]), panel("monitor", "s"), THEME)
        assert not fig["layout"].get("shapes") and not fig["layout"].get("annotations")

    def test_a_monitor_without_samples_has_no_markers(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        run.add_event(1005.0, "Vgt", 1.0)
        assert not figure_for(run, panel("monitor", "s"), THEME)["layout"].get("shapes")

    def test_sweeps_have_no_event_markers(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[S])
        assert not figure_for(run, panel("line", "s", ["x"]), THEME)["layout"].get("shapes")
