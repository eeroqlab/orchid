"""Removing an instrument takes the controllers that use it with it, and works when the bench also has virtual
controllers (which have no instrument)."""

import pytest

from orchid import Bench


class Dev:
    def __init__(self):
        self.v = 0.0


def test_removing_an_instrument_removes_its_controllers_and_keeps_virtual_ones(capsys):
    bench = Bench()
    bench.add_instrument("dev", Dev(), backend="custom")
    bench.add_instrument("other", Dev(), backend="custom")
    bench.add_controller("Vgt", instrument="dev", attr="v", unit="V")
    bench.add_controller("Vbg", instrument="other", attr="v", unit="V")
    bench.add_virtual_controller("VP", binding={"Vbg": 1.0})
    bench.add_controller_binding("both", ["Vbg"])
    bench.remove_instrument("dev")
    assert "dev" not in bench.instruments
    assert set(bench.controllers) == {"Vbg", "VP", "both"}
    assert "Removed dependent controllers: ['Vgt']" in capsys.readouterr().out


def test_an_unknown_instrument_is_a_key_error():
    with pytest.raises(KeyError, match="nope"):
        Bench().remove_instrument("nope")
