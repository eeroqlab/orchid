"""Example: a 1D sweep with simulated instruments.

The whole pipeline in one short script:
  1. mock instruments
  2. a Bench with a controller and a readout
  3. a Procedure with one sweep
  4. run it (optionally watch it in the live viewer)
  5. read the saved data back

Run from the repository root:   python examples/example_1d_sweep.py
To watch it live, start `orchid-viewer` in another terminal first and set WATCH = True below.
"""

import numpy as np
import zarr

from orchid import Bench, ExperimentRunner, Procedure, Sweep

WATCH = False        # True: stream the run to the live viewer (bench.serve())


# ── 1. mock instruments ───────────────────────────────────────────────

class MockVoltageSource:
    """A voltage source with one channel."""

    def __init__(self):
        self._voltage = 0.0

    @property
    def voltage(self):
        return self._voltage

    @voltage.setter
    def voltage(self, v):
        self._voltage = float(v)


class MockLockin:
    """A lock-in amplifier whose signal depends on the source voltage."""

    def __init__(self, source: MockVoltageSource):
        self._source = source

    def read_x(self) -> float:
        """The X channel: a Lorentzian peak at V = 0.5 with a little noise."""
        v = self._source.voltage
        return 1.0 / (1.0 + ((v - 0.5) / 0.05) ** 2) + np.random.normal(0, 0.01)


source = MockVoltageSource()
lockin = MockLockin(source)

# ── 2. the bench ──────────────────────────────────────────────────────

bench = Bench(data_root="./example_data", metadata={"sample": "test_chip"})
bench.add_instrument("voltage_source", source)
bench.add_instrument("lockin", lockin)
bench.add_controller("Vgt", instrument="voltage_source", attr="voltage", unit="V")
bench.add_readout("lockin_X", kind="scalar", get_func=lockin.read_x, unit="V")

# ── 3. the procedure ──────────────────────────────────────────────────

proc = Procedure(
    name="gate_sweep",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(0, 1, 101))],
    readouts=["lockin_X"],
)

# ── 4. run it ─────────────────────────────────────────────────────────

if WATCH:
    server = bench.serve()
    print(f"Live endpoint on {server.url}; start orchid-viewer and watch.")

data_dir = ExperimentRunner().run(proc)

# ── 5. read the data back ─────────────────────────────────────────────

vault = zarr.open(str(data_dir / "vault.zarr"), mode="r")
signal = vault["lockin_X"][:]
print(f"{signal.shape[0]} points saved in {data_dir}; the peak is {signal.max():.2f} at Vgt = "
      f"{np.linspace(0, 1, 101)[signal.argmax()]:.2f} V")

if WATCH:
    bench.stop_serving()
