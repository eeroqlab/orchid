"""What the viewer shows, decided without Dash: connection summary, header texts, default panels, figures."""

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.figures import empty_figure, figure_for
from orchid.live.viewer.model import (
    PanelSpec, data_dir_parts, default_panels, elapsed_clock, elapsed_text, shown_elapsed, summarize,
)
from orchid.live.viewer.themes import THEMES


def arr(value):
    """A figure array as the browser receives it: plain list, or plotly's base64 typed-array form."""
    if isinstance(value, dict):
        import base64
        out = np.frombuffer(base64.b64decode(value["bdata"]), dtype=np.dtype(value["dtype"]))
        if "shape" in value:
            out = out.reshape([int(n) for n in str(value["shape"]).split(",")])
        return out.astype(float)
    return np.asarray(value, dtype=float)


class FakeClient:
    def __init__(self, connection="connected", run=None, error=None, info=None):
        self.connection, self.run, self.error, self.info = connection, run, error, info or {}


def sweep(axes, readouts, **kwargs):
    return LiveRun(run_id="r", kind="sweep", name="scan", axes=axes, readouts=readouts, started=1000.0, **kwargs)


X = AxisInfo("x", 0, "V", np.linspace(0, 1, 4))
Y = AxisInfo("y", 1, "mV", np.linspace(0, 3, 3))
Z = AxisInfo("z", 0, None, np.arange(2.0))
S = ReadoutInfo("s", "scalar", unit="A")
T = ReadoutInfo("tr", "trace", shape=(5,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(5.0) * 10),))
IMG = ReadoutInfo("img", "image", shape=(3, 5))


class TestSummary:
    def test_not_connected_says_how_to_start_the_endpoint(self):
        s = summarize(FakeClient("disconnected"))
        assert s.state == "disconnected" and s.dot == "mute"
        assert "bench.serve()" in s.detail

    def test_connecting(self):
        assert summarize(FakeClient("connecting")).state == "connecting"

    def test_refused_shows_the_servers_reason(self):
        s = summarize(FakeClient("disconnected", error="the server refused the connection: wrong token"))
        assert s.state == "refused" and s.dot == "err" and "wrong token" in s.detail

    def test_connected_without_a_run_waits(self):
        s = summarize(FakeClient("connected"))
        assert s.state == "waiting" and s.label == "Waiting for a run" and s.dot == "idle"

    @pytest.mark.parametrize("status,label,dot", [
        ("completed", "Done", "ok"), ("stopped", "Stopped", "idle"),
        ("error", "Failed", "err"), ("interrupted", "Interrupted", "err"),
    ])
    def test_finished_runs(self, status, label, dot):
        run = sweep([X], [S])
        run.finish(status)
        s = summarize(FakeClient("connected", run))
        assert (s.state, s.label, s.dot) == ("finished", label, dot)

    def test_a_running_run_pulses(self):
        s = summarize(FakeClient("connected", sweep([X], [S])))
        assert (s.state, s.label, s.dot) == ("running", "Running", "pulse")

    def test_a_disconnected_viewer_keeps_showing_the_last_run_but_says_so(self):
        run = sweep([X], [S])
        run.finish("completed")
        s = summarize(FakeClient("disconnected", run))
        assert s.state == "disconnected" and s.run_label == "Done"
        assert s.label == "Not connected" and s.detail.startswith("Showing the last run")

    def test_a_run_cut_off_by_a_lost_connection_says_so(self):
        s = summarize(FakeClient("disconnected", sweep([X], [S])))
        assert s.run_label == "Running" and "still going" in s.detail

    def test_the_run_name_is_not_needed_for_the_summary_of_an_idle_viewer(self):
        assert summarize(FakeClient("connected")).run_label is None


class TestHeaderTexts:
    def test_elapsed_of_a_running_run_counts_from_the_start(self):
        assert elapsed_text(sweep([X], [S]), now=1000.0 + 75) == "01:15"

    def test_elapsed_of_a_finished_run_stops_counting(self):
        run = sweep([X], [S])
        run.finish("completed", finished=1000.0 + 3725)
        assert elapsed_text(run, now=1e9) == "1:02:05"

    @pytest.mark.parametrize("run", [None, "unstarted"])
    def test_no_elapsed_without_a_start(self, run):
        if run == "unstarted":
            run = LiveRun(run_id="r", kind="sweep", name="n", axes=[X], readouts=[S])
        assert elapsed_text(run, now=5.0) == "--:--"

    def test_a_clock_that_runs_behind_does_not_show_negative_time(self):
        assert elapsed_text(sweep([X], [S]), now=900.0) == "00:00"

    def test_elapsed_is_live_while_connected_and_frozen_at_the_last_update_when_not(self):
        run = sweep([X], [S])
        client = FakeClient("connected", run)
        client.last_update = 1030.0
        assert shown_elapsed(client, now=1100.0) == "01:40"
        client.connection = "disconnected"
        assert shown_elapsed(client, now=1100.0) == "00:30"

    def test_the_page_clock_gets_start_end_and_the_server_time(self):
        run = sweep([X], [S])
        client = FakeClient("connected", run)
        client.last_update = 1030.0
        assert elapsed_clock(client, now=1100.0) == {"start": 1000.0, "end": None, "now": 1100.0}        # it counts
        client.connection = "disconnected"
        assert elapsed_clock(client, now=1100.0)["end"] == 1030.0                                         # frozen
        run.finish("completed", finished=1050.0)
        assert elapsed_clock(client, now=1100.0)["end"] == 1050.0
        assert elapsed_clock(FakeClient("connected"), now=5.0) == {"start": None, "end": None, "now": 5.0}

    def test_data_dir_is_split_into_parent_and_leaf_with_home_abbreviated(self, tmp_path):
        home = str(tmp_path)
        assert data_dir_parts(str(tmp_path / "data" / "run_1"), home=home) == ("~/data/", "run_1")
        assert data_dir_parts("/elsewhere/a/run_2", home=home) == ("/elsewhere/a/", "run_2")

    def test_no_data_dir_means_nothing_to_show_and_empty_means_not_saving(self):
        assert data_dir_parts(None) is None
        assert data_dir_parts("") == "not saving"


class TestDefaultPanels:
    def test_a_1d_sweep_gets_a_line_per_scalar_readout(self):
        panels = default_panels(sweep([X], [S, ReadoutInfo("t", "scalar")]))
        assert [(p.kind, p.readout, p.x, p.y) for p in panels] == [("line", "s", "axis:x", None), ("line", "t", "axis:x", None)]

    def test_a_2d_sweep_gets_heatmaps_with_the_inner_axis_on_x(self):
        (panel,) = default_panels(sweep([X, Y], [S]))
        assert (panel.kind, panel.readout, panel.x, panel.y) == ("heatmap", "s", "axis:y", "axis:x")

    def test_a_3d_sweep_shows_the_last_two_axes(self):
        (panel,) = default_panels(sweep([Z, AxisInfo("x", 1, "V", np.arange(4.0)), AxisInfo("y", 2, None, np.arange(3.0))], [S]))
        assert (panel.kind, panel.x, panel.y) == ("heatmap", "axis:y", "axis:x")

    def test_a_trace_readout_gets_a_line_against_its_own_axis(self):
        panels = default_panels(sweep([X], [S, T]))
        assert [(p.kind, p.readout, p.x) for p in panels] == [("line", "s", "axis:x"), ("line", "tr", "dim:freq")]

    def test_an_image_readout_gets_a_heatmap_of_its_two_dimensions(self):
        panels = default_panels(sweep([X], [S, IMG]))
        assert [(p.kind, p.readout, p.x, p.y) for p in panels] == [("line", "s", "axis:x", None), ("heatmap", "img", "dim:#1", "dim:#0")]

    def test_a_monitor_gets_a_line_against_time_per_scalar_and_the_latest_trace(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S, T])
        assert [(p.kind, p.readout, p.x) for p in default_panels(run)] == [("line", "s", "time"), ("line", "tr", "dim:freq")]

    def test_there_are_at_most_six_and_ids_are_unique_and_stable(self):
        many = [ReadoutInfo(f"r{i}", "scalar") for i in range(9)]
        panels = default_panels(sweep([X], many))
        assert len(panels) == 6 and len({p.id for p in panels}) == 6
        assert [p.id for p in default_panels(sweep([X], many))] == [p.id for p in panels]

    def test_no_run_no_panels(self):
        assert default_panels(None) == []

    def test_titles_say_what_the_plot_is(self):
        (panel,) = default_panels(sweep([X], [S]))
        assert panel.title == "S vs x"


def filled(run, points):
    for index, values in points:
        run.set_point(index, values)
    return run


class TestFigures:
    theme = THEMES["orchid"]

    def test_line_shows_written_points_and_leaves_the_rest_empty(self):
        run = filled(sweep([X], [S]), [((0,), {"s": 1.0}), ((1,), {"s": 2.0})])
        (panel,) = default_panels(run)
        fig = figure_for(run, panel, self.theme)
        trace, newest = fig["data"]                       # the run is going: its newest point is marked
        np.testing.assert_allclose(arr(trace["x"]), X.values)
        np.testing.assert_allclose(arr(trace["y"]), [1, 2, np.nan, np.nan])
        assert list(newest["x"]) == [X.values[1]] and list(newest["y"]) == [2.0]
        assert fig["layout"]["xaxis"]["title"]["text"] == "x (V)"
        assert fig["layout"]["yaxis"]["title"]["text"] == "s (A)"

    def test_the_axis_range_covers_the_whole_sweep_from_the_start(self):
        run = filled(sweep([X], [S]), [((0,), {"s": 1.0})])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        assert list(fig["layout"]["xaxis"]["range"]) == pytest.approx([0.0, 1.0])

    def test_heatmap_shows_the_grid_with_nan_where_not_measured(self):
        run = filled(sweep([X, Y], [S]), [((0, 0), {"s": 5.0}), ((0, 1), {"s": 6.0})])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        (trace,) = fig["data"]
        assert trace["type"] == "heatmap"
        z = arr(trace["z"])
        assert z.shape == (4, 3)                                   # x is the outer axis: rows
        assert z[0, 0] == 5.0 and z[0, 1] == 6.0 and np.isnan(z[3, 2])
        np.testing.assert_allclose(arr(trace["x"]), Y.values)
        np.testing.assert_allclose(arr(trace["y"]), X.values)

    def test_heatmap_puts_the_outer_axis_on_the_rows(self):
        x_outer = AxisInfo("x", 0, "V", np.arange(4.0))
        y_inner = AxisInfo("y", 1, "mV", np.arange(3.0))
        run = filled(sweep([x_outer, y_inner], [S]), [((2, 1), {"s": 9.0})])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (4, 3) and z[2, 1] == 9.0
        assert fig["layout"]["xaxis"]["title"]["text"].startswith("y")
        assert fig["layout"]["yaxis"]["title"]["text"].startswith("x")
        assert len(arr(fig["data"][0]["x"])) == 3 and len(arr(fig["data"][0]["y"])) == 4

    def test_a_3d_heatmap_shows_the_plane_of_the_latest_point(self):
        x = AxisInfo("x", 1, None, np.arange(2.0))
        y = AxisInfo("y", 2, None, np.arange(3.0))
        run = filled(sweep([Z, x, y], [S]), [((0, 1, 2), {"s": 1.0}), ((1, 0, 1), {"s": 7.0})])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        z = arr(fig["data"][0]["z"])
        assert z.shape == (2, 3) and z[0, 1] == 7.0 and np.isnan(z[1, 2])      # plane 1, not plane 0

    def test_the_current_trace_is_the_latest_point_against_its_trailing_axis(self):
        run = filled(sweep([X], [T]), [((0,), {"tr": np.arange(5.0)}), ((1,), {"tr": np.arange(5.0) * 2})])
        (panel,) = default_panels(run)
        fig = figure_for(run, panel, self.theme)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), np.arange(5.0) * 10)
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), np.arange(5.0) * 2)
        assert fig["layout"]["xaxis"]["title"]["text"] == "freq (Hz)"

    def test_a_trace_without_axis_values_uses_the_index(self):
        bare = ReadoutInfo("tr", "trace", shape=(3,))
        run = filled(sweep([X], [bare]), [((0,), {"tr": np.ones(3)})])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), [0, 1, 2])

    def test_a_figure_before_any_point_is_empty_but_has_its_axes(self):
        run = sweep([X], [S])
        fig = figure_for(run, default_panels(run)[0], self.theme)
        assert np.isnan(arr(fig["data"][0]["y"])).all()

    def test_a_trace_figure_before_any_point_has_its_axis_and_no_values(self):
        run = sweep([X], [T])
        fig = figure_for(run, [p for p in default_panels(run) if p.readout == "tr"][0], self.theme)
        assert len(arr(fig["data"][0]["x"])) == 5 and np.isnan(arr(fig["data"][0]["y"])).all()

    def test_monitor_series_is_seconds_since_the_first_sample(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S], started=100.0)
        run.append(100.5, {"s": 1.0})
        run.append(101.5, {"s": 2.0})
        fig = figure_for(run, default_panels(run)[0], self.theme)
        np.testing.assert_allclose(arr(fig["data"][0]["x"]), [0.0, 1.0])
        np.testing.assert_allclose(arr(fig["data"][0]["y"]), [1.0, 2.0])
        assert fig["layout"]["xaxis2"]["title"]["text"] == "time (s)"

    def test_a_monitor_without_samples_gives_an_empty_figure(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S])
        assert len(arr(figure_for(run, default_panels(run)[0], self.theme)["data"][0]["x"])) == 0

    def test_the_theme_colours_the_figure(self):
        run = sweep([X], [S])
        for key, theme in THEMES.items():
            layout = figure_for(run, default_panels(run)[0], theme)["layout"]
            assert layout["paper_bgcolor"] == layout["plot_bgcolor"] == "rgba(0,0,0,0)", key      # the card shows through
            axis = layout["xaxis"]
            assert axis["gridcolor"] == theme["hairline"] and axis["zeroline"] is False and axis["ticks"] == "", key
            assert axis["tickfont"] == {"family": theme["mono"], "color": theme["ink_mute"], "size": 11}, key
            assert axis["title"]["font"] == {"family": theme["font"], "color": theme["ink_mute"], "size": 11}, key
            assert layout["margin"] == {"l": 48, "r": 10, "t": 32, "b": 40}, key     # the top clears the toolbar

    def test_a_heatmaps_colour_bar_is_thin_without_an_outline(self):
        run = sweep([X, Y], [S])
        bar = figure_for(run, default_panels(run)[0], self.theme)["data"][0]["colorbar"]
        assert (bar["thickness"], bar["outlinewidth"], bar["ticks"]) == (12, 0, "")

    def test_a_panel_for_something_the_run_does_not_have_gives_a_message_not_an_error(self):
        run = sweep([X], [S])
        fig = empty_figure("gone", self.theme)
        assert figure_for(run, PanelSpec("p", "line", "nope", "nope", "axis:x"), self.theme)["layout"]["annotations"][0]["text"] \
            == "readout 'nope' is not in this run"
        assert fig["layout"]["annotations"][0]["text"] == "gone"

    def test_figures_are_json_serialisable_with_nan(self):
        import json
        import plotly
        run = filled(sweep([X, Y], [S, T]), [((0, 0), {"s": 5.0, "tr": np.ones(5)})])
        for panel in default_panels(run):
            json.dumps(figure_for(run, panel, self.theme), cls=plotly.utils.PlotlyJSONEncoder)
