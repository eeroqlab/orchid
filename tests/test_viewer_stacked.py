"""Stacked axes: two sweep axes joined into one axis of len(outer) * len(inner) points, outer first, so a whole 2-D
scan fits on one axis (all of a VNA scan's traces in one heatmap). The axis is the combined index, with ticks at the
start of each outer block, separator lines and a hover label naming both values. Large heatmaps are binned along the
axis that is not stacked to stay within a cell budget."""

import base64
import json

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer import builder
from orchid.live.viewer.figures import MAX_CELLS, figure_and_note, figure_for, sweep_legend
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import PanelSpec, dims_for, make_spec, panel_summary, plot_data, slider_dims, validate

THEME = THEMES["orchid"]
Z = AxisInfo("z", 0, "T", np.array([10.0, 20.0, 30.0]))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
FREQ = np.arange(1.0, 7.0)
T = ReadoutInfo("tr", "trace", shape=(6,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=FREQ),))


def cube(points=None):
    """A 3x4x5 scan where s = 100 z_index + 10 x_index + y_index, and tr = s + trailing index."""
    run = LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=[S, T], started=1.0)
    for iz in range(3):
        for ix in range(4):
            for iy in range(5):
                if points is None or (iz, ix, iy) in points:
                    value = 100.0 * iz + 10 * ix + iy
                    run.set_point((iz, ix, iy), {"s": value, "tr": value + np.arange(6.0)})
    return run


def spec(kind, readout, x=None, y=None, **kw):
    return PanelSpec("p", kind, "t", readout, x, y, **kw)


def arr(value):
    if isinstance(value, dict):
        out = np.frombuffer(base64.b64decode(value["bdata"]), dtype=np.dtype(value["dtype"]))
        if "shape" in value:
            out = out.reshape([int(n) for n in str(value["shape"]).split(",")])
        return out.astype(float)
    return np.asarray(value)


def separators(fig):
    return [s for s in fig["layout"].get("shapes", []) if s.get("name") == "block-separator"]


class TestTheModel:
    def test_stacked_choices_are_ordered_pairs_of_sweep_axes(self):
        dims = {d.id: d for d in dims_for(cube(), S)}
        stack = dims["stack:z,x"]
        assert (stack.name, stack.size, stack.source) == ("z ▸ x", 12, "stack")
        assert [p.id for p in stack.parts] == ["axis:z", "axis:x"]
        assert "stack:x,z" in dims and "stack:z,z" not in dims

    def test_a_monitor_has_no_stacked_axes(self):
        run = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S, T])
        assert not [d for d in dims_for(run, T) if d.source == "stack"]

    @pytest.mark.parametrize("panel", [
        spec("line", "s", "stack:z,x"), spec("line", "s", "stack:x,z"), spec("heatmap", "s", "axis:y", "stack:z,x"),
        spec("heatmap", "tr", "dim:freq", "stack:x,y"), spec("heatmap", "tr", "stack:z,y", "dim:freq"),
    ])
    def test_good_panels(self, panel):
        assert validate(cube(), panel) is None

    @pytest.mark.parametrize("panel,message", [
        (spec("heatmap", "s", "axis:x", "stack:z,x"), "share a sweep axis"),
        (spec("heatmap", "s", "stack:x,y", "stack:y,z"), "share a sweep axis"),
        (spec("line", "s", "stack:z,x", index_axes=("x",)), "a stacked axis is always an index"),
        (spec("line", "s", "stack:z,q"), "is not an axis"),
    ])
    def test_bad_panels_say_why(self, panel, message):
        assert message in validate(cube(), panel)

    def test_both_stacked_axes_leave_the_sliders(self):
        assert [d.id for d in slider_dims(cube(), spec("line", "s", "stack:z,x"))] == ["axis:y"]
        assert [d.id for d in slider_dims(cube(), spec("heatmap", "tr", "dim:freq", "stack:x,y"))] == ["axis:z"]
        assert slider_dims(cube(), spec("heatmap", "s", "axis:y", "stack:z,x")) == []

    def test_the_summary_names_both_axes(self):
        assert panel_summary(spec("heatmap", "tr", "dim:freq", "stack:z,x")) == "Heatmap · freq × z ▸ x"


class TestTheData:
    def test_a_line_runs_through_the_inner_axis_within_each_outer_point(self):
        values = plot_data(cube(), spec("line", "s", "stack:z,x")).values          # y follows the latest point: 4
        np.testing.assert_allclose(values, [100 * (k // 4) + 10 * (k % 4) + 4 for k in range(12)])

    def test_the_order_is_the_one_chosen(self):
        values = plot_data(cube(), spec("line", "s", "stack:x,z", slices={"axis:y": 1})).values
        np.testing.assert_allclose(values, [10 * (k // 3) + 100 * (k % 3) + 1 for k in range(12)])

    def test_a_heatmap_with_the_stacked_axis_down(self):
        values = plot_data(cube(), spec("heatmap", "tr", "dim:freq", "stack:z,x")).values
        assert values.shape == (12, 6)
        np.testing.assert_allclose(values[7], 100 + 30 + 4 + np.arange(6.0))

    def test_a_heatmap_with_the_stacked_axis_across(self):
        values = plot_data(cube(), spec("heatmap", "tr", "stack:z,x", "dim:freq")).values
        assert values.shape == (6, 12)
        np.testing.assert_allclose(values[:, 7], 100 + 30 + 4 + np.arange(6.0))

    def test_stacking_non_adjacent_axes_with_one_in_between_on_a_slider(self):
        values = plot_data(cube(), spec("heatmap", "s", "axis:x", "stack:z,y")).values
        assert values.shape == (15, 4) and values[7, 2] == 100 + 20 + 2

    def test_points_not_measured_yet_are_gaps(self):
        values = plot_data(cube(points={(0, 0, 4), (0, 1, 4)}), spec("line", "s", "stack:z,x")).values
        assert values[:2].tolist() == [4.0, 14.0] and np.isnan(values[2:]).all()


class TestTheFigure:
    def test_points_are_labelled_with_both_values_and_blocks_with_the_outer_one(self):
        fig = figure_for(cube(), spec("heatmap", "tr", "dim:freq", "stack:z,x"), THEME)
        labels = list(fig["data"][0]["y"])
        assert len(labels) == 12 and labels[5] == "#5 · z = 20 T · x = 1 V"
        axis = fig["layout"]["yaxis"]
        assert axis["type"] == "category" and list(axis["tickvals"]) == [labels[0], labels[4], labels[8]]
        assert list(axis["ticktext"]) == ["z = 10 T", "z = 20 T", "z = 30 T"]
        assert axis["title"]["text"] == "z ▸ x"
        assert [s["y0"] for s in separators(fig)] == [3.5, 7.5]

    def test_a_line_against_a_stacked_axis_has_one_trace_per_sweep_coloured_by_the_outer_value(self):
        fig, note = figure_and_note(cube(), spec("line", "s", "stack:z,x"), THEME)
        traces = fig["data"]
        assert [t["name"] for t in traces] == ["z = 10 T", "z = 20 T", "z = 30 T"]     # the live row last, on top
        assert list(traces[0]["x"])[0] == "#0 · z = 10 T · x = 0 V" and all(len(arr(t["y"])) == 4 for t in traces)
        assert traces[2]["line"] == {"color": THEME["live"], "width": 2.2}              # z = 30 T is being measured
        assert traces[0]["line"]["color"] != traces[1]["line"]["color"] and traces[0]["line"]["width"] == 1.3
        assert not any(t["showlegend"] for t in traces)
        assert [s["x0"] for s in separators(fig)] == [3.5, 7.5] and note == "y = 4 (latest)"

    def test_the_sweep_legend_spans_the_finished_rows_and_names_the_live_one(self):
        legend = sweep_legend(cube(), spec("line", "s", "stack:z,x"), THEME)
        assert (legend["name"], legend["first"], legend["last"], legend["live"]) == ("z", "10 T", "20 T", "30 T")
        assert legend["gradient"].startswith("linear-gradient(90deg, ")
        assert sweep_legend(cube(), spec("heatmap", "tr", "dim:freq", "stack:z,x"), THEME) is None

    def test_many_blocks_get_fewer_ticks_and_no_separators(self):
        outer = AxisInfo("a", 0, "V", np.arange(70.0))
        run = LiveRun(run_id="r", kind="sweep", name="n", axes=[outer, AxisInfo("b", 1, None, np.arange(3.0))], readouts=[S])
        fig = figure_for(run, spec("line", "s", "stack:a,b"), THEME)
        assert len(fig["layout"]["xaxis"]["tickvals"]) <= 20 and separators(fig) == []

    def test_the_figure_is_json(self):
        json.dumps(figure_for(cube(points=set()), spec("heatmap", "tr", "dim:freq", "stack:x,y"), THEME), default=str)


class TestTheCellBudget:
    @staticmethod
    def scan(n_freq=801):
        freq = np.linspace(4e9, 8e9, n_freq)
        info = ReadoutInfo("s21", "trace", shape=(n_freq,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=freq),))
        run = LiveRun(run_id="r", kind="sweep", name="v", readouts=[info], axes=[
            AxisInfo("Vsd", 0, "mV", np.linspace(-5, 5, 21)), AxisInfo("Vgt", 1, "V", np.linspace(-1, 1, 41))])
        for i in range(21):
            for j in range(41):
                run.set_point((i, j), {"s21": np.arange(n_freq, dtype=float) + 1000 * i + j})
        return run, freq

    def test_a_large_heatmap_is_binned_along_the_axis_that_is_not_stacked(self):
        run, freq = self.scan()
        fig, note = figure_and_note(run, spec("heatmap", "s21", "dim:freq", "stack:Vsd,Vgt"), THEME)
        z, x = arr(fig["data"][0]["z"]), arr(fig["data"][0]["x"])
        assert z.shape == (861, 267) and z.size <= MAX_CELLS
        np.testing.assert_allclose(z[42, 0], 1000 + 1 + 1.0)                    # the mean of points 0, 1, 2
        np.testing.assert_allclose(x[0], freq[:3].mean())
        assert note == "freq binned ×3"

    def test_the_binning_is_also_given_on_its_own_for_the_cards_chip(self):
        from orchid.live.viewer.page.plots import _panel_chip
        from orchid.live.viewer.figures import figure_parts

        run, _ = self.scan()
        panel = spec("heatmap", "s21", "dim:freq", "stack:Vsd,Vgt")
        _, slices, binned = figure_parts(run, panel, THEME)
        assert (slices, binned) == (None, "freq binned ×3")                     # nothing on a slider here
        chip = _panel_chip(run, panel, THEME, binned).to_plotly_json()["props"]
        assert (chip["children"], chip["className"]) == ("freq binned ×3", "ov-chip")
        assert _panel_chip(run, panel, THEME, None) is None                      # within budget: no chip

    def test_a_heatmap_within_the_budget_is_untouched(self):
        run, _ = self.scan(n_freq=101)
        fig = figure_for(run, spec("heatmap", "s21", "dim:freq", "stack:Vsd,Vgt"), THEME)
        assert arr(fig["data"][0]["z"]).shape == (861, 101)
        assert fig["layout"].get("title", {}).get("text") is None


class TestFormAndLayouts:
    def test_the_index_toggle_does_not_apply_to_a_stacked_axis(self):
        run = cube()
        draft = builder.change_field(run, builder.new_draft(run, "line"), "index_x", ["on"])
        assert draft["index"] == ["x"]
        draft = builder.change_field(run, draft, "x", "stack:z,x")
        assert draft["x"] == "stack:z,x" and draft["index"] == []

    def test_choosing_a_stack_that_includes_the_other_axis_moves_that_axis(self):
        run = cube()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "readout", "tr")    # freq × y
        draft = builder.change_field(run, draft, "x", "stack:x,y")
        assert draft["x"] == "stack:x,y" and draft["y"] == "dim:freq"            # swapped
        draft = builder.change_field(run, draft, "y", "axis:y")                  # inside the stack: x takes the old y
        assert (draft["x"], draft["y"]) == ("dim:freq", "axis:y")

    def test_a_stacked_axis_has_no_scale_button(self):
        from orchid.live.viewer.page.form import _builder_children
        run = cube()
        draft = builder.change_field(run, builder.new_draft(run, "line"), "x", "stack:z,x")
        text = json.dumps(_builder_children(run, draft), default=lambda o: o.to_plotly_json(), ensure_ascii=False)
        assert builder.scale_field(run, draft, "x") is None
        assert "index_x" not in text and "z ▸ x" in text

    def test_a_stacked_axis_is_saved_and_survives_the_next_run(self, tmp_path):
        store = LayoutStore(tmp_path)
        panel = make_spec(cube(), "heatmap", "tr", "dim:freq", "stack:z,x", slices={"axis:y": 2})
        store.save("cube", Layout([panel]))
        loaded = store.load("cube").panels[0]
        assert (loaded.y, loaded.slices) == ("stack:z,x", {"axis:y": 2}) and validate(cube(), loaded) is None
