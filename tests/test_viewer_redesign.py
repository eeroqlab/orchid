"""The pieces added by the viewer redesign (docs/orchid-viewer-redesign.md): the layouts of the layout picker and where
the cards go in them, automatic plot titles, the Now strip's texts, the line-cut slider's range and the real minus."""

from types import SimpleNamespace

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.callbacks.plots import with_zoom
from orchid.live.viewer.page.layouts import card_placement
from orchid.live.viewer.arrangements import DEFAULT, LAYOUTS, ORDER, UNITS, arrange
from orchid.live.viewer.figures import MINUS, cut_max, cut_value, num
from orchid.live.viewer.model import PanelSpec, plot_title, plot_titles, slider_dims
from orchid.live.viewer.rail import STALL_MIN, activity_text, run_summary, scan_direction

S = ReadoutInfo("s", "scalar", unit="A")
T = ReadoutInfo("t", "scalar", unit="V")


def sweep(snake=False, points=((0, 0), (0, 1))):
    run = LiveRun(run_id="r", kind="sweep", name="scan", snake=snake, readouts=[S, T],
                  axes=[AxisInfo("Vgt", 0, "V", np.linspace(-1.0, 1.0, 3)), AxisInfo("Vsd", 1, "mV", np.arange(4.0))])
    for k, index in enumerate(points):
        run.set_point(index, {"s": float(k), "t": -float(k)})
    return run


def card(pid, kind="line"):
    return SimpleNamespace(id=pid, kind=kind)


# ── the layouts ───────────────────────────────────────────────────────

class TestLayouts:
    def test_there_are_nine_in_the_pickers_order_and_the_default_is_one_of_them(self):
        assert len(ORDER) == 9 and set(ORDER) == set(LAYOUTS) and DEFAULT in ORDER

    @pytest.mark.parametrize("layout_id", ORDER)
    def test_every_layout_tiles_the_six_column_grid_exactly(self, layout_id):
        arrangement = LAYOUTS[layout_id]
        covered = np.zeros((arrangement.rows, UNITS), dtype=int)
        for slot in arrangement.slots:
            rows, columns = (tuple(int(v) - 1 for v in part.split(" / ")) for part in arrangement.grid_area(slot))
            covered[rows[0]:rows[1], columns[0]:columns[1]] += 1
        assert (covered == 1).all(), covered

    def test_the_main_slot_is_the_large_one(self):
        assert LAYOUTS["main2r"].grid_area("a") == ("1 / 3", "1 / 5") and LAYOUTS["main2r"].grid_area("c") == ("2 / 3", "5 / 7")
        assert LAYOUTS["main2b"].grid_area("a") == ("1 / 2", "1 / 7")

    def test_a_main_layout_puts_the_first_heatmap_in_the_main_slot(self):
        panels = [card("p1"), card("p2", "heatmap"), card("p3"), card("p4", "heatmap")]
        placed = arrange("main2r", panels)
        assert placed.slots == [("a", "p2"), ("b", "p1"), ("c", "p3")] and placed.extras == ["p4"]

    def test_other_layouts_keep_the_list_order_and_leave_empty_slots(self):
        placed = arrange("g2x2", [card("p1"), card("p2", "heatmap")])
        assert placed.slots == [("a", "p1"), ("b", "p2"), ("c", None), ("d", None)] and placed.extras == []

    def test_an_unknown_layout_falls_back_to_the_default(self):
        assert arrange("spiral", [card("p1")]).arrangement.id == DEFAULT


class TestCardPlacement:
    def test_extras_go_two_to_a_row_below_a_divider_that_counts_them(self):
        placed = arrange("main2r", [card(f"p{n}") for n in range(1, 7)])
        styles, grid, slots = card_placement(placed, has_run=True)
        assert styles["p1"] == {"gridRow": "1 / 3", "gridColumn": "1 / 5"}
        assert styles["p4"] == {"gridRow": "4", "gridColumn": "1 / 4"} and styles["p5"] == {"gridRow": "4", "gridColumn": "4 / 7"}
        assert styles["p6"] == {"gridRow": "5", "gridColumn": "1 / 4"}
        (divider,) = [s.to_plotly_json()["props"] for s in slots]
        assert divider["className"] == "ov-overflow-divider" and divider["style"]["gridRow"] == "3"
        assert divider["children"][0].children == "Main + 2 right shows 3 · 3 more below"
        assert grid == {"gridTemplateRows": "repeat(2, var(--ov-row)) auto repeat(2, var(--ov-extra-h))", "--ov-rows": "2",
                        "--ov-more": "1"}                                   # the slots leave room to show there is more

    def test_empty_slots_offer_add_plot_while_there_is_a_run(self):
        placed = arrange("cols3", [card("p1")])
        _, grid, slots = card_placement(placed, has_run=True)
        assert [s.className for s in slots] == ["ov-slot-empty", "ov-slot-empty"]
        assert [s.children[0].id for s in slots] == [{"type": "lp-slot-add", "index": 1}, {"type": "lp-slot-add", "index": 2}]
        assert grid["gridTemplateRows"] == "repeat(1, var(--ov-row))"
        assert card_placement(placed, has_run=False)[2] == []


def test_a_zoom_is_put_back_as_fixed_ranges():
    figure = {"layout": {"xaxis": {"title": "x"}}}
    assert with_zoom(figure, None) is figure
    zoomed = with_zoom(figure, {"xaxis": [1, 2], "yaxis": [3, 4], "bogus": [0, 1]})["layout"]
    assert zoomed["xaxis"] == {"title": "x", "range": [1, 2], "autorange": False}
    assert zoomed["yaxis"] == {"range": [3, 4], "autorange": False} and "bogus" not in zoomed


# ── automatic titles ──────────────────────────────────────────────────

class TestTitles:
    def test_each_kind_of_plot_gets_its_own_title_and_subtitle(self):
        run = sweep()
        assert plot_title(run, PanelSpec("a", "heatmap", "", "s", "axis:Vsd", "axis:Vgt")) == ("S map", "s · Vsd × Vgt")
        assert plot_title(run, PanelSpec("b", "line", "", "s", "axis:Vsd")) == ("Line cut", "s vs Vsd")
        assert plot_title(run, PanelSpec("c", "line", "", "s", "stack:Vgt,Vsd")) == (
            "Vsd sweeps", "s vs Vsd, one trace per Vgt, colored by Vgt")
        assert plot_title(run, PanelSpec("d", "line", "", "s", "time", window=60.0)) == ("S vs time", "s · last 1 min")

    def test_titles_on_one_page_are_made_unique(self):
        run = sweep()
        panels = [PanelSpec("a", "line", "", "s", "axis:Vsd"), PanelSpec("b", "line", "", "t", "axis:Vsd"),
                  PanelSpec("c", "heatmap", "", "s", "axis:Vsd", "axis:Vgt"), PanelSpec("d", "heatmap", "", "s", "axis:Vsd", "axis:Vgt")]
        titles = {pid: title for pid, (title, _) in plot_titles(run, panels).items()}
        assert titles == {"a": "Line cut · s", "b": "Line cut · t", "c": "S map", "d": "S map 2"}


# ── the Now strip ─────────────────────────────────────────────────────

class TestNowStrip:
    def test_the_run_info_line(self):
        assert run_summary(sweep(snake=True)) == "sweep · 3 × 4 · snake"
        monitor = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S, T])
        assert run_summary(monitor) == "monitor · 2 readouts" and run_summary(None) == ""

    def test_the_direction_of_the_fastest_axis_in_a_snake_scan(self):
        assert scan_direction(sweep(snake=True, points=((0, 0), (0, 1)))) == "forward"
        assert scan_direction(sweep(snake=True, points=((0, 0), (1, 3), (1, 2)))) == "reverse"     # odd row: backwards
        assert scan_direction(sweep(snake=False)) is None
        back = LiveRun(run_id="r", kind="sweep", name="s", readouts=[S], snake=True,
                       axes=[AxisInfo("x", 0, "V", np.arange(3.0)), AxisInfo("y", 1, "V", np.array([0.0, 1.0, 1.0, 0.0]))])
        back.set_point((1, 0), {"s": 1.0})
        assert scan_direction(back) is None                                                      # there and back: never turned around

    def test_recent_values_come_in_the_order_they_were_measured(self):
        run = sweep(points=((0, 0), (0, 1), (1, 3), (1, 2), (1, 1)))
        assert run.recent("s", 3).tolist() == [2.0, 3.0, 4.0] and run.recent("s", 99).tolist() == [0, 1, 2, 3, 4]
        monitor = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S])
        for k in range(5):
            monitor.append(100.0 + k, {"s": float(k)})
        assert monitor.recent("s", 2).tolist() == [3.0, 4.0]

    def test_activity_says_when_and_how_fast_then_warns_when_the_data_stops(self):
        run, tracker = sweep(points=((0, 0),)), {}
        assert activity_text(tracker, run, True, 10.0) == ("updated 0.0 s ago", False)
        run.set_point((0, 1), {"s": 1.0})
        run.set_point((0, 2), {"s": 1.0})
        assert activity_text(tracker, run, True, 11.0) == ("updated 0.0 s ago · 2.0 pts/s", False)
        assert activity_text(tracker, run, True, 11.5) == ("updated 0.5 s ago · 2.0 pts/s", False)
        text, stalled = activity_text(tracker, run, True, 11.0 + STALL_MIN + 0.5)
        assert stalled and text == "no new data for 4 s"
        assert activity_text({}, run, False, 20.0) == ("", False)                 # an earlier run says nothing
        run.finish("completed")
        assert activity_text(tracker, run, True, 30.0) == ("", False)

    def test_before_the_first_point(self):
        assert activity_text({}, sweep(points=()), True, 1.0) == ("waiting for the first point", False)


# ── the line cut and the minus sign ───────────────────────────────────

def test_the_slider_reaches_only_as_far_as_the_data():
    run = sweep(points=((0, 0), (1, 0)))
    vgt, = slider_dims(run, PanelSpec("p", "line", "", "s", "axis:Vsd"))
    assert cut_max(run, vgt) == 1 and cut_max(sweep(points=()), vgt) == 0
    assert cut_value(run, vgt, 0) == f"{MINUS}1 V" and cut_value(run, vgt, 9) == "—"


def test_negative_numbers_use_the_real_minus_sign():
    assert num(-0.5) == f"{MINUS}0.5" and num(2.5e-7) == "2.5e-07" and "-" not in num(-3.25e-7).replace("e-", "")


def test_every_theme_has_its_css_block_with_the_same_base_colours():
    import re
    from pathlib import Path
    from orchid.live.viewer.themes import THEMES

    css = (Path(__file__).resolve().parent.parent / "src" / "orchid" / "live" / "viewer" / "assets" / "liveplot.css").read_text()
    for key, theme in THEMES.items():
        block = re.search(r"\.theme-" + re.escape(key) + r" \{(.*?)\}", css, re.S)
        assert block, key
        tokens = dict(re.findall(r"--([\w-]+):\s*([^;]+);", block.group(1)))
        for css_name, py_name in (("surface", "surface"), ("panel", "panel"), ("ink", "ink"), ("accent", "accent"),
                                  ("ink-mute", "ink_mute"), ("ok", "ok"), ("err", "err")):
            assert tokens[css_name].strip().lower() == theme[py_name].lower(), (key, css_name)


def test_dark_orchid_is_the_palette_on_black_with_a_gold_accent():
    from orchid.live.viewer.themes import THEMES

    dark = THEMES["orchid-dark"]
    assert (dark["surface"], dark["ink"], dark["accent"], dark["live"], dark["mode"]) == ("#0B0B0B", "#EEECE6", "#F3D27F", "#6FB08F", "dark")
