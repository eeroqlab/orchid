"""The live-viewer example scenarios keep working: each runs against a served bench, a client follows it, and the
viewer would have something sensible to show."""

import argparse
import importlib.util
from pathlib import Path

import pytest

from orchid.live.client import LiveClient
from orchid.live.viewer.figures import figure_and_note, figure_for
from orchid.live.viewer.model import default_panels, validate
from orchid.live.viewer.themes import THEMES

PATH = Path(__file__).resolve().parent.parent / "examples" / "live_viewer_scenarios.py"
spec = importlib.util.spec_from_file_location("live_viewer_scenarios", PATH)
scenarios = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scenarios)


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ORCHID_PORT", raising=False)


def args(**kwargs):
    return argparse.Namespace(**{"quick": True, "speed": 0.05, "stop_after": None, **kwargs})


def serve(tmp_path):
    sim = scenarios.Sim(delay=0.001)
    sim.speed = 0.05
    bench = scenarios.make_bench(tmp_path / "data", sim)
    server = bench.serve(port=0, batch_interval=0.01)
    client = LiveClient(server.url, retry_delay=0.05).start()
    assert client.wait(lambda c: c.connection == "connected", 10)
    return bench, sim, client


@pytest.mark.parametrize("name", list(scenarios.SCENARIOS))
def test_each_scenario_runs_and_the_viewer_can_show_it(name, tmp_path):
    bench, sim, client = serve(tmp_path)
    try:
        outcome = scenarios.run_one(name, args(), bench, sim)
        expected = "error" if name == "error" else "completed"
        assert outcome == expected
        assert client.wait(lambda c: c.run is not None and c.run.status is not None, 15)
        run = client.run
        assert run.status == expected and run.name == name and not run.out_of_sync
        panels = default_panels(run)
        assert panels, "nothing for the viewer to plot"
        for panel in panels:
            assert validate(run, panel) is None
            figure = figure_for(run, panel, THEMES["orchid"])
            assert "annotations" not in figure["layout"] or not figure["layout"]["annotations"], panel
        if expected == "completed" and run.kind == "sweep":
            assert run.written.all()
        if name in OPENING_PLOTS:
            assert [(p.kind, p.readout, p.component, p.x) for p in panels] == OPENING_PLOTS[name]
    finally:
        client.close()
        bench.stop_serving()


OPENING_PLOTS = {          # the scenarios with images and components open with these plots
    "images": [("line", "current", None, "axis:Vgt"), ("line", "vna", "mag", "dim:freq"), ("line", "lockin", "X", "axis:Vgt"),
               ("line", "lockin", "Y", "axis:Vgt")],
    "vna_scan": [("line", "s21", "mag", "dim:freq")],
    "camera": [("heatmap", "camera", None, "dim:x")],
    "monitor": [("line", "current", None, "time"), ("line", "spectrum", None, "dim:freq"), ("line", "vna", "mag", "dim:freq")],
}


def test_the_vna_scan_saves_the_whole_image_and_plots_a_layer_against_the_gate(tmp_path):
    from orchid.vault import open_run
    from orchid.live.viewer.model import make_spec

    bench, sim, client = serve(tmp_path)
    try:
        scenarios.run_one("vna_scan", args(), bench, sim)
        assert client.wait(lambda c: c.run is not None and c.run.status is not None, 15)
        run = client.run
        assert run.data("s21").shape == (5, 9, 2, 801)
        saved = open_run(run.data_dir).values("s21", component="phase")
        assert saved.shape == (5, 9, 801) and (saved == run.data("s21")[:, :, 1]).all()
        panel = make_spec(run, "heatmap", "s21", "dim:freq", "axis:Vgt", component="phase", slices={"axis:Vsd": 2})
        figure, note = figure_and_note(run, panel, THEMES["orchid"])
        assert note == "Vsd = 0 mV" and "title" not in figure["layout"]          # the note goes to the card's subtitle
        assert figure["data"][0]["colorbar"]["title"]["text"] == "s21 · phase (deg)"
    finally:
        client.close()
        bench.stop_serving()


def test_stop_after_ends_the_run_as_stopped(tmp_path):
    bench, sim, client = serve(tmp_path)
    try:
        sim.delay = 0.02
        outcome = scenarios.run_one("long", args(quick=True, stop_after=0.3), bench, sim)
        assert outcome == "stopped"
        assert client.wait(lambda c: c.run is not None and c.run.status == "stopped", 15)
        assert 0 < client.run.written.sum() < client.run.total
    finally:
        client.close()
        bench.stop_serving()


def test_the_events_scenario_records_controller_steps(tmp_path):
    bench, sim, client = serve(tmp_path)
    try:
        scenarios.run_one("events", args(), bench, sim)
        assert client.wait(lambda c: c.run is not None and c.run.status is not None, 15)
        assert client.wait(lambda c: len(c.run.events) > 0, 5) and client.run.events[0]["param"] == "Vgt"
    finally:
        client.close()
        bench.stop_serving()


def test_the_list_and_unknown_names(capsys):
    assert scenarios.main(["list"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in scenarios.SCENARIOS) and "playlist" in out
    with pytest.raises(SystemExit):
        scenarios.main(["nonsense"])


def test_a_busy_port_is_reported_not_raised(tmp_path, capsys):
    bench, _, client = serve(tmp_path)
    try:
        code = scenarios.main(["line", "--port", str(bench._server.port), "--data-root", str(tmp_path / "other")])
        assert code == 1 and "cannot start the endpoint" in capsys.readouterr().out
    finally:
        client.close()
        bench.stop_serving()


def test_the_monitor_with_actions(tmp_path, monkeypatch, capsys):
    from orchid import read_events
    from test_docs import free_port

    source = PATH.with_name("monitor_with_actions.py")
    spec = importlib.util.spec_from_file_location("monitor_with_actions", source)
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    path = example.main(["--demo", "--every", "0.1", "--duration", "6", "--no-browser", "--panel-port", str(free_port()),
                         "--port", str(free_port()), "--data-root", str(tmp_path / "data")])
    events = read_events(path)
    assert [(e["param"], e["value"]) for e in events] == [
        (value, "failed" if value == "check level meter" else "done") if name == "do" else (name, value)
        for name, value in example.DEMO]
    assert events[0]["set"] == [["Vbg", 0.6], ["Vbg", 0.35]]
    assert "12 events saved" in capsys.readouterr().out


def test_a_whole_playlist_run_switches_runs(tmp_path):
    bench, sim, client = serve(tmp_path)
    try:
        seen = []
        for name in ("line", "heatmap"):
            scenarios.run_one(name, args(), bench, sim)
            assert client.wait(lambda c, n=name: c.run is not None and c.run.name == n and c.run.status is not None, 15)
            seen.append(client.run.name)
        assert seen == ["line", "heatmap"]
    finally:
        client.close()
        bench.stop_serving()
