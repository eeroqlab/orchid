"""The plot builder's form logic: plot type (line or heatmap), readout, component, x and y with their index toggles,
the window; sensible defaults, and what changing a field does to the others. No web code."""

import numpy as np

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.builder import WINDOWS, change_field, draft_args, draft_for, form_fields, new_draft, options
from orchid.live.viewer.model import TIME, PanelSpec, make_spec, validate

Z = AxisInfo("z", 0, "T", np.arange(3.0))
X = AxisInfo("x", 1, "V", np.arange(4.0))
Y = AxisInfo("y", 2, None, np.arange(5.0))
S = ReadoutInfo("s", "scalar", unit="A")
U = ReadoutInfo("u", "scalar")
T = ReadoutInfo("tr", "trace", shape=(6,), trailing_dims=(TrailingDim("freq", "Hz", values=np.arange(6.0)),))
VNA = ReadoutInfo("vna", "image", shape=(2, 6), trailing_dims=(
    TrailingDim("component", data_units=["dB", "deg"], values=["mag", "phase"]), TrailingDim("freq", "Hz", values=np.arange(6.0))))


def cube(readouts=(S, U, T, VNA)):
    return LiveRun(run_id="r", kind="sweep", name="cube", axes=[Z, X, Y], readouts=list(readouts))


def line_scan():
    return LiveRun(run_id="r", kind="sweep", name="l", axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[S, T])


def monitor():
    return LiveRun(run_id="m", kind="monitor", name="m", readouts=[S, T, VNA])


def valid(run, draft):
    args = draft_args(draft)
    return validate(run, PanelSpec("p", args["kind"], "", args["readout"], args["x"], args["y"], args["component"],
                                   args["index_axes"], {}, args["window"]))


class TestFields:
    def test_the_form_shows_what_the_plot_needs(self):
        run = cube()
        assert form_fields(run, new_draft(run, "line")) == ["kind", "readout", "x"]
        assert form_fields(run, new_draft(run, "heatmap")) == ["kind", "readout", "x", "y", "colormap"]
        draft = change_field(run, new_draft(run, "line"), "readout", "vna")
        assert form_fields(run, draft) == ["kind", "readout", "component", "x"]

    def test_the_window_appears_when_time_is_on_an_axis(self):
        run = monitor()
        draft = new_draft(run, "line")
        assert draft["x"] == TIME and form_fields(run, draft) == ["kind", "readout", "x", "window"]
        draft = change_field(run, draft, "readout", "tr")
        assert draft["x"] == "dim:freq" and "window" not in form_fields(run, draft)


class TestNewDraft:
    def test_the_first_plot_type_of_a_run_with_defaults_that_are_valid(self):
        run = cube()
        draft = new_draft(run)
        assert draft["target"] == "new" and draft["kind"] == "line" and draft["readout"] == "s"
        assert draft["x"] == "axis:y" and valid(run, draft) is None              # the innermost axis

    def test_each_readout_starts_with_valid_axes(self):
        run = cube()
        for kind in ("line", "heatmap"):
            for readout in ("s", "u", "tr", "vna"):
                draft = change_field(run, new_draft(run, kind), "readout", readout)
                assert valid(run, draft) is None, (kind, readout)

    def test_a_heatmap_starts_with_the_two_innermost_axes(self):
        heat = new_draft(cube(), "heatmap")
        assert (heat["x"], heat["y"]) == ("axis:y", "axis:x")

    def test_a_readout_with_its_own_dimension_starts_with_it_on_x(self):
        run = cube()
        draft = change_field(run, new_draft(run, "heatmap"), "readout", "tr")
        assert (draft["x"], draft["y"]) == ("dim:freq", "axis:y")
        draft = change_field(run, new_draft(run, "line"), "readout", "vna")
        assert (draft["x"], draft["component"]) == ("dim:freq", "mag")

    def test_monitor_runs_start_with_time(self):
        draft = new_draft(monitor())
        assert draft["x"] == TIME and valid(monitor(), draft) is None and draft_args(draft)["window"] is None

    def test_no_run_no_draft(self):
        assert new_draft(None) is None


class TestChangingFields:
    def test_changing_the_type_keeps_what_still_fits_and_fixes_the_rest(self):
        run = cube()
        draft = change_field(run, new_draft(run, "line"), "readout", "u")
        draft = change_field(run, draft, "x", "axis:z")
        heat = change_field(run, draft, "kind", "heatmap")
        assert heat["readout"] == "u" and heat["x"] == "axis:z" and heat["y"] is not None and valid(run, heat) is None
        back = change_field(run, heat, "kind", "line")
        assert back["y"] is None and valid(run, back) is None

    def test_choosing_for_x_what_y_shows_swaps_the_two(self):
        run = cube()
        draft = new_draft(run, "heatmap")                                      # x=y, y=x
        swapped = change_field(run, draft, "x", "axis:x")
        assert (swapped["x"], swapped["y"]) == ("axis:x", "axis:y") and valid(run, swapped) is None
        again = change_field(run, swapped, "y", "axis:x")
        assert (again["x"], again["y"]) == ("axis:y", "axis:x")

    def test_axes_on_the_same_dimension_never_both_chosen(self):
        run = LiveRun(run_id="r", kind="sweep", name="n", readouts=[S], axes=[
            AxisInfo("a", 0, None, np.arange(3.0)), AxisInfo("b", 0, None, np.arange(3.0)), AxisInfo("c", 1, None, np.arange(4.0)),
            AxisInfo("d", 2, None, np.arange(2.0)),
        ])
        draft = change_field(run, new_draft(run, "heatmap"), "x", "axis:a")
        draft = change_field(run, draft, "y", "axis:b")
        assert valid(run, draft) is None and (draft["x"], draft["y"]) != ("axis:a", "axis:b")

    def test_the_component_is_kept_only_if_the_readout_has_it(self):
        run = cube()
        draft = change_field(run, change_field(run, new_draft(run, "line"), "readout", "vna"), "component", "phase")
        assert draft["component"] == "phase"
        assert change_field(run, draft, "component", "volume")["component"] == "phase"
        assert change_field(run, draft, "readout", "tr")["component"] is None

    def test_an_axis_the_new_readout_lacks_falls_back_to_its_default(self):
        run = cube()
        draft = change_field(run, new_draft(run, "line"), "readout", "tr")
        assert draft["x"] == "dim:freq"
        assert change_field(run, draft, "readout", "s")["x"] == "axis:y"

    def test_index_toggles(self):
        run = cube()
        draft = change_field(run, new_draft(run, "heatmap"), "index_y", ["on"])
        draft = change_field(run, draft, "index_x", ["on"])
        assert sorted(draft["index"]) == ["x", "y"]
        assert change_field(run, draft, "index_y", [])["index"] == ["x"]
        assert change_field(run, draft, "kind", "line")["index"] == ["x"]

    def test_time_cannot_be_an_index(self):
        run = monitor()
        assert change_field(run, new_draft(run, "line"), "index_x", ["on"])["index"] == []

    def test_unknown_values_are_ignored_rather_than_stored(self):
        run = cube()
        draft = new_draft(run)
        assert change_field(run, draft, "readout", "ghost")["readout"] == "s"
        assert change_field(run, draft, "x", "axis:ghost")["x"] == draft["x"]
        assert change_field(run, draft, "kind", "sparkle")["kind"] == "line"

    def test_a_change_clears_the_error(self):
        run = cube()
        draft = dict(new_draft(run), error="oops")
        assert change_field(run, draft, "readout", "u").get("error") is None

    def test_the_window_is_a_known_choice(self):
        run = monitor()
        draft = change_field(run, new_draft(run), "window", 60)
        assert draft_args(draft)["window"] == 60.0
        assert draft_args(change_field(run, draft, "window", 0))["window"] is None
        assert draft_args(change_field(run, draft, "window", 7))["window"] == 60.0      # not a choice: unchanged

    def test_the_original_draft_is_not_modified(self):
        run = cube()
        draft = new_draft(run)
        before = dict(draft)
        change_field(run, draft, "kind", "heatmap")
        assert draft == before


class TestEditingAnExistingPanel:
    def test_the_draft_of_a_panel_has_its_values_and_target(self):
        run = cube()
        panel = make_spec(run, "heatmap", "vna", "dim:freq", "axis:z", component="phase", index_axes=("y",), id="p3")
        draft = draft_for(run, panel)
        assert (draft["target"], draft["kind"], draft["readout"], draft["x"], draft["y"]) == ("p3", "heatmap", "vna", "dim:freq", "axis:z")
        assert draft_args(draft) == {"kind": "heatmap", "readout": "vna", "x": "dim:freq", "y": "axis:z", "component": "phase",
                                     "index_axes": ("y",), "window": None, "colormap": None, "reverse": False, "centre": False,
                                     "waterfall": False, "spacing": None, "scales": {}, "directions": {}}

    def test_a_panel_against_time_keeps_its_window(self):
        run = monitor()
        panel = make_spec(run, "line", "s", TIME, window=300)
        assert draft_args(draft_for(run, panel))["window"] == 300.0


class TestOptions:
    def test_choices_follow_the_draft(self):
        run = cube()
        choices = options(run, new_draft(run, "line"))
        assert choices["kind"] == [{"label": "Line", "value": "line"}, {"label": "Multi-line", "value": "multiline"},
                                   {"label": "Heatmap", "value": "heatmap"}]
        assert [o["value"] for o in choices["readout"]] == ["s", "u", "tr", "vna"]
        assert [o["value"] for o in choices["x"]][:4] == ["axis:z", "axis:x", "axis:y", "stack:z,x"]
        assert choices["x"][0]["label"] == "z (T)" and choices["x"][2]["label"] == "y"
        assert choices["readout"][0]["label"] == "s (A)"
        vna = options(run, change_field(run, new_draft(run, "line"), "readout", "vna"))
        assert [o["value"] for o in vna["x"]][:5] == ["axis:z", "axis:x", "axis:y", "dim:freq", "stack:z,x"]
        assert {"label": "x ▸ y", "value": "stack:x,y"} in vna["x"]
        assert vna["component"] == [{"label": "mag (dB)", "value": "mag"}, {"label": "phase (deg)", "value": "phase"}]

    def test_windows(self):
        assert [v for v, _ in WINDOWS][0] == 0 and options(monitor(), new_draft(monitor()))["window"][0]["label"] == "All samples"

    def test_a_line_scan_of_scalars_offers_no_heatmap(self):
        run = LiveRun(run_id="r", kind="sweep", name="l", axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[S])
        assert [o["value"] for o in options(run, new_draft(run))["kind"]] == ["line"]
        assert [o["value"] for o in options(line_scan(), new_draft(line_scan(), "heatmap"))["readout"]] == ["tr"]
