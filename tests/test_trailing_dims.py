"""Trailing dimensions of a readout (for example the frequency axis of a trace).

They are registered with ``add_readout(trailing_dims=...)``, changed later with
``readout.update(trailing_dims={...})`` without registering again, and stored in the
vault when a run starts.
"""

import numpy as np
import pytest
import yaml

from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep
from orchid.vault import open_run

F1 = np.linspace(4e9, 8e9, 5)
F2 = np.linspace(5e9, 6e9, 5)


class Device:
    """A custom instrument whose attribute is read as a trace."""

    @property
    def trace(self):
        return np.ones(5)


def freq(values=F1):
    return [{"name": "freq", "unit": "Hz", "values": values}]


def make_bench(root):
    state = {"g": 0.0}
    bench = Bench(data_root=root)
    bench.add_controller(
        "g", get_func=lambda: state["g"], set_func=lambda v: state.__setitem__("g", v)
    )
    bench.add_readout(
        "img", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
        contains=["f", "mag", "phase"], unit="a.u.", trailing_dims=freq(),
    )
    bench.add_readout(
        "tr", kind="trace", get_func=lambda: np.ones(5), shape=(5,), unit="dB", trailing_dims=freq(),
    )
    return bench


def run(bench, name, readouts):
    proc = Procedure(name=name, bench=bench, sweeps=[Sweep("g", np.linspace(0, 1, 3))], readouts=readouts)
    ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
    return open_run(bench.data_root / name)


def test_axis_is_stored_with_the_run(tmp_path):
    result = run(make_bench(tmp_path), "a", ["img", "tr"])

    assert result.readouts["img"].trailing_dims == ("component", "freq")
    assert result.readouts["tr"].trailing_dims == ("freq",)
    np.testing.assert_allclose(result.trailing_coords["img"]["freq"], F1, rtol=1e-6)
    np.testing.assert_allclose(result.trailing_coords["tr"]["freq"], F1, rtol=1e-6)
    assert list(result.trailing_coords["img"]["component"]) == ["f", "mag", "phase"]
    assert result.read("img", component="mag").shape == (3, 5)


def test_update_changes_the_next_run_without_registering_again(tmp_path):
    bench = make_bench(tmp_path)
    readout = bench.readouts["img"]
    first = run(bench, "a", ["img"])

    readout.update(trailing_dims={"freq": F2})
    second = run(bench, "b", ["img"])

    assert bench.readouts["img"] is readout
    np.testing.assert_allclose(second.trailing_coords["img"]["freq"], F2, rtol=1e-6)
    np.testing.assert_allclose(first.trailing_coords["img"]["freq"], F1, rtol=1e-6)  # old run unchanged


def test_update_is_checked_and_leaves_the_axis_alone_on_error(tmp_path):
    readout = make_bench(tmp_path).readouts["img"]

    with pytest.raises(ValueError, match="freq.*3 values.*5 points"):
        readout.update(trailing_dims={"freq": F2[:3]})
    with pytest.raises(ValueError, match="wavelength.*freq"):
        readout.update(trailing_dims={"wavelength": F2})
    with pytest.raises(TypeError, match="unit.*trailing_dims"):
        readout.update(unit="V")

    np.testing.assert_array_equal(readout.trailing_dims[0]["values"], F1)


def test_update_needs_registered_trailing_dims(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("plain", kind="scalar", get_func=lambda: 1.0)

    with pytest.raises(ValueError, match="plain.*trailing_dims"):
        bench.readouts["plain"].update(trailing_dims={"freq": F1})


def test_update_stores_a_copy(tmp_path):
    readout = make_bench(tmp_path).readouts["tr"]
    axis = F2.copy()

    readout.update(trailing_dims={"freq": axis})
    axis[:] = 0

    np.testing.assert_array_equal(readout.trailing_dims[0]["values"], F2)


def test_registration_is_checked(tmp_path):
    bench = make_bench(tmp_path)

    with pytest.raises(ValueError, match="needs 1 entr"):  # the component axis comes from contains
        bench.add_readout(
            "bad", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
            contains=["f", "mag", "phase"], trailing_dims=freq() + freq(),
        )
    with pytest.raises(ValueError, match="freq.*3 values.*5 points"):
        bench.add_readout("bad", kind="trace", get_func=lambda: np.ones(5), shape=(5,), trailing_dims=freq(F2[:3]))
    with pytest.raises(ValueError, match="needs 0 entr"):
        bench.add_readout("bad", kind="scalar", get_func=lambda: 1.0, trailing_dims=freq())


def test_dimension_without_values_warns_and_can_be_filled_later(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout(
        "late", kind="trace", get_func=lambda: np.ones(5), shape=(5,),
        trailing_dims=[{"name": "freq", "unit": "Hz"}],
    )

    with pytest.warns(UserWarning, match="late.*freq"):
        first = run(bench, "a", ["late"])
    assert "freq" not in first.trailing_coords.get("late", {})

    bench.readouts["late"].update(trailing_dims={"freq": F1})
    second = run(bench, "b", ["late"])
    np.testing.assert_allclose(second.trailing_coords["late"]["freq"], F1, rtol=1e-6)


def test_virtual_readout_can_carry_an_axis(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_virtual_readout(
        "smooth", sources=["tr"], transform=lambda d: d["tr"], kind="trace", shape=(5,), trailing_dims=freq(F2),
    )

    result = run(bench, "a", ["tr", "smooth"])

    np.testing.assert_allclose(result.trailing_coords["smooth"]["freq"], F2, rtol=1e-6)
    bench.readouts["smooth"].update(trailing_dims={"freq": F1})
    np.testing.assert_array_equal(bench.readouts["smooth"].trailing_dims[0]["values"], F1)


def test_repr_and_procedure_yaml_show_the_axis(tmp_path):
    bench = make_bench(tmp_path)
    run(bench, "a", ["img"])

    assert "freq" in repr(bench.readouts["img"]) and "5 pts" in repr(bench.readouts["img"])
    readouts = yaml.safe_load((tmp_path / "a" / "procedure.yaml").read_text())["readouts"]
    assert readouts[0]["trailing_dims"] == [
        {"name": "freq", "unit": "Hz", "n": 5, "min": pytest.approx(4e9), "max": pytest.approx(8e9)}
    ]


def test_save_and_load_keep_the_axis(tmp_path):
    bench = Bench(data_root=tmp_path)
    bench.add_instrument("dev", Device())
    bench.add_readout("tr", kind="trace", instrument="dev", attr="trace", shape=(5,), trailing_dims=freq())
    bench.save(tmp_path / "bench.yaml")

    loaded = Bench.load(tmp_path / "bench.yaml")

    dim = loaded.readouts["tr"].trailing_dims[0]
    assert dim["name"] == "freq" and dim["unit"] == "Hz"
    np.testing.assert_allclose(dim["values"], F1)


def test_monitor_run_stores_units_layers_and_axis(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("s", kind="scalar", get_func=lambda: 1.0, unit="A")
    proc = MonitorProcedure(
        name="mon", bench=bench, readouts=["s", "img", "tr"], interval=0.01, duration=0.05, chunk_size=2,
    )
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)

    result = open_run(tmp_path / "mon")

    assert result.readouts["s"].unit == "A"
    assert result.readouts["img"].unit == "a.u."
    assert result.readouts["img"].contains == ["f", "mag", "phase"]
    assert result.readouts["img"].trailing_dims == ("component", "freq")
    assert result.readouts["tr"].trailing_dims == ("freq",)
    np.testing.assert_allclose(result.trailing_coords["img"]["freq"], F1, rtol=1e-6)
    assert result.read("img", component="mag").shape[1:] == (5,)
