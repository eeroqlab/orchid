"""Heatmaps of a sweep that goes there and back (``reverse=True``): which half belongs to which direction, both drawn next
to each other or one of them, the Direction field of the plot form, the zoom, and saved layouts."""

import json

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer import builder
from orchid.live.viewer.app import _builder_children, with_zoom
from orchid.live.viewer.figures import MAX_CELLS, figure_parts
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import PanelSpec, make_spec, plot_titles, there_and_back, validate
from orchid.live.viewer.themes import THEMES
from test_viewer_figures import arr

THEME = THEMES["orchid"]
T = np.array([1.0, 2.0, 3.0])
UP = np.array([0.0, 1.0, 2.0, 3.0])


def back(values):
    return np.concatenate([values, values[::-1]])


def scan(inner=back(UP), outer=T, value=None, points=None):
    """s over T (outer) and B (inner); its values count the points in the order they are measured."""
    run = LiveRun(run_id="r", kind="sweep", name="loop", axes=[AxisInfo("T", 0, "K", outer), AxisInfo("B", 1, "T", inner)],
                  readouts=[ReadoutInfo("s", "scalar", unit="V")], started=1.0)
    grid = np.arange(1.0, len(outer) * len(inner) + 1).reshape(len(outer), len(inner)) if value is None else value
    for k, index in enumerate(np.ndindex(grid.shape)):
        if points is None or k < points:
            run.set_point(index, {"s": grid[index]})
    return run, grid


def heat(run, x="axis:B", y="axis:T", **kwargs):
    return make_spec(run, "heatmap", "s", x, y, **kwargs)


def draw(run, panel):
    figure, _, chip = figure_parts(run, panel, THEME)
    return figure, chip


class TestThereAndBack:
    @pytest.mark.parametrize("values, forward, backward", [
        ([0, 1, 1, 0], [0, 1], [1, 0]), ([3, 2, 1, 1, 2, 3], [3, 2, 1], [1, 2, 3]),
        ([0, 1, 2, 1, 0], [0, 1, 2], [2, 1, 0]),                             # the turning point once: in both halves
    ])
    def test_the_two_halves(self, values, forward, backward):
        a, b = there_and_back(np.array(values, dtype=float))
        assert values[a] == forward and values[b] == backward

    @pytest.mark.parametrize("values", [
        [0.0, 1.0, 2.0], [0.0, 1.0, 1.0, 0.5], [1.0, 1.0], [1.0, 1.0, 1.0], [5.0], [], [0.0, 1.0, 0.0, 0.0, 1.0, 0.0], None, ["a", "b", "a"],
    ])
    def test_other_sweeps(self, values):
        assert there_and_back(np.array(values) if values and not isinstance(values[0], str) else values) is None


class TestBoth:
    def test_forward_then_backward_with_the_real_values(self):
        run, grid = scan()
        figure, chip = draw(run, heat(run))
        first, second = figure["data"]
        np.testing.assert_array_equal(arr(first["x"]), UP)
        np.testing.assert_array_equal(arr(second["x"]), UP)
        np.testing.assert_array_equal(arr(first["z"]), grid[:, :4])
        np.testing.assert_array_equal(arr(second["z"]), grid[:, :3:-1])      # each value under its own coordinate
        assert (first["name"], second["name"]) == ("forward", "backward")    # in the hover text
        assert "xaxis" not in first and second["xaxis"] == "x2" and "yaxis" not in second and chip is None

        x, x2 = figure["layout"]["xaxis"], figure["layout"]["xaxis2"]
        assert (x["domain"], x["range"]) == ([0, 0.5], [0, 3]) and (x2["domain"], x2["range"]) == ([0.5, 1], [3, 0])
        assert (x["title"]["text"], x2["title"]["text"]) == ("B (T) · forward", "B (T) · backward")
        assert "yaxis2" not in figure["layout"] and [s["x0"] for s in figure["layout"]["shapes"]] == [0.5, 0.5]

    def test_a_falling_sweep_still_turns_in_the_middle(self):
        run, _ = scan(back(UP[::-1]))
        layout = draw(run, heat(run))[0]["layout"]
        assert layout["xaxis"]["range"] == [3, 0] and layout["xaxis2"]["range"] == [0, 3]

    def test_a_turning_point_measured_once_is_in_both_halves(self):
        run, grid = scan(np.array([0.0, 1.0, 2.0, 1.0, 0.0]))
        first, second = draw(run, heat(run))[0]["data"]
        np.testing.assert_array_equal(arr(first["z"]), grid[:, :3])
        np.testing.assert_array_equal(arr(second["z"]), grid[:, [4, 3, 2]])

    def test_the_y_axis(self):
        run, grid = scan(inner=UP, outer=back(T))
        figure, _ = draw(run, heat(run))
        first, second = figure["data"]
        np.testing.assert_array_equal(arr(first["z"]), grid[:3])
        np.testing.assert_array_equal(arr(second["z"]), grid[:2:-1])
        assert second["yaxis"] == "y2" and "xaxis2" not in figure["layout"]
        assert figure["layout"]["yaxis"]["range"] == [1, 3] and figure["layout"]["yaxis2"]["range"] == [3, 1]

    def test_both_axes(self):
        run, grid = scan(outer=back(T))
        figure, _ = draw(run, heat(run))
        assert [(t.get("xaxis", "x"), t.get("yaxis", "y")) for t in figure["data"]] == [("x", "y"), ("x2", "y"), ("x", "y2"), ("x2", "y2")]
        np.testing.assert_array_equal(arr(figure["data"][3]["z"]), grid[:2:-1, :3:-1])
        assert figure["data"][2]["name"] == "B forward, T backward"

    def test_the_halves_share_their_colours(self):
        run, grid = scan(value=np.arange(24.0).reshape(3, 8) - 10)
        figure, _ = draw(run, heat(run))
        colours = figure["layout"]["coloraxis"]
        assert all(t["coloraxis"] == "coloraxis" and "colorbar" not in t for t in figure["data"])
        assert colours["cmid"] == 0 and colours["colorbar"]["title"]["text"] == "s (V)"             # both signs: centred
        chosen = draw(run, heat(run, colormap="Viridis", centre=False))[0]["layout"]["coloraxis"]
        assert "cmid" not in chosen and chosen["colorscale"][0][1] == "#440154"

    def test_log_axes_and_colours(self):
        f = np.geomspace(1e3, 1e6, 4)
        run, grid = scan(back(f))
        figure, _ = draw(run, heat(run, scales={"z": "log"}))
        layout = figure["layout"]
        for name, span in (("xaxis", [3, 6]), ("xaxis2", [6, 3])):
            assert layout[name]["type"] == "log"
            np.testing.assert_allclose(layout[name]["range"], span)
        np.testing.assert_allclose(arr(figure["data"][1]["z"]), np.log10(grid[:, :3:-1]), rtol=1e-6)
        np.testing.assert_array_equal(arr(figure["data"][1]["customdata"]), grid[:, :3:-1])
        assert layout["coloraxis"]["colorbar"]["ticktext"][0] == "1"
        assert figure["data"][1]["hovertemplate"].endswith("<extra>backward</extra>")

    def test_what_a_log_axis_hides_is_counted_once(self):
        run, _ = scan(back(np.array([-1.0, 0.0, 1.0, 2.0])))
        figure, chip = draw(run, heat(run, scales={"x": "log"}))
        assert chip == "4 ≤ 0 hidden" and [arr(t["x"]).tolist() for t in figure["data"]] == [[1, 2], [1, 2]]

    def test_a_big_map_is_binned_the_same_way_on_both_sides(self):
        run, _ = scan(back(np.arange(1000.0)), np.arange(300.0), value=np.zeros((300, 2000)))
        figure, chip = draw(run, heat(run))
        first, second = figure["data"]
        assert chip == "B binned ×3" and arr(first["z"]).size + arr(second["z"]).size <= MAX_CELLS
        np.testing.assert_array_equal(arr(first["x"]), arr(second["x"]))

    def test_the_index_and_other_plots_are_as_before(self):
        run, grid = scan()
        figure, _ = draw(run, heat(run, index_axes=("x",)))
        assert len(figure["data"]) == 1 and arr(figure["data"][0]["z"]).shape == grid.shape and "meta" not in figure["layout"]
        assert len(draw(run, make_spec(run, "line", "s", "axis:B"))[0]["data"][0]["x"]["bdata"]) > 0


class TestOneDirection:
    def test_forward_and_backward(self):
        run, grid = scan()
        for direction, expected in (("forward", grid[:, :4]), ("backward", grid[:, :3:-1])):
            (trace,), layout = (draw(run, heat(run, directions={"x": direction}))[0][k] for k in ("data", "layout"))
            np.testing.assert_array_equal(arr(trace["x"]), UP)
            np.testing.assert_array_equal(arr(trace["z"]), expected)
            assert layout["xaxis"]["range"] == [0, 3] and "xaxis2" not in layout and "coloraxis" not in layout

    def test_of_the_y_axis(self):
        run, grid = scan(inner=UP, outer=back(T))
        (trace,) = draw(run, heat(run, directions={"y": "backward"}))[0]["data"]
        np.testing.assert_array_equal(arr(trace["y"]), T)
        np.testing.assert_array_equal(arr(trace["z"]), grid[:2:-1])

    def test_the_way_back_before_it_is_measured(self):
        run, _ = scan(points=3)
        layout = draw(run, heat(run, directions={"x": "backward"}))[0]["layout"]
        assert [a["text"] for a in layout["annotations"] if a["name"] == "empty-note"] == ["Not measured yet in this direction"]

    def test_the_title_names_it(self):
        run, _ = scan(outer=back(T))
        panels = [heat(run, id="a"), heat(run, id="b", directions={"x": "forward"}),
                  heat(run, id="c", directions={"x": "forward", "y": "backward"})]
        assert [t for t, _ in plot_titles(run, panels).values()] == ["S map", "S map, forward", "S map, B forward, T backward"]

    def test_it_has_no_effect_on_a_run_that_does_not_come_back(self):
        run, grid = scan(inner=UP)
        panel = heat(run, directions={"x": "backward"})                     # a saved plot, used for another run
        figure, _ = draw(run, panel)
        np.testing.assert_array_equal(arr(figure["data"][0]["z"]), grid)
        assert panel.title == "S map"


def test_what_cannot_be_chosen():
    run, _ = scan()
    assert "unknown direction" in validate(run, PanelSpec("p", "heatmap", "", "s", "axis:B", "axis:T", directions={"x": "sideways"}))
    assert "unknown direction" in validate(run, PanelSpec("p", "heatmap", "", "s", "axis:B", "axis:T", directions={"z": "forward"}))
    assert "only applies to heatmaps" in validate(run, PanelSpec("p", "line", "", "s", "axis:B", directions={"x": "forward"}))


class TestForm:
    def test_the_field_is_under_the_axis_that_comes_back(self):
        run, _ = scan()
        draft = builder.new_draft(run, "heatmap")
        assert builder.form_fields(run, draft) == ["kind", "readout", "x", "direction_x", "y", "colormap"]
        swapped = builder.change_field(run, draft, "x", "axis:T")
        assert builder.form_fields(run, swapped) == ["kind", "readout", "x", "y", "direction_y", "colormap"]
        for other in (builder.change_field(run, draft, "index_x", ["on"]), builder.change_field(run, draft, "kind", "line"),
                      builder.new_draft(scan(inner=UP)[0], "heatmap")):
            assert not [f for f in builder.form_fields(run if other["kind"] == "line" or other["index"] else scan(inner=UP)[0], other)
                        if f.startswith("direction")]

    def test_choosing(self):
        run, _ = scan()
        draft = builder.new_draft(run, "heatmap")
        chosen = builder.change_field(run, draft, "direction_x", "backward")
        assert chosen["directions"] == {"x": "backward"} and builder.draft_args(chosen)["directions"] == {"x": "backward"}
        assert builder.draft_for(run, heat(run, directions={"x": "backward"}))["directions"] == {"x": "backward"}
        for name, value in (("direction_x", "both"), ("x", "axis:T"), ("index_x", ["on"]), ("kind", "line")):
            assert builder.change_field(run, chosen, name, value)["directions"] == {}
        assert builder.change_field(run, chosen, "direction_x", "sideways")["directions"] == {"x": "backward"}

    def test_the_page(self):
        run, _ = scan()
        page = json.dumps(_builder_children(run, builder.new_draft(run, "heatmap")), default=lambda c: c.to_plotly_json())
        assert "direction_x" in page and all(f'"{label}"' in page for label in ("Direction", "Both", "Forward", "Backward"))


def test_the_kept_zoom_goes_to_both_halves():
    run, _ = scan()
    figure, _ = draw(run, heat(run))
    assert figure["layout"]["meta"] == {"mirrored": ["x"]}
    layout = with_zoom(figure, {"xaxis": [0.5, 1.5], "yaxis": [1, 2]})["layout"]
    assert layout["xaxis"]["range"] == [0.5, 1.5] and layout["xaxis2"]["range"] == [1.5, 0.5] and "yaxis2" not in layout
    single, _ = draw(run, heat(run, directions={"x": "forward"}))
    assert single["layout"]["uirevision"] != figure["layout"]["uirevision"]


def test_directions_are_saved(tmp_path):
    run, _ = scan()
    store = LayoutStore(tmp_path)
    store.save("loop", Layout([heat(run, directions={"x": "backward"})]))
    assert store.load("loop").panels[0].directions == {"x": "backward"}
    path = store.path_for("loop")
    saved = json.loads(path.read_text())
    for damaged in (None, "x", {"x": "sideways", "z": "forward"}):
        saved["panels"][0]["directions"] = damaged
        path.write_text(json.dumps(saved))
        assert store.load("loop").panels[0].directions == {}
