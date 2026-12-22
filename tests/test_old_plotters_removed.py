"""The old plotters are gone (last in v0.4.0): using them says what replaced them, and nothing else still needs them."""

import subprocess
import sys

import pytest

import orchid
from orchid import ExperimentRunner

OLD = ["DashPlotter", "LivePlotter", "PlotSpec", "PostResult", "PlotterBase", "BrowseApp"]


@pytest.mark.parametrize("name", OLD)
def test_importing_an_old_name_says_what_to_use(name):
    with pytest.raises(ImportError, match=f"orchid.{name} was removed.*orchid-viewer.*orchid-databrowser"):
        exec(f"from orchid import {name}")
    assert name not in orchid.__all__


def test_the_old_module_says_what_to_use():
    with pytest.raises(ImportError, match="orchid.plotting was removed.*orchid-viewer"):
        exec("from orchid.plotting import PlotSpec")


def test_other_missing_names_are_ordinary_errors():
    assert not hasattr(orchid, "no_such_name")


@pytest.mark.parametrize("method", ["run", "run_monitor"])
@pytest.mark.parametrize("argument", ["plotter", "save_plot"])
def test_the_runner_refuses_the_old_arguments(method, argument):
    with pytest.raises(TypeError, match=argument):
        getattr(ExperimentRunner(), method)(None, **{argument: None})
    with pytest.raises(TypeError, match="positional"):
        getattr(ExperimentRunner(), method)(None, None)           # a plotter given without its name


def test_importing_orchid_still_sets_the_plot_style():
    code = "import orchid, plotly.io as pio; print(pio.templates.default)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "simple_white+sw_clean"


@pytest.mark.parametrize("host, shown", [("0.0.0.0", "localhost"), ("127.0.0.1", "127.0.0.1")])
def test_the_control_panel_opens_an_address_a_browser_can_open(host, shown, tmp_path, monkeypatch, capsys):
    import webbrowser

    import werkzeug.serving

    bound, opened, real = [], [], werkzeug.serving.make_server

    def local_only(address, port, app, **kwargs):
        bound.append(address)
        return real("127.0.0.1", 0, app, **kwargs)                # never listen on the network in a test

    monkeypatch.setattr(werkzeug.serving, "make_server", local_only)
    monkeypatch.setattr(webbrowser, "open", opened.append)
    panel = orchid.ControlPanel(orchid.Bench(data_root=tmp_path), host=host, port=8051, open_browser=True)
    panel.start()
    panel.stop()
    assert bound == [host] and opened == [f"http://{shown}:8051"]
    assert f"http://{shown}:8051" in capsys.readouterr().out
