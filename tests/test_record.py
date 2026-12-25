"""runner.record: one reading of some readouts saved as a run of its own, without a sweep. It reads readouts now
and/or saves values given to it, keeps the readouts' units and trailing dimensions, adds a snapshot of the
controllers and extra metadata, and is read back like any run (and shown by the live viewer)."""

import numpy as np
import pytest
import yaml

from orchid import Bench, ExperimentRunner, TrailingDim
from orchid.live.client import LiveClient
from orchid.live.viewer.themes import THEMES
from orchid.vault import open_run
from orchid.live.viewer.figures import figure_for
from orchid.live.viewer.model import default_panels, validate

F = np.linspace(4e9, 8e9, 11)


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ORCHID_PORT", raising=False)


def make_bench(root):
    state = {"Vgt": 0.4, "reads": 0}

    def vna():
        state["reads"] += 1
        return np.vstack([-3.0 - F / 1e9, F / 1e9])

    bench = Bench(data_root=root, metadata={"sample": "A1"})
    bench.add_controller("Vgt", get_func=lambda: state["Vgt"], set_func=lambda v: state.__setitem__("Vgt", v), unit="V")
    bench.add_controller("RF", set_func=lambda v: None)                                    # set-only
    bench.add_controller("broken", get_func=lambda: 1 / 0, set_func=lambda v: None, unit="A")
    bench.add_virtual_controller("VP", binding={"Vgt": 1.0})                               # never set
    bench.add_readout("S21", kind="image", shape=(2, F.size), get_func=vna, trailing_dims=[
        TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]), TrailingDim("freq", unit="Hz", values=F)])
    bench.add_readout("T", kind="scalar", get_func=lambda: 0.012, unit="K")
    bench.add_virtual_readout("S21_min", sources=["S21"], transform=lambda d: float(np.min(d["S21"][0])), unit="dB")
    return bench, state


def files(path):
    return yaml.safe_load((path / "metadata.yaml").read_text()), yaml.safe_load((path / "procedure.yaml").read_text())


class TestSaving:
    def test_values_already_measured_are_saved_with_their_dimensions(self, tmp_path):
        bench, state = make_bench(tmp_path / "data")
        data = bench["S21"]
        reads = state["reads"]
        path = ExperimentRunner().record(bench, values={"S21": data}, name="vna_check", tags=["cooldown_3"])
        assert state["reads"] == reads                                  # saved as given, not read again
        assert path == tmp_path / "data" / "0001"
        run = open_run(path)
        assert (run.name, run.shape, run.status) == ("vna_check", (), "completed")
        np.testing.assert_allclose(run.values("S21"), data)
        np.testing.assert_allclose(run.values("S21", component="phase"), F / 1e9)
        xr = run.to_xarray("S21")
        assert xr.dims == ("component", "freq") and xr.attrs["component_units"] == {"mag": "dB", "phase": "deg"}
        metadata, procedure = files(path)
        assert (procedure["kind"], procedure["total_points"], procedure["sweeps"]) == ("record", 1, [])
        assert metadata["tags"] == ["cooldown_3"] and metadata["sample"] == "A1"

    def test_readouts_named_are_read_now(self, tmp_path):
        bench, state = make_bench(tmp_path / "data")
        path = ExperimentRunner().record(bench, "T", "S21")
        run = open_run(path)
        assert run.values("T") == pytest.approx(0.012) and state["reads"] == 1
        assert files(path)[1]["readouts"][0]["name"] == "T"

    def test_given_values_win_and_virtual_readouts_are_computed_from_them(self, tmp_path):
        bench, state = make_bench(tmp_path / "data")
        given = np.vstack([np.full(F.size, -7.0), np.zeros(F.size)])
        path = ExperimentRunner().record(bench, "S21", "S21_min", values={"S21": given})
        run = open_run(path)
        assert state["reads"] == 0 and run.values("S21_min") == pytest.approx(-7.0)

    def test_a_scalar_value_and_a_list(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        path = ExperimentRunner().record(bench, values={"T": 0.5, "S21": np.zeros((2, F.size)).tolist()})
        assert open_run(path).values("T") == pytest.approx(0.5)

    def test_without_experiment_ids_the_folder_is_the_name(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        path = ExperimentRunner(use_experiment_id=False).record(bench, "T", name="fridge")
        assert path == tmp_path / "data" / "fridge"

    def test_records_and_runs_share_the_numbering(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        runner = ExperimentRunner()
        first = runner.record(bench, "T")
        second = runner.record(bench, "T")
        assert (first.name, second.name) == ("0001", "0002")

    def test_it_says_where_it_saved(self, tmp_path, capsys):
        bench, _ = make_bench(tmp_path / "data")
        path = ExperimentRunner().record(bench, "T", "S21")
        assert f"Recorded T, S21 → {path}" in capsys.readouterr().out


class TestMetadata:
    def test_the_controllers_at_that_moment_and_extra_meta(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        path = ExperimentRunner().record(bench, "T", meta={"instruments": {"vna": {"power": -30}}, "note": "after anneal"})
        metadata, _ = files(path)
        assert metadata["controllers"] == {
            "Vgt": {"value": 0.4, "unit": "V"},
            "RF": {"value": None, "unit": None},          # set-only: nothing to read
            "broken": {"value": None, "unit": "A"},       # its getter fails: the record goes on
            "VP": {"value": None, "unit": "V"},           # virtual, never set
        }
        assert metadata["instruments"] == {"vna": {"power": -30}} and metadata["note"] == "after anneal"

    def test_meta_keys_win_over_the_snapshot(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        path = ExperimentRunner().record(bench, "T", meta={"controllers": "by hand"})
        assert files(path)[0]["controllers"] == "by hand"


class TestRefusals:
    @pytest.mark.parametrize("kwargs,message", [
        ({}, "at least one readout"),
        ({"values": {"ghost": 1.0}}, "unknown readout 'ghost'"),
        ({"values": {"S21": np.zeros(F.size)}}, "shape (11,) does not match the readout's shape (2, 11)"),
        ({"values": {"T": [1.0, 2.0]}}, "shape (2,) does not match the readout's shape ()"),
        ({"values": [1.0]}, "values must be a dict"),
    ])
    def test_bad_requests_raise_before_anything_is_written(self, tmp_path, kwargs, message):
        bench, _ = make_bench(tmp_path / "data")
        with pytest.raises(ValueError, match=message.replace("(", r"\(").replace(")", r"\)")):
            ExperimentRunner().record(bench, **kwargs)
        assert not (tmp_path / "data").exists() or not any((tmp_path / "data").iterdir())

    def test_an_unknown_readout_name(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        with pytest.raises(ValueError, match="unknown readout"):
            ExperimentRunner().record(bench, "ghost")

    def test_a_virtual_readout_needs_its_sources_recorded(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        with pytest.raises(ValueError, match="sources"):
            ExperimentRunner().record(bench, "S21_min")

    def test_a_failing_read_marks_the_record_as_failed(self, tmp_path):
        bench, _ = make_bench(tmp_path / "data")
        bench.add_readout("bad", kind="scalar", get_func=lambda: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            ExperimentRunner().record(bench, "bad", name="oops")
        assert files(tmp_path / "data" / "0001")[0]["status"] == "error"


def test_a_serving_bench_shows_the_record_in_the_viewer(tmp_path):
    bench, _ = make_bench(tmp_path / "data")
    server = bench.serve(port=0, batch_interval=0.01)
    try:
        with LiveClient(server.url) as client:
            assert client.wait(lambda c: c.connection == "connected", 10)
            ExperimentRunner().record(bench, "T", "S21", name="vna_check")
            assert client.wait(lambda c: c.run is not None and c.run.status == "completed", 10)
            run = client.run
            assert (run.name, run.shape, run.total) == ("vna_check", (), 1)
            np.testing.assert_allclose(run.data("S21")[0], -3.0 - F / 1e9)
            panels = default_panels(run)
            assert [(p.kind, p.readout, p.x) for p in panels] == [("line", "S21", "dim:freq")]   # T: nothing to plot against
            for panel in panels:
                assert validate(run, panel) is None
                assert not figure_for(run, panel, THEMES["orchid"])["layout"].get("annotations")
    finally:
        bench.stop_serving()
