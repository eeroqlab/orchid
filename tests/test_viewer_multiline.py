"""Multi-line plots: one line against x per value of y, coloured along y, the row being measured on top in the live
colour, only every k-th line when there are many, and the waterfall that draws the lines apart."""

import numpy as np
import plotly.colors
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer import builder
from orchid.live.viewer.figures import MAX_LINES, figure_parts, sweep_legend
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import (
    TIME, PanelSpec, default_xy, kinds_for, make_spec, panel_summary, plot_title, readouts_for, validate,
)

THEME = THEMES["orchid"]
S = ReadoutInfo("s", "scalar", unit="A")
TR = ReadoutInfo("tr", "trace", shape=(5,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(5.0) * 1e9),))


def scan(rows=4, cols=3, done_rows=None, last_cols=None, snake=False):
    """A Vgt (rows) × Vsd (cols) scan of s = row + col/10, measured up to ``done_rows`` full rows and ``last_cols``
    points of the next."""
    run = LiveRun(run_id="r", kind="sweep", name="scan", readouts=[S, TR], snake=snake, started=1.0, axes=[
        AxisInfo("Vgt", 0, "V", np.linspace(-1.0, 1.0, rows)), AxisInfo("Vsd", 1, "mV", np.arange(float(cols)))])
    done_rows = rows if done_rows is None else done_rows
    for i in range(done_rows):
        for j in range(cols):
            run.set_point((i, j), {"s": i + j / 10, "tr": np.full(5, float(i))})
    for j in range(last_cols or 0):
        run.set_point((done_rows, j), {"s": done_rows + j / 10, "tr": np.full(5, float(done_rows))})
    return run


def lines(x="axis:Vsd", y="axis:Vgt", readout="s", **kw):
    return PanelSpec("p", "multiline", "", readout, x, y, **kw)


def draw(run, panel, theme=THEME):
    figure, _, binned = figure_parts(run, panel, theme)
    traces = [t for t in figure["data"] if t.get("name") != "newest"]
    return figure, traces, binned


def ys(trace):
    """A trace's y values (the figure carries them as Plotly's typed arrays)."""
    import base64
    value = trace["y"]
    return np.frombuffer(base64.b64decode(value["bdata"]), dtype=value["dtype"]) if isinstance(value, dict) else np.asarray(value)


class TestModel:
    def test_it_needs_two_dimensions_and_is_offered_with_the_heatmap(self):
        one_axis = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S, TR], axes=[AxisInfo("x", 0, "V", np.arange(3.0))])
        assert kinds_for(one_axis) == ["line", "multiline", "heatmap"]                  # the trace against x
        assert [r.name for r in readouts_for(one_axis, "multiline")] == ["tr"]          # a number has one dimension

    def test_what_it_may_show(self):
        run = scan()
        assert validate(run, lines()) is None
        assert validate(run, lines(y=None)) == "choose what to draw one line per"
        assert validate(run, lines(y="axis:Vsd")) == "x and y must be different"
        assert "stacked" in validate(run, lines(y="stack:Vgt,Vsd"))
        assert validate(run, lines(colormap="Viridis", reverse=True)) is None           # the lines' colours
        assert validate(run, lines(centre=True)) == "centre on 0 only applies to heatmaps"
        assert validate(run, lines(waterfall=True, spacing=0.5)) is None
        assert validate(run, lines(waterfall=True, spacing=-1.0)) == "a waterfall's spacing is a positive number"
        assert validate(run, lines(spacing=1.0)) == "a waterfall's spacing is a positive number"   # spacing without waterfall
        assert validate(run, PanelSpec("p", "line", "", "s", "axis:Vsd", waterfall=True)) == "a waterfall only applies to multi-line plots"

    def test_default_axes(self):
        run = scan()
        assert default_xy(run, S, "multiline") == ("axis:Vsd", "axis:Vgt")             # the inner sweep across, one line per outer
        assert default_xy(run, TR, "multiline") == ("dim:freq", "axis:Vsd")              # a trace across, one line per sweep value

    def test_title_and_summary(self):
        run = scan()
        assert plot_title(run, lines()) == ("Vsd sweeps", "s vs Vsd, one line per Vgt")
        assert plot_title(run, lines(x="dim:freq", readout="tr", waterfall=True)) == ("Tr by Vgt", "tr vs freq, one line per Vgt, waterfall")
        assert panel_summary(lines(waterfall=True)) == "Multi-line · Vsd, per Vgt · waterfall"

    def test_make_spec_keeps_the_waterfall(self):
        panel = make_spec(scan(), "multiline", "s", "axis:Vsd", "axis:Vgt", waterfall=True, spacing=0.25)
        assert (panel.kind, panel.waterfall, panel.spacing, panel.title) == ("multiline", True, 0.25, "Vsd sweeps")
        with pytest.raises(ValueError):
            make_spec(scan(), "multiline", "s", "axis:Vsd", "axis:Vsd")


class TestFigure:
    def test_one_line_per_measured_row_coloured_along_y_and_the_live_row_on_top(self):
        run = scan(rows=4, done_rows=2, last_cols=1)                                    # row 2 is being measured
        figure, traces, binned = draw(run, lines())
        assert [t["name"] for t in traces] == ["Vgt = −1 V", "Vgt = −0.3333 V", "Vgt = 0.3333 V"]
        assert traces[-1]["line"] == {"color": THEME["live"], "width": 2.2}
        ramp = THEME["sweep_colorscale"]
        assert traces[0]["line"]["color"] == plotly.colors.sample_colorscale(ramp, [0.0])[0]       # its place in all of Vgt
        assert traces[1]["line"]["color"] == plotly.colors.sample_colorscale(ramp, [1 / 3])[0]
        (newest,) = [t for t in figure["data"] if t.get("name") == "newest"]
        assert newest["x"] == [0.0] and newest["y"] == [2.0]                           # the point measured last
        assert binned is None and "Vgt" in traces[0]["hovertemplate"]
        assert figure["layout"]["xaxis"]["title"]["text"] == "Vsd (mV)" and figure["layout"]["yaxis"]["title"]["text"] == "s (A)"

    def test_a_finished_run_has_no_live_row(self):
        run = scan()
        run.finish("completed")
        figure, traces, _ = draw(run, lines())
        assert len(traces) == 4 and THEME["live"] not in [t["line"]["color"] for t in traces]
        assert not [t for t in figure["data"] if t.get("name") == "newest"]

    def test_a_slider_pinned_elsewhere_means_no_live_row(self):
        run = scan(done_rows=2, last_cols=1)
        _, traces, _ = draw(run, lines(x="dim:freq", y="axis:Vgt", readout="tr", slices={"axis:Vsd": 2}))
        assert THEME["live"] not in [t["line"]["color"] for t in traces]

    def test_a_snake_scan_is_drawn_by_coordinate(self):
        run = scan(snake=True)
        _, traces, _ = draw(run, lines())
        assert ys(traces[1]).tolist() == pytest.approx([1.0, 1.1, 1.2])             # the reversed row reads forwards

    def test_many_rows_draw_every_kth_and_the_latest_and_say_so(self):
        rows = 3 * MAX_LINES + 1
        run = scan(rows=rows, cols=2, done_rows=rows - 2, last_cols=1)
        _, traces, binned = draw(run, lines())
        assert len(traces) <= MAX_LINES + 3 and binned == "every 4th Vgt"
        names = [t["name"] for t in traces]
        assert names[0].startswith("Vgt = −1 V") and traces[-1]["line"]["color"] == THEME["live"]   # the live row, last
        figure_again, again, _ = draw(scan(rows=rows, cols=2, done_rows=rows - 1, last_cols=1), lines())
        assert again[0]["line"]["color"] == traces[0]["line"]["color"]                 # a line keeps its colour

    def test_a_chosen_map_colours_the_lines(self):
        run = scan()
        run.finish("completed")
        _, traces, _ = draw(run, lines(colormap="Viridis", reverse=True))
        assert traces[0]["line"]["color"] == plotly.colors.sample_colorscale(plotly.colors.get_colorscale("Viridis"), [1.0])[0]

    def test_the_monitors_latest_spectrum_is_live(self):
        run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=[S, TR])
        for k in range(4):
            run.append(100.0 + k, {"s": float(k), "tr": np.full(5, float(k))})
        figure, traces, _ = draw(run, lines(x="dim:freq", y=TIME, readout="tr"))
        assert len(traces) == 4 and traces[-1]["line"]["color"] == THEME["live"] and traces[-1]["name"].startswith("t = ")


class TestWaterfall:
    def test_each_line_is_lifted_by_its_place_along_y(self):
        run = scan()
        run.finish("completed")
        figure, traces, _ = draw(run, lines(waterfall=True, spacing=2.0))
        for k, trace in enumerate(traces):
            assert ys(trace).tolist() == pytest.approx([k + j / 10 + 2.0 * k for j in range(3)])
        axis = figure["layout"]["yaxis"]
        assert axis["showticklabels"] is False and axis["title"]["text"] == "s (A) · +2 A per Vgt step"
        assert "customdata" in traces[0] and "%{customdata" in traces[0]["hovertemplate"]      # hover says the measured value

    def test_the_automatic_spacing_is_a_typical_lines_height(self):
        run = scan()
        run.finish("completed")
        figure, traces, _ = draw(run, lines(waterfall=True))
        assert (ys(traces[1]) - ys(traces[0])).tolist() == pytest.approx([1.1] * 3)   # 1 apart, + half a row's span 0.2
        assert "+100 mA per Vgt step" in figure["layout"]["yaxis"]["title"]["text"]


class TestLegend:
    def test_the_header_legend_names_the_lines(self):
        run = scan(done_rows=2, last_cols=1)
        legend = sweep_legend(run, lines(), THEME)
        assert (legend["name"], legend["first"], legend["last"], legend["live"]) == ("Vgt", "−1 V", "−333.3 mV", "333.3 mV")
        assert legend["gradient"].startswith("linear-gradient(90deg, ")


class TestBuilder:
    def test_the_form_for_a_multiline(self):
        run = scan()
        draft = builder.new_draft(run, "multiline")
        assert builder.form_fields(run, draft) == ["kind", "readout", "x", "y", "colormap", "waterfall"]
        assert (draft["x"], draft["y"]) == ("axis:Vsd", "axis:Vgt")
        choices = builder.options(run, draft)
        assert not [o for o in choices["x"] if o["value"].startswith("stack:")]          # one line per value, not stacked

    def test_the_waterfall_and_its_spacing(self):
        run = scan()
        draft = builder.change_field(run, builder.new_draft(run, "multiline"), "waterfall", ["on"])
        assert draft["waterfall"] and draft["spacing"] is None
        draft = builder.change_field(run, draft, "spacing", "0,25")
        assert draft["spacing"] == 0.25
        assert builder.change_field(run, draft, "spacing", "lots")["spacing"] == 0.25   # not a number: kept
        assert builder.change_field(run, draft, "spacing", "-1")["spacing"] == 0.25
        assert builder.change_field(run, draft, "spacing", "")["spacing"] is None       # empty: automatic
        args = builder.draft_args(draft)
        assert (args["kind"], args["waterfall"], args["spacing"], args["centre"]) == ("multiline", True, 0.25, False)
        plain = builder.change_field(run, draft, "waterfall", [])
        assert builder.draft_args(plain)["spacing"] is None                              # no spacing without a waterfall

    def test_a_heatmap_draft_never_carries_a_waterfall(self):
        run = scan()
        draft = builder.change_field(run, builder.new_draft(run, "multiline"), "waterfall", ["on"])
        args = builder.draft_args(builder.change_field(run, draft, "kind", "heatmap"))
        assert (args["waterfall"], args["spacing"]) == (False, None)


def test_a_waterfall_is_saved_with_the_layout(tmp_path):
    store = LayoutStore(tmp_path)
    store.save("scan", Layout([lines(waterfall=True, spacing=0.5)]))
    (panel,) = store.load("scan").panels
    assert (panel.kind, panel.waterfall, panel.spacing) == ("multiline", True, 0.5)


def test_the_form_renders_for_a_multiline_with_a_waterfall():
    from dash import html
    from orchid.live.viewer.page.form import _builder_children

    def walk(c):
        yield c
        kids = getattr(c, "children", None)
        for k in kids if isinstance(kids, list) else [kids] if kids is not None and not isinstance(kids, str) else []:
            yield from walk(k)

    run = scan()
    draft = builder.new_draft(run, "multiline")
    labels = [c.children for c in walk(html.Div(_builder_children(run, draft))) if getattr(c, "className", "") == "lp-label"]
    assert labels == ["Plot type", "Readout", "X axis", "One line per", "Colours", "Lines"]
    on = builder.change_field(run, draft, "waterfall", ["on"])
    spacing = [c for c in walk(html.Div(_builder_children(run, on))) if getattr(c, "id", None) == {"type": "lp-field", "name": "spacing"}]
    assert len(spacing) == 1 and spacing[0].placeholder == "auto" and spacing[0].value == ""
    flags = [c.id["name"] for c in walk(html.Div(_builder_children(run, draft)))
             if isinstance(getattr(c, "id", None), dict) and c.id.get("name") in ("reverse", "centre")]
    assert flags == ["reverse"]                                          # no centre on 0 for lines
