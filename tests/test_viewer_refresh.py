"""Cheaper refreshes while a run goes: figures are built as plain dicts (the same dict ``go.Figure`` gives, without its
per-property validation), a panel is redrawn only when the part of the run it shows changed, and big figures are
redrawn at most every couple of seconds until the run ends."""

import json

import numpy as np
import plotly
import plotly.graph_objects as go
import plotly.io as pio
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES, plotly_template
from orchid.live.viewer.callbacks.plots import BIG_FIGURE_BYTES, BIG_FIGURE_INTERVAL, refresh_plan
from orchid.live.viewer.figures import _default_template, _Figure, payload_estimate
from orchid.live.viewer.model import TIME, PanelSpec, data_key

F = np.linspace(4e9, 8e9, 801)
S = ReadoutInfo("s", "scalar", unit="A")
TR = ReadoutInfo("tr", "trace", shape=(801,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=F),))


def sweep(points=()):
    run = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S, TR],
                  axes=[AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 1, "V", np.arange(4.0))])
    for point in points:
        write(run, point)
    return run


def write(run, point):
    run.set_point(point, {"s": float(sum(point)), "tr": np.zeros(801)})


def monitor(samples=3):
    run = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S, TR], started=1000.0)
    for i in range(samples):
        run.append(1000.0 + i, {"s": float(i), "tr": np.zeros(801)})
    return run


def spec(kind, readout, x, y=None, pid="p", **kw):
    return PanelSpec(pid, kind, "t", readout, x, y, **kw)


def plain(figure):
    return json.loads(json.dumps(figure, cls=plotly.utils.PlotlyJSONEncoder, sort_keys=True))


class TestPlainFigures:
    def test_the_same_calls_give_the_same_dict_as_go_figure(self):
        theme = THEMES["orchid"]
        built = []
        template = _default_template(pio.templates.default or "")           # part of every go.Figure
        for fig in (go.Figure(), _Figure({"template": template} if template else {})):
            fig.update_layout(**plotly_template(theme))
            fig.update_layout(uirevision="r:p", showlegend=False, title=dict(text="z = 1 T", x=0.01))
            fig.update_xaxes(exponentformat="SI", title_text="freq (Hz)", range=[0, 1])
            fig.update_yaxes(exponentformat="SI", title_text="tr (dB)", range=None)
            fig.add_scatter(x=np.arange(5.0), y=np.array([1.0, np.nan, 3.0, 4.0, 5.0], np.float32), mode="lines",
                            line=dict(color="#123456", width=1.5), connectgaps=False)
            fig.add_heatmap(x=["a", "b"], y=np.arange(3.0), z=np.arange(6.0).reshape(3, 2),
                            colorbar=dict(title=dict(text="s (A)")), hoverongaps=False)
            fig.add_shape(type="line", xref="x", yref="paper", x0=0.5, x1=0.5, y0=0, y1=1, line=dict(color="#000", width=1))
            fig.add_annotation(text="hello", x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
            built.append(plain(fig.to_dict()))
        assert built[0] == built[1]

    def test_rows_of_a_two_row_layout(self):
        fig = _Figure({"xaxis": {}, "xaxis2": {}, "yaxis": {}, "yaxis2": {}})
        fig.add_scatter(x=[1], y=[2], row=1, col=1)
        fig.add_scatter(x=[1], y=[2], row=2, col=1)
        fig.update_xaxes(range=[0, 1], row=2, col=1)
        fig.update_yaxes(visible=False)                                   # no row: every y axis
        d = fig.to_dict()
        assert [(t["xaxis"], t["yaxis"]) for t in d["data"]] == [("x", "y"), ("x2", "y2")]
        assert d["layout"]["xaxis2"]["range"] == [0, 1] and "range" not in d["layout"]["xaxis"]
        assert d["layout"]["yaxis"]["visible"] is False and d["layout"]["yaxis2"]["visible"] is False

    def test_numeric_arrays_are_sent_as_typed_arrays_and_labels_as_lists(self):
        fig = _Figure()
        fig.add_heatmap(x=["a", "b"], y=np.arange(2.0), z=np.ones((2, 2), np.float32))
        trace = fig.to_dict()["data"][0]
        assert trace["x"] == ["a", "b"] and trace["y"]["dtype"] == "f8" and trace["z"]["dtype"] == "f4"


class TestDataKeys:
    def test_a_line_changes_only_when_its_slice_is_written(self):
        run = sweep([(0, 0)])
        pinned = spec("line", "s", "axis:y", slices={"axis:x": 0})
        before = data_key(run, pinned)
        write(run, (1, 0))                                                # another row
        assert data_key(run, pinned) == before
        write(run, (0, 1))                                                # its row
        assert data_key(run, pinned) != before

    def test_a_following_slider_moving_is_a_change(self):
        run = sweep([(0, 3)])
        follows = spec("line", "s", "axis:y")
        before = data_key(run, follows)
        write(run, (1, 0))
        assert data_key(run, follows) != before and data_key(run, follows)[0] == [["axis:x", 1]]

    def test_a_heatmap_of_the_grid_changes_with_every_point_and_at_the_end(self):
        run = sweep()
        heat = spec("heatmap", "s", "axis:y", "axis:x")
        keys = [data_key(run, heat)]
        write(run, (0, 0))
        keys.append(data_key(run, heat))
        run.finish("completed")
        keys.append(data_key(run, heat))
        assert keys[0] != keys[1] != keys[2]

    def test_a_monitor_changes_with_each_sample_unless_its_time_slider_is_pinned(self):
        run = monitor()
        latest = spec("line", "tr", "dim:freq")
        pinned = spec("line", "tr", "dim:freq", slices={TIME: 0})
        a, b = data_key(run, latest), data_key(run, pinned)
        run.append(1003.0, {"s": 3.0, "tr": np.zeros(801)})
        assert data_key(run, latest) != a and data_key(run, pinned) == b

    def test_events_change_a_line_against_time_only(self):
        run = monitor()
        series, trace = spec("line", "s", TIME), spec("line", "tr", "dim:freq", slices={TIME: 0})
        a, b = data_key(run, series), data_key(run, trace)
        run.add_event(1001.5, "Vgt", 0.5)
        assert data_key(run, series) != a and data_key(run, trace) == b

    def test_keys_survive_the_trip_to_the_browser(self):
        key = data_key(sweep([(0, 0)]), spec("line", "s", "axis:y"))
        assert json.loads(json.dumps(key)) == key


class TestRefreshPlan:
    PAGE = ["run", "structure", "orchid", 1, [], None]

    def test_first_time_everything_then_nothing(self):
        run = sweep([(0, 0)])
        panels = [spec("line", "s", "axis:y", pid="a"), spec("heatmap", "s", "axis:y", "axis:x", pid="b")]
        redraw, seen = refresh_plan(run, panels, None, self.PAGE, 100.0)
        assert redraw == {"a", "b"}
        again, seen2 = refresh_plan(run, panels, json.loads(json.dumps(seen)), self.PAGE, 100.5)
        assert again == set() and seen2 == json.loads(json.dumps(seen))

    def test_only_the_panel_whose_data_changed(self):
        run = sweep([(0, 0)])
        panels = [spec("line", "s", "axis:y", pid="a", slices={"axis:x": 2}), spec("heatmap", "s", "axis:y", "axis:x", pid="b")]
        _, seen = refresh_plan(run, panels, None, self.PAGE, 100.0)
        write(run, (0, 1))
        redraw, _ = refresh_plan(run, panels, seen, self.PAGE, 100.5)
        assert redraw == {"b"}                                            # "a" is pinned on another row

    def test_a_page_change_redraws_everything(self):
        run = sweep([(0, 0)])
        panels = [spec("line", "s", "axis:y", pid="a")]
        _, seen = refresh_plan(run, panels, None, self.PAGE, 100.0)
        redraw, _ = refresh_plan(run, panels, seen, self.PAGE[:2] + ["console"] + self.PAGE[3:], 100.5)
        assert redraw == {"a"}

    def test_big_figures_wait_while_the_run_goes_and_not_after(self):
        run = sweep([(0, 0)])
        big = spec("heatmap", "tr", "dim:freq", "axis:y", pid="big")       # 801 x 4 cells: small, so force the threshold
        assert payload_estimate(run, big) == 801 * 4 * 4
        import orchid.live.viewer.callbacks.plots as plots
        threshold = plots.BIG_FIGURE_BYTES
        plots.BIG_FIGURE_BYTES = 1000
        try:
            _, seen = refresh_plan(run, [big], None, self.PAGE, 100.0)
            write(run, (0, 1))
            waiting, seen = refresh_plan(run, [big], seen, self.PAGE, 100.0 + BIG_FIGURE_INTERVAL / 2)
            assert waiting == set()                                       # still due
            due, seen = refresh_plan(run, [big], seen, self.PAGE, 100.0 + BIG_FIGURE_INTERVAL + 0.1)
            assert due == {"big"}
            write(run, (0, 2))
            run.finish("completed")
            final, _ = refresh_plan(run, [big], seen, self.PAGE, 100.0 + BIG_FIGURE_INTERVAL + 0.2)
            assert final == {"big"}                                       # the end is never held back
        finally:
            plots.BIG_FIGURE_BYTES = threshold

    def test_small_figures_are_never_held_back(self):
        run = sweep([(0, 0)])
        small = spec("line", "s", "axis:y", pid="a")
        assert payload_estimate(run, small) < BIG_FIGURE_BYTES
        _, seen = refresh_plan(run, [small], None, self.PAGE, 100.0)
        write(run, (0, 1))
        assert refresh_plan(run, [small], seen, self.PAGE, 100.1)[0] == {"a"}


class TestPayloadEstimate:
    @pytest.mark.parametrize("panel,expected", [
        (spec("line", "s", "axis:y"), 4 * 16),
        (spec("heatmap", "s", "axis:y", "axis:x"), 12 * 4),
        (spec("heatmap", "tr", "dim:freq", "stack:x,y"), 801 * 12 * 4),
        (spec("heatmap", "nope", "axis:y", "axis:x"), 0),
    ])
    def test_sweeps(self, panel, expected):
        assert payload_estimate(sweep(), panel) == expected

    def test_monitors_count_samples_and_thin_time_on_heatmaps(self):
        run = monitor(samples=1500)
        assert payload_estimate(run, spec("line", "s", TIME)) == 1500 * 16
        assert payload_estimate(run, spec("heatmap", "tr", "dim:freq", TIME)) == min(801 * 1000, 250_000) * 4
        assert payload_estimate(monitor(samples=200), spec("heatmap", "tr", "dim:freq", TIME)) == 801 * 200 * 4

    def test_the_cell_budget_caps_it(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", readouts=[TR],
                      axes=[AxisInfo("a", 0, None, np.arange(30.0)), AxisInfo("b", 1, None, np.arange(40.0))])
        assert payload_estimate(run, spec("heatmap", "tr", "dim:freq", "stack:a,b")) == 250_000 * 4


def test_last_write_of_a_region():
    run = sweep()
    assert run.last_write() == 0
    write(run, (0, 0))
    write(run, (2, 3))
    assert run.last_write((2, slice(None))) == 2 and run.last_write((1, slice(None))) == 0
    assert monitor(samples=5).last_write() == 5
