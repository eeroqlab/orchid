"""Figures of panels: lines and heatmaps over sweep axes and a readout's own dimension, sliders, the monitor window
and the events strip of a line against time."""

import base64

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer.events import DARK_PALETTE, EventsView
from orchid.live.viewer.figures import figure_and_note
from orchid.live.viewer.model import TIME, PanelSpec

THEME = THEMES["orchid"]
Z = AxisInfo("z", 0, "T", np.array([10.0, 20.0, 30.0]))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
FREQ = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
T = ReadoutInfo("tr", "trace", shape=(6,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=FREQ),))

def figure_for(run, panel, theme, view=None):
    """The figure, with the card subtitle's note kept beside it for the tests (``_note``)."""
    figure, note = figure_and_note(run, panel, theme, view)
    return {**figure, "_note": note}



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


def panel(kind, readout, x=None, y=None, **kwargs):
    return PanelSpec("p", kind, "t", readout, x, y, **kwargs)


def title(fig):
    return fig["_note"]


class TestLineAndHeatmapSlices:
    def test_a_line_follows_the_latest_point_in_the_other_axes(self):
        fig = figure_for(cube(), panel("line", "s", "axis:x"), THEME)          # latest point is (2, 3, 4)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), X.values)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 10 * np.arange(4) + 4)

    def test_a_pinned_slice_stays_put(self):
        fig = figure_for(cube(), panel("line", "s", "axis:x", slices={"axis:z": 0, "axis:y": 2}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 10 * np.arange(4) + 2)

    def test_a_line_along_another_axis(self):
        fig = figure_for(cube(), panel("line", "s", "axis:z", slices={"axis:x": 1, "axis:y": 3}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), Z.values)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 100 * np.arange(3) + 13)
        assert fig["layout"]["xaxis"]["title"]["text"] == "z (T)"

    def test_the_title_says_where_the_slice_is(self):
        fig = figure_for(cube(), panel("line", "s", "axis:x", slices={"axis:z": 1}), THEME)
        assert title(fig) == "z = 20 T · y = 4 (latest)"

    def test_following_axes_are_marked_latest_and_pinned_ones_are_not(self):
        assert title(figure_for(cube(), panel("line", "s", "axis:x", slices={"axis:z": 0, "axis:y": 0}), THEME)) == "z = 10 T · y = 0"
        assert "(latest)" in title(figure_for(cube(), panel("line", "s", "axis:x"), THEME))

    def test_no_title_when_there_is_nothing_to_slice(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[S])
        assert title(figure_for(run, panel("line", "s", "axis:x"), THEME)) is None

    def test_heatmap_with_the_axes_either_way_round(self):
        run = cube()
        a = figure_for(run, panel("heatmap", "s", "axis:y", "axis:x", slices={"axis:z": 1}), THEME)     # y across, x down
        za = arr(a["data"][0]["z"])
        assert za.shape == (4, 5) and za[2, 3] == 100 + 20 + 3
        b = figure_for(run, panel("heatmap", "s", "axis:x", "axis:y", slices={"axis:z": 1}), THEME)     # x across, y down (transposed)
        zb = arr(b["data"][0]["z"])
        assert zb.shape == (5, 4) and zb[3, 2] == 100 + 20 + 3
        np.testing.assert_allclose(arr(b["data"][0]["x"]), X.values)
        np.testing.assert_allclose(arr(b["data"][0]["y"]), Y.values)

    def test_heatmap_over_the_outer_and_middle_axes_with_y_slice_following(self):
        fig = figure_for(cube(), panel("heatmap", "s", "axis:x", "axis:z"), THEME)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (3, 4) and z[1, 2] == 100 + 20 + 4          # y follows the latest point: index 4

    def test_a_pin_beyond_the_axis_is_clamped_not_an_error(self):
        fig = figure_for(cube(), panel("line", "s", "axis:x", slices={"axis:z": 99}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 10 * np.arange(4) + 4)


class TestAReadoutsOwnDimension:
    def test_the_current_trace_follows_the_latest_point(self):
        fig = figure_for(cube(), panel("line", "tr", "dim:freq"), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 200 + 34 + np.arange(6.0))
        assert title(fig) == "z = 30 T (latest) · x = 3 V (latest) · y = 4 (latest)"

    def test_a_pinned_trace_shows_that_point_even_if_the_run_moved_on(self):
        fig = figure_for(cube(), panel("line", "tr", "dim:freq", slices={"axis:z": 0, "axis:x": 1, "axis:y": 2}), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), 12 + np.arange(6.0))

    def test_a_pinned_point_that_is_not_measured_yet_is_an_empty_trace(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[T])
        fig = figure_for(run, panel("line", "tr", "dim:freq", slices={"axis:x": 2}), THEME)
        assert np.isnan(arr(fig["data"][0]["y"])).all()

    def test_trace_map_shows_the_trace_against_a_sweep_axis(self):
        fig = figure_for(cube(), panel("heatmap", "tr", "dim:freq", "axis:x", slices={"axis:z": 1}), THEME)      # y follows: 4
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
        fig = figure_for(run, panel("heatmap", "tr", "dim:freq", "axis:x"), THEME)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (3, 6) and (z[0] == 1).all() and np.isnan(z[1:]).all()
        assert title(fig) is None

    def test_a_trace_map_without_axis_values_uses_the_index(self):
        bare = ReadoutInfo("tr", "trace", shape=(3,))
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(2.0))], readouts=[bare])
        fig = figure_for(run, panel("heatmap", "tr", "dim:#0", "axis:x"), THEME)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), [0, 1, 2])
        assert fig["layout"]["xaxis"]["title"]["text"] == "index"


class TestTimeWindow:
    @staticmethod
    def monitor(n=101):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        for i in range(n):
            run.append(1000.0 + i, {"s": float(i)})
        return run

    def test_all_samples_without_a_window(self):
        fig = figure_for(self.monitor(), panel("line", "s", TIME), THEME)
        assert len(arr(fig["data"][0]["x"])) == 101

    def test_a_window_shows_only_the_last_seconds_on_the_same_time_scale(self):
        fig = figure_for(self.monitor(), panel("line", "s", TIME, window=30.0), THEME)
        x, y = arr(fig["data"][0]["x"]), arr(fig["data"][0]["y"])
        assert x[0] == 70.0 and x[-1] == 100.0 and y[0] == 70.0 and y[-1] == 100.0

    def test_a_window_longer_than_the_run_shows_everything(self):
        fig = figure_for(self.monitor(10), panel("line", "s", TIME, window=3600.0), THEME)
        assert len(arr(fig["data"][0]["x"])) == 10

    def test_a_window_on_an_empty_monitor(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S])
        assert len(arr(figure_for(run, panel("line", "s", TIME, window=30.0), THEME)["data"][0]["x"])) == 0


class TestInvalidPanels:
    def test_a_panel_the_run_cannot_show_gives_the_reason(self):
        fig = figure_for(cube(), panel("heatmap", "s", "axis:x"), THEME)
        assert fig["layout"]["annotations"][0]["text"] == "a heatmap needs a y axis"
        fig = figure_for(cube(), panel("line", "ghost", "axis:x"), THEME)
        assert fig["layout"]["annotations"][0]["text"] == "readout 'ghost' is not in this run"


class TestEventStrip:
    """Lines against time: a strip of markers above the trace, guides and chips for the selected events, a now marker."""

    @staticmethod
    def monitor(events, samples=101):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        for i in range(samples):
            run.append(1000.0 + i, {"s": float(i)})
        for t, param, value, *unit in events:
            run.add_event(1000.0 + t, param, value, unit=unit[0] if unit else None)
        return run

    @staticmethod
    def strip(fig):
        (trace,) = [t for t in fig["data"] if t.get("name") == "events"]
        return trace

    @staticmethod
    def guides(fig):
        return [s for s in fig["layout"].get("shapes", []) if s.get("name") == "event-guide"]

    @staticmethod
    def chips(fig):
        return [a for a in fig["layout"].get("annotations", []) if a.get("name") == "event-chip"]

    def figure(self, events, view=None, **panel_options):
        run = self.monitor(events)
        return figure_for(run, panel("line", "s", TIME, **panel_options), THEME, view)

    def test_the_strip_has_a_marker_per_event_at_its_time_with_its_id(self):
        fig = self.figure([(10.0, "Vgt", 0.25, "V"), (50.0, "RF", True), (60.0, "RF", False)])
        strip = self.strip(fig)
        np.testing.assert_allclose(arr(strip["x"]), [10.0, 50.0, 60.0])
        assert list(strip["customdata"]) == [0, 1, 2]
        assert list(strip["marker"]["symbol"]) == ["diamond", "triangle-up", "triangle-down"]

    def test_markers_of_one_controller_share_a_colour_and_rest_a_bit_faded(self):
        fig = self.figure([(10.0, "Vgt", 0.25), (20.0, "RF", True), (30.0, "Vgt", 0.5)])
        marker = self.strip(fig)["marker"]
        assert marker["color"][0] == marker["color"][2] != marker["color"][1]
        assert set(marker["opacity"]) == {0.55} and set(marker["size"]) == {10}

    def test_selected_markers_are_bigger_opaque_and_outlined(self):
        fig = self.figure([(10.0, "Vgt", 0.25), (20.0, "RF", True)], view=EventsView(selected=(1,)))
        marker = self.strip(fig)["marker"]
        assert list(marker["size"]) == [10, 13] and list(marker["opacity"]) == [0.55, 1.0]
        assert list(marker["line"]["width"]) == [0, 1.2]

    def test_the_hover_text_names_the_controller_value_and_time(self):
        fig = self.figure([(18.7, "Vgt", 0.85, "V")])
        text = self.strip(fig)["text"][0]
        assert "Vgt" in text and "0.85 V" in text and "00:18.7" in text

    def test_events_outside_the_shown_range_are_left_out(self):
        fig = self.figure([(-3.0, "a", 1.0), (10.0, "a", 2.0), (90.0, "a", 3.0)], window=30.0)
        np.testing.assert_allclose(arr(self.strip(fig)["x"]), [90.0])
        assert list(self.strip(fig)["customdata"]) == [2]               # ids stay the position in the run

    def test_no_events_an_empty_strip_and_no_guides(self):
        fig = self.figure([])
        assert len(arr(self.strip(fig)["x"])) == 0 and self.guides(fig) == [] and self.chips(fig) == []

    def test_selected_events_get_a_guide_in_their_colour_under_the_trace(self):
        fig = self.figure([(10.0, "Vgt", 0.25), (20.0, "RF", True)], view=EventsView(selected=(0,)))
        (guide,) = self.guides(fig)
        assert guide["x0"] == guide["x1"] == 10.0 and guide["layer"] == "below"
        assert guide["line"]["color"] == self.strip(fig)["marker"]["color"][0] and guide["opacity"] == 0.8

    def test_with_several_selected_the_guides_are_fainter(self):
        fig = self.figure([(10.0, "a", 1.0), (20.0, "b", 2.0)], view=EventsView(selected=(0, 1)))
        assert [g["opacity"] for g in self.guides(fig)] == [0.45, 0.45]

    def test_guides_run_over_the_reading_not_the_strip(self):
        fig = self.figure([(10.0, "a", 1.0)], view=EventsView(selected=(0,)))
        (guide,) = self.guides(fig)
        assert guide["yref"] == "y2 domain" and (guide["y0"], guide["y1"]) == (0, 1)

    def test_chips_label_the_selected_events_when_asked_to(self):
        events = [(10.0, "Vgt", 0.85, "V"), (50.0, "RF", True)]
        fig = self.figure(events, view=EventsView(selected=(0, 1), chips=True, width=964))
        texts = [c["text"] for c in self.chips(fig)]
        assert len(texts) == 2 and "VGT" in texts[0] and "0.85V" in texts[0] and "10.0s" in texts[0]
        assert "RF" in texts[1] and "ON" in texts[1]
        first = self.chips(fig)[0]
        assert first["showarrow"] is True and first["bordercolor"] == self.strip(fig)["marker"]["color"][0]
        assert first["x"] == 10.0 and first["axref"] == "pixel" and first["ay"] < 0

    def test_without_the_chips_flag_there_are_no_chips(self):
        fig = self.figure([(10.0, "a", 1.0)], view=EventsView(selected=(0,), chips=False))
        assert self.chips(fig) == [] and len(self.guides(fig)) == 1

    def test_chips_that_would_touch_are_stacked_and_the_overflow_is_counted(self):
        events = [(10.0 + 0.2 * i, "a", float(i)) for i in range(5)]
        fig = self.figure(events, view=EventsView(selected=tuple(range(5)), chips=True, width=964))
        rises = sorted({c["ay"] for c in self.chips(fig)})
        assert len(self.chips(fig)) == 3 and len(rises) == 3 and rises[1] - rises[0] == rises[2] - rises[1] == 26
        notes = [a["text"] for a in fig["layout"]["annotations"] if a.get("name") != "event-chip"]
        assert any("+2" in t for t in notes)

    def test_the_top_margin_grows_with_the_rows_of_chips(self):
        plain = self.figure([(10.0, "a", 1.0)])["layout"]["margin"]["t"]
        one = self.figure([(10.0, "a", 1.0)], view=EventsView(selected=(0,), chips=True, width=964))["layout"]["margin"]["t"]
        events = [(10.0 + 0.2 * i, "a", float(i)) for i in range(3)]
        three = self.figure(events, view=EventsView(selected=(0, 1, 2), chips=True, width=964))["layout"]["margin"]["t"]
        assert plain < one < three

    def test_the_now_marker_sits_at_the_last_sample(self):
        fig = self.figure([])
        now = [t for t in fig["data"] if t.get("name") == "now"][0]
        assert arr(now["x"])[0] == 100.0 and arr(now["y"])[0] == 100.0
        assert any(s.get("x0") == 100.0 and s["line"]["color"] == THEME["live"] for s in fig["layout"]["shapes"])   # live, not accent

    def test_the_time_axis_follows_the_window_and_cannot_be_zoomed(self):
        fig = self.figure([], window=30.0)
        assert list(fig["layout"]["xaxis2"]["range"]) == [70.0, 100.0] and fig["layout"]["xaxis2"]["fixedrange"] is True
        assert list(self.figure([])["layout"]["xaxis2"]["range"]) == [0.0, 100.0]

    def test_the_strip_and_the_reading_share_the_time_axis(self):
        fig = self.figure([(10.0, "a", 1.0)])
        assert fig["layout"]["xaxis"]["matches"] == "x2"

    def test_the_reading_is_still_the_first_trace(self):
        fig = self.figure([(10.0, "a", 1.0)])
        assert fig["data"][0].get("name") != "events" and len(arr(fig["data"][0]["x"])) == 101

    def test_sweeps_have_no_strip(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[AxisInfo("x", 0, "V", np.arange(3.0))], readouts=[S])
        fig = figure_for(run, panel("line", "s", "axis:x"), THEME)
        assert not [t for t in fig["data"] if t.get("name") == "events"]

    def test_a_dark_theme_uses_the_lighter_colours(self):
        fig = figure_for(self.monitor([(10.0, "a", 1.0)]), panel("line", "s", TIME), THEMES["console"])
        assert self.strip(fig)["marker"]["color"][0] in DARK_PALETTE

    def test_a_monitor_without_samples_still_draws(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=1000.0)
        run.add_event(1005.0, "a", 1.0)
        fig = figure_for(run, panel("line", "s", TIME), THEME, EventsView(selected=(0,), chips=True, width=900))
        assert len(arr(fig["data"][0]["x"])) == 0
