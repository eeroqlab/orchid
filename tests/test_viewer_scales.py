"""Log scales: when an axis is log by itself, what the user can choose, what the figures send to Plotly (whose log axes
take ranges in powers of ten and which has no log colours), the plot form, and saved layouts."""

import json

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer import builder
from orchid.live.viewer.page.form import _builder_children
from orchid.live.viewer.page.plots import _panel_chip
from orchid.live.viewer.figures import MAX_CELLS, _log_ticks, _ramp_t, figure_parts, payload_estimate
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import TIME, PanelSpec, axis_scale, dims_for, log_spaced, make_spec, panel_summary, validate
from orchid.live.viewer.themes import THEMES
from test_viewer_figures import arr

THEME = THEMES["orchid"]
F = np.geomspace(1e3, 1e7, 9)
P = np.geomspace(1e-3, 1.0, 7)
V = np.linspace(-1.0, 1.0, 9)


def scan(x=F, y=P, value=None, status=None):
    """s over P (outer) and f (inner): a low-pass that spans many decades unless ``value`` is given."""
    run = LiveRun(run_id="r", kind="sweep", name="scan", axes=[AxisInfo("P", 0, "W", y), AxisInfo("f", 1, "Hz", x)],
                  readouts=[ReadoutInfo("s", "scalar", unit="V")], started=1.0)
    grid = np.outer(np.abs(y), 1 / (1 + (np.abs(x) / 1e5) ** 2)) if value is None else value
    for i in range(len(y)):
        for j in range(len(x)):
            run.set_point((i, j), {"s": grid[i, j]})
    return run, grid


def heat(run, **kwargs):
    return make_spec(run, "heatmap", "s", "axis:f", "axis:P", **kwargs)


def line(run, **kwargs):
    return make_spec(run, "line", "s", "axis:f", **kwargs)


def draw(run, panel):
    figure, _, chip = figure_parts(run, panel, THEME)
    return figure, chip


class TestAutomatic:
    @pytest.mark.parametrize("values", [
        np.logspace(0, 3, 31), np.geomspace(1e7, 1e3, 50), np.r_[np.geomspace(1, 1e3, 20), np.geomspace(1e3, 1, 20)],
        np.array([float(f"{x:.3g}") for x in np.geomspace(1, 1e4, 60)]), np.array([1, 2, 5, 10, 20, 50, 100]),
        np.array([1, 10, 100, 1000]), np.geomspace(1e-9, 1e-3, 100).astype(np.float32), 2 ** np.arange(8), np.geomspace(1, 10, 11),
    ], ids=["logspace", "falling", "there and back", "rounded", "1-2-5", "decades", "float32", "doubling", "one decade"])
    def test_values_evenly_spaced_in_log(self, values):
        assert log_spaced(values)

    @pytest.mark.parametrize("values", [
        np.linspace(1, 10, 50), np.linspace(1e-3, 10, 101), np.linspace(0, 1, 11), np.linspace(-1, 1, 21),
        np.r_[0, np.geomspace(1, 1e3, 10)], -np.geomspace(1, 1e3, 10), np.geomspace(5, 5.2, 30), np.array([1, 10, 100]),
        np.arange(1, 30) ** 2, np.ones(9), np.array([]), np.array([1, 10, np.nan, 1000]), None, ["a", "b", "c", "d"],
        np.array([True, False] * 3), np.ones((4, 4)),
    ], ids=["linear", "linear from near 0", "0 to 1", "signed", "a 0 in front", "negative", "narrow", "3 points", "squares",
            "constant", "empty", "nan", "none", "labels", "switch", "2-D"])
    def test_everything_else_stays_linear(self, values):
        assert not log_spaced(values)

    def test_a_log_sweep_gets_log_axes_and_a_linear_one_does_not(self):
        run, _ = scan()
        layout = draw(run, heat(run))[0]["layout"]
        assert layout["xaxis"]["type"] == layout["yaxis"]["type"] == "log"
        assert layout["xaxis"]["range"] == pytest.approx([3, 7]) and layout["yaxis"]["range"] == pytest.approx([-3, 0])
        linear, _ = scan(x=V)
        layout = draw(linear, heat(linear))[0]["layout"]
        assert "type" not in layout["xaxis"] and layout["xaxis"]["range"] == [-1.0, 1.0] and layout["yaxis"]["type"] == "log"

    def test_the_users_choice_wins(self):
        run, _ = scan()
        layout = draw(run, heat(run, scales={"x": "linear"}))[0]["layout"]
        assert "type" not in layout["xaxis"] and layout["xaxis"]["range"] == [1e3, 1e7] and layout["yaxis"]["type"] == "log"

    def test_measured_values_and_colours_never_change_by_themselves(self):
        run, grid = scan()
        assert "type" not in draw(run, line(run))[0]["layout"]["yaxis"]
        trace = draw(run, heat(run))[0]["data"][0]
        np.testing.assert_allclose(arr(trace["z"]), grid, rtol=1e-6)
        assert "customdata" not in trace

    def test_a_readouts_own_dimension(self):
        tr = ReadoutInfo("tr", "trace", shape=(9,), trailing_dims=(TrailingDim("freq", "Hz", values=F),))
        run = LiveRun(run_id="r", kind="monitor", name="m", readouts=[tr], started=0.0)
        run.append(1.0, {"tr": np.arange(9.0)})
        assert draw(run, make_spec(run, "line", "tr", "dim:freq"))[0]["layout"]["xaxis"]["type"] == "log"

    def test_the_index_and_time_are_linear(self):
        run, _ = scan()
        layout = draw(run, line(run, index_axes=("x",)))[0]["layout"]
        assert "type" not in layout["xaxis"] and layout["xaxis"]["range"] == [0.0, 8.0]

    def test_colours_of_lines_follow_log_values_evenly(self):
        assert [_ramp_t(P, k) for k in range(7)] == pytest.approx(np.arange(7) / 6)
        assert _ramp_t(V, 2) == pytest.approx(0.25)


class TestLogValues:
    def test_a_line(self):
        run, _ = scan()
        figure, chip = draw(run, line(run, scales={"y": "log"}))
        assert figure["layout"]["yaxis"]["type"] == "log" and chip is None

    def test_values_a_log_scale_cannot_show_are_counted_not_folded(self):
        run, _ = scan(x=V, value=np.tile(V, (7, 1)))
        figure, chip = draw(run, line(run, scales={"y": "log"}))
        np.testing.assert_allclose(arr(figure["data"][0]["y"]), V, atol=1e-6)               # sent as they are
        assert chip == "5 ≤ 0 hidden"                                                      # -1 … 0
        assert "zero or negative" in _panel_chip(run, line(run, scales={"y": "log"}), THEME, chip).title

    def test_nothing_above_zero_says_so(self):
        run, _ = scan(value=np.full((7, 9), -1.0))
        for panel in (line(run, scales={"y": "log"}), heat(run, scales={"z": "log"})):
            texts = [a["text"] for a in draw(run, panel)[0]["layout"]["annotations"]]
            assert texts == ["No values above 0 to show on a log scale"]

    def test_a_multiline_and_a_line_against_time(self):
        run, _ = scan()
        multi = make_spec(run, "multiline", "s", "axis:f", "axis:P", scales={"y": "log"})
        layout = draw(run, multi)[0]["layout"]
        assert layout["xaxis"]["type"] == layout["yaxis"]["type"] == "log"
        m = LiveRun(run_id="m", kind="monitor", name="m", readouts=[ReadoutInfo("s", "scalar")], started=0.0)
        for k, v in enumerate([0.0, 1.0, 10.0]):
            m.append(float(k), {"s": v})
        figure, chip = draw(m, make_spec(m, "line", "s", TIME, scales={"y": "log"}))
        assert figure["layout"]["yaxis2"]["type"] == "log" and "type" not in figure["layout"]["yaxis"]      # not the event strip
        assert chip == "1 ≤ 0 hidden"


class TestLogColours:
    def test_the_map_shows_log10_and_the_hover_text_the_value(self):
        run, grid = scan()
        trace = draw(run, heat(run, scales={"z": "log"}))[0]["data"][0]
        np.testing.assert_allclose(arr(trace["z"]), np.log10(grid), atol=1e-5)
        np.testing.assert_allclose(arr(trace["customdata"]), grid, rtol=1e-6)
        assert "%{customdata" in trace["hovertemplate"] and "s (V)" in trace["hovertemplate"]
        bar = trace["colorbar"]
        assert len(bar["tickvals"]) == len(bar["ticktext"]) <= 9 and "0.1" in bar["ticktext"] and "10µ" in bar["ticktext"]

    def test_zero_and_negative_cells_are_blank(self):
        run, _ = scan(x=V, value=np.tile(V, (7, 1)))
        figure, chip = draw(run, heat(run, scales={"z": "log"}))
        assert np.isnan(arr(figure["data"][0]["z"])[:, :5]).all() and chip == "35 ≤ 0 hidden"
        assert "zmid" not in figure["data"][0]                                             # no zero to centre on

    def test_colour_bar_labels(self):
        assert _log_ticks(-3, 0)["ticktext"] == ["0.001", "0.01", "0.1", "1"]
        assert _log_ticks(np.log10(1.5), np.log10(8))["ticktext"] == ["2", "5"]            # less than a decade
        assert _log_ticks(np.log10(5.0), np.log10(5.2))["ticktext"] == ["5", "5.2"]
        assert len(_log_ticks(-15, 12)["ticktext"]) <= 8 and _log_ticks(2.0, 2.0)["ticktext"] == ["100"]

    def test_the_size_of_an_update_counts_the_values_for_the_hover_text(self):
        run, _ = scan()
        assert payload_estimate(run, heat(run, scales={"z": "log"})) == 2 * payload_estimate(run, heat(run))


class TestCoordinatesALogAxisCannotShow:
    def test_a_heatmap_leaves_their_rows_and_columns_out(self):
        run, grid = scan(x=V)
        figure, chip = draw(run, heat(run, scales={"x": "log"}))
        trace = figure["data"][0]
        np.testing.assert_allclose(arr(trace["x"]), V[5:])
        np.testing.assert_allclose(arr(trace["z"]), grid[:, 5:], rtol=1e-6)
        assert chip == "5 ≤ 0 hidden" and figure["layout"]["xaxis"]["range"] == pytest.approx([np.log10(0.25), 0])

    def test_an_axis_without_a_positive_value_is_linear_whatever_was_chosen(self):
        run, _ = scan(x=-F)
        assert "type" not in draw(run, line(run, scales={"x": "log"}))[0]["layout"]["xaxis"]

    def test_binning_keeps_log_coordinates_in_the_middle_of_their_bins(self):
        x = np.geomspace(1, 1e6, 60_000)
        run = LiveRun(run_id="r", kind="sweep", name="big", axes=[AxisInfo("P", 0, "W", P), AxisInfo("f", 1, "Hz", x)],
                      readouts=[ReadoutInfo("s", "scalar")])
        run.set_point((0, 0), {"s": 1.0})
        figure, chip = draw(run, heat(run))
        drawn = arr(figure["data"][0]["x"])
        assert chip == "f binned ×2" and drawn.size * 7 <= MAX_CELLS
        np.testing.assert_allclose(np.diff(np.log(drawn)), np.log(drawn[1] / drawn[0]), rtol=1e-6)


class TestRules:
    def test_what_cannot_be_log(self):
        run, _ = scan()
        for args, text in ((("line", "s", "stack:P,f"), "stacked"), (("line", "s", "axis:f", None, None, ("x",)), "index")):
            panel = PanelSpec("p", args[0], "", args[1], args[2], index_axes=args[5] if len(args) > 5 else (), scales={"x": "log"})
            assert text in validate(run, panel)
        assert "waterfall" in validate(run, PanelSpec("p", "multiline", "", "s", "axis:f", "axis:P", waterfall=True, scales={"y": "log"}))
        assert "centre" in validate(run, PanelSpec("p", "heatmap", "", "s", "axis:f", "axis:P", centre=True, scales={"z": "log"}))
        assert validate(run, PanelSpec("p", "line", "", "s", "axis:f", scales={"q": "log"}))
        assert validate(run, PanelSpec("p", "line", "", "s", "axis:f", scales={"y": "cubic"}))

    def test_a_layout_still_fits_a_run_whose_axis_has_labels(self):
        run = LiveRun(run_id="r", kind="sweep", name="scan", axes=[AxisInfo("f", 0, None, np.arange(3.0))],
                      readouts=[ReadoutInfo("tr", "trace", shape=(2,), trailing_dims=(
                          TrailingDim("mode", values=["a", "b"]),))])
        panel = PanelSpec("p", "line", "", "tr", "dim:mode", scales={"x": "log"})
        dim = next(d for d in dims_for(run, run.readouts["tr"]) if d.id == "dim:mode")
        assert validate(run, panel) is None and axis_scale(panel, "x", dim) == "linear"

    def test_a_zoom_on_the_other_scale_is_not_used(self):
        run, _ = scan()
        kept = {draw(run, line(run, id="p1", scales=s))[0]["layout"]["uirevision"] for s in ({}, {"x": "linear"}, {"y": "log"})}
        assert len(kept) == 3

    def test_the_summary_names_the_log_scales(self):
        run, _ = scan()
        assert panel_summary(heat(run, scales={"x": "log", "z": "log"})).endswith("log x, colours")


class TestForm:
    def test_what_each_axis_offers(self):
        run, _ = scan()
        draft = builder.new_draft(run, "heatmap")
        labels = {a: [o["label"] for o in builder.scale_options(run, draft, a)[0]] for a in "xyz"}
        assert labels == {"x": ["Auto", "Linear", "Log"], "y": ["Auto", "Linear", "Log"], "z": ["Linear", "Log"]}
        assert builder.scale_options(run, draft, "x")[0][0]["hint"] == "log"
        linear, _ = scan(x=V)
        assert builder.scale_options(linear, builder.new_draft(linear, "line"), "x")[0][0]["hint"] == "linear"
        on_index = builder.change_field(run, draft, "index_x", ["on"])
        assert builder.scale_options(run, on_index, "x") is None

    def test_a_choice_is_applied_and_the_default_is_not_written_down(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "scale_x", "linear")
        draft = builder.change_field(run, draft, "scale_z", "log")
        assert builder.draft_args(draft)["scales"] == {"x": "linear", "z": "log"}
        draft = builder.change_field(run, builder.change_field(run, draft, "scale_x", "auto"), "scale_z", "linear")
        assert builder.draft_args(draft)["scales"] == {}

    def test_a_choice_belongs_to_what_the_axis_shows(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "scale_x", "linear")
        assert builder.change_field(run, draft, "x", "axis:P")["scales"] == {}
        values = builder.change_field(run, builder.new_draft(run, "line"), "scale_y", "log")
        assert builder.change_field(run, values, "x", "axis:P")["scales"] == {"y": "log"}         # still the same values
        assert builder.change_field(run, values, "kind", "multiline")["scales"] == {"y": "log"}
        assert builder.change_field(run, values, "kind", "heatmap")["scales"] == {}               # y is an axis there

    def test_log_colours_and_centre_on_0_exclude_each_other(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "centre", ["on"])
        draft = builder.change_field(run, draft, "scale_z", "log")
        assert not draft["centre"] and draft["scales"] == {"z": "log"}
        draft = builder.change_field(run, draft, "centre", ["on"])
        assert draft["centre"] and draft["scales"] == {}

    def test_a_waterfall_has_linear_values(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "multiline"), "scale_y", "log")
        draft = builder.change_field(run, draft, "waterfall", ["on"])
        assert draft["scales"] == {} and builder.scale_options(run, draft, "y") is None
        assert make_spec(run, **builder.draft_args(draft)).waterfall

    def test_every_draft_that_can_be_built_is_valid(self):
        run, _ = scan()
        for kind in ("line", "multiline", "heatmap"):
            for name in ("scale_x", "scale_y", "scale_z"):
                draft = builder.change_field(run, builder.new_draft(run, kind), name, "log")
                for x in [o["value"] for o in builder.options(run, draft)["x"]]:
                    for change in (("index_x", ["on"]), ("waterfall", ["on"]), ("centre", ["on"])):
                        d = builder.change_field(run, builder.change_field(run, draft, "x", x), *change)
                        if kind == "line" or d["y"] is not None:          # a stacked x leaves a heatmap no y
                            make_spec(run, **builder.draft_args(d))


def button(run, draft, name):
    """The scale button of a form field, as it reads, and its checkboxes; None for a field without one."""
    field = builder.scale_field(run, draft, name)
    return field and (field["scale"] + (" auto" if field["auto"] else ""), [label for _, label, _ in field["checks"]])


class TestScaleMenu:
    """The button at the end of a field and its menu (docs/design, live-plotter-form/scale-menu.md, S3 and S4)."""

    def test_a_heatmap(self):
        run, _ = scan()
        draft = builder.new_draft(run, "heatmap")
        assert {n: button(run, draft, n) for n in builder.form_fields(run, draft)} == {
            "kind": None, "readout": None, "x": ("Log auto", ["index"]), "y": ("Log auto", ["index"]),
            "colormap": ("Linear", ["reverse", "centre on 0"])}
        draft = builder.change_field(run, draft, "scale_x", "log")
        assert button(run, draft, "x")[0] == "Log"                                    # chosen by hand: no "auto"
        linear, _ = scan(x=V)
        assert button(linear, builder.new_draft(linear, "heatmap"), "x")[0] == "Linear auto"

    @pytest.mark.parametrize("kind", ["line", "multiline"])
    def test_a_line_has_the_scale_of_its_values_at_the_readout(self, kind):
        run, _ = scan()
        draft = builder.new_draft(run, kind)
        assert button(run, draft, "readout") == ("Linear", []) and button(run, draft, "x") == ("Log auto", ["index"])
        assert button(run, draft, "y") is None and button(run, draft, "colormap") is None
        assert builder.scale_field(run, draft, "readout")["axis"] == "y"
        assert button(run, builder.change_field(run, draft, "scale_y", "log"), "readout")[0] == "Log"

    def test_a_waterfall_takes_the_readouts_button_away(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "multiline"), "waterfall", ["on"])
        assert button(run, draft, "readout") is None and button(run, draft, "x") is not None

    def test_time_has_no_button(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[ReadoutInfo("s", "scalar", unit="V")], started=1.0)
        draft = builder.new_draft(run, "line")
        assert draft["x"] == TIME and button(run, draft, "x") is None and button(run, draft, "readout") == ("Linear", [])

    def test_an_axis_of_labels_has_only_the_index(self):
        run = LiveRun(run_id="r", kind="sweep", name="scan", axes=[AxisInfo("P", 0, "W", P)], started=1.0, readouts=[
            ReadoutInfo("img", "image", shape=(2, 3), trailing_dims=(TrailingDim("gate", values=["a", "b"]), TrailingDim("k")))])
        draft = builder.change_field(run, builder.new_draft(run, "line"), "x", "dim:gate")
        field = builder.scale_field(run, draft, "x")
        assert (field["options"], button(run, draft, "x")) == ([], ("Linear", ["index"]))

    def test_an_index_keeps_the_button_with_its_scales_greyed_out(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "scale_x", "linear")
        on = builder.change_field(run, draft, "index_x", ["on"])
        field = builder.scale_field(run, on, "x")
        assert field["scale"] == "Index" and not field["auto"] and field["indexed"] and len(field["options"]) == 3
        assert field["checks"] == [("index_x", "index", True)]
        assert builder.scale_field(run, builder.change_field(run, on, "index_x", []), "x")["indexed"] is False

    def test_the_markup_says_what_is_chosen(self):
        run, _ = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "reverse", ["on"])
        draft = builder.change_field(run, draft, "index_x", ["on"])
        parts = list(walk(_builder_children(run, draft)))
        titles = [p.title for p in parts if getattr(p, "className", None) == "lp-scale-btn"]
        assert titles == ["X axis scale: Index", "Y axis scale: Log (auto)", "Colours scale: Linear, reverse"]
        assert sum(getattr(p, "className", None) == "lp-scale-dot" for p in parts) == 1          # Colours' only
        picks = {(p.id["axis"], p.id["value"]): p for p in parts if getattr(p, "className", "") == "lp-menu-item lp-scale-pick"}
        assert [k for k, p in picks.items() if getattr(p, "aria-checked") == "true"] == [("x", "auto"), ("y", "auto"), ("z", "linear")]
        assert [k for k, p in picks.items() if p.disabled] == [("x", "auto"), ("x", "linear"), ("x", "log")]

    def test_only_a_button_that_is_never_auto_is_narrower(self):
        run, _ = scan()
        def menus(kind):
            return [p.className for p in walk(_builder_children(run, builder.new_draft(run, kind))) if "lp-scale-menu" in (getattr(p, "className", None) or "")]
        assert menus("heatmap") == ["lp-menu lp-scale-menu"] * 3
        assert menus("line") == ["lp-menu lp-scale-menu lp-scale-short", "lp-menu lp-scale-menu"]

    def test_a_multilines_reverse_stays_beside_its_colours(self):
        run, _ = scan()
        parts = list(walk(_builder_children(run, builder.new_draft(run, "multiline"))))
        flags = [p.id["name"] for p in parts if getattr(p, "className", None) == "lp-index"]
        assert flags == ["index_x", "reverse", "waterfall"]


def walk(part):
    for child in part if isinstance(part, (list, tuple)) else [part]:
        if hasattr(child, "to_plotly_json"):
            yield child
            yield from walk(getattr(child, "children", None) or [])


class TestLayouts:
    def test_scales_are_saved(self, tmp_path):
        run, _ = scan()
        store = LayoutStore(tmp_path)
        store.save("scan", Layout([heat(run, scales={"x": "linear", "z": "log"})]))
        assert store.load("scan").panels[0].scales == {"x": "linear", "z": "log"}

    def test_a_file_from_before_and_a_damaged_one_are_automatic(self, tmp_path):
        run, _ = scan()
        store = LayoutStore(tmp_path)
        store.save("scan", Layout([heat(run)]))
        data = json.loads(store.path_for("scan").read_text())
        for scales in (None, "log", {"x": "cubic", "w": "log", "y": 3}):
            data["panels"][0].pop("scales", None)
            if scales is not None:
                data["panels"][0]["scales"] = scales
            store.path_for("scan").write_text(json.dumps(data))
            assert store.load("scan").panels[0].scales == {}
