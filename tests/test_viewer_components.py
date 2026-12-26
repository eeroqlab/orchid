"""Readouts with a component dimension and their own dimensions in the viewer: a ``"component"`` trailing dimension
is picked in its own field, every other trailing dimension can go on x or y (or a slider) like a sweep axis or a
monitor's time, any axis can be drawn against its index, and layouts saved by the earlier plot types are translated."""

import base64
import json

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo, TrailingDim
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer import builder
from orchid.live.viewer.events import LIGHT_PALETTE, compare_rows, event_records
from orchid.live.viewer.figures import figure_and_note
from orchid.live.viewer.layout import Layout, LayoutStore
from orchid.live.viewer.model import (
    MAX_TIME_ROWS, TIME, PanelSpec, component_dim, default_panels, make_spec, own_dims, plot_data, plot_title,
    resolve_own, validate,
)
from orchid.live.viewer.state import ViewerState

THEME = THEMES["orchid"]
F5 = np.linspace(4e9, 8e9, 5)
VGT = AxisInfo("Vgt", 0, "V", np.array([0.0, 1.0, 2.0]))

S = ReadoutInfo("s", "scalar", unit="A")
LOCK = ReadoutInfo("lock", "trace", shape=(2,), trailing_dims=(TrailingDim("component", data_units=["V", "V"], values=["X", "Y"]),))
VNA = ReadoutInfo("vna", "image", shape=(2, 5), trailing_dims=(
    TrailingDim("component", data_units=["dB", "deg"], values=["mag", "phase"]), TrailingDim("freq", "Hz", values=F5)))
COLS = ReadoutInfo("cols", "image", shape=(5, 2), trailing_dims=(
    TrailingDim("freq", "Hz", values=F5), TrailingDim("component", values=["I", "Q"])))
CAM = ReadoutInfo("cam", "image", shape=(3, 4), unit="counts")
OLD = ReadoutInfo("old", "image", shape=(3, 5), trailing_dims=(TrailingDim("component", values=["f", "mag", "phase"]),))
LABELS = ReadoutInfo("ports", "trace", shape=(3,), trailing_dims=(TrailingDim("port", values=["a", "b", "c"]),))
TR = ReadoutInfo("tr", "trace", shape=(5,), unit="dB", trailing_dims=(TrailingDim("freq", "Hz", values=F5),))
ALL = (S, LOCK, VNA, COLS, CAM, OLD, LABELS, TR)

def figure_for(run, panel, theme, view=None):
    """The figure, with the card subtitle's note kept beside it for the tests (``_note``)."""
    figure, note = figure_and_note(run, panel, theme, view)
    return {**figure, "_note": note}



def values(i):
    """What every readout returns at measurement point (or sample) ``i``."""
    return {
        "s": float(i), "lock": np.array([10.0 + i, 20.0 + i]),
        "vna": np.vstack([i * 10 + np.arange(5.0), 100 + i * 10 + np.arange(5.0)]),
        "cols": np.arange(10.0).reshape(5, 2) + 100 * i, "cam": np.arange(12.0).reshape(3, 4) + 100 * i,
        "old": np.vstack([F5 + i, i * 10 + np.arange(5.0), -np.arange(5.0)]), "ports": np.array([1.0, 2.0, 3.0]) * i,
        "tr": np.arange(5.0) + 10 * i,
    }


def sweep(readouts=ALL, points=3):
    run = LiveRun(run_id="r", kind="sweep", name="scan", axes=[VGT], readouts=list(readouts), started=1000.0)
    for i in range(points):
        run.set_point((i,), {r.name: values(i)[r.name] for r in readouts})
    return run


def monitor(readouts=ALL, samples=3):
    run = LiveRun(run_id="m", kind="monitor", name="mon", readouts=list(readouts), started=1000.0)
    for i in range(samples):
        run.append(1000.0 + i, {r.name: values(i)[r.name] for r in readouts})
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


def fig(run, panel):
    out = figure_for(run, panel, THEME)
    assert not out["layout"].get("annotations"), out["layout"].get("annotations")
    return out


def titles(f, n=""):
    return f["layout"][f"xaxis{n}"]["title"]["text"], f["layout"][f"yaxis{n}"]["title"]["text"]


def heading(f):
    return f["_note"]


# ── the model ─────────────────────────────────────────────────────────

class TestComponents:
    def test_the_component_dimension_is_found_by_name_wherever_it_is(self):
        assert component_dim(VNA) == (0, ["mag", "phase"], ["dB", "deg"])
        assert component_dim(COLS) == (1, ["I", "Q"], None)
        assert component_dim(LOCK) == (0, ["X", "Y"], ["V", "V"])
        assert component_dim(LABELS) is None and component_dim(CAM) is None and component_dim(S) is None

    def test_the_readouts_own_dimensions_leave_the_component_out(self):
        assert [d.id for d in own_dims(VNA)] == ["dim:freq"]
        assert [d.id for d in own_dims(COLS)] == ["dim:freq"]
        assert [d.id for d in own_dims(OLD)] == ["dim:#1"]
        assert own_dims(LOCK) == [] and [d.id for d in own_dims(LABELS)] == ["dim:port"]

    @pytest.mark.parametrize("panel,message", [
        (spec("line", "vna", "dim:freq"), "has components (mag, phase): choose one"),
        (spec("line", "vna", "dim:freq", component="volume"), "component 'volume' is not in 'vna'"),
        (spec("line", "tr", "dim:freq", component="mag"), "has no components"),
    ])
    def test_component_problems_say_why(self, panel, message):
        assert message in validate(sweep(), panel)

    def test_titles_say_what_the_plot_is_and_subtitles_name_the_component(self):
        run = sweep()
        assert plot_title(run, spec("line", "vna", "dim:freq", component="mag")) == ("Line cut", "vna · mag vs freq")
        assert plot_title(run, spec("line", "cols", "dim:freq", component="Q")) == ("Line cut", "cols · Q vs freq")
        assert plot_title(run, spec("heatmap", "cam", "dim:#1", "dim:#0")) == ("Cam map", "cam · #1 × #0")


class TestDefaultPanels:
    def test_a_sweep_opens_with_components_as_lines_and_pictures_as_heatmaps(self):
        panels = default_panels(sweep(readouts=(S, LOCK, VNA, CAM, TR)))
        assert [(p.kind, p.readout, p.component, p.x, p.y) for p in panels] == [
            ("line", "s", None, "axis:Vgt", None), ("line", "lock", "X", "axis:Vgt", None),
            ("line", "lock", "Y", "axis:Vgt", None), ("line", "vna", "mag", "dim:freq", None),
            ("heatmap", "cam", None, "dim:#1", "dim:#0"), ("line", "tr", None, "dim:freq", None),
        ]
        assert len({p.id for p in panels}) == len(panels)

    def test_a_monitor_opens_with_the_same_but_over_time(self):
        panels = default_panels(monitor(readouts=(S, LOCK, VNA, TR)))
        assert [(p.kind, p.readout, p.component, p.x) for p in panels] == [
            ("line", "s", None, TIME), ("line", "lock", "X", TIME), ("line", "lock", "Y", TIME),
            ("line", "vna", "mag", "dim:freq"), ("line", "tr", None, "dim:freq"),
        ]

    def test_every_default_panel_is_valid(self):
        for run in (sweep(), monitor()):
            for panel in default_panels(run):
                assert validate(run, panel) is None, panel


# ── figures ───────────────────────────────────────────────────────────

class TestSweepFigures:
    def test_a_component_against_its_own_axis(self):
        f = fig(sweep(), spec("line", "vna", "dim:freq", component="mag"))          # latest point: i = 2
        np.testing.assert_allclose(arr(f["data"][0]["x"]), F5)
        np.testing.assert_allclose(arr(f["data"][0]["y"]), 20 + np.arange(5.0))
        assert titles(f) == ("freq (Hz)", "vna · mag (dB)") and heading(f) == "Vgt = 2 V (latest)"

    def test_the_component_on_the_second_axis(self):
        f = fig(sweep(), spec("line", "cols", "dim:freq", component="Q"))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), (np.arange(10.0).reshape(5, 2) + 200)[:, 1])

    def test_a_point_of_the_trace_against_the_sweep_with_the_frequency_on_a_slider(self):
        f = fig(sweep(), spec("line", "vna", "axis:Vgt", component="phase", slices={"dim:freq": 3}))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [103, 113, 123])
        assert titles(f) == ("Vgt (V)", "vna · phase (deg)") and heading(f) == "freq = 7e+09 Hz"

    def test_the_frequency_slider_starts_at_the_first_point(self):
        f = fig(sweep(), spec("line", "tr", "axis:Vgt"))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [0, 10, 20])

    def test_a_component_of_a_trace_against_the_sweep(self):
        f = fig(sweep(), spec("line", "lock", "axis:Vgt", component="X"))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [10, 11, 12])
        assert titles(f) == ("Vgt (V)", "lock · X (V)")

    def test_a_heatmap_of_the_component_with_either_axis_across(self):
        a = fig(sweep(), spec("heatmap", "vna", "dim:freq", "axis:Vgt", component="mag"))
        z = arr(a["data"][0]["z"])
        assert z.shape == (3, 5) and z[1, 2] == 12.0
        np.testing.assert_allclose(arr(a["data"][0]["x"]), F5)
        assert titles(a) == ("freq (Hz)", "Vgt (V)") and a["data"][0]["colorbar"]["title"]["text"] == "vna · mag (dB)"
        b = fig(sweep(), spec("heatmap", "vna", "axis:Vgt", "dim:freq", component="mag"))
        assert arr(b["data"][0]["z"]).shape == (5, 3) and arr(b["data"][0]["z"])[2, 1] == 12.0

    def test_both_axes_as_index(self):
        f = fig(sweep(), spec("heatmap", "tr", "dim:freq", "axis:Vgt", index_axes=("x", "y")))
        np.testing.assert_allclose(arr(f["data"][0]["x"]), np.arange(5.0))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [0, 1, 2])
        assert titles(f) == ("freq index", "Vgt index")

    def test_without_coordinates_the_axis_is_the_index(self):
        f = fig(sweep(), spec("line", "old", "dim:#1", component="mag"))
        np.testing.assert_allclose(arr(f["data"][0]["x"]), np.arange(5.0))
        assert titles(f)[0] == "index"

    def test_a_frequency_stored_as_a_component_is_a_component(self):
        f = fig(sweep(), spec("line", "old", "dim:#1", component="f"))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), F5 + 2)

    def test_a_picture_with_rows_and_columns(self):
        f = fig(sweep(), spec("heatmap", "cam", "dim:#1", "dim:#0"))
        np.testing.assert_allclose(arr(f["data"][0]["z"]), np.arange(12.0).reshape(3, 4) + 200)
        assert titles(f) == ("column", "row") and f["data"][0]["colorbar"]["title"]["text"] == "cam (counts)"

    def test_a_picture_follows_its_slider(self):
        f = fig(sweep(), spec("heatmap", "cam", "dim:#1", "dim:#0", slices={"axis:Vgt": 0}))
        np.testing.assert_allclose(arr(f["data"][0]["z"]), np.arange(12.0).reshape(3, 4))
        assert heading(f) == "Vgt = 0 V"

    def test_a_labelled_dimension_that_is_not_the_component_is_an_axis_with_labels(self):
        f = fig(sweep(), spec("heatmap", "ports", "dim:port", "axis:Vgt"))
        assert list(f["data"][0]["x"]) == ["a", "b", "c"]
        f = fig(sweep(), spec("line", "ports", "axis:Vgt", slices={"dim:port": 1}))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [0, 2, 4])
        assert heading(f) == "port = b"


class TestMonitorFigures:
    def test_the_trace_is_the_latest_sample(self):
        f = fig(monitor(), spec("line", "tr", "dim:freq"))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), np.arange(5.0) + 20)
        assert heading(f) == "t = 00:02.0 (latest)"

    def test_a_pinned_sample(self):
        f = fig(monitor(), spec("line", "vna", "dim:freq", component="phase", slices={TIME: 0}))
        np.testing.assert_allclose(arr(f["data"][0]["y"]), 100 + np.arange(5.0))
        assert heading(f) == "t = 00:00.0"

    def test_before_any_sample_the_trace_is_empty_and_says_why(self):
        f = figure_for(monitor(samples=0), spec("line", "tr", "dim:freq"), THEME)
        assert len(arr(f["data"][0]["y"])) == 0 and heading(f) == "no samples yet"
        assert [a["text"] for a in f["layout"]["annotations"]] == ["Waiting for the first sample"]

    def test_the_trace_against_time_as_a_heatmap(self):
        f = fig(monitor(), spec("heatmap", "tr", "dim:freq", TIME))
        z = arr(f["data"][0]["z"])
        assert z.shape == (3, 5) and z[1, 3] == 13
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [0, 1, 2])
        assert titles(f) == ("freq (Hz)", "time (s)")

    def test_time_across_works_too(self):
        f = fig(monitor(), spec("heatmap", "tr", TIME, "dim:freq"))
        assert arr(f["data"][0]["z"]).shape == (5, 3)
        np.testing.assert_allclose(arr(f["data"][0]["x"]), [0, 1, 2])

    def test_the_heatmap_follows_the_window_and_the_component(self):
        f = fig(monitor(samples=10), spec("heatmap", "vna", "dim:freq", TIME, component="mag", window=3.0))
        y = arr(f["data"][0]["y"])
        assert y[0] == 6.0 and y[-1] == 9.0
        assert f["data"][0]["colorbar"]["title"]["text"] == "vna · mag (dB)"

    def test_a_long_run_is_thinned_but_keeps_the_first_and_latest_samples(self):
        run = monitor(readouts=(TR,), samples=2500)
        y = arr(fig(run, spec("heatmap", "tr", "dim:freq", TIME))["data"][0]["y"])
        assert len(y) <= MAX_TIME_ROWS and y[-1] == 2499 and y[0] == 0

    def test_one_frequency_against_time_has_the_events_strip(self):
        f = figure_for(monitor(), spec("line", "tr", TIME, slices={"dim:freq": 2}), THEME)
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [2, 12, 22])
        assert any(t.get("name") == "events" for t in f["data"])
        assert heading(f) == "freq = 6e+09 Hz"

    def test_a_component_against_time(self):
        f = figure_for(monitor(), spec("line", "lock", TIME, component="Y"), THEME)
        np.testing.assert_allclose(arr(f["data"][0]["y"]), [20, 21, 22])
        assert f["layout"]["yaxis2"]["title"]["text"] == "lock · Y (V)"

    def test_the_compare_panel_reads_what_the_plot_shows(self):
        run = monitor(readouts=(LOCK,), samples=10)
        run.add_event(1002.0, "Vgt", 0.5)
        run.add_event(1006.0, "Vgt", 1.0)
        series = plot_data(run, spec("line", "lock", TIME, component="Y")).values
        rows = compare_rows(run, "lock", event_records(run, LIGHT_PALETTE), "event", values=series)
        assert [r.value for r in rows] == [22.0, 26.0]


# ── builder, layouts, state, app ──────────────────────────────────────

class TestSavedAndState:
    def test_component_axes_and_index_survive_a_layout_round_trip(self, tmp_path):
        store = LayoutStore(tmp_path)
        store.save("x", Layout([spec("heatmap", "vna", "dim:freq", "axis:Vgt", component="mag", index_axes=("x", "y"),
                                     slices={"dim:freq": 2})]))
        panel = store.load("x").panels[0]
        assert (panel.component, panel.x, panel.y, panel.index_axes, panel.slices) == (
            "mag", "dim:freq", "axis:Vgt", ("x", "y"), {"dim:freq": 2})

    @pytest.mark.parametrize("bad", [{"component": 3}, {"x": ""}, {"y": 4}, {"index_axes": "x"}, {"index_axes": ["x", 1]}])
    def test_a_damaged_entry_is_skipped(self, tmp_path, bad):
        store = LayoutStore(tmp_path)
        store.save("x", Layout([spec("line", "tr", "dim:freq")]))
        data = json.loads(store.path_for("x").read_text())
        data["panels"][0].update(bad)
        store.path_for("x").write_text(json.dumps(data))
        assert store.load("x").panels == []

    @pytest.mark.parametrize("entry,expected", [
        ({"kind": "line", "readout": "s", "axes": ["Vgt"], "slices": {}}, ("line", "axis:Vgt", None, None)),
        ({"kind": "trace", "readout": "vna", "axes": [], "layer": "phase"}, ("line", "dim:freq", None, "phase")),
        ({"kind": "trace_map", "readout": "tr", "axes": ["Vgt"]}, ("heatmap", "dim:freq", "axis:Vgt", None)),
        ({"kind": "image", "readout": "cam", "axes": []}, ("heatmap", "dim:#1", "dim:#0", None)),
    ])
    def test_layouts_of_the_earlier_plot_types_are_translated(self, tmp_path, entry, expected):
        store = LayoutStore(tmp_path)
        store.path_for("x").parent.mkdir(parents=True, exist_ok=True)
        store.path_for("x").write_text(json.dumps({"version": 1, "columns": 2, "panels": [{"id": "p1", **entry}]}))
        run = sweep()
        panel = resolve_own(run, store.load("x").panels[0])
        assert (panel.kind, panel.x, panel.y, panel.component) == expected and validate(run, panel) is None

    def test_earlier_monitor_plots_are_translated_with_their_window(self, tmp_path):
        store = LayoutStore(tmp_path)
        store.path_for("x").parent.mkdir(parents=True, exist_ok=True)
        store.path_for("x").write_text(json.dumps({"version": 1, "columns": 2, "panels": [
            {"id": "p1", "kind": "monitor", "readout": "s", "axes": [], "window": 30.0},
            {"id": "p2", "kind": "time_map", "readout": "tr", "axes": [], "window": 60.0}]}))
        run = monitor()
        panels = [resolve_own(run, p) for p in store.load("x").panels]
        assert [(p.kind, p.x, p.y, p.window) for p in panels] == [("line", TIME, None, 30.0), ("heatmap", "dim:freq", TIME, 60.0)]
        assert all(validate(run, p) is None for p in panels)

    def test_the_state_adds_edits_and_pins_a_readouts_own_dimension(self, tmp_path):
        class Client:
            run = sweep()
        state = ViewerState(Client(), LayoutStore(tmp_path))
        state.sync()
        panel = state.add("line", "vna", "axis:Vgt", component="phase", index_axes=("x",))
        assert (panel.component, panel.index_axes, panel.title) == ("phase", ("x",), "Vna · phase vs Vgt")
        assert state.set_slice(panel.id, "dim:freq", 9) is True and state.panel(panel.id).slices == {"dim:freq": 4}
        changed = state.update(panel.id, "line", "vna", "dim:freq", component="mag")
        assert changed.component == "mag" and changed.index_axes == () and changed.slices == {}
        assert LayoutStore(tmp_path).load("scan").panels[-1].component == "mag"


def test_the_form_renders_the_type_choice_a_component_dropdown_and_index_toggles():
    from orchid.live.viewer.page.form import _builder_children
    run = sweep()
    draft = builder.change_field(run, builder.new_draft(run, "heatmap"), "readout", "vna")
    text = json.dumps(_builder_children(run, draft), default=lambda o: o.to_plotly_json())
    assert '"name": "component"' in text and '"name": "index_x"' in text and '"name": "index_y"' in text
    assert "mag (dB)" in text and "Component" in text and "RadioItems" in text


def test_a_made_spec_for_a_monitor_trace_at_one_frequency_is_valid():
    run = monitor()
    panel = make_spec(run, "line", "tr", TIME, slices={"dim:freq": 2}, window=30)
    assert panel.slices == {"dim:freq": 2} and validate(run, panel) is None
