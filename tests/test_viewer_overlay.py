"""Kept runs drawn as references: a kept run's Runs row toggles it, it is drawn thin and behind the live line on every
line plot it fits (same readout, unit and x; cut where the live plot's sliders are, at the nearest coordinate), each
in its own quiet colour, and the card's legend names them."""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer.figures import REFERENCE_COLOURS, drawn_references, figure_parts, reference_colour
from orchid.live.viewer.model import PanelSpec
from orchid.live.viewer.page.plots import _panel_chip
from test_viewer_app import pattern_key
from test_viewer_multiline import ys
from test_viewer_runs import _runs_list, _viewed, card, figures_request, finish, page, send, start, texts

THEME = THEMES["orchid"]
S = ReadoutInfo("s", "scalar", unit="A")
TR = ReadoutInfo("tr", "trace", shape=(4,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(4.0)),))


def vg_run(run_id, folder, offset=0.0, points=5, measured=None, vg=None, unit="A", started=1.0):
    """A 1-D sweep of s against Vg (s = Vg + offset), measured up to ``measured`` points."""
    vg = np.linspace(0.0, 1.0, points) if vg is None else np.asarray(vg, dtype=float)
    run = LiveRun(run_id=run_id, kind="sweep", name="scan", readouts=[ReadoutInfo("s", "scalar", unit=unit)],
                  started=started, data_dir=f"/data/{folder}", axes=[AxisInfo("Vg", 0, "V", vg)])
    for i in range(len(vg) if measured is None else measured):
        run.set_point((i,), {"s": vg[i] + offset})
    return run


def grid_run(run_id, folder, b_values, offset=0.0):
    """A B (outer) × Vg (inner) sweep of s = 10·B + Vg + offset, every point measured."""
    vg = np.linspace(0.0, 1.0, 3)
    run = LiveRun(run_id=run_id, kind="sweep", name="scan", readouts=[S], started=1.0, data_dir=f"/data/{folder}",
                  axes=[AxisInfo("B", 0, "T", np.asarray(b_values, dtype=float)), AxisInfo("Vg", 1, "V", vg)])
    for i, b in enumerate(b_values):
        for j, v in enumerate(vg):
            run.set_point((i, j), {"s": 10 * b + v + offset})
    return run


def line(x="axis:Vg", readout="s", **kw):
    return PanelSpec("p", "line", "", readout, x, **kw)


def draw(run, panel, refs, theme=THEME):
    figure, _, _ = figure_parts(run, panel, theme, None, refs)
    return figure


def refs_of(figure):
    return [t for t in figure["data"] if t.get("meta") == "reference"]


class TestFigure:
    def test_a_kept_run_is_drawn_thin_behind_the_live_line_in_its_colour(self):
        live, kept = vg_run("b", "0128", measured=3), vg_run("a", "0127", offset=1.0)
        figure = draw(live, line(), [(kept, 0)])
        (ref,) = refs_of(figure)
        assert figure["data"].index(ref) == 0                                     # behind everything else
        assert ref["name"] == "0127" and ref["mode"] == "lines" and ref["line"]["width"] < 1.5
        assert ref["line"]["color"] == reference_colour(THEME, 0) == REFERENCE_COLOURS["light"][0]
        assert ys(ref).tolist() == pytest.approx([1.0, 1.25, 1.5, 1.75, 2.0])     # the whole earlier run
        assert figure["data"][1]["name"] == "0128"                                # the live line, named by its id
        assert drawn_references(figure) == [("0127", REFERENCE_COLOURS["light"][0])]

    def test_each_slot_has_its_own_colour_and_dark_themes_their_own(self):
        live = vg_run("c", "0129")
        refs = [(vg_run("a", "0127"), 0), (vg_run("b", "0128"), 3)]
        assert [c for _, c in drawn_references(draw(live, line(), refs))] == [REFERENCE_COLOURS["light"][0], REFERENCE_COLOURS["light"][3]]
        dark = draw(live, line(), refs, THEMES["orchid-dark"])
        assert [c for _, c in drawn_references(dark)] == [REFERENCE_COLOURS["dark"][0], REFERENCE_COLOURS["dark"][3]]
        assert len(set(REFERENCE_COLOURS["light"])) == len(REFERENCE_COLOURS["dark"]) == 5
        live_greens = {t["live"].lower() for t in THEMES.values()}
        assert not live_greens & {c.lower() for c in REFERENCE_COLOURS["light"] + REFERENCE_COLOURS["dark"]}

    def test_the_css_swatches_match_the_plot_colours(self):
        css = (Path(__file__).parents[1] / "src/orchid/live/viewer/assets/viewer.css").read_text()
        for mode in ("light", "dark"):
            for slot, colour in enumerate(REFERENCE_COLOURS[mode]):
                assert re.search(rf"--ref-{slot}: {colour};", css), (mode, slot)

    def test_a_run_that_does_not_fit_is_left_out(self):
        live = vg_run("b", "0128")
        other_unit = vg_run("a", "0127", unit="V")
        other_x = LiveRun(run_id="c", kind="sweep", name="scan", readouts=[S], started=1.0, data_dir="/data/0126",
                          axes=[AxisInfo("Vsd", 0, "V", np.linspace(0, 1, 5))])
        no_readout = LiveRun(run_id="d", kind="sweep", name="scan", readouts=[ReadoutInfo("t", "scalar")], started=1.0,
                             axes=[AxisInfo("Vg", 0, "V", np.linspace(0, 1, 5))])
        nothing_yet = vg_run("e", "0125", measured=0)
        assert refs_of(draw(live, line(), [(r, i) for i, r in enumerate([other_unit, other_x, no_readout, nothing_yet])])) == []

    def test_a_slider_cuts_the_reference_at_the_nearest_coordinate(self):
        live = grid_run("b", "0128", [0.0, 0.5, 1.0])
        kept = grid_run("a", "0127", [0.0, 0.52, 1.0, 1.5], offset=100.0)        # a slightly different grid
        figure = draw(live, line(slices={"axis:B": 1}), [(kept, 0)])
        (ref,) = refs_of(figure)
        assert ys(ref).tolist() == pytest.approx([105.2, 105.7, 106.2])          # B = 0.52, the nearest to 0.5

    def test_a_reference_that_never_reached_the_value_is_left_out(self):
        live = grid_run("b", "0128", [0.0, 1.0, 2.0])
        kept = grid_run("a", "0127", [0.0, 0.5, 1.0])
        assert refs_of(draw(live, line(slices={"axis:B": 2}), [(kept, 0)])) == []     # B = 2 is past its end
        assert len(refs_of(draw(live, line(slices={"axis:B": 1}), [(kept, 0)]))) == 1
        stopped = grid_run("c", "0126", [0.0, 1.0, 2.0])
        stopped.data("s")[2] = np.nan                                                    # stopped before B = 2
        assert refs_of(draw(live, line(slices={"axis:B": 2}), [(stopped, 0)])) == []

    def test_different_sliders_do_not_fit(self):
        live = grid_run("b", "0128", [0.0, 1.0])
        assert refs_of(draw(live, line(slices={"axis:B": 0}), [(vg_run("a", "0127"), 0)])) == []

    def test_a_readouts_own_dimension_on_x_is_drawn_too(self):
        def trace_run(run_id, folder, level):
            run = LiveRun(run_id=run_id, kind="sweep", name="scan", readouts=[TR], started=1.0, data_dir=f"/data/{folder}",
                          axes=[AxisInfo("Vg", 0, "V", np.linspace(0, 1, 3))])
            for i in range(3):
                run.set_point((i,), {"tr": np.full(4, level + i)})
            return run

        figure = draw(trace_run("b", "0128", 0.0), line("dim:freq", "tr", slices={"axis:Vg": 2}), [(trace_run("a", "0127", 10.0), 0)])
        (ref,) = refs_of(figure)
        assert ys(ref).tolist() == [12.0] * 4

    def test_only_line_plots_draw_references(self):
        live, kept = grid_run("b", "0128", [0.0, 1.0]), grid_run("a", "0127", [0.0, 1.0])
        heat = PanelSpec("p", "heatmap", "", "s", "axis:Vg", "axis:B")
        multi = PanelSpec("p", "multiline", "", "s", "axis:Vg", "axis:B")
        stacked = line("stack:B,Vg")
        for panel in (heat, multi, stacked):
            assert refs_of(draw(live, panel, [(kept, 0)])) == [], panel.kind


def fill(run, points):
    """Measure the first points of a run the client holds (a run_started carries no data)."""
    for i in range(points):
        run.set_point((i,), {"s": float(i)})
    return run


class TestState:
    def kept_pair(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        fill(start(client, vg_run("a", "0127")), 5)
        finish(client)
        client.keep("a")
        fill(start(client, vg_run("b", "0128", started=2.0)), 2)
        return client, state, app

    def test_a_kept_run_toggles_and_keeps_its_slot(self, tmp_path):
        client, state, _ = self.kept_pair(tmp_path)
        version = state.version
        assert state.toggle_overlay("a") is True and state.version == version + 1
        assert [(r.run_id, slot) for r, slot in state.overlays()] == [("a", 0)]
        assert state.overlay_slot("a") == 0
        assert state.toggle_overlay("a") is False and state.overlays() == [] and state.overlay_slot("a") is None

    def test_slots_are_reused_lowest_first(self, tmp_path):
        client, state, _ = self.kept_pair(tmp_path)
        start(client, vg_run("c", "0129", started=3.0))      # b was not kept: let go
        client.keep("c")
        start(client, vg_run("d", "0130", started=4.0))
        client.keep("d")
        start(client, vg_run("e", "0131", started=5.0))
        for run_id in ("a", "c", "d"):
            state.toggle_overlay(run_id)
        state.toggle_overlay("c")
        state.toggle_overlay("c")
        assert {r.run_id: slot for r, slot in state.overlays()} == {"a": 0, "c": 1, "d": 2}

    def test_only_kept_runs_that_are_not_current(self, tmp_path):
        client, state, _ = self.kept_pair(tmp_path)
        with pytest.raises(ValueError, match="only kept runs"):
            state.toggle_overlay("b")
        client.keep("b")
        with pytest.raises(ValueError, match="current run"):
            state.toggle_overlay("b")

    def test_a_run_let_go_is_not_drawn_and_undo_brings_it_back(self, tmp_path):
        client, state, _ = self.kept_pair(tmp_path)
        state.toggle_overlay("a")
        state.release_runs(["a"])
        assert state.overlays() == [] and state.overlay_slot("a") is None
        state.undo_release()
        assert [(r.run_id, slot) for r, slot in state.overlays()] == [("a", 0)]

    def test_a_shown_run_is_never_its_own_reference(self, tmp_path):
        client, state, _ = self.kept_pair(tmp_path)
        state.toggle_overlay("a")
        assert state.overlays(client.find("a")) == []


def overlay_post(app, trigger, ids, tick=0):
    key = next(k for k in app.callback_map if "lp-runs-error" in k and "lp-runs.children" not in k
               and "lp-run-overlay" in json.dumps(app.callback_map[k]["inputs"]))
    clicks = [{"id": {"type": "lp-run-overlay", "run": r}, "property": "n_clicks", "value": 1 if r == trigger else 0} for r in ids]
    changed = json.dumps({"run": trigger, "type": "lp-run-overlay"}, separators=(",", ":")) + ".n_clicks"
    reply = send(app, {
        "output": key, "outputs": [{"id": "lp-tick", "property": "data"}, {"id": "lp-runs-error", "property": "children"}],
        "inputs": [clicks], "state": [{"id": "lp-tick", "property": "data", "value": tick}], "changedPropIds": [changed],
    })
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


class TestPage:
    def test_kept_rows_have_the_toggle_and_the_current_run_does_not(self, tmp_path):
        client, state, app = TestState().kept_pair(tmp_path)
        client.keep("b")                                              # kept and still running: no toggle
        _, (live, kept), _ = card(client, state)
        assert [(r["id"], r["overlay"]) for r in kept] == [("0128", None), ("0127", "false")]
        assert overlay_post(app, "a", ["a"])["lp-runs-error"]["children"] == ""
        _, (_, kept), _ = card(client, state)
        assert kept[1]["overlay"] == "true"

    def test_the_toggle_says_what_it_does_and_shows_the_slot(self, tmp_path):
        client, state, _ = TestState().kept_pair(tmp_path)
        state.toggle_overlay("a")
        body = texts(_runs_list(client, _viewed(client, state, None), state))
        assert '"aria-label": "Stop overlaying run 0127"' in body and '"data-slot": "0"' in body and "is-overlaid" in body
        state.toggle_overlay("a")
        body = texts(_runs_list(client, _viewed(client, state, None), state))
        assert '"aria-label": "Overlay run 0127 on the line plots"' in body and "is-overlaid" not in body

    def test_the_plots_draw_it_and_the_legend_names_it(self, tmp_path):
        client, state, app = TestState().kept_pair(tmp_path)
        state.toggle_overlay("a")
        response = figures_request(app)
        (panel,) = [p for p in state.panels if p.kind == "line"][:1]
        figure = response[pattern_key("lp-graph", panel.id)]["figure"]
        assert drawn_references(figure) == [("0127", REFERENCE_COLOURS["light"][0])]
        chip = json.dumps(response[pattern_key("lp-chip", panel.id)]["children"])
        assert "ov-ref-legend" in chip and "0128" in chip and "0127" in chip

    def test_the_legend_lists_the_shown_run_then_each_reference(self):
        live = vg_run("b", "0128")
        chip = _panel_chip(live, line(), THEME, None, [("0127", "#5B7FA6"), ("0125", "#B5735A")])
        parts = [c.children[1] for c in chip.children]
        colours = [c.children[0].style["background"] for c in chip.children]
        assert parts == ["0128", "0127", "0125"] and colours == [THEME["traces"][0], "#5B7FA6", "#B5735A"]
        assert _panel_chip(live, line(), THEME, None, ()) is None
