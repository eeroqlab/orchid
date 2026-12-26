"""One readout of a monitor against another: what can go on x, the points drawn (window, thinning, time colours), the
plot form, the card's legend, and saved layouts."""

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer import builder
from orchid.live.viewer.page.plots import _panel_chip
from orchid.live.viewer.figures import MAX_SAMPLES, figure_parts, payload_estimate, sweep_legend
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import (
    TIME, PanelSpec, data_key, default_panels, is_versus, make_spec, plot_title, readout_dims, slice_notes, validate,
)
from orchid.live.viewer.themes import THEMES
from test_viewer_figures import arr

THEME = THEMES["orchid"]
I = ReadoutInfo("current", "scalar", unit="nA")
LOCKIN = ReadoutInfo("lockin", "trace", shape=(2,), unit="V", trailing_dims=(
    TrailingDim("component", data_units=["V", "deg"], values=["X", "Y"]),))
TRACE = ReadoutInfo("tr", "trace", shape=(4,), trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(4.0)),))


def monitor(n=20, status=None):
    run = LiveRun(run_id="m", kind="monitor", name="m", readouts=[I, LOCKIN, TRACE], started=100.0)
    if n:
        t = np.arange(n, dtype=float)
        run.append_many(100.0 + t, {"current": 10 + t, "lockin": np.stack([t, -t], axis=1), "tr": np.zeros((n, 4))})
    return run


def versus(run, **kwargs):
    return make_spec(run, "line", "lockin", "readout:lockin:X", component="Y", **kwargs)


def points(figure):
    trace = figure["data"][0]
    return arr(trace["x"]), arr(trace["y"]), arr(trace["marker"]["color"])


class TestWhatCanGoOnX:
    def test_every_other_number_and_component(self):
        run = monitor()
        ids = [d.id for d in readout_dims(run, run.readouts["lockin"], "Y")]
        assert ids == ["readout:current", "readout:lockin:X"]                       # not itself, not the trace
        assert [d.label for d in readout_dims(run, I, None)] == ["lockin · X (V)", "lockin · Y (deg)"]
        assert readout_dims(run, TRACE, None) == []

    def test_only_for_lines_in_a_monitor(self):
        run = monitor()
        sweep = LiveRun(run_id="s", kind="sweep", name="s", axes=[AxisInfo("V", 0, "V", np.arange(3.0))], readouts=[I, LOCKIN])
        assert readout_dims(sweep, I, None) == []
        assert validate(sweep, PanelSpec("p", "line", "", "current", "readout:lockin:X"))
        assert validate(run, PanelSpec("p", "heatmap", "", "tr", "readout:current", TIME))
        assert "not an axis" in validate(run, PanelSpec("p", "line", "", "current", "readout:gone"))
        assert validate(run, PanelSpec("p", "line", "", "current", "readout:lockin:X", index_axes=("x",)))

    def test_a_new_monitor_still_starts_with_plots_against_time(self):
        assert all(not is_versus(p) for p in default_panels(monitor()))


class TestFigure:
    def test_the_same_samples_on_both_axes_coloured_by_time(self):
        run = monitor()
        figure, note, chip = figure_parts(run, versus(run), THEME)
        x, y, t = points(figure)
        np.testing.assert_array_equal(x, np.arange(20))
        np.testing.assert_array_equal(y, -np.arange(20))
        np.testing.assert_array_equal(t, np.arange(20))
        newest = figure["data"][1]
        assert (arr(newest["x"]), arr(newest["y"])) == ([19.0], [-19.0]) and note is None and chip is None
        assert figure["layout"]["xaxis"]["title"]["text"] == "lockin · X (V)"
        assert figure["layout"]["yaxis"]["title"]["text"] == "lockin · Y (deg)"

    def test_a_number_without_components(self):
        run = monitor()
        x, y, _ = points(figure_parts(run, make_spec(run, "line", "current", "readout:lockin:Y"), THEME)[0])
        np.testing.assert_array_equal(x, -np.arange(20))
        np.testing.assert_array_equal(y, 10 + np.arange(20))

    def test_the_window(self):
        run = monitor()
        assert points(figure_parts(run, versus(run, window=5), THEME)[0])[2].tolist() == [14, 15, 16, 17, 18, 19]

    def test_a_long_monitor_is_thinned_and_keeps_its_points(self):
        run = monitor(2 * MAX_SAMPLES + 1)
        figure, _, chip = figure_parts(run, versus(run), THEME)
        t = points(figure)[2]
        assert chip == "every 3rd sample" and t.size <= MAX_SAMPLES + 1 and t[-1] == 2 * MAX_SAMPLES
        assert (t[:-1] % 3 == 0).all()
        assert "samples" in _panel_chip(run, versus(run), THEME, chip)[0].title
        assert payload_estimate(run, versus(run)) == MAX_SAMPLES * 32

    def test_before_the_first_sample_and_with_a_failed_reading(self):
        empty = monitor(0)
        figure = figure_parts(empty, versus(empty), THEME)[0]
        assert [a["text"] for a in figure["layout"]["annotations"]] == ["Waiting for the first sample"]
        run = monitor(3)
        run.append(103.0, {"current": 1.0, "lockin": [np.nan, 1.0], "tr": np.zeros(4)})
        assert [t["name"] for t in figure_parts(run, versus(run), THEME)[0]["data"]] == ["m"]      # no newest point to mark

    def test_log_axes(self):
        run = monitor()
        figure, _, chip = figure_parts(run, make_spec(run, "line", "current", "readout:lockin:X", scales={"x": "log", "y": "log"}), THEME)
        assert figure["layout"]["xaxis"]["type"] == figure["layout"]["yaxis"]["type"] == "log" and chip == "1 ≤ 0 hidden"

    def test_it_has_no_sliders_and_changes_with_each_sample(self):
        run = monitor()
        panel = versus(run)
        key = data_key(run, panel)
        run.append(200.0, {"current": 1.0, "lockin": [1.0, 2.0], "tr": np.zeros(4)})
        assert slice_notes(run, panel) == [] and data_key(run, panel) != key


class TestCard:
    def test_title_and_legend(self):
        run = monitor()
        title, sub = plot_title(run, versus(run, window=30))
        assert title == "Lockin · Y vs lockin · X" and sub == "lockin · Y vs lockin · X, colored by time · last 30 s"
        legend = sweep_legend(run, versus(run), THEME)
        assert (legend["name"], legend["first"], legend["last"], legend["live"]) == ("t", "00:00.0", "00:19.0", None)
        assert sweep_legend(monitor(1), versus(run), THEME) is None


class TestForm:
    def test_x_offers_time_first_then_the_readouts(self):
        run = monitor()
        draft = builder.new_draft(run, "line")
        values = [o["value"] for o in builder.options(run, draft)["x"]]
        assert values == [TIME, "readout:lockin:X", "readout:lockin:Y"]
        draft = builder.change_field(run, draft, "x", "readout:lockin:X")
        assert "window" in builder.form_fields(run, draft)
        assert [o["value"] for o in builder.scale_options(run, draft, "x")[0]] == ["linear", "log"]      # never by itself
        field = builder.scale_field(run, draft, "x")
        assert (field["scale"], field["auto"], field["checks"]) == ("Linear", False, [])                 # and no index
        assert is_versus(make_spec(run, **builder.draft_args(draft)))

    def test_choosing_the_component_on_x_swaps_the_two(self):
        run = monitor()
        draft = builder.draft_for(run, versus(run))
        draft = builder.change_field(run, draft, "component", "X")
        assert (draft["component"], draft["x"]) == ("X", "readout:lockin:Y")

    def test_another_readout_keeps_x_where_it_can(self):
        run = monitor()
        draft = builder.draft_for(run, versus(run, window=30))
        draft = builder.change_field(run, draft, "readout", "current")
        assert (draft["x"], draft["window"]) == ("readout:lockin:X", 30)
        assert builder.change_field(run, draft, "readout", "tr")["x"] == "dim:freq"
        assert builder.change_field(run, draft, "kind", "heatmap")["x"] == "dim:freq"


def test_it_is_saved(tmp_path):
    run = monitor()
    store = LayoutStore(tmp_path)
    store.save("m", Layout([versus(run, window=30)]))
    panel = store.load("m").panels[0]
    assert (panel.x, panel.component, panel.window) == ("readout:lockin:X", "Y", 30.0) and validate(run, panel) is None
