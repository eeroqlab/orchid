"""A heatmap's colours: the theme's own scale by default, or a colour map from a short list, reversed if asked, and
optionally centred on zero (a symmetric range with zero at the middle colour). Chosen per plot and kept in layouts."""

import json

import numpy as np
import plotly.colors
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer import builder
from orchid.live.viewer.figures import figure_for
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import COLORMAPS, PanelSpec, make_spec, panel_summary, validate

THEME = THEMES["orchid"]
S = ReadoutInfo("s", "scalar", unit="A")


def scan(offset=-2.0):
    """A 3 × 4 scan of 0…11 + offset: of both signs by default, one-sided with offset=0."""
    run = LiveRun(run_id="r", kind="sweep", name="scan", readouts=[S], started=1.0,
                  axes=[AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 1, "V", np.arange(4.0))])
    for i in range(3):
        for j in range(4):
            run.set_point((i, j), {"s": float(i * 4 + j) + offset})
    return run


def heat(**kw):
    return PanelSpec("p", "heatmap", "t", "s", "axis:y", "axis:x", **kw)


def trace(fig):
    return fig["data"][0]


def scale(fig):
    return [[float(p), c] for p, c in trace(fig)["colorscale"]]


class TestFigure:
    def test_the_theme_scale_by_default(self):
        for name, theme in THEMES.items():
            fig = figure_for(scan(offset=0.0), heat(), theme)                    # one-sided data
            assert scale(fig) == [[float(p), c] for p, c in theme["colorscale"]], name
            assert "zmid" not in trace(fig)

    def test_orchids_diverging_map_is_for_all_data_and_centred_on_zero_for_both_signs(self):
        orchid = THEMES["orchid"]
        fig = figure_for(scan(), heat(), orchid)                                 # −2 … 9: both signs
        assert scale(fig) == [[float(p), c] for p, c in orchid["colorscale"]] and trace(fig)["zmid"] == 0
        assert scale(fig)[3][1] == "#F2F0EA"                                     # cream at 0
        one_sided = figure_for(scan(offset=0.0), heat(), orchid)                 # the same map, over the data's range
        assert scale(one_sided) == scale(fig) and "zmid" not in trace(one_sided)
        for name, theme in THEMES.items():                                        # themes with a sequential map
            if not theme.get("centre_signed"):
                assert "zmid" not in trace(figure_for(scan(), heat(), theme)), name
        chosen = figure_for(scan(), heat(colormap="Viridis"), orchid)            # a chosen map wins
        assert "zmid" not in trace(chosen) and scale(chosen)[0][1] == plotly.colors.get_colorscale("Viridis")[0][1]

    @pytest.mark.parametrize("name", list(COLORMAPS))
    def test_a_chosen_map(self, name):
        fig = figure_for(scan(), heat(colormap=name), THEME)
        assert not fig["layout"].get("annotations")
        assert scale(fig) == [[float(p), c] for p, c in plotly.colors.get_colorscale(name)]

    def test_reversed(self):
        fig = figure_for(scan(), heat(colormap="Viridis", reverse=True), THEME)
        viridis = plotly.colors.get_colorscale("Viridis")
        assert scale(fig)[0] == [0.0, viridis[-1][1]] and scale(fig)[-1] == [1.0, viridis[0][1]]
        themed = figure_for(scan(offset=0.0), heat(reverse=True), THEME)
        assert scale(themed)[0][1] == THEME["colorscale"][-1][1]

    def test_centred_on_zero(self):
        assert trace(figure_for(scan(), heat(colormap="RdBu", centre=True), THEME))["zmid"] == 0


class TestModel:
    def test_colours_are_for_heatmaps_and_known_maps(self):
        run = scan()
        assert validate(run, heat(colormap="Twilight", reverse=True, centre=True)) is None
        assert "unknown colour map 'Jet'" in validate(run, heat(colormap="Jet"))
        line = PanelSpec("p", "line", "t", "s", "axis:y")
        for kw in ({"colormap": "Viridis"}, {"reverse": True}, {"centre": True}):
            assert validate(run, PanelSpec("p", "line", "t", "s", "axis:y", **kw)) == "colours only apply to heatmaps and multi-line plots"
        assert validate(run, line) is None

    def test_make_spec_and_the_summary(self):
        panel = make_spec(scan(), "heatmap", "s", "axis:y", "axis:x", colormap="RdBu", centre=True)
        assert (panel.colormap, panel.reverse, panel.centre) == ("RdBu", False, True)
        assert panel_summary(panel) == "Heatmap · y × x · RdBu centred"
        assert panel_summary(heat(reverse=True)) == "Heatmap · y × x · theme reversed"
        assert panel_summary(heat()) == "Heatmap · y × x"


class TestForm:
    def test_the_colour_field_is_for_heatmaps(self):
        run = scan()
        assert "colormap" in builder.form_fields(run, builder.new_draft(run, "heatmap"))
        assert "colormap" not in builder.form_fields(run, builder.new_draft(run, "line"))

    def test_choices_start_with_the_theme(self):
        run = scan()
        choices = builder.options(run, builder.new_draft(run, "heatmap"))["colormap"]
        assert choices[0] == {"label": "Theme", "value": builder.THEME}
        assert {"label": "Twilight (cyclic)", "value": "Twilight"} in choices and len(choices) == len(COLORMAPS) + 1

    def test_changing_the_colours(self):
        run = scan()
        draft = builder.new_draft(run, "heatmap")
        assert (draft["colormap"], draft["reverse"], draft["centre"]) == (builder.THEME, False, False)
        draft = builder.change_field(run, draft, "colormap", "RdBu")
        draft = builder.change_field(run, draft, "centre", ["on"])
        draft = builder.change_field(run, draft, "reverse", [])
        assert builder.change_field(run, draft, "colormap", "Jet")["colormap"] == "RdBu"         # not a choice
        args = builder.draft_args(draft)
        assert (args["colormap"], args["reverse"], args["centre"]) == ("RdBu", False, True)
        assert builder.draft_args(builder.change_field(run, draft, "colormap", builder.THEME))["colormap"] is None

    def test_a_line_drops_the_colours_and_a_heatmap_gets_them_back(self):
        run = scan()
        draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "colormap", "Magma")
        line = builder.change_field(run, builder.change_field(run, draft, "centre", ["on"]), "kind", "line")
        args = builder.draft_args(line)
        assert (args["colormap"], args["reverse"], args["centre"]) == (None, False, False)
        assert builder.draft_args(builder.change_field(run, line, "kind", "heatmap"))["colormap"] == "Magma"

    def test_editing_a_panel_starts_from_its_colours(self):
        run = scan()
        draft = builder.draft_for(run, make_spec(run, "heatmap", "s", "axis:y", "axis:x", colormap="Cividis", reverse=True))
        assert (draft["colormap"], draft["reverse"], draft["centre"]) == ("Cividis", True, False)

    def test_the_form_renders_the_dropdown_and_both_toggles(self):
        from orchid.live.viewer.page.form import _builder_children
        run = scan()
        text = json.dumps(_builder_children(run, builder.new_draft(run, "heatmap")), default=lambda o: o.to_plotly_json())
        assert '"name": "colormap"' in text and '"name": "reverse"' in text and '"name": "centre"' in text
        assert "Colours" in text and "centre on 0" in text


class TestLayouts:
    def test_colours_survive_a_round_trip(self, tmp_path):
        store = LayoutStore(tmp_path)
        store.save("scan", Layout([heat(colormap="Twilight", reverse=True, centre=True)]))
        panel = store.load("scan").panels[0]
        assert (panel.colormap, panel.reverse, panel.centre) == ("Twilight", True, True)

    def test_an_unknown_map_falls_back_to_the_theme_and_bad_flags_drop_the_entry(self, tmp_path):
        store = LayoutStore(tmp_path)
        store.save("scan", Layout([heat(colormap="Viridis")]))
        data = json.loads(store.path_for("scan").read_text())
        data["panels"][0]["colormap"] = "Jet"
        store.path_for("scan").write_text(json.dumps(data))
        assert store.load("scan").panels[0].colormap is None
        data["panels"][0]["reverse"] = "yes"
        store.path_for("scan").write_text(json.dumps(data))
        assert store.load("scan").panels == []

    def test_the_state_adds_and_edits_colours(self, tmp_path):
        from orchid.live.viewer.state import ViewerState

        class Client:
            run = scan()
        state = ViewerState(Client(), LayoutStore(tmp_path))
        state.sync()
        panel = state.add("heatmap", "s", "axis:y", "axis:x", colormap="Balance", centre=True)
        changed = state.update(panel.id, "heatmap", "s", "axis:y", "axis:x", colormap="Inferno")
        assert (changed.colormap, changed.centre) == ("Inferno", False)
        assert LayoutStore(tmp_path).load("scan").panels[-1].colormap == "Inferno"
