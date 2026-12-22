"""Trailing dimensions of a readout: the axes inside each measured value (the frequency axis of a trace, the
layers of an image). They are ``TrailingDim`` objects, one per trailing axis in order, registered with
``add_readout(trailing_dims=...)``, changed later with ``readout.update(trailing_dims={...})`` and stored in the
vault when a run starts. ``contains=``, dicts and list units are gone and say what to write instead.
"""

import numpy as np
import pytest
import yaml

from orchid import Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, TrailingDim
from orchid.vault import open_run

F1 = np.linspace(4e9, 8e9, 5)
F2 = np.linspace(5e9, 6e9, 5)
LAYERS = ["f", "mag", "phase"]


class Device:
    """A custom instrument whose attribute is read as a trace."""

    @property
    def trace(self):
        return np.ones(5)


def freq(values=F1):
    return TrailingDim("freq", unit="Hz", values=values)


def layers(data_units=None):
    return TrailingDim("component", values=list(LAYERS), data_units=data_units)


def make_bench(root):
    state = {"g": 0.0}
    bench = Bench(data_root=root)
    bench.add_controller("g", get_func=lambda: state["g"], set_func=lambda v: state.__setitem__("g", v))
    bench.add_readout("img", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5), unit="a.u.",
                      trailing_dims=[layers(), freq()])
    bench.add_readout("tr", kind="trace", get_func=lambda: np.ones(5), shape=(5,), unit="dB", trailing_dims=[freq()])
    return bench


def run(bench, name, readouts):
    proc = Procedure(name=name, bench=bench, sweeps=[Sweep("g", np.linspace(0, 1, 3))], readouts=readouts)
    ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)
    return open_run(bench.data_root / name)


# ── stored with the run ───────────────────────────────────────────────

def test_axes_and_layers_are_stored_with_the_run(tmp_path):
    result = run(make_bench(tmp_path), "a", ["img", "tr"])

    assert result.readouts["img"].trailing_dims == ("component", "freq")
    assert result.readouts["tr"].trailing_dims == ("freq",)
    np.testing.assert_allclose(result.trailing_coords["img"]["freq"], F1, rtol=1e-6)
    np.testing.assert_allclose(result.trailing_coords["tr"]["freq"], F1, rtol=1e-6)
    assert list(result.trailing_coords["img"]["component"]) == LAYERS
    assert result.read("img", component="mag").shape == (3, 5)


def test_the_unit_of_each_layer_is_stored_as_data_units(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("vna", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
                      trailing_dims=[layers(["Hz", "dB", "deg"]), freq()])

    result = run(bench, "a", ["vna"])

    assert result.trailing_units["vna"]["component"] == ["Hz", "dB", "deg"]
    assert result.to_xarray("vna").attrs["component_units"] == {"f": "Hz", "mag": "dB", "phase": "deg"}


def test_the_layers_can_be_on_any_trailing_axis(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("cols", kind="image", get_func=lambda: np.arange(15.0).reshape(5, 3), shape=(5, 3),
                      trailing_dims=[freq(), layers()])

    result = run(bench, "a", ["cols"])

    assert result.readouts["cols"].trailing_dims == ("freq", "component")
    np.testing.assert_array_equal(result.read("cols", component="mag")[0], np.arange(15.0).reshape(5, 3)[:, 1])


def test_fewer_dimensions_than_axes_describe_the_first_axes(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("part", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5), trailing_dims=[layers()])

    result = run(bench, "a", ["part"])

    assert result.readouts["part"].trailing_dims == ("component",)
    assert result.read("part", component="phase").shape == (3, 5)


def test_a_monitor_run_stores_units_layers_and_axis(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("s", kind="scalar", get_func=lambda: 1.0, unit="A")
    proc = MonitorProcedure(name="mon", bench=bench, readouts=["s", "img", "tr"], interval=0.01, duration=0.05,
                            chunk_size=2)
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)

    result = open_run(tmp_path / "mon")

    assert result.readouts["s"].unit == "A" and result.readouts["img"].unit == "a.u."
    assert result.readouts["img"].trailing_dims == ("component", "freq")
    assert result.readouts["tr"].trailing_dims == ("freq",)
    np.testing.assert_allclose(result.trailing_coords["img"]["freq"], F1, rtol=1e-6)
    assert result.read("img", component="mag").shape[1:] == (5,)


# ── the old ways are refused, with what to write instead ──────────────

def test_contains_is_refused_with_the_replacement(tmp_path):
    bench = make_bench(tmp_path)
    with pytest.raises(TypeError, match=r"contains.*TrailingDim\(\"component\", values=\['X', 'Y'\]\)"):
        bench.add_readout("lockin", kind="trace", get_func=lambda: np.ones(2), shape=(2,), contains=["X", "Y"])
    with pytest.raises(TypeError, match="contains.*no replacement"):
        bench.add_readout("s21", kind="trace", get_func=lambda: np.ones(5), shape=(5,), contains="transmission")
    with pytest.raises(TypeError, match="contains"):
        bench.add_virtual_readout("v", sources=["tr"], transform=lambda d: d["tr"], kind="trace", shape=(5,),
                                  contains=["a"] * 5)
    assert "lockin" not in bench.readouts and "s21" not in bench.readouts and "v" not in bench.readouts


def test_a_dict_dimension_is_refused_with_the_replacement(tmp_path):
    bench = make_bench(tmp_path)
    with pytest.raises(TypeError, match=r"TrailingDim\(\"freq\", unit='Hz', values=\.\.\.\)"):
        bench.add_readout("tr2", kind="trace", get_func=lambda: np.ones(5), shape=(5,),
                          trailing_dims=[{"name": "freq", "unit": "Hz", "values": F1}])
    with pytest.raises(TypeError, match="TrailingDim"):
        bench.add_readout("tr3", kind="trace", get_func=lambda: np.ones(5), shape=(5,), trailing_dims=freq())
    with pytest.raises(TypeError, match="TrailingDim"):
        bench.add_virtual_readout("v", sources=["tr"], transform=lambda d: d["tr"], kind="trace", shape=(5,),
                                  trailing_dims=[{"name": "freq"}])


def test_a_list_unit_is_refused_with_the_replacement(tmp_path):
    bench = make_bench(tmp_path)
    with pytest.raises(TypeError, match="unit.*single.*data_units"):
        bench.add_readout("vna", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
                          unit=["Hz", "dB", "deg"], trailing_dims=[layers()])


# ── registration is checked ───────────────────────────────────────────

def test_registration_is_checked(tmp_path):
    bench = make_bench(tmp_path)

    with pytest.raises(ValueError, match="freq.*expected \\(5,\\)"):
        bench.add_readout("bad", kind="trace", get_func=lambda: np.ones(5), shape=(5,), trailing_dims=[freq(F2[:3])])
    with pytest.raises(ValueError, match="trailing_dims for shape"):
        bench.add_readout("bad", kind="trace", get_func=lambda: np.ones(5), shape=(5,), trailing_dims=[freq(), layers()])
    with pytest.raises(ValueError, match="trailing_dims for shape"):
        bench.add_readout("bad", kind="scalar", get_func=lambda: 1.0, trailing_dims=[freq()])
    with pytest.raises(ValueError, match="duplicate"):
        bench.add_readout("bad", kind="image", get_func=lambda: np.ones((5, 5)), shape=(5, 5), trailing_dims=[freq(), freq()])
    with pytest.raises(ValueError, match="data_units"):
        bench.add_readout("bad", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
                          trailing_dims=[layers(["dB"]), freq()])
    assert "bad" not in bench.readouts


def test_registration_keeps_a_copy(tmp_path):
    bench = make_bench(tmp_path)
    axis, labels = F2.copy(), ["a", "b", "c"]
    dims = [TrailingDim("component", values=labels), TrailingDim("freq", unit="Hz", values=axis)]
    bench.add_readout("c", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5), trailing_dims=dims)
    axis[:] = 0
    labels[0] = "changed"

    stored = bench.readouts["c"].trailing_dims
    np.testing.assert_array_equal(stored[1].values, F2)
    assert stored[0].values == ["a", "b", "c"] and stored[0] is not dims[0]


# ── updating the axes between runs ────────────────────────────────────

def test_update_changes_the_next_run_without_registering_again(tmp_path):
    bench = make_bench(tmp_path)
    readout = bench.readouts["img"]
    first = run(bench, "a", ["img"])

    readout.update(trailing_dims={"freq": F2})
    second = run(bench, "b", ["img"])

    assert bench.readouts["img"] is readout
    np.testing.assert_allclose(second.trailing_coords["img"]["freq"], F2, rtol=1e-6)
    np.testing.assert_allclose(first.trailing_coords["img"]["freq"], F1, rtol=1e-6)  # old run unchanged


def test_update_can_rename_the_layers(tmp_path):
    bench = make_bench(tmp_path)
    bench.readouts["img"].update(trailing_dims={"component": ["x", "y", "z"]})

    result = run(bench, "a", ["img"])

    assert list(result.trailing_coords["img"]["component"]) == ["x", "y", "z"]


def test_update_is_checked_and_leaves_the_axes_alone_on_error(tmp_path):
    readout = make_bench(tmp_path).readouts["img"]

    with pytest.raises(ValueError, match="freq.*3 values.*5 points"):
        readout.update(trailing_dims={"freq": F2[:3]})
    with pytest.raises(ValueError, match="wavelength.*component.*freq"):
        readout.update(trailing_dims={"wavelength": F2})
    with pytest.raises(ValueError, match="component.*labels"):
        readout.update(trailing_dims={"component": [1.0, 2.0, 3.0]})
    with pytest.raises(ValueError, match="freq.*numbers"):
        readout.update(trailing_dims={"freq": ["a"] * 5})
    with pytest.raises(TypeError, match="unit.*trailing_dims"):
        readout.update(unit="V")

    np.testing.assert_array_equal(readout.trailing_dims[1].values, F1)
    assert readout.trailing_dims[0].values == LAYERS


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

    np.testing.assert_array_equal(readout.trailing_dims[0].values, F2)


def test_dimension_without_values_warns_and_can_be_filled_later(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("late", kind="trace", get_func=lambda: np.ones(5), shape=(5,),
                      trailing_dims=[TrailingDim("freq", unit="Hz")])

    with pytest.warns(UserWarning, match="late.*freq"):
        first = run(bench, "a", ["late"])
    assert "freq" not in first.trailing_coords.get("late", {})

    bench.readouts["late"].update(trailing_dims={"freq": F1})
    second = run(bench, "b", ["late"])
    np.testing.assert_allclose(second.trailing_coords["late"]["freq"], F1, rtol=1e-6)


def test_virtual_readout_can_carry_an_axis(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_virtual_readout("smooth", sources=["tr"], transform=lambda d: d["tr"], kind="trace", shape=(5,),
                              trailing_dims=[freq(F2)])

    result = run(bench, "a", ["tr", "smooth"])

    np.testing.assert_allclose(result.trailing_coords["smooth"]["freq"], F2, rtol=1e-6)
    bench.readouts["smooth"].update(trailing_dims={"freq": F1})
    np.testing.assert_array_equal(bench.readouts["smooth"].trailing_dims[0].values, F1)


# ── where the axes show up ────────────────────────────────────────────

def test_repr_and_procedure_yaml_show_the_axes(tmp_path):
    bench = make_bench(tmp_path)
    bench.add_readout("vna", kind="image", get_func=lambda: np.ones((3, 5)), shape=(3, 5),
                      trailing_dims=[layers(["Hz", "dB", "deg"]), freq()])
    run(bench, "a", ["vna"])

    text = repr(bench.readouts["vna"])
    assert "freq" in text and "5 pts" in text and "component=[f, mag, phase]" in text
    readouts = yaml.safe_load((tmp_path / "a" / "procedure.yaml").read_text())["readouts"]
    assert readouts[0]["trailing_dims"] == [
        {"name": "component", "n": 3, "labels": LAYERS, "data_units": ["Hz", "dB", "deg"]},
        {"name": "freq", "unit": "Hz", "n": 5, "min": pytest.approx(4e9), "max": pytest.approx(8e9)},
    ]


# ── saving and loading the bench ──────────────────────────────────────

def saved_bench(tmp_path):
    bench = Bench(data_root=tmp_path)
    bench.add_instrument("dev", Device())
    bench.add_readout("tr", kind="trace", instrument="dev", attr="trace", shape=(5,), unit="dB", trailing_dims=[freq()])
    bench.add_readout("img", kind="image", instrument="dev", attr="trace", shape=(3, 5),
                      trailing_dims=[layers(["Hz", "dB", "deg"]), freq()])
    bench.save(tmp_path / "bench.yaml")
    return tmp_path / "bench.yaml"


def test_save_and_load_keep_the_axes_layers_and_their_units(tmp_path):
    loaded = Bench.load(saved_bench(tmp_path))

    tr, img = loaded.readouts["tr"], loaded.readouts["img"]
    assert tr.unit == "dB" and tr.trailing_dims[0].name == "freq" and tr.trailing_dims[0].unit == "Hz"
    np.testing.assert_allclose(tr.trailing_dims[0].values, F1)
    assert [d.name for d in img.trailing_dims] == ["component", "freq"]
    assert img.trailing_dims[0].values == LAYERS and img.trailing_dims[0].data_units == ["Hz", "dB", "deg"]


def test_the_saved_file_has_no_contains_and_plain_values(tmp_path):
    config = yaml.safe_load(saved_bench(tmp_path).read_text())
    img = config["readouts"]["img"]
    assert "contains" not in img
    assert img["trailing_dims"][0] == {"name": "component", "values": LAYERS, "data_units": ["Hz", "dB", "deg"]}
    assert img["trailing_dims"][1]["unit"] == "Hz" and img["trailing_dims"][1]["values"][0] == pytest.approx(4e9)


def test_a_file_saved_before_trailing_dims_were_objects_is_translated(tmp_path, capsys):
    path = saved_bench(tmp_path)
    config = yaml.safe_load(path.read_text())
    config["readouts"]["img"] = {                  # how an image readout was saved before
        **config["readouts"]["img"], "unit": ["Hz", "dB", "deg"], "contains": list(LAYERS),
        "trailing_dims": [{"name": "freq", "unit": "Hz", "values": F1.tolist()}],
    }
    config["readouts"]["tr"] = {
        **config["readouts"]["tr"], "contains": "transmission",
        "trailing_dims": [{"name": "freq", "unit": "Hz", "values": F1.tolist()}],
    }
    path.write_text(yaml.safe_dump(config))

    loaded = Bench.load(path)

    img = loaded.readouts["img"]
    assert img.unit is None and [d.name for d in img.trailing_dims] == ["component", "freq"]
    assert img.trailing_dims[0].values == LAYERS and img.trailing_dims[0].data_units == ["Hz", "dB", "deg"]
    tr = loaded.readouts["tr"]
    assert tr.unit == "dB" and [d.name for d in tr.trailing_dims] == ["freq"]
    out = capsys.readouterr().out
    assert "old format" in out and "img" in out and "save" in out


def test_an_old_units_key_becomes_data_units(tmp_path):
    path = saved_bench(tmp_path)
    config = yaml.safe_load(path.read_text())
    config["readouts"]["img"]["trailing_dims"][0] = {"name": "component", "values": list(LAYERS), "units": ["Hz", "dB", "deg"]}
    path.write_text(yaml.safe_dump(config))

    assert Bench.load(path).readouts["img"].trailing_dims[0].data_units == ["Hz", "dB", "deg"]
