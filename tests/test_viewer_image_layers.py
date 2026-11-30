"""An image readout with components (VNA magnitude and phase over frequency) from a real bench, end to end: the
viewer plots a component of it directly, as the same trace a virtual readout that pulls it out gives (the
virtual-readout recipe stays for derived values such as the minimum), in sweeps and monitors."""

import numpy as np
import pytest

from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, TrailingDim
from orchid.endpoint.client import LiveClient
from orchid.plotting._themes import THEMES
from orchid.vault import open_run
from orchid.viewer import builder
from orchid.viewer.figures import figure_for
from orchid.viewer.model import default_panels, make_spec, validate

FREQ = np.linspace(4e9, 8e9, 41)
READOUTS = ["vna", "vna_mag", "vna_min"]


def arr(value):
    """A figure array as the browser receives it: a plain list, or plotly's base64 typed-array form."""
    if isinstance(value, dict):
        import base64
        return np.frombuffer(base64.b64decode(value["bdata"]), dtype=np.dtype(value["dtype"])).astype(float)
    return np.asarray(value, dtype=float)


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ORCHID_PORT", raising=False)


def make_bench(root):
    state = {"Vgt": 0.0}

    def vna_read():
        """Magnitude (dB) and phase (rad) over FREQ; the dip moves with Vgt."""
        centre = 6e9 + 1e9 * state["Vgt"]
        mag = -10 - 18 * np.exp(-(((FREQ - centre) / 0.25e9) ** 2))
        return np.stack([mag, np.arctan((FREQ - centre) / 0.25e9)])

    bench = Bench(data_root=root)
    bench.add_controller("Vgt", get_func=lambda: state["Vgt"], set_func=lambda v: state.__setitem__("Vgt", v), unit="V")
    bench.add_readout("vna", kind="image", shape=(2, FREQ.size), get_func=vna_read, trailing_dims=[
        TrailingDim("component", values=["mag", "phase"], data_units=["dB", "rad"]),
        TrailingDim("freq", unit="Hz", values=FREQ),
    ])
    bench.add_virtual_readout("vna_mag", sources=["vna"], transform=lambda d: d["vna"][0], kind="trace",
                              shape=(FREQ.size,), unit="dB", trailing_dims=[TrailingDim("freq", unit="Hz", values=FREQ)])
    bench.add_virtual_readout("vna_min", sources=["vna"], transform=lambda d: float(np.min(d["vna"][0])), unit="dB")
    return bench


def follow(bench, proc):
    """Run ``proc`` on a served bench with a viewer's client attached; the client's run and the saved run."""
    server = bench.serve(port=0, batch_interval=0.01)
    try:
        with LiveClient(server.url) as client:
            assert client.wait(lambda c: c.connection == "connected", 10)
            runner = ExperimentRunner(use_experiment_id=False)
            (runner.run_monitor if isinstance(proc, MonitorProcedure) else runner.run)(proc, save_plot=False)
            assert client.wait(lambda c: c.run is not None and c.run.status is not None, 15)
            return client.run, open_run(bench.data_root / proc.name)
    finally:
        bench.stop_serving()


@pytest.fixture(scope="module")
def swept(tmp_path_factory):
    bench = make_bench(tmp_path_factory.mktemp("sweep"))
    proc = Procedure(name="vna_vs_gate", bench=bench, sweeps=[Sweep("Vgt", np.linspace(-1, 1, 21))], readouts=READOUTS)
    return follow(bench, proc)


@pytest.fixture(scope="module")
def monitored(tmp_path_factory):
    bench = make_bench(tmp_path_factory.mktemp("monitor"))
    proc = MonitorProcedure(name="vna_drift", bench=bench, readouts=READOUTS, interval=0.005, duration=0.2)
    return follow(bench, proc)


@pytest.mark.parametrize("which", ["swept", "monitored"])
def test_the_viewer_receives_what_is_saved_and_the_trace_is_the_layer(which, request):
    live, vault = request.getfixturevalue(which)
    assert live.status == "completed" and live.done > 3
    for name in READOUTS:
        np.testing.assert_array_equal(live.data(name), vault.values(name), err_msg=name)
    np.testing.assert_allclose(vault.values("vna_mag"), vault.values("vna", component="mag"))
    dims = live.readouts["vna_mag"].trailing_dims
    assert [d.name for d in dims] == ["freq"] and np.allclose(dims[0].values, FREQ)


def test_a_sweep_opens_with_the_first_component_of_the_image(swept):
    live, _ = swept
    panels = default_panels(live)
    assert {(p.kind, p.readout, p.component, p.x) for p in panels} == {
        ("line", "vna", "mag", "dim:freq"), ("line", "vna_mag", None, "dim:freq"), ("line", "vna_min", None, "axis:Vgt")}


def test_the_builder_offers_the_image_with_its_components(swept):
    live, _ = swept
    draft = builder.new_draft(live, "heatmap")
    choices = builder.options(live, draft)
    assert [o["value"] for o in choices["readout"]] == ["vna", "vna_mag"]
    assert [o["label"] for o in choices["component"]] == ["mag (dB)", "phase (rad)"]


def test_every_plot_of_the_image_builds_and_the_component_is_the_virtual_trace(swept):
    live, _ = swept
    extra = [make_spec(live, "heatmap", "vna", "dim:freq", "axis:Vgt", component="phase", id="p1"),
             make_spec(live, "heatmap", "vna", "dim:freq", "axis:Vgt", component="mag", index_axes=("x",), id="p2"),
             make_spec(live, "line", "vna", "axis:Vgt", component="mag", slices={"dim:freq": 20}, id="p3")]
    figures = {}
    for panel in default_panels(live) + extra:
        assert validate(live, panel) is None
        figures[panel.id] = figure_for(live, panel, THEMES["orchid"])
        assert not figures[panel.id]["layout"].get("annotations"), panel
    component, virtual = figures["line:vna:mag"]["data"][0], figures["line:vna_mag"]["data"][0]
    np.testing.assert_allclose(arr(component["x"]), FREQ)
    np.testing.assert_allclose(arr(component["y"]), arr(virtual["y"]))
    assert figures["p1"]["layout"]["xaxis"]["title"]["text"] == "freq (Hz)"
    assert figures["p1"]["layout"]["yaxis"]["title"]["text"] == "Vgt (V)"
    np.testing.assert_allclose(arr(figures["p2"]["data"][0]["x"]), np.arange(FREQ.size))
    np.testing.assert_allclose(arr(figures["p3"]["data"][0]["y"]), live.data("vna")[:, 0, 20])


def test_a_monitor_plots_the_latest_trace_and_the_trace_against_time(monitored):
    live, _ = monitored
    panels = default_panels(live) + [make_spec(live, "heatmap", "vna", "dim:freq", "time", component="mag", id="p1")]
    assert {(p.kind, p.readout, p.x) for p in panels} == {
        ("line", "vna", "dim:freq"), ("line", "vna_mag", "dim:freq"), ("line", "vna_min", "time"), ("heatmap", "vna", "dim:freq")}
    for panel in panels:
        assert not figure_for(live, panel, THEMES["orchid"])["layout"].get("annotations"), panel
