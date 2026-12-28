# Orchid Documentation

**Orchestrating Instruments & Data** — a Python package for lab experiment control.

Orchid provides a clean pipeline for running automated lab experiments:  
**Instruments** &rarr; **Controllers & Readouts** &rarr; **Bench** &rarr; **Procedure** &rarr; **Runner** &rarr; **Data (zarro)**

---

## Table of Contents

- [Installation](#installation)
- [Quick Start](#quick-start)
- [Tutorial](#tutorial)
  - [Step 1: Instruments](#step-1-instruments)
  - [Step 2: Controllers & Readouts](#step-2-controllers--readouts)
  - [Step 3: Bench](#step-3-bench)
  - [Step 4: Procedures](#step-4-procedures)
  - [Step 5: Running Experiments](#step-5-running-experiments)
  - [Step 6: Reading Data Back](#step-6-reading-data-back)
  - [Step 7: Following a Run in the Live Viewer](#step-7-following-a-run-in-the-live-viewer)
- [Cookbook](#cookbook)
  - [1D Sweep](#1d-sweep)
  - [2D Sweep](#2d-sweep)
  - [2D Sweep with Snake Scan](#2d-sweep-with-snake-scan)
  - [Hysteresis (Forward + Backward)](#hysteresis-forward--backward)
  - [Time-Series Monitoring](#time-series-monitoring)
  - [Controller Limits](#controller-limits)
  - [Virtual Controllers](#virtual-controllers)
  - [Gate Arrays](#gate-arrays)
  - [Controller Event Logging](#controller-event-logging)
  - [Background Monitoring](#background-monitoring)
  - [Custom Hooks](#custom-hooks)
  - [Actions](#actions)
  - [Mixed Readouts (Scalar + Trace)](#mixed-readouts-scalar--trace)
  - [Async Usage](#async-usage)
  - [Inspecting a Procedure](#inspecting-a-procedure)
  - [Saving and Loading Bench Configuration](#saving-and-loading-bench-configuration)
  - [Interactive Control Panel](#interactive-control-panel)
  - [Live Viewer Recipes](#live-viewer-recipes)
- [API Reference](#api-reference)
  - [InstrumentAdapter](#instrumentadapter)
  - [Controller](#controller)
  - [LimitPolicy](#limitpolicy)
  - [PhysicalReadout](#physicalreadout)
  - [VirtualReadout](#virtualreadout)
  - [DataKind](#datakind)
  - [Bench](#bench)
  - [GateArray](#gatearray)
  - [Sweep](#sweep)
  - [MultiSweep](#multisweep)
  - [Procedure](#procedure)
  - [MonitorProcedure](#monitorprocedure)
  - [ControlPanel](#controlpanel)
  - [Live Viewer (orchid-viewer)](#live-viewer-orchid-viewer)
  - [Data Browser (orchid-databrowser)](#data-browser-orchid-databrowser)
  - [LiveClient](#liveclient)
  - [WriteMode](#writemode)
  - [ErrorPolicy](#errorpolicy)
  - [ExperimentRunner](#experimentrunner)
  - [Utility Functions](#utility-functions)
- [Data Backend (zarro)](#data-backend-zarro)
- [Architecture](#architecture)

---

## Installation

```bash
pip install -e ./zarro    # data backend (if not already installed)
pip install -e .          # orchid
```

**Dependencies** (installed with orchid): `numpy`, `tqdm`, `pyyaml`, `tabulate`, `plotly`, `dash`, `qcodes`, `pymeasure`, `websockets`, `zarro`, `zarr`. qcodes and pymeasure are regular dependencies, not optional extras.

Installing creates the `orchid-viewer` command for the [live viewer](#step-7-following-a-run-in-the-live-viewer). If you update orchid in an existing environment, run `pip install -e . --no-deps` once so the command appears (`python -m orchid.live.viewer` works without it).

---

## Quick Start

```python
import numpy as np
from orchid import *

# Mock instrument
class VoltageSource:
    def __init__(self):
        self._v = 0.0
    @property
    def voltage(self):
        return self._v
    @voltage.setter
    def voltage(self, v):
        self._v = v

vs = VoltageSource()

# Set up bench
bench = Bench(data_root="./data", metadata={"sample": "chip_A1"})
bench.add_instrument("vs", vs)
bench.add_controller("Vgt", instrument="vs", attr="voltage", unit="V")
bench.add_readout("signal", kind="scalar", get_func=lambda: vs.voltage ** 2, unit="V")

# Set/get values (pymeasure style)
bench["Vgt"] = 0.5
print(bench["Vgt"])        # 0.5
print(bench["signal"])     # 0.25

# Snapshot
bench.snapshot()

# Define and run a 1D sweep
proc = Procedure(
    name="gate_sweep",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(0, 1, 101))],
    readouts=["signal"],
)
data_dir = ExperimentRunner().run(proc)
```

---

## Tutorial

### Step 1: Instruments

Orchid supports three instrument backends: **pymeasure**, **qcodes**, and **custom** (any Python object). Register instruments through `Bench.add_instrument()` or create adapters directly.

#### Custom instruments (any Python object)

Any object with properties or attributes works:

```python
class MyKeithley:
    def __init__(self):
        self._voltage = 0.0
    
    @property
    def voltage(self):
        return self._voltage
    
    @voltage.setter
    def voltage(self, v):
        self._voltage = v

keithley = MyKeithley()
bench.add_instrument("keithley", keithley)
# backend is auto-detected as "custom"
```

#### pymeasure instruments

```python
from pymeasure.instruments.keithley import Keithley2400

keithley = Keithley2400("GPIB::24")
bench.add_instrument("keithley", keithley, backend="pymeasure")
# get/set uses property access: keithley.source_voltage
```

#### qcodes instruments

```python
from qcodes.instrument_drivers.stanford_research import SR830

lockin = SR830("lockin", "GPIB::8")
bench.add_instrument("lockin", lockin, backend="qcodes")
# get/set uses qcodes Parameter API: lockin.frequency.get() / .set()
```

#### Auto-detection

When `backend="auto"` (the default), orchid inspects the class MRO to detect pymeasure or qcodes instruments automatically:

```python
bench.add_instrument("lockin", lockin)  # auto-detects qcodes
```

#### Registering connection info for save/load

Pass `args` and `kwargs` to record how the instrument was constructed. This allows `bench.save()` to write a fully self-contained YAML that `Bench.load()` can replay without any extra code:

```python
# pymeasure — single positional address arg
bench.add_instrument("keithley", keithley,
    args=["GPIB::24"])

# qcodes — name + address as positional args
bench.add_instrument("lockin", lockin,
    args=["lockin", "GPIB::8"])

# custom with keyword args
bench.add_instrument("vs", vs,
    kwargs={"port": "COM3", "timeout": 5000})
```

If `class_path` is omitted, orchid auto-detects it from `type(instrument).__module__`. Instruments defined directly in a Jupyter notebook (`__main__`) emit a warning and are saved as a stub — you must provide the importable path manually before using `Bench.load()`.

#### Direct adapter creation

You can also create adapters without a context:

```python
from orchid import InstrumentAdapter

adapter = InstrumentAdapter.from_qcodes("lockin", lockin)
adapter = InstrumentAdapter.from_pymeasure("keithley", keithley)
adapter = InstrumentAdapter.auto("lockin", lockin)
```

---

### Step 2: Controllers & Readouts

**Controllers** are named controls that map to instrument channels. They support both get and set.  
**Readouts** are read-only measurement channels that acquire data.

There are several ways to define a controller depending on your instrument driver.

#### Controllers for pymeasure instruments

pymeasure instruments expose parameters as Python properties. Pass the property name as `attr`:

```python
from pymeasure.instruments.keithley import Keithley2400
from pymeasure.instruments.srs import SR830

keithley = Keithley2400("GPIB::24")
lockin = SR830("GPIB::8")

bench.add_instrument("keithley", keithley)
bench.add_instrument("lockin", lockin)

# attr matches the pymeasure property name
# internally uses: keithley.source_voltage / keithley.source_voltage = val
bench.add_controller("Vgt", instrument="keithley", attr="source_voltage", unit="V")
bench.add_controller("I_compliance", instrument="keithley", attr="compliance_current", unit="A")

# lockin frequency
# internally uses: lockin.frequency / lockin.frequency = val
bench.add_controller("fac", instrument="lockin", attr="frequency", unit="Hz")
bench.add_controller("sensitivity", instrument="lockin", attr="sensitivity", unit="V")
```

To find available property names, check the pymeasure docs or use `dir(instrument)`.

#### Controllers for qcodes instruments

qcodes instruments expose parameters as `qcodes.Parameter` objects with `.get()` / `.set()` methods. The adapter handles this automatically:

```python
from qcodes.instrument_drivers.stanford_research import SR830
from qcodes.instrument_drivers.yokogawa import GS200

yoko = GS200("yoko", "GPIB::1")
lockin = SR830("lockin", "GPIB::8")

bench.add_instrument("yoko", yoko)
bench.add_instrument("lockin", lockin)

# attr matches the qcodes parameter name
# internally uses: yoko.voltage.get() / yoko.voltage.set(val)
bench.add_controller("Vgt", instrument="yoko", attr="voltage", unit="V")
bench.add_controller("I_range", instrument="yoko", attr="current_range", unit="A")

# internally uses: lockin.frequency.get() / lockin.frequency.set(val)
bench.add_controller("fac", instrument="lockin", attr="frequency", unit="Hz")
bench.add_controller("amplitude", instrument="lockin", attr="amplitude", unit="V")
```

To find available parameter names, use `instrument.print_readable_snapshot()` or `instrument.parameters.keys()`.

#### Controllers via InstrumentAdapter directly

You can create an `InstrumentAdapter` first and pass it to `add_controller` instead of using a registered name:

```python
from orchid import InstrumentAdapter

adapter = InstrumentAdapter.from_pymeasure("keithley", keithley)
# or
adapter = InstrumentAdapter.from_qcodes("yoko", yoko)
# or
adapter = InstrumentAdapter.from_custom("my_device", my_device)

bench.add_controller("Vgt", instrument=adapter, attr="voltage", unit="V")
```

This is useful when you want to manage adapters outside the context, or use the same adapter for multiple controllers without registering it.

#### Controllers via custom callables

For full flexibility — or when the get/set logic doesn't map cleanly to a single attribute — pass `get_func` and/or `set_func`:

```python
# Custom getter + setter (any arbitrary logic)
bench.add_controller(
    "fac",
    get_func=lambda: lockin.driver.frequency,
    set_func=lambda v: setattr(lockin.driver, 'frequency', v),
    unit="Hz",
)

# Read-only controller (no set_func)
bench.add_controller(
    "T_mc",
    get_func=lambda: fridge.get_temperature("MC"),
    unit="K",
)

# Computed controller (e.g., converting DAC codes to voltage)
bench.add_controller(
    "Vgt_actual",
    get_func=lambda: dac.read_channel(3) * 10.0 / 65535,
    set_func=lambda v: dac.write_channel(3, int(v * 65535 / 10.0)),
    unit="V",
)
```

#### Toggles and choices

A controller is a number unless you say otherwise. `kind="toggle"` is on or off, `kind="choice"` is one of a list:

```python
bench.add_controller("RF", kind="toggle", instrument="vna", attr="rf_output")
bench.add_controller("coupling", kind="choice", choices=["AC", "DC"], instrument="lockin", attr="coupling")

bench["RF"] = True            # or "on" / "off", 1 / 0
bench["coupling"] = "DC"
bench["coupling"] = "GND"     # ValueError: coupling can be 'AC', 'DC'; not 'GND'
```

If the instrument uses other words or codes, `choices` says what it gets for each value. Readings are translated back the same way:

```python
bench.add_controller("RF", kind="toggle", choices={True: "ON", False: "OFF"}, instrument="vna", attr="output")
bench.add_controller("filter", kind="choice", choices={"off": 0, "50 Hz": 1, "50 and 100 Hz": 2},
                     instrument="lockin", attr="notch")
```

- `get_func` and `set_func` work as for a number. A toggle without a getter is unknown until it is first set.
- A choice that was picked at the instrument and is not in the list is returned as the instrument gives it.
- Toggles and choices have no limits, and a toggle has no unit. They can't be swept, or be part of a virtual controller or a gate array: each of these is an error when you define it. Set them before a run or in a hook.
- During a monitor their changes are events, like those of a number, and the control panel shows a switch or a list.

#### Summary: which approach to use

| Situation                              | Approach                                    |
|----------------------------------------|---------------------------------------------|
| pymeasure instrument, standard property | `instrument="name", attr="property_name"`   |
| qcodes instrument, standard parameter  | `instrument="name", attr="param_name"`      |
| Custom Python object with properties   | `instrument="name", attr="property_name"`   |
| Adapter created externally             | `instrument=adapter_obj, attr="attr_name"`  |
| Non-standard access pattern            | `get_func=..., set_func=...`                |
| Read-only value                        | `get_func=...` (no `set_func`)              |
| Computed / derived quantity            | `get_func=..., set_func=...` with logic     |
| On / off                               | `kind="toggle"`                             |
| One of a fixed list                    | `kind="choice", choices=[...]`              |
| Cross-capacitance virtual gate (linear) | `add_virtual_controller("name", binding={...})` |
| Non-linear virtual gate (callable)     | `add_virtual_controller("name", binding=fn)` |
| Fan-out to multiple channels equally   | `add_controller_binding("name", [...])`     |

#### Readouts

Readouts can be defined with a `get_func` callable **or** with `instrument + attr` — just like controllers. The `instrument + attr` form is fully serializable by `bench.save()` / `Bench.load()`.

```python
# Scalar — get_func form (arbitrary logic, not serializable)
bench.add_readout("lockin_X", kind="scalar",
    get_func=lockin_amplifier.read_x, unit="V")

# Scalar — instrument+attr form (serializable)
bench.add_readout("lockin_X", kind="scalar",
    instrument="lockin", attr="x", unit="V")

# Trace readout (1D array per point), with its frequency axis
bench.add_readout("mag", kind="trace", shape=(1601,),
    instrument="vna", attr="magnitude", unit="dB",
    trailing_dims=[TrailingDim("freq", unit="Hz", values=vna.get_freqs())])

# Image readout with named layers: a VNA returning magnitude and phase over 1601 frequencies
bench.add_readout("S21", kind="image", shape=(2, 1601), get_func=vna.get_trace,
    trailing_dims=[TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"]),
                   TrailingDim("freq", unit="Hz", values=vna.get_freqs())])

# Simple 2D image
bench.add_readout("camera", kind="image", shape=(480, 640),
    get_func=camera.capture, unit="counts")
```

| `kind`   | `shape`        | Data per point      | `trailing_dims` (optional)                  |
|----------|----------------|---------------------|---------------------------------------------|
| `scalar` | not needed     | single `float`      | none                                        |
| `trace`  | `(N,)`         | 1D `ndarray`        | one `TrailingDim`: an axis (e.g. `freq`) or layer labels (e.g. `["X", "Y"]`) |
| `image`  | `(H, W)`       | 2D `ndarray`        | up to two `TrailingDim`, in order (e.g. the layers, then `freq`) |

Layer labels in a dimension named `"component"` let the live viewer offer the layers by name (*Component* in the plot form), and let `run.read("S21", component="mag")` pick one layer when reading the data back.

#### Trailing dimensions (the axes inside a trace or image)

A trace of 1601 points is saved as 1601 numbers per measurement point, but not as the frequencies they belong to. `trailing_dims` names the axes inside each measured value, one `TrailingDim` per trailing axis in order, and stores them with every run, so analysis code and viewers see labelled axes:

```python
from orchid import TrailingDim

TrailingDim("freq", unit="Hz", values=freqs)                                  # an axis: numbers with one unit
TrailingDim("component", values=["mag", "phase"], data_units=["dB", "deg"])   # layers: labels, a unit per layer
```

| Argument     | Meaning |
|--------------|---------|
| `name`       | The dimension's name; `"component"` for layers |
| `unit`       | Unit of an axis's values (e.g. `"Hz"`) |
| `data_units` | Unit of the measured data in each layer, one per label (e.g. `["dB", "deg"]`). Give `unit` or `data_units`, not both |
| `values`     | Numbers (an axis; stored in the vault) or labels (layers; stored in the metadata). May be left out and set later |

Fewer entries than axes describe the first axes. `add_readout` checks the dimensions with the same rules as the vault (no more dimensions than axes, the number of values and `data_units` per axis, distinct names) and raises an error otherwise. A readout whose layers have different units (magnitude and phase) leaves its own `unit` empty and gives `data_units` on the layer dimension.

When you change the instrument (center and span, or start and stop), update the values without registering the readout again:

```python
vna.center, vna.span = 6e9, 1e9
bench.readouts["S21"].update(trailing_dims={"freq": vna.get_freqs()})
```

`update` takes the same keyword names as `add_readout`; only `trailing_dims` can be updated for now, by dimension name: numbers for an axis, labels for layers (`update(trailing_dims={"component": ["I", "Q"]})` renames them). The dimension must already be registered, the length is checked, and nothing changes if the check fails. A run uses the values that are registered when it starts; a run that is already going, and runs already saved, keep theirs. A readout's `repr` and the run's `procedure.yaml` show each dimension (in `procedure.yaml` an axis's unit, number of points, minimum and maximum, and the labels and `data_units` of layers; the `repr` shows an axis's range and number of points), so a forgotten update is easy to spot.

If you register a dimension without `values`, the run stores none and warns; set them later with `update`. Trailing dimensions are also saved by `bench.save()`, and monitor runs store them too.

#### Migrating from `contains`

`contains` was removed, and trailing dimensions are `TrailingDim` objects (as in zarro). The old forms raise `TypeError` with the line to write instead:

| Before | Now |
|--------|-----|
| `contains=["X", "Y"]` | `trailing_dims=[TrailingDim("component", values=["X", "Y"])]` |
| `contains=["f", "mag", "phase"], trailing_dims=[{"name": "freq", ...}]` | `trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"]), TrailingDim("freq", unit="Hz", values=freqs)]` — every axis listed, in order |
| `{"name": "freq", "unit": "Hz", "values": freqs}` | `TrailingDim("freq", unit="Hz", values=freqs)` |
| `unit=["Hz", "dB", "deg"]` | `TrailingDim("component", values=[...], data_units=["Hz", "dB", "deg"])` |
| `contains="transmission magnitude"` | nothing: the name, unit and trailing dimensions describe the readout |

`Bench.load()` translates `bench.yaml` files saved in the old format and says so; save the bench again to update the file. Saved runs need nothing: zarro reads them.

#### Virtual Readouts

A **VirtualReadout** computes a derived quantity from already-measured physical readouts. The runner always measures physicals first, then calls each virtual's `transform` with the data dict. This keeps fits, unit conversions, or any combined channel in the same zarr dataset as the raw data.

```python
# Physical readout — the raw VNA sweep
bench.add_readout("S21", kind="image", shape=(3, 1601), get_func=vna.get_trace,
    trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])])

# Virtual readout — fit resonance frequency from the raw trace
def fit_resonance(data):
    f, mag = data["S21"][0], data["S21"][1]
    return float(f[np.argmin(mag)])   # resonance frequency in Hz

bench.add_virtual_readout(
    "res_freq",
    sources=["S21"],          # must be a PhysicalReadout
    transform=fit_resonance,
    kind=DataKind.SCALAR,
    unit="Hz",
)

# Both readouts must be listed in proc.readouts
proc = Procedure(
    name="resonance_vs_gate",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(-1, 1, 50))],
    readouts=["S21", "res_freq"],   # the order does not matter: physical readouts are always read first
)
```

**Rules:**
- `sources` must be `PhysicalReadout` entries on the bench (no virtual-to-virtual).
- All sources must be in `proc.readouts`; the runner raises `ValueError` otherwise (not for a virtual readout with a `setup` callable: the runner calls `setup()` and then reads its sources itself).
- Compute errors follow `proc.error_policy` (STOP_AND_SAVE / RETRY_AND_SKIP / IGNORE) but no retries are attempted.
- `transform` cannot be serialized by `bench.save()` — a stub is written with the source text as a hint.

---

### Step 3: Bench

The `Bench` is the central container that holds your entire lab bench configuration: instruments, parameters, readouts, and metadata.

```python
bench = Bench(
    data_root="./data/2026-12-06/bluefors",
    fridge="bluefors",
    metadata={
        "sample": "chip_A1",
        "operator": "alice",
        "cooldown": 42,
    },
)
```

`fridge` names the fridge (or setup) the bench measures on. Every run records it, in `procedure.yaml` as it starts and in `metadata.yaml` when it ends, so a run says where it was taken without anyone trusting its folder. The runner does not build folders from it: point `data_root` at the fridge's folder (the lab keeps `data/<date>/<fridge>/`). A bench without a fridge records `fridge: null` and warns once. `Bench.save` and `Bench.load` keep it in `bench.yaml`.

#### pymeasure-style access

```python
# Set a parameter
bench["Vgt"] = 0.4

# Read a parameter or readout
voltage = bench["Vgt"]       # reads from instrument
signal  = bench["lockin_X"]  # acquires measurement
```

#### Snapshot

Print a table of current parameter values:

```python
bench.snapshot()
```

Output:
```
Name    Type      Value  Unit    Limits
------  ------  -------  ------  --------
Vgt     ctrl        0.4  V
fac     ctrl     2500    Hz
VP1     ctrl      nan    V
```

Virtual controllers are listed as controllers; one that was never set shows `nan` (with a warning). A controller with `limits` shows them in the last column.

By default `snapshot()` reads only **controllers** (fast: no instrument queries for readouts). Pass `include_readouts=True` to also acquire readout values — useful for a quick sanity check, but slow if readouts involve VNA sweeps or camera captures:

```python
bench.snapshot(include_readouts=True)
# Also prints readout rows:
# lockin_X  read / scalar  0.0023   V       N/A
# S21       read / trace   [...]    dB      N/A
```

Print only specific parameters or readouts by name:

```python
bench.snapshot(["Vgt", "lockin_X"])
# explicit list overrides include_readouts; reads exactly what is named
```

#### Saving the bench

`bench.save()` writes the full bench configuration to a YAML file — instrument class paths, connection args, all controllers, virtual controllers, and `instrument + attr` readouts, plus source hints for any custom callables. `Bench.load()` reads it back and re-instantiates everything via Python's `importlib` (no `eval`). Virtual controllers with linear bindings round-trip fully; callable bindings become stubs. Entries that cannot be auto-wired (custom `get_func`, callable virtual bindings, failed connections, `__main__` classes) are collected as *stubs* — call `bench.show_stubs()` to review them.

```python
bench.save("bench.yaml")          # write once

# In any future session:
bench = Bench.load("bench.yaml")  # instruments connected, controllers wired
# Bench loaded ← bench.yaml  ·  2 stubs — call bench.show_stubs()

bench.show_stubs()    # compact table with source hints for custom callables
bench["Vgt"] = 0.5
```

See the [Saving and Loading Bench Configuration](#saving-and-loading-bench-configuration) cookbook section for the full workflow, generated YAML format, and stub re-registration.

#### Removing instruments, controllers, and readouts

```python
bench.remove_controller("Vgt")
bench.remove_readout("S21")
bench.remove_instrument("keithley")
# also removes any controllers that depend on it
```

#### Accessing raw objects

The `Controller` and `Readout` objects are accessible when you need them (e.g., for `Sweep` setup):

```python
bench.controllers["Vgt"]   # -> Controller object
bench.readouts["S21"]      # -> Readout object
bench.instruments["keithley"]  # -> InstrumentAdapter object
```

---

### Step 4: Procedures

Procedures define **what** to do. Two types are available:

#### Procedure (sweeps)

```python
proc = Procedure(
    name="gate_sweep",
    bench=bench,
    sweeps=[
        Sweep("Vgt", np.linspace(0, 1, 101)),
    ],
    readouts=["lockin_X"],
    settle_time=0.01,          # 10ms settle after each set
    tags=["transport", "1d"],
    metadata={"field": "0T"},
)
```

**Sweep ordering:** `sweeps[0]` is the **outermost** (slowest) axis, `sweeps[-1]` is the **innermost** (fastest). The dimensionality is determined by the number of sweeps:

| Sweeps              | Dimensionality |
|---------------------|----------------|
| `[Sweep(Vgt, ...)]` | 1D             |
| `[Sweep(Vgt, ...), Sweep(fac, ...)]` | 2D |
| `[Sweep(Vgt, ...), Sweep(fac, ...), Sweep(power, ...)]` | 3D |

You can reference controllers by name (`"Vgt"`) or by the `Controller` object directly.

**Reusing sweeps:** each procedure takes its own copy of the sweeps and looks up the names in its own bench, so the same `Sweep` or `MultiSweep` can be used again, with this bench or another. A `Controller` object always stays that controller. To change a sweep after the procedure is made, change `proc.sweeps[i]` or make the procedure again.

#### Write mode

The `write_mode` parameter controls when data is flushed to disk. This maps directly to the zarro `WriteType`:

```python
from orchid import WriteMode

# Default — write after every point (safest, most I/O)
proc = Procedure(..., write_mode=WriteMode.POINTWISE)

# Write after each inner sweep completes (good for 2D/3D scans)
proc = Procedure(..., write_mode=WriteMode.SWEEPWISE)

# Write after each 2D plane completes (good for 3D scans)
proc = Procedure(..., write_mode=WriteMode.PLANEWISE)

# Buffer everything, write once at the end (fastest; lost only if the process itself dies)
proc = Procedure(..., write_mode=WriteMode.ALL)

# Run without saving anything — useful for dry runs and live visualisation
proc = Procedure(..., write_mode=WriteMode.NONE)
```

With `WriteMode.NONE` no output directory is created and no files are written. The live viewer still follows the run and shows *not saving*.

| Mode        | Writes to disk                | zarro method          | Min. sweeps | Trade-off                        |
|-------------|-------------------------------|-----------------------|-------------|----------------------------------|
| `POINTWISE` | After every point             | `write_point(index)`  | 1           | Safest; most I/O overhead        |
| `SWEEPWISE` | After each inner sweep        | `write_trace(index)`  | 1           | Good balance for 2D/3D scans     |
| `PLANEWISE` | After each 2D plane           | `write_image(index)`  | 2           | Good for 3D scans                |
| `ALL`       | Once at the end               | `write_all(data)`     | 1           | Fastest; a killed process loses all |
| `NONE`      | Never                         | —                     | 1           | Dry run / live-only; no files created |

When a run ends early, every point measured so far is saved in every write mode. That covers pressing Stop, an error in an instrument or a hook, and Ctrl+C. In the buffered modes the row, plane or run in progress is written as it stands, with `NaN` at the points that were not measured yet. Only a process that is killed (power loss, a crashed kernel) loses what was still in memory, so the safest choice for a run you cannot repeat is still `POINTWISE`. Monitor runs save their samples in the same situations.

**Example — 2D scan with SWEEPWISE:**

```python
proc = Procedure(
    name="gate_freq_map",
    bench=bench,
    sweeps=[
        Sweep("Vgt", np.linspace(0, 5, 50)),     # outer (slow)
        Sweep("fac", np.linspace(1e3, 1e6, 200)), # inner (fast)
    ],
    readouts=["lockin_X"],
    write_mode=WriteMode.SWEEPWISE,
    # Data for all 200 inner points is buffered in memory,
    # then written as one trace after each inner sweep completes.
    # Only 50 writes to disk instead of 10,000.
)
```

**Example — 3D scan with PLANEWISE:**

```python
proc = Procedure(
    name="power_gate_freq_cube",
    bench=bench,
    sweeps=[
        Sweep("power", np.linspace(-30, 0, 20)),    # outer (slowest)
        Sweep("Vgt", np.linspace(0, 5, 50)),         # middle
        Sweep("fac", np.linspace(1e3, 1e6, 200)),    # inner (fastest)
    ],
    readouts=["lockin_X"],
    write_mode=WriteMode.PLANEWISE,
    # The full 50x200 plane is buffered, then written at once
    # after the two inner sweeps complete. Only 20 writes to disk.
)
```

#### MonitorProcedure (time-series)

```python
monitor = MonitorProcedure(
    name="temperature_log",
    bench=bench,
    readouts=["lockin_X", "temperature"],
    interval=0.5,        # read every 0.5 seconds
    duration=60.0,       # run for 60 seconds (None = until stopped)
    stop_condition=lambda data: data["temperature"] > 4.2,
    tags=["monitoring"],
)
```

---

### Step 5: Running Experiments

The `ExperimentRunner` executes procedures and handles data saving:

```python
runner = ExperimentRunner()

# Sweep experiment
data_dir = runner.run(proc)            # sync
data_dir = await runner.arun(proc)     # async

# Monitor experiment
data_dir = runner.run_monitor(monitor)            # sync (blocking)
data_dir = await runner.arun_monitor(monitor)     # async

# Monitor in background (non-blocking) — change parameters while running
runner.run_monitor(monitor, background=True)
bench["Vgt"] = 0.5   # change parameters from the next cell
data_dir = runner.stop_monitor()  # stop and get data path
```

The runner saves a `procedure.yaml` to the data directory. To also print a formatted summary, pass `print_summary=True`:

```python
runner.run(proc, print_summary=True)
```

Output:

```
Experiment     gate_sweep
Tags           cooldown_3
────────────────────────────────────────
Sweeps 2D      5,000 pts
[0] Vbias      -1 → 1         100 pts  V
[1] Vgt        -3 → 3         50 pts   V
────────────────────────────────────────
Readouts
lockin_X       scalar                  V
lockin_Y       scalar                  V
────────────────────────────────────────
Settings
write_mode     sweepwise
settle_time    10 ms
error_policy   stop_and_save
est. duration  ~50 s
```

You can also call `proc.summary()` manually at any time without running.

#### Interrupt handling

Pressing `Ctrl+C` (or interrupting the Jupyter kernel) cleanly stops the experiment, saves all collected data with `status: "interrupted"` in the metadata, and prints a short message — no tracebacks:

```
my_sweep:   5%|█         | 5/100 [00:02<00:45]

Experiment 'my_sweep' interrupted. Data saved to: data/0003
```

The runner:
1. Creates a numbered output directory (e.g., `data/0001/`)
2. Builds a zarro `MeasurementSchema` from the procedure
3. Executes the sweep loops with a tqdm progress bar
4. At each point: sets parameters, waits `settle_time`, reads all readouts
5. Writes data via `ZarrWriter.write_point()` (or `StreamingWriter.append()` for monitors)
6. Saves metadata on completion (or on error)
7. Returns the `Path` to the data directory

#### How write modes execute internally

The runner uses recursive sweep loops that change behavior depending on the `write_mode`. Here is how each mode works for a 3D scan with `sweeps = [power, Vgt, fac]`:

**POINTWISE** — flat recursion, writes at every leaf:

```
for each power[i]:          # axis 0
  for each Vgt[j]:          # axis 1
    for each fac[k]:        # axis 2
      set, settle, measure
      write_point((i,j,k))  # one write per point
```

**SWEEPWISE** — recurses through outer axes, buffers the innermost:

```
for each power[i]:          # axis 0 (outer loop)
  for each Vgt[j]:          # axis 1 (outer loop)
    buffer = []
    for each fac[k]:        # axis 2 (buffered)
      set, settle, measure
      buffer[k] = data
    write_trace((i,j), buffer)  # one write per inner sweep
```

The runner walks axes 0 and 1 with normal recursion. When it reaches the innermost axis (2), it switches to a buffering loop that collects all `fac` points into a numpy array, then writes them in one shot via `write_trace(outer_index, buffer)`. For a 20x50x200 scan, that is 1,000 writes instead of 200,000.

**PLANEWISE** — recurses through outer axes, buffers the two innermost:

```
for each power[i]:          # axis 0 (outer loop)
  buffer = np.empty((50, 200))
  for each Vgt[j]:          # axis 1 (buffered)
    for each fac[k]:        # axis 2 (buffered)
      set, settle, measure
      buffer[j, k] = data
  write_image((i,), buffer)  # one write per 2D plane
```

Same idea but buffers a full 2D plane (the two innermost axes). For a 20x50x200 scan, only 20 writes to disk.

**ALL** — buffers everything, single write:

```
buffer = np.empty((20, 50, 200))
for each power[i]:
  for each Vgt[j]:
    for each fac[k]:
      set, settle, measure
      buffer[i, j, k] = data
write_all(buffer)             # one single write
```

#### Experiment ID numbering

By default, data is saved in auto-numbered subdirectories:

```
data/
  0001/       # first run
    vault.zarr/
    metadata.yaml
  0002/       # second run
    vault.zarr/
    metadata.yaml
```

Disable with:

```python
runner = ExperimentRunner(use_experiment_id=False)
# saves to data/<procedure_name>/ instead
```

#### Recording a single reading

To save one reading without a sweep (a VNA trace you just took, the fridge temperature), use `runner.record`. It makes a run of its own with one point and no sweep axes, numbered like every other run:

```python
runner = ExperimentRunner()

runner.record(bench, "S21", name="vna_check")                  # read S21 now and save it
runner.record(bench, "S21", "T_mc", tags=["cooldown_3"],       # several readouts, tags,
              meta={"note": "after anneal"})                   # and extra metadata

data = bench["S21"]                                            # already measured: save it as it is
runner.record(bench, values={"S21": data}, name="vna_check",
              meta={"instruments": {"vna": {"power_dBm": -30, "ifbw_Hz": 1000}}})
# Recorded S21 → data/0007
```

- Each readout is saved whole, with its units and trailing dimensions: `S21` above is one `(2, 801)` array over `component` × `freq`, so there is no need to split it into magnitude and phase or to save the frequencies yourself.
- `values` takes `{readout name: value}`; each value must have the readout's shape (`()` for a scalar), in the order of its dimensions, or `record` refuses it before writing anything. A virtual readout listed next to a given value is computed from it.
- `metadata.yaml` gets the bench's metadata, `controllers` (the value and unit of every controller at that moment, [as for any run](#controller-values-saved-with-a-run)) and then `meta`, whose keys win. `procedure.yaml` says `kind: record`.
- It returns the run folder. With `bench.serve()` the live viewer shows it like any run.

Read it back like any run:

```python
run = open_run("data/0007")
run.values("S21")                     # (2, 801)
run.values("S21", component="mag")    # (801,)
run.to_xarray("S21")                  # dims (component, freq)
```

---

### Step 6: Reading Data Back

All data is stored using the [zarro](https://github.com/eeroqlab/zarro) package in Zarr v3 format:

```python
import zarr
import yaml

# Open vault
z = zarr.open("./data/0001/vault.zarr", mode="r")

# List arrays
print(list(z.keys()))    # ['Vgt', 'lockin_X']

# Read arrays (standard NumPy indexing)
vgt = z["Vgt"][:]          # control values, shape (101,)
signal = z["lockin_X"][:]  # measured data, shape (101,)

# For 2D: shape is (outer_len, inner_len)
data_2d = z["lockin_X"][:]  # shape (50, 101)
row_5 = z["lockin_X"][5, :]  # one outer slice

# Read metadata
from orchid import read_metadata
meta = read_metadata("./data/0001")
print(meta["sample"])     # "chip_A1"
print(meta["status"])     # "completed"
```

#### When a run started and ended

Every saved run records its times and fridge. As the run starts, `procedure.yaml` gets `started` and `fridge`, so even a run whose process died says when it began, and `metadata.yaml` gets `started`, `fridge` and the bench's and procedure's `metadata` (sample, operator, ...), so a run that is still going shows them in the [Data Browser](#data-browser-orchid-databrowser). However it ends (completed, stopped, error or interrupted), `metadata.yaml` gets:

```yaml
fridge: bluefors
started: '2026-12-06T14:02:11+01:00'    # local time with its UTC offset, to the second
finished: '2026-12-06T14:07:43+01:00'
duration_s: 332.418                      # sweeps: measured by the runner; monitors: by zarro's writer
status: completed
points_written: 41                       # sweeps: grid points measured; monitors record count instead
```

`points_written` against `total_points` in `procedure.yaml` says how far a stopped or failed sweep got; the [Data Browser](#data-browser-orchid-databrowser) shows it as "stopped · 20%". Runs from before it was recorded don't have it.

`open_run(path)` reads them back as `run.started` and `run.finished` (timezone-aware `datetime`s), `run.duration` (seconds), `run.status` and `run.fridge`. All but `fridge` come from zarro's reader (zarro 0.2.6 or newer); `duration` is `duration_s`, else `finished` − `started`. A run that never recorded its end has `started` (from `metadata.yaml`, which zarro writes as the run starts, else from `procedure.yaml`) and `finished = None`; runs from before these were recorded have `None` for all four. (The vault's own `date` attribute is when its metadata was last written, which is the end of the run, not its start.)

#### Controller values saved with a run

Every saved run (sweep, monitor and `record()`) reads all controllers of the bench once as it starts, after the `before_experiment` hook, and keeps them in `metadata.yaml`. So a run also says where the gates were that it did not sweep:

```yaml
controllers:
  Vgt: {value: 0.35, unit: V}
  RF: {value: true, unit: null}
  coupling: {value: DC, unit: null}
  atten: {value: null, unit: dB}        # not known
```

`read_metadata(path)["controllers"]` gives them back. A controller that can't be read back (set-only or virtual) has the value last set through orchid. `null` means that the value is not known or that the instrument did not answer; this never stops a run. A `controllers` entry of your own in the procedure's `metadata` is kept instead.

The controllers are read one after the other, so many slow instruments delay the start of the run. `Bench(save_controllers=False)`, or `bench.save_controllers = False` later, turns this off.

#### Reading procedure info

Every run saves a `procedure.yaml` alongside `metadata.yaml`. Use `read_procedure()` to retrieve and display it:

```python
from orchid import read_procedure

# Prints summary table and returns the dict
d = read_procedure("./data/0001")

# Just the dict, no print
d = read_procedure("./data/0001", print_summary=False)
print(d["total_points"])          # 5000
print(d["settings"]["write_mode"])  # "sweepwise"
```

The dict structure mirrors what `proc.to_dict()` returns — full sweep ranges, readout specs, settings, estimated duration, and hook source code.

#### Updating metadata after an experiment

Use `update_metadata` to annotate an experiment with additional information at any time after it completes — notes, analysis results, quality flags, etc.:

```python
from orchid import update_metadata, read_metadata

data_dir = runner.run(proc)

# Later (even in a different script/session):
update_metadata(data_dir, notes="clean Coulomb diamonds", quality="A")
update_metadata(data_dir, T_mc=0.015, B_field="1T")

# Keys are merged — existing keys are overwritten, new keys are added
meta = read_metadata(data_dir)
print(meta["notes"])      # "clean Coulomb diamonds"
print(meta["T_mc"])       # 0.015
```

---

### Step 7: Following a Run in the Live Viewer

The **live viewer** is a separate program that plots your experiment while it runs. Your notebook or script keeps owning the bench and running the experiment; the viewer is a second window that only *listens*. It never reads files, so it costs the experiment nothing and keeps working when the notebook is busy.

There are three things to do, in this order (the order does not matter, the viewer connects by itself):

```python
# doc-test
bench.serve()                                   # in your notebook or script, once per session

proc = Procedure(name="gate_sweep", bench=bench,
                 sweeps=[Sweep("Vgt", np.linspace(0, 1, 101))], readouts=["signal"])
ExperimentRunner().run(proc)                    # the viewer follows it
```

```bash
orchid-viewer                                   # in a terminal; opens http://127.0.0.1:8054
```

`bench.serve()` starts a small server inside your process (see [Architecture](#live-endpoint-and-viewer)). From then on **every run of that bench is streamed to the viewer**: sweeps, monitors, successful or not. If you run an experiment without calling `bench.serve()`, orchid prints a one-line hint the first time.

> **Not seeing `orchid-viewer`?** The command is created when the package is installed. After updating orchid run `pip install -e . --no-deps` once, or use `python -m orchid.live.viewer`, which does the same thing.

#### Starting and stopping

There are two pieces, and each starts and stops on its own:

| Piece | Runs in | Start | Stop |
|-------|---------|-------|------|
| **Endpoint**: streams the runs of one bench | your notebook's (or script's) process | `bench.serve()` | `bench.stop_serving()`, or the kernel ending |
| **Viewer**: the web page | its own terminal | `orchid-viewer` | Ctrl+C in that terminal |

Neither controls the other: the viewer connects to whatever endpoint is serving on this machine and reconnects by itself, so either can be started first and either can be restarted without touching the other.

**Starting.** Call `bench.serve()` once per kernel, after building the bench. Calling it again in the same kernel returns the same server, so it is safe in a cell you re-run. Only runs started after it are streamed. Start `orchid-viewer` in a terminal whenever you like (before, during or after a run) and leave it open: it follows every new run, and your plots are kept per procedure name. There is no command to open the viewer from the notebook; it is a separate program on purpose, so neither can take the other down.

**Stopping a run.** **Stop** in the viewer (one click) or `runner.stop_monitor()` ends it after the current point or sample, as *Stopped*, with the data so far saved. Interrupting the notebook (Ctrl+C, or Interrupt in Jupyter) ends it as *Interrupted*.

**Stopping the endpoint and the viewer.** `bench.stop_serving()` is optional: the endpoint also closes when the kernel shuts down or restarts. Closing the viewer (Ctrl+C, or closing the terminal) has no effect on the experiment.

**When something fails:**

| What happens | What you get |
|--------------|--------------|
| The experiment fails (for example an instrument error) | The run ends as *Failed*; the data up to that point is saved |
| The endpoint has a problem of its own | One warning in the notebook, "Live endpoint: … The experiment is not affected."; the experiment carries on and saves as usual, the viewer gets no more updates of that run, the next run streams normally |
| The kernel dies or is restarted | The viewer shows *Not connected* and keeps the last run on screen; call `bench.serve()` in the new kernel and it reconnects by itself |
| The viewer crashes or is closed | Nothing happens to the experiment; start `orchid-viewer` again and it catches up with the current run from its first point |
| The browser tab is closed | Open `http://127.0.0.1:8054` again (reload it after upgrading orchid) |

**Two notebooks.** Only one `bench.serve()` can use a port: a second kernel gets `port 8765 is already in use`. Stop the first one (`bench.stop_serving()` there, or shut that kernel down), or serve on another port and point the viewer at it:

```python
bench.serve(port=8766)
```

```bash
orchid-viewer --endpoint ws://127.0.0.1:8766
```

Or set `ORCHID_PORT=8766` for both. The notebook and the terminal must use the same orchid installation (otherwise the viewer says the endpoint runs a different orchid version) and the same `~/.orchid/token` (otherwise the connection is refused); see [Limits and troubleshooting](#limits-and-troubleshooting).

#### What the viewer remembers

| Situation | What you see |
|-----------|--------------|
| Viewer started before the experiment | "Waiting for a run", then the run appears by itself |
| Viewer started in the middle of a run | The whole run so far, then it keeps following |
| Run finished | It stays on screen, under **Live** in the Runs list, until the *next* run starts; then it is gone unless you kept it (see [Earlier runs](#earlier-runs)) |
| Notebook restarted or `stop_serving()` | "Not connected", the last run stays on screen; the viewer reconnects when the endpoint is back |
| Viewer restarted | The endpoint's last run comes back (the endpoint keeps it until the next run starts); if the notebook was restarted too, it is gone. Layouts are kept either way (see below) |

Each tab shows **one run at a time**: the live one, or an earlier run the viewer still holds in memory (next section). The viewer never reads saved data. Use the [Data Browser](#data-browser-orchid-databrowser) for older runs.

#### Earlier runs

The sidebar starts with the **Runs** card (which run this tab shows), above **Plots**, **Run info** and, for a monitor, **Events**. The Runs card lets you look back without leaving the viewer:

```
┌ Runs ─────────────────────── 0.3 GB ┐
│ Live                                 │
│ ●  0128  vna_scan            0.3 GB  │
│          14:02 · running             │
│ Kept · 1                             │
│ ▮  0127  gate_sweep        3.2 kB ━ │
│          13:40 · stopped             │
│ Unkept runs are cleared when the     │
│ next run starts.                     │
└──────────────────────────────────────┘
┌ Plots ───────────── for 'gate_sweep' ┐
│ ...                                  │
```

Each row shows the run's experiment id (its data folder, large, e.g. **0128**; "—" for a run that saves nothing), its procedure's name and the memory it takes, then when it started and its status. The mark at the start of a row is its **keep toggle**:

| Mark | Means | A click |
|------|-------|---------|
| green dot, pulsing | Live, measuring, not kept | keeps it |
| grey ring | Live, finished, not kept: let go when the next run starts | keeps it |
| bookmark, green | kept, still measuring | unkeeps it |
| bookmark, grey | kept, finished | unkeeps it |

Pointing at the mark (or tabbing to it) shows what a click does: an outline bookmark to keep, a crossed one to unkeep. Enter or Space works too.

- **Live** is the current run, tinted: the one going now, or the last one once it ended, until the next run starts; **a run you did not keep is then let go**.
- **Kept · N** are the runs you chose, newest first. Keeping the live run moves its row to the top of Kept as it is, and Live shows a dashed *No live run · the next run appears here* until the next run starts. Unkeeping the current run moves it back to Live; unkeeping an earlier run lets it go (**Undo** brings it back for a few seconds). Up to 5 runs (`orchid-viewer --keep-runs N`); when all are used, the live run's mark cannot be clicked and the note under the list says why. **A kept run is never dropped behind your back**: it leaves memory only when you unkeep it, or when you quit the viewer.

Click a row (anywhere but its mark) to show that run in this tab: the header, plots, rail and events switch to it, and an earlier run's row is outlined. **The current run's row follows the live run**, wherever it is listed: the tab stays on it when it ends and jumps to the next run when it starts. **A kept row stays put**: once a newer run exists, the header shows a tag after the run's name, *earlier run · 13:40*, and **Back to live** in Stop's place (Stop is for the live run only); when a new run starts meanwhile, the button reads *New run: vna_scan*. If a run you are looking at is let go, the tab goes back to the live run and says so for a few seconds at the bottom of the page. Each tab chooses on its own; the kept runs are shared by every tab of the viewer.

**Comparing with a kept run.** A kept row (other than the current run's) has a short dashed line at its top right, beside the name: click it to **overlay** that run on the plots. Repeat an experiment, keep the first run, and the new run's *Signal vs Vgt* is drawn over the earlier one as it is measured. The earlier run is drawn behind the live line, thinner, in a quiet colour of its own (up to 5, never the live green); the toggle turns into a solid line of that colour, and the plot's legend names each run (`— 0128  — 0127`). Click it again to stop. Several kept runs can be overlaid at once, and each keeps its colour while it is on.

An overlaid run is drawn on every **line plot** it fits: the same readout (and component) in the same unit, against the same x (a sweep axis or one of the readout's own dimensions, such as `freq`), with the same sliders. Its sliders are set where the live plot's are, at the nearest coordinate (a label must match exactly), so a trace taken at *B = 0.5 T* is compared with the earlier run's trace at *B ≈ 0.5 T*; if the earlier run never got there (its range ends before, or it was stopped first), it is left out of that plot. It is drawn with its own coordinates, so a run taken on a different grid still lines up. Heatmaps, multi-line plots, lines along a stacked axis and lines against time draw no overlays. Overlays live in memory, for the viewer (every tab), like the kept runs: unkeeping a run removes its overlay (**Undo** brings both back), and when you show an earlier run in a tab, the overlays are drawn on its plots too (never the run on itself).

Plots belong to the procedure name, as saved layouts do: an earlier run of the same name shows the live run's plots, and editing them on either changes both (and the saved layout). An earlier run of another name shows its own saved layout. A plot that does not fit the earlier run says so on the plot instead of being removed.

**Memory.** Each row shows how much memory the run takes (at the end of its first line), and the card's title the total of every run in memory. A 201 × 201 sweep of a VNA trace with two components and 801 points takes about 0.26 GB (`201·201·2·801` values at 4 bytes), so keep only what you are looking at. With `--keep-runs 0` the viewer holds only the live run, as before.

#### A tour of the page

```
┌ header: run · data folder · progress / time left · elapsed · status · Stop run… · Appearance ┐
├────────────┬─────────────────────────────────────────────────────────────────────────────────┤
│ sidebar    │ Vgt −0.250 V → forward  Vsd 1.20 mV │ s 1.870 nA ╱╲╱  updated 0.4 s ago  [▦ ▾] │
│  Runs      │                                                                                  │
│  Plots ⋯   │ ┌ S map ──────────────────┐ ┌ Line cut ─────────────┐                           │
│  Run info ▸│ │                          │ │                       │                           │
│  Events    │ │                          │ └───────────────────────┘                           │
│ (monitors) │ │                          │ ┌ Vsd sweeps ───────────┐                           │
│            │ └──────────────────────────┘ └───────────────────────┘                           │
└────────────┴─────────────────────────────────────────────────────────────────────────────────┘
```

**Header.** The run's name and data folder, progress (`123 / 400 pts · ~00:42 left` for a sweep, `96 samples · 00:12 of 00:40` for a monitor; the bar under the header shows the fraction), elapsed time, a status pill (*Running, Done, Stopped, Failed, Interrupted, Not connected*, tinted by state; click it for the details: where the viewer connects, or why it cannot and what to do, marked with ⓘ when there is something to read), **Stop run…** and the theme picker (the same six themes as `DashPlotter`; the menu closes when you click, tab or press Esc anywhere outside it). The elapsed clock is counted in your browser, so it moves on exactly once a second; when the connection is lost it freezes at the last update. The thin progress bar under the header glides from one update to the next (and jumps straight back to the start when a new run begins; with *reduce motion* set in your system it simply steps). The time left comes from the run's own pace once it has 3 points and 3 seconds behind it (before that, from the procedure's estimate, if any), and is shown to 5 s once it is over a minute, so it does not flicker.

**Stop run….** Asks first (*Stop this run? Points measured so far are kept.*), so a stray click never ends a measurement; it is outlined in the theme's danger colour, never the accent. Once confirmed it reads *Stopping…* until the current point (or monitor sample) is done, then *Stopped*. The data measured so far is saved in every write mode and the run is recorded with `status: "stopped"`. Stop is disabled when nothing is running or the connection is lost.

**Now strip.** One line above the plots with what is happening now: where a sweep's controllers are (each axis's value and `i/n`; in a snake scan the fastest axis has a *→ forward* / *← reverse* chip, since its position is a grid index, not progress along the row), the latest value of each scalar readout (hover one and click its **×** to hide it; hidden readouts fold into a **+N hidden** chip at the end, whose menu shows them again, one by one or **Show all**; saved per procedure name; see *Readings that stay still* below), a sparkline of one readout's last 40 readings in the order they were measured, right after that readout, whose name has a dot in the accent colour (click another readout's value to move it there; saved per procedure name), and on the right *updated 0.4 s ago · 8.0 pts/s*. When a running measurement sends nothing for five times its usual interval (at least 3 s), that turns into *no new data for 12 s* in the warning colour: the measurement has stalled, the viewer has not frozen. Negative numbers everywhere use a real minus sign (−), as wide as a digit.

**Plots.** A new run starts with default plots, at most six, readout by readout: a number is a line against the innermost sweep axis (a heatmap of the two innermost axes when there are two or more; a line against time in a monitor); a readout with its own dimension (a trace's `freq`) is a line against it, its first component if it has components (a VNA's `mag`); a 2-D readout without components (a camera frame) is a heatmap of its two dimensions; a readout that is only components (a lock-in's `X`, `Y`) gets one plot per component. You can change them freely, see the next section.

**Titles.** Every plot is named by what it is: a heatmap is *Current map*, a line with sliders (a cut through more dimensions) *Line cut*, a line against time *Current vs time*, any other line *Current vs Vgt*, a multi-line plot *Vsd sweeps* (*S21 by Vgt* when its x is not a sweep axis), a line along a stacked axis *Vgt sweeps*. There is no line under the title: the axis titles and the colour bar name the readout and the axes, and the sliders say where the slices are; hover the title for the whole description (`s vs Vsd at Vgt = 0.25 V (latest)`). A heatmap that was binned to keep it small has a chip next to its title (`freq binned ×3`). Two plots that would share a title get their readout added (*Line cut · s*, *Line cut · t*), then a number. A multi-line plot and a line along a stacked axis have a gradient legend under their title (below); a multi-line plot that draws only some of its lines says so in a chip (`every 4th Vgt`). Click a plot's title to find it in the Plots list, where its **⋯** menu is.

**Layout.** The **layout picker** sits at the right of the Now strip: nine layouts in a 3 × 3 grid (*Single, Main + 2 right, 2 × 2, 2 columns, Main + 2 below, Main + 3 right, 2 rows, 3 columns, 3 × 2*), also on **Alt+1** … **Alt+9**. The layout fills the window below the toolbar, so the plots are as large as the screen allows; in a layout with a main slot, the first heatmap goes there. Plots beyond the layout's slots go two to a row below a divider (*Main + 2 right shows 3 · 2 more below*) and the page scrolls to them; an empty slot offers **+ Add plot**. Switching layouts only moves the cards: nothing is redrawn and zoom is kept. The layout is saved with the plots, per procedure name; on a window under 900 px the plots are one column. *Reset layout* (at the bottom of the picker) brings the default plots and layout back.

**Zoom.** Drag on a plot to zoom; the zoom survives every update while the run goes, a change of layout and of theme. Double-click to zoom back out.

**Run info.** The measurement schema, in a card folded at first (its summary line says `sweep · 41 × 101 · snake` or `monitor · 3 readouts`): name, type, grid size, start time, estimated duration, write mode, scan order, tags, every axis (points, range, unit), every readout (kind, shape, unit) with its trailing dimensions (an axis's points and range, the components with their units, e.g. `mag (dB), phase (deg)`) and the controllers in use.

**Readings that stay still.** The numbers in the Now strip change in place without moving sideways, like a multimeter display. Each has a sign slot, four significant digits with their trailing zeros (`2.500`, `25.00`, `250.0`) and the unit in its own column. A readout's unit follows its value with hysteresis: it goes up as soon as the value needs it (`999.8 mV` → `1.000 V`) but comes back down only below a tenth of the range (`0.420 V` stays in volts; `0.094 V` shows as `94.00 mV`), so values that wander across a boundary keep one unit and one decimal point, with at least three significant digits. A prefixed unit is re-prefixed the same way (a readout in `nA` that reads 0.8 shows `800.0 pA`). A sweep axis is formatted once for the whole axis, which is known before the run: one unit, the fewest decimals that show every setpoint exactly, and the position padded to the width of the total (` 5/41`).

#### Building your own plots

The plots are made in the **sidebar**, which is always open (on a window under 900 px it sits above the plots). The **Plots** card lists the plots (a glyph for the type, the title and what it shows; click a row to scroll to its plot).

* **+ Add plot** (next to the card's title, or in an empty slot of the layout) opens a small form, filled in from the top: **Plot type** (*Line*, *Multi-line* or *Heatmap*), **Readout**, **Component** (only for a readout with a `"component"` dimension), **X axis** and, for a heatmap, **Y axis** (for a multi-line plot, **One line per**), **Direction** under a line's or heatmap's axis that is swept there and back, **Show** (the time window) when time is on an axis or two readouts are plotted against each other, **Colours** for a heatmap or a multi-line plot, and, for a multi-line plot, **Lines** (*waterfall* and its *spacing*). The button at the right end of a field shows its scale (`Log auto`, `Linear`, `Index`) and opens a menu: the scales and *index* for an axis, the scale of the measured values at **Readout** for a line or a multi-line plot, the scale, *reverse* and *centre on 0* at **Colours** for a heatmap (see *Log scales*, *Index* and *Colours* below). A field without a button, such as time, has nothing to choose. From the keyboard: Enter or Space opens the menu, the arrow keys move in it, Enter or Space chooses, Esc closes it. *Add* closes the form once the plot is added.
* The **⋯** menu at the end of a plot's row in the Plots list has **Edit…** (the same form for that plot), **Duplicate** (a copy right after it, to try other settings) and **Remove**. When editing, **Apply** changes the plot and keeps the form open (the button reads *✓ Applied* until you change a field), so you can try several settings in a row; **Close** puts the form away.
* **Removing a plot** is immediate, while a run goes too (nothing stops the live plots to ask): a note at the bottom offers **Undo** for 8 seconds and puts the plot back where it was.

There are three plot types: a **line** draws the readout's value against x, a **multi-line** plot draws one line against x for each value of y, and a **heatmap** draws the value against x and y. What can go on x and y depends on the run and the readout:

| Run | Choices for x and y |
|-----|---------------------|
| sweep | every controller swept (both controllers of a parametric sweep), the readout's own dimensions (`freq`, a camera's `x` and `y`; unnamed ones are `index`, or `row` and `column`), then two sweep axes stacked into one (`Vsd ▸ Vgt`) |
| monitor | `time`, then the readout's own dimensions; for a line of a number, also every other number read with it, each component on its own (see *One readout against another* below) |

Every dimension that is not on x or y gets a **slider** under the plot (see below), so any slice can be shown: for example, with a VNA readout `S21` over `freq` in a sweep of `Vgt` and `Vsd`,

| You want | Plot type | X | Y | Sliders |
|----------|-----------|---|---|---------|
| the trace at the latest point | Line | `freq` | | `Vsd`, `Vgt` (latest) |
| the trace against the gate | Heatmap | `freq` | `Vgt` | `Vsd` |
| the magnitude at one frequency over the plane | Heatmap | `Vgt` | `Vsd` | `freq` |
| the magnitude at one frequency against the gate | Line | `Vgt` | | `Vsd`, `freq` |
| the traces against the gate, overlaid | Multi-line | `freq` | `Vgt` (one line per) | `Vsd` |
| every trace of the scan at once | Heatmap | `freq` | `Vsd ▸ Vgt` | none |
| the whole scan at one frequency, unrolled | Line | `Vsd ▸ Vgt` | | `freq` |

and in a monitor: the latest trace (Line, x = `freq`, a time slider), the trace against time (Heatmap, `freq` × `time`), one frequency against time (Line, x = `time`, a `freq` slider). A line against time has the events strip above it (see [the Events card](#monitor-runs-the-events-card)); with time on an axis the window can be *all samples*, 30 s, 1 min, 5 min or 30 min, and a heatmap past 1000 samples is thinned (the first and latest are always kept).

**Stacked axes.** `Vsd ▸ Vgt` joins two sweep axes into one axis of `len(Vsd) × len(Vgt)` points: the first (outer) axis in blocks, the second (inner) running within each block, so a 3-D data set fits in one heatmap (all of a VNA scan's traces, or every Coulomb-diamond plane of a `B`, `Vsd`, `Vgt` scan). The axis is the combined index: ticks at the start of the blocks name the outer value (`Vsd = -4.5 mV`), faint lines separate the blocks, and hovering a point names both values (`#42 · Vsd = -4.5 mV · Vgt = 0.1 V`). Both orders are offered (`Vsd ▸ Vgt`, `Vgt ▸ Vsd`); axes that move together (a parametric sweep) are not stacked, and neither are time or a readout's own dimension. Both stacked axes leave the sliders; the index toggle does not apply. A **line** along a stacked axis (*Vgt sweeps*) draws one trace per outer value, coloured along the theme's sweep ramp by that value (light to dark, so a row keeps its colour as the run goes on), with the row being measured on top in the theme's live colour (never the accent, which marks what is selected in the page); the plot's header has a gradient legend from the first to the latest finished row and names the live one, instead of a legend per trace.

**Multi-line plots.** One line against x for each value of y, all on the same axes, in x's own units: in a `Vgt` × `Vsd` scan, x = `Vsd` with one line per `Vgt` overlays the sweeps so their shapes can be compared (a heatmap of the same data paints them as colours instead). Any two dimensions that do not move together will do: a VNA trace against `freq` with one line per `Vgt`, or a monitor's spectrum against `freq` with one line per sample (time, kept to the window). Every other dimension gets a slider, as for a heatmap. A line is coloured by its value along y on the theme's sweep ramp, or on the map chosen in **Colours** (*reverse* flips it), placed by where the value sits in all of y, so it keeps its colour as the run goes on. While the run goes, the row being measured is drawn on top in the live colour with a dot on its newest point (when every slider follows the latest point; the latest sample when y is time). Rows not measured yet are not drawn, and a snake scan's reversed rows are drawn by coordinate, so they read forwards. With more than 60 rows only every k-th is drawn (by its place along y, so a row is drawn or not for the whole run), plus the latest measured row and the live one; the chip says which (`every 4th Vgt`). Hovering a line names its value of y, x and the measured value. A stacked axis cannot be x or y here: draw one line per value instead.

**Waterfall.** Tick *waterfall* under **Lines** to draw a multi-line plot's lines apart: each is lifted by its place along y times the *spacing* (in the readout's unit), so the first is at the bottom and the latest at the top. Leave *spacing* empty for automatic: neighbouring drawn lines then sit half a typical line's height apart (half the median of their peak-to-peak), so peaks reach into the line above, which can change a little as rows come in; type a number (Enter or leaving the field applies it) to fix it. The y axis then has no tick labels (the offsets make them meaningless) and its title says the spacing (`current (nA) · +0.2 nA per Vgt step`); hovering still shows the measured value.

A heatmap sends at most 250 000 cells to the browser: above that, the axis that is not stacked (nor time) is binned, neighbouring points averaged, and a chip next to the plot's title says so (`freq binned ×3`). Points along a stacked axis are never binned.

**Empty plots say why:** *Waiting for the first point* (or *sample*) before any data arrives, *Not measured yet at this slice* when a slider points at a part of the scan not reached yet, the reason and *Edit the plot, or remove it* when a saved plot does not fit this run, and *Could not draw this plot: …* if drawing it failed; the other plots keep updating.

**Keyboard.** Every control is reachable with Tab, including the segmented switches (plot type, the event filter; the arrow keys move between their options), the ⋯ menus and the layout picker (Alt+1 … Alt+9), and shows a focus ring in the theme's accent.

**Refreshing.** While a run goes, a plot is redrawn only when the part of the run it shows has changed (a plot pinned on a slider to points already measured stays still), and a figure larger than about 2 MB (in practice a line against time with more than about 125 000 samples; a heatmap stays under it, since it sends at most 250 000 cells) is redrawn at most every 2 s. When the run ends, or when you change the theme, a slider, the selection or the layout, every plot is redrawn at once.

**Colours.** A heatmap uses its theme's colour scale until you pick another in **Colours**. On *Orchid* and *Dark Orchid* that is a diverging green–cream–gold (green–dark–gold on Dark Orchid) for all data: centred on 0 when the data has both signs, so zero gets the middle colour, otherwise spread over the data's range. The maps: Viridis, Cividis, Inferno, Magma, Plasma or Greys (sequential, for a magnitude), RdBu or Balance (diverging, for signed data), Twilight (cyclic, for a phase). In the menu at the end of the field (for a multi-line plot, next to it), *reverse* flips the scale; for a heatmap, *centre on 0* makes the colour range symmetric around zero, so zero always gets the middle colour (white on RdBu) — use it with the diverging maps; on data that is all positive it only uses the upper half of the scale. The choice is per plot and saved with the layout. On the dark *console* theme, maps whose low end is near black (Inferno, Magma) blend into the background where the data is low.

**Components.** A readout with a trailing dimension named `"component"` (at any position: `S21` with `mag` and `phase`, a lock-in with `X` and `Y`) shows one component at a time; pick it in the **Component** field. Axis titles and colour bars use the component's own unit from `data_units`, e.g. `S21 · mag (dB)`. A dimension of labels with another name is an ordinary dimension: labelled ticks on an axis, or a slider, with the chosen label shown next to its slider.

**Log scales.** An axis is log by itself when its values are evenly spaced in log: `np.geomspace(1e3, 1e7, 50)`, `np.logspace(...)`, or steps such as 1, 2, 5, 10, 20, 50 (all positive, at least four different values, at least a factor of 5 from the smallest to the largest; rounding, falling sweeps and there-and-back sweeps are fine). This goes for controllers and for a readout's own dimensions such as `freq`; the lines of a multi-line plot over such an axis also get evenly spaced colours. The button at the end of the axis then reads `Log auto` (`Linear auto` otherwise). *Linear* and *Log* in its menu overrule it, and are saved with the layout; the button then reads just `Linear` or `Log`. *Auto*, or choosing something else for the axis, goes back to automatic. Time, an index and a stacked axis are always linear.

Measured values are linear until you choose otherwise: *Log* in the menu at the end of **Readout** for a line or a multi-line plot (not a waterfall, whose lines are a fixed step apart, so it has no button there), *Log* in the menu of **Colours** for a heatmap (not together with *centre on 0*: the one chosen last stays). The colour bar is labelled with the values themselves, and hovering shows the measured value. A log scale cannot show zero or negative values: they are left blank, and a chip next to the plot's title counts them (`12 ≤ 0 hidden`; on a heatmap's log axis, rows or columns). To see the size of a signed value on a log scale, record its absolute value as a [virtual readout](#virtual-readouts).

**There and back (`reverse=True`).** A heatmap of a sweep that returns the way it went shows both directions side by side: the forward half, then the backward half mirrored, meeting at a line where the sweep turns. Both have the controller's real values on their axis and the same colours, so a hysteresis loop reads like one continuous picture, and during a run it fills in the order it is measured. Hovering names the direction. Zooming in one half zooms the other to the same values (the line in the middle is then where the two halves meet, not the turning point); a double-click resets both. **Direction**, under the axis in the form, shows only *Forward* or only *Backward* instead (the plot is then called *Hall map, backward*), for example in two plots next to each other. *Difference* is forward − backward at each value, so what doesn't depend on the direction disappears and the hysteresis stays: the colours are centred on 0, always linear, and named `Δ hall (mV)`; it fills in while the sweep comes back. (On a theme whose own colour scale runs one way it uses Orchid's green–cream–gold instead, which shows the sign; **Colours** picks another.) The choice is saved with the layout and has no effect on a run whose sweep doesn't come back. This works for an outer sweep on y as well, and for values you write there and back by hand. *Index* and stacked axes still show the points in the order they were measured.

A **line** against such a sweep draws the way there in the usual colour and the way back in blue, with a legend under the title; **Direction** offers the same four choices. A kept run overlaid on it is drawn the same way (a loop in one colour, only one direction, or its difference), and is left out if its own sweep doesn't come back as the plot needs. A multi-line plot, whose colours already say which line is which, draws each loop in one colour.

**One readout against another (monitors).** In a line plot of a number, **X axis** also lists the other numbers of the monitor, each component on its own: for example `lockin` *Y* against *lockin · X*. There is one point per sample, joined in the order they were measured and coloured by time (the legend under the title says from when to when), with the newest in the live colour. **Show** limits it to the last seconds or minutes. A long monitor is thinned to about 5000 points (chip: `every 3rd sample`). Choosing for **Component** what is on x swaps the two. Traces and images cannot go on x; make the number you need from them a virtual readout.

**Index.** Tick *index* in the menu at the end of X or Y to draw that axis against the point number instead of its coordinate values (titles say `freq index`, `Vgt index`). Use it when the values are missing, change from run to run, or are stored as a component of the data rather than as an axis (an old `["f", "mag", "phase"]` image, where the frequency is itself a component: plot `mag` against the index, or `f` as its own component). The button then reads `Index` and the scales are greyed out until you untick it. Time has no index option.

Plot type, component, axes, index choices, scales, pins, window, colours and the waterfall are saved with the layout. A derived value (the minimum of a trace, a ratio of two components) is still a [virtual readout](#virtual-readouts):

```python
bench.add_virtual_readout("S21_min", sources=["S21"], transform=lambda d: float(d["S21"][0].min()), unit="dB")
```

List the image too (`readouts=["S21", "S21_min"]`): a virtual readout's sources must be recorded. The `images`, `vna_scan`, `camera` and `layers` scenarios of the examples show all of this.

**Sliders and "Latest".** Every dimension a plot does not show gets a slider under the plot's title, one line each, with the value it selects next to it. A sweep axis (and a monitor's time) also gets a **Latest** checkbox (its tooltip says *Follow the latest row*, or *sample*): ticked, the slider moves with the newest row and the plot follows it; dragging the slider unticks it and pins the plot to that row; ticking it again jumps back to the newest row. A sweep axis's slider reaches only as far as the rows measured so far. A readout's own dimension (`freq`) cannot follow: its slider starts at the first point. While the run goes, a line marks its newest point with a dot in the theme's live colour. The title's tooltip says where all the slices are at once, for example `B = 0.5 T · Vsd = 2 mV (latest) · freq = 6e+09 Hz`. A plot never spills out of its card: in a small layout slot the slider bar scrolls first, then the plot gets smaller.

**Layouts are remembered per procedure name.** Every change is saved in `~/.orchid/viewer/` (or `$ORCHID_HOME/viewer/`), so the next run with the same name opens your plots. Plots that do not fit the new run (a readout or axis that is gone, a sweep plot for a monitor) are left out with a note at the top of the Plots card (a layout that could not be saved is reported there too); if none fit, the defaults are used. No message is ever inserted above the plots, so the page never shifts under you: run state is in the header, connection details behind the status, notes about plots in the Plots card, and one-off messages at the bottom. Hidden readouts in the rail are saved the same way.

#### Monitor runs: the Events card

During a monitor run, every controller change you make (`bench["Vgt"] = 0.5`, from a hook or from the next notebook cell) is an **event**. The viewer shows them in two places:

* a **strip above every line against time**: one marker per event (a diamond for a setpoint, ▲ for ON, ▽ for OFF, a square for an [action](#actions)), one colour per controller or action; hover for the value and time, and for what an action set;
* the **Events card** in the sidebar: the log, newest first, with a filter *All / Setpoints / Toggles*.

| Gesture | Effect |
|---------|--------|
| click a marker or a log row | select or deselect that event |
| Shift + click a log row | select everything between the last clicked event and this one (in the filtered order) |
| Esc, *Clear · Esc*, or a click on empty plot area | clear the selection |
| hover a marker or a row | highlights the other one and shows the tooltip |

Selected events get a **guide line** through every line against time and a **label chip** above the first of them (up to three rows; more are counted as "+N more selected"). With two or more selected, a **compare panel** lists the reading at each event in time order and the change from the one before (the reading the first line against time shows, its component or slice included; without such a plot, the first scalar readout). *Settled* (the default) takes the median of the second half of the stretch after the event (up to the next event, at most 5 s), which is the value the event led to; *At event* takes the sample nearest the event, which is mostly the value just before the response. The selection lives in your browser tab and is not shared. While the pointer is on the log, new events do not move the rows under it.

#### Options, ports and the token

```bash
orchid-viewer --port 8055 --theme console --no-browser
orchid-viewer --endpoint ws://127.0.0.1:9000 --token <token>
```

| Option | Default | Meaning |
|--------|---------|---------|
| `--port` | `8054` | port of the viewer's own web page |
| `--endpoint` | `ws://127.0.0.1:$ORCHID_PORT` (8765) | where the bench is serving |
| `--token` | read from `~/.orchid/token` | the endpoint's token |
| `--theme` | `orchid` | `orchid`, `orchid-dark`, `t1000`, `vitsoe`, `modern` or `console` |
| `--keep-runs` | `5` | how many earlier runs you can keep in memory ([Earlier runs](#earlier-runs)); `0` turns earlier runs off |
| `--no-browser` | off | do not open the page |

On the bench side, `bench.serve(port=None, **options)` listens on **127.0.0.1 only**, on port 8765 unless you pass `port=` or set `ORCHID_PORT`. The first time it runs it creates a random token in `~/.orchid/token` (readable by you only); every viewer must present it, and pages from a web browser's other tabs are refused. Set `ORCHID_HOME` to keep these files somewhere else. Only one `bench.serve()` can hold a port; a second one fails with a message telling you so.

#### Examples to try

`examples/live_viewer_scenarios.py` runs simulated experiments built to exercise the viewer: 1D, 2D (snake), 3D with sliders, log-spaced axes (`logscan`), parametric axes, traces, images with components, camera frames, a lock-in's components, a lock-in's Y against X in a monitor (`loop`), monitors with traces and events, a slow run to try Stop, a failing run, and a stress test. In one terminal:

```bash
python examples/live_viewer_scenarios.py list
python examples/live_viewer_scenarios.py events        # or: cube, heatmap, long, playlist, ...
```

and `orchid-viewer` in another. Options: `--repeat`, `--speed 0.2`, `--quick`, `--stop-after 5`, `--wait 10`.

`examples/monitor_with_actions.py` is a monitor to play with: it opens the control panel with [toggles, choices](#toggles-and-choices) and [actions](#actions), and the simulated signal reacts to each of them. Run it, start `orchid-viewer` and click; `--demo` makes the changes by itself.

#### Limits and troubleshooting

* **Same machine only.** The endpoint listens on localhost. There is no remote viewer yet.
* **One bench, one endpoint, one run at a time** in the viewer.
* **Windows:** the exclusive port binding, the firewall prompt on the first `serve()`, and the permissions of the token file have not been verified there yet. macOS and Linux are tested.
* **The old plotters are gone.** `v0.4.0` is the last version with `DashPlotter` (also called `LivePlotter`), `PlotSpec`, `PostResult` and `DashPlotter.browse()`; see [below](#coming-from-the-old-plotters).

| What you see | Why, and what to do |
|--------------|--------------------|
| *Not connected. No endpoint found* | `bench.serve()` has not been called in the process that runs the experiment, or it is on another port. Print what it returned: `print(bench.serve().url)` and pass that to `--endpoint`. |
| *The server refused the connection: wrong token* | The viewer read a different `~/.orchid/token` (another user, or another `ORCHID_HOME`). Give it the right one with `--token`. The viewer does not retry. |
| `port 8765 is already in use` when serving | Another bench is serving on this machine, or an old session still is. Call `stop_serving()` there, or use `bench.serve(port=...)`. |
| `orchid-viewer: command not found`, or it stops with *No module named 'orchid.viewer'* | `pip install -e . --no-deps`, or use `python -m orchid.live.viewer`. The viewer's code moved to `orchid.live` after `v0.5.0`, and a command installed before that still looks in the old place. |
| The plots of an old run are still there | By design: the last run stays until the next one starts. |
| A plot asks to *choose one* of the components | The readout has a `"component"` dimension; pick one in **Edit** → *Component*. |
| A heatmap title says `freq binned ×3` | The heatmap had more than 250 000 cells, so neighbouring points of that axis are averaged; plot fewer points (a smaller stack, or one block) to see every point. |
| A plot's chip says `12 ≤ 0 hidden` | A log scale cannot show zero or negative values; choose *Linear* in **Edit**, or plot the absolute value (a virtual readout). |
| The x axis of a trace jumps from run to run | Its values change between runs; tick *index* next to the axis in **Edit**. |
| Plots saved before the line/heatmap form | Translated when the layout is loaded (a "current trace" becomes a line against the trace's axis, a "trace map" a heatmap, and so on) and saved in the new form at the next change. |
| A saved plot is missing, with a note | Its readout or axis is not in this run, so it was left out; add it again or *Reset layout*. |
| Stop seems to do nothing | The experiment stops after the current point (or monitor sample). A long single readout delays it. |
| The page misbehaves after upgrading orchid | Reload the browser tab; an open page keeps the old callbacks. |

#### Coming from the old plotters

| Before | Now |
|--------|-----|
| `runner.run(proc, plotter=plotter, save_plot=False)` | `bench.serve()` once, then `runner.run(proc)`; both arguments are gone, so delete them (also `plotter=None`) |
| `PlotSpec(x="Vgt", y="signal")` | A *Line* plot in the viewer; plots are kept per procedure name |
| `PlotSpec(x=..., y=..., z=...)`, `y_col=`, `z_col=` | A *Heatmap*, and *Component* in the plot form |
| `DashPlotter.browse(folder)`, `DashPlotter.load(run)` | `orchid-databrowser folder` ([Data Browser](#data-browser-orchid-databrowser)); it draws from the saved data, so it opens old runs too |
| `PostResult`, `update_func=` | No replacement: plot analysis results in the notebook, and compute derived values with a [virtual readout](#virtual-readouts) |
| `host="0.0.0.0"` on a plotter | No replacement: the viewer runs on the computer that runs the experiment |

Runs saved before keep their `figure.json.gz` and `plotter_config.yaml`; new runs don't write them. A saved figure still opens with plotly alone:

```python
import gzip, json
import plotly.graph_objects as go

figure = json.loads(gzip.open("data/0006/figure.json.gz").read())
go.Figure(figure, skip_invalid=True).show()
```

---

## Cookbook

### 1D Sweep

```python
proc = Procedure(
    name="iv_curve",
    bench=bench,
    sweeps=[Sweep("Vbias", np.linspace(-1, 1, 201))],
    readouts=["current"],
    settle_time=0.01,
)
data_dir = ExperimentRunner().run(proc)
```

### 2D Sweep

```python
proc = Procedure(
    name="gate_frequency_map",
    bench=bench,
    sweeps=[
        Sweep("Vgt", np.linspace(0, 5, 50)),    # outer (slow)
        Sweep("fac", np.linspace(1e3, 1e6, 200)),  # inner (fast)
    ],
    readouts=["lockin_X", "lockin_Y"],
    settle_time=0.005,
)
data_dir = ExperimentRunner().run(proc)
# Data shape: lockin_X -> (50, 200)
```

### 2D Sweep with Snake Scan

Snake scan reverses the inner sweep direction on alternating outer iterations, reducing backlash and improving speed:

```python
proc = Procedure(
    name="gate_map_snake",
    bench=bench,
    sweeps=[
        Sweep("Vgt", np.linspace(0, 5, 50)),
        Sweep("fac", np.linspace(1e3, 1e6, 200)),
    ],
    readouts=["lockin_X"],
    snake=True,   # <-- enables snake scan
)
```

```
Outer index 0: fac sweeps  0 → 199   (forward)
Outer index 1: fac sweeps  199 → 0   (backward)
Outer index 2: fac sweeps  0 → 199   (forward)
...
```

The vault is always aligned with the coordinate arrays: `vault["lockin_X"][i, j]` was measured at `Vgt[i]`, `fac[j]`, whichever way the row was swept. The live plot is aligned the same way. Hooks still receive the loop counters, i.e. the order in which points are visited, so on a backward row the `index` a hook sees and the stored position differ.

A sweep with `reverse=True` (or any sweep that comes back the way it went) is not turned around: it already ends where the next row starts, so every row goes there first and then back, and the first half of the stored row is always the way there.

Runs saved by older versions store snake scans differently; `vault_layout` in `procedure.yaml` says how, and `orchid.vault.open_run()` handles all of them, so analysis code only needs this when it reads `vault.zarr` directly:

| `vault_layout` | Odd rows of a snake scan |
|----------------|--------------------------|
| missing        | In visiting order, so reversed |
| `2`            | At their coordinates, but in a sweep with `reverse=True` the way there and the way back are swapped |
| `3` (now)      | At their coordinates, the way there first |

The vault itself also records the visiting order (`"scan": "snake"` or `"raster"` in its zarro manifest), so `zarro.open_vault(path).scan` and `.scan_order()` give it without orchid. A snake scan whose inner sweeps all come back by themselves is `"raster"`. In a 3D snake scan with one inner sweep that comes back and one that doesn't, `.scan_order()` is wrong for the one that does; `open_run()` knows better.

### Hysteresis (Forward + Backward)

Use `reverse=True` on a `Sweep` to automatically append the reversed values:

```python
proc = Procedure(
    name="hysteresis",
    bench=bench,
    sweeps=[
        Sweep("Vgt", np.linspace(0, 1, 100), reverse=True),
        # values become: [0, 0.01, ..., 1.0, 1.0, 0.99, ..., 0]
        # total length: 200
    ],
    readouts=["lockin_X"],
)
```

### Time-Series Monitoring

Monitor instruments in real time without sweeping:

```python
monitor = MonitorProcedure(
    name="stability_check",
    bench=bench,
    readouts=["lockin_X", "temperature"],
    interval=1.0,       # 1 second between reads
    duration=3600.0,    # 1 hour
    tags=["stability"],
)
data_dir = ExperimentRunner().run_monitor(monitor)
```

With a stop condition:

```python
monitor = MonitorProcedure(
    name="cooldown_watch",
    bench=bench,
    readouts=["temperature"],
    interval=5.0,
    duration=None,  # run indefinitely
    stop_condition=lambda data: data["temperature"] < 0.01,
)
```

Stop manually with `Ctrl+C` — data is always saved.

#### Controlling disk flush frequency

Samples are buffered in memory and written to disk in batches. The `chunk_size` parameter
controls how many samples accumulate before a flush:

```python
# Default: flush every 256 samples
monitor = MonitorProcedure(..., interval=1.0)

# Flush every 10 samples — safer on crash, more I/O
monitor = MonitorProcedure(..., interval=0.1, chunk_size=10)

# Flush every 1000 samples — less I/O, good for fast logging
monitor = MonitorProcedure(..., interval=0.01, chunk_size=1000)

# Flush after every sample — maximum safety
monitor = MonitorProcedure(..., chunk_size=1)
```

Up to `chunk_size - 1` samples may be in memory at any time. On a clean exit or `Ctrl+C`,
the remaining buffer is always flushed before the file is closed, so no data is lost under
normal conditions. Only an abrupt process kill (power loss, `SIGKILL`) could lose buffered
samples.

### Controller Limits

Attach soft or hard bounds to any controller. When `set()` or `aset()` is called with a value outside the range, the value is clamped and the violation is handled according to the `limit_policy` (with `RAISE`, a `ValueError` is raised instead and nothing is set).

```python
from orchid import LimitPolicy

# Soft limit — warn once, then log silently (default)
bench.add_controller("Vgt", instrument="yoko", attr="voltage", unit="V",
                     limits=(-3.0, 3.0))

# Hard safety limit — stop the experiment immediately
bench.add_controller("heater", instrument="tc", attr="power", unit="W",
                     limits=(0.0, 0.1), limit_policy=LimitPolicy.RAISE)

# Silent log — inspect after the run
bench.add_controller("Vbg", instrument="yoko", attr="voltage", unit="V",
                     limits=(-5.0, 5.0), limit_policy=LimitPolicy.LOG)
```

The runner resets all limit logs at the start of each run and saves `limit_log.yaml` when violations occurred:

```python
data_dir = runner.run(proc)

# Read violations after the run:
from orchid import read_limit_log

entries = read_limit_log(data_dir)
for e in entries:
    print(f"{e['controller']}[{e['index']}]: {e['requested']} → {e['clamped']}")
# Vgt[[42]]: 3.2 → 3.0
# Vgt[[43]]: 3.5 → 3.0
```

Inspect live (without a file):

```python
bench.controllers["Vgt"].limit_log
# [LimitEntry(index=(42,), requested=3.2, clamped=3.0),
#  LimitEntry(index=(43,), requested=3.5, clamped=3.0)]

len(bench.controllers["Vgt"].limit_log)  # how many points were clamped
```

`limit_log.yaml` is only written when at least one violation occurred. Returns `[]` if the file does not exist.

---

### Virtual Controllers

Virtual controllers map one logical gate voltage to one or more physical controllers via a binding function. There is no hardware readback: `bench["VP1"]` returns the last value set (`nan`, with a warning, before the first set; pass `initial=` to seed it). Physical controllers still enforce their own limits when they receive the dispatched value.

#### Linear binding — cross-capacitance correction

Pass a `dict` mapping each target controller name to a scale factor. `set(v)` calls `target.set(factor * v)` for every entry. This is the standard virtual gate used in quantum dot tuning to compensate cross-capacitance between gates:

```python
bench.add_controller("P1", instrument="qdac", attr="ch01.dc_constant_V", unit="V")
bench.add_controller("B1", instrument="qdac", attr="ch02.dc_constant_V", unit="V")
bench.add_controller("B2", instrument="qdac", attr="ch03.dc_constant_V", unit="V")

# VP1 moves P1 by 1.0× and compensates B1 by -0.3×
bench.add_virtual_controller("VP1", binding={"P1": 1.0, "B1": -0.3})

bench["VP1"] = 1.0
# → P1.set(1.0),  B1.set(-0.3)
```

Add limits on the virtual value itself (checked before dispatch):

```python
bench.add_virtual_controller("VP1",
    binding={"P1": 1.0, "B1": -0.3},
    limits=(-1.0, 0.5),
    unit="V",
)
```

Virtual controllers can be used directly in `Sweep` and `MultiSweep` — the binding dispatches at every sweep point:

```python
proc = Procedure(
    sweeps=[Sweep("VP1", np.linspace(-0.8, 0.0, 51))],
    ...
)
```

Virtual-to-virtual chaining is supported — a virtual controller can target another virtual controller. Cycles are detected at registration time and raise `ValueError`.

#### Callable binding — non-linear mapping

Pass a function `f(v) -> dict[str, float]` for arbitrary mappings:

```python
bench.add_virtual_controller(
    "VB",
    binding=lambda v: {"B1": v, "B2": v + 0.05 * v**2},
)

bench["VB"] = 2.0
# → B1.set(2.0),  B2.set(2.2)
```

#### Fan-out at equal weight

`add_controller_binding` is a convenience wrapper for the common case where all bound controllers receive the same value (weight = 1.0):

```python
bench.add_controller_binding("reservoir", ["stp", "stm"])
bench["reservoir"] = -0.25   # → stp.set(-0.25), stm.set(-0.25)
```

#### Serialization

| Binding type  | `bench.save()` | `Bench.load()` |
|---------------|----------------|----------------|
| Linear (`dict`) | ✅ fully serialized | ✅ auto-restored |
| Callable (`fn`) | ⚠️ source recorded as text | ❌ becomes stub |

Linear virtual controllers in the saved YAML look like:

```yaml
controllers:
  VP1:
    virtual: true
    binding:
      P1: 1.0
      B1: -0.3
    unit: V
    limits:
    - -1.0
    - 0.5
    limit_policy: warn
    last_value: 0.2      # only once it has been set
```

`Bench.load()` always loads physical controllers before virtual ones, so binding order in the YAML file does not matter even for chained virtuals.

---

### Gate Arrays

A **gate array** bundles a group of bench controllers (e.g. all the gate voltages on a multi-channel DAC) into a single object that supports simultaneous set, linear ramps, named presets, and sweep integration. The underlying controllers remain individually accessible on the bench — the array is a coordination layer on top.

```python
from orchid import GateArray   # or just use bench.add_gate_array()

gates = bench.add_gate_array("gates", ["P1", "B1", "B2", "ST", "ACC"])
```

#### Basic get / set

```python
# Read all channels
state = gates.get()   # {"P1": -0.4, "B1": -0.2, ...}

# Read a subset
gates.get(["P1", "B1"])

# Set channels (partial dict — unspecified channels unchanged)
gates.set({"P1": -0.5, "B1": -0.3})
```

`set()` fires bench events normally and respects controller limits.

#### Ramp

```python
# Linear interleaved ramp — all channels step simultaneously
gates.ramp({"P1": -0.5, "B1": -0.3}, steps=200, dt=0.005)
```

Bench events are suppressed during the ramp (no flood of intermediate entries in the monitor log). One summary event per channel is emitted when the ramp completes.

```python
# Async version for Jupyter notebooks
await gates.aramp({"P1": -0.5}, steps=100, dt=0.01)

# Suppress the summary event too (e.g. in automated scripts)
gates.ramp({"P1": -0.5}, log_events=False)
```

If the ramp is interrupted (`Ctrl+C`), channels stay at their last completed step.

**Ramp speed.** Without `steps` and `dt`, a ramp takes 100 steps of 10 ms however far the channels move. Give the array a speed to have it depend on the distance:

```python
gates = bench.add_gate_array("gates", ["P1", "B1", "B2", "ST", "ACC"], ramp=0.1)   # 0.1 V per second
gates.ramp_speed = 0.05                                                           # change it later; None for no speed
```

- The channel that moves furthest goes at this speed. The others start and arrive with it.
- Every ramp of the array uses it unless you pass `steps` or `dt`, and `apply_preset` ramps instead of jumping. `gates.set(...)`, `bench["P1"] = ...` and sweeps are not affected.
- The channels move in steps of 50 ms. If setting them all takes longer than that, the ramp is slower than the speed, never faster.
- The speed is in the channels' own unit, so put only channels with the same unit in an array with a speed.
- If the present value of a channel is not known (a virtual controller that was never set), the ramp raises an error and nothing moves.

#### Named presets

```python
# Store current state as "pinchoff"
gates.add_preset("pinchoff")

# Store a partial preset (only two channels)
gates.add_preset("wide_open", {"P1": 0.0, "B1": 0.0})

# Inherit from an existing preset and override one channel
gates.add_preset("near_pinchoff", base="pinchoff", P1=-0.35)

# List / inspect
gates.list_presets()             # ["pinchoff", "wide_open", "near_pinchoff"]
gates.get_preset("near_pinchoff")   # returns dict without applying

# Apply (jump or ramp)
gates.apply_preset("pinchoff")              # ramps if the array has a ramp speed, else jumps
gates.apply_preset("pinchoff", ramp=False)  # always jumps
gates.apply_preset("pinchoff", ramp=True, steps=150)
gates.ramp_to_preset("near_pinchoff", steps=100, dt=0.01)

# Clean up
gates.delete_preset("wide_open")
```

Presets are **partial by design** — a preset that specifies only `P1` will only touch `P1` when applied; all other channels are left unchanged.

**Presets and actions.** A preset holds values, an [action](#actions) does steps in order. Let the action use presets by name: when you tune the gates and save the preset again, the action uses the new values.

```python
# doc-test
dots = bench.add_gate_array("dots", ["Vgt", "Vbg"], ramp=5.0)
dots.add_preset("measure", {"Vgt": 0.0, "Vbg": 0.35})
dots.add_preset("loading", {"Vgt": 0.2, "Vbg": 0.5})

dots.apply_preset("loading")     # go there, then tune and watch the signal
bench["Vbg"] = 0.55
dots.add_preset("loading")       # it worked: save all gates of the array as they are now

@bench.action("load and return")
def load_and_return():
    dots.apply_preset("loading")
    # fire the pulse here, e.g. awg.trigger()
    dots.apply_preset("measure")

bench.do("load and return")
```

Saving under a name that exists replaces its values. Use another name to keep both.

#### Sweep integration

```python
# Build a MultiSweep from current values to targets (reads bench live)
ms = gates.to_multisweep({"P1": -0.5, "B1": -0.3}, n_pts=50)

proc = Procedure(
    name="gate_ramp_scan",
    bench=bench,
    sweeps=[ms],
    readouts=["lockin_X"],
)
```

An explicit starting point can be passed with `start=`:

```python
ms = gates.to_multisweep(
    targets={"P1": -0.5, "B1": -0.3},
    n_pts=50,
    start=gates.get_preset("pinchoff"),
)
```

#### Summary

```python
gates.summary()
# GateArray 'gates'  (5 channels, 2 presets)
# Channel           Value      Unit  Limits
# --------  -------------  ------  -------------------
# P1             -0.4         V     [-1.0, 0.0]
# B1             -0.2         V     [-2.0, 0.5]
# ...
```

#### Persisting presets

`bench.save()` writes the presets and the ramp speed to `bench.yaml`, and `Bench.load()` brings them back. They are not saved by themselves: call `bench.save()` again after you changed one. To keep the presets of one array in a file of their own, or to take them to another bench:

```python
gates.save("gates_presets.yaml")   # write to file
gates.load("gates_presets.yaml")   # merge into existing presets
```

#### Bench registration and save/load

`bench.add_gate_array()` registers the array; `bench.gate_arrays` gives access to all registered arrays. The channels, the presets and the ramp speed are saved in `bench.yaml` and restored on `Bench.load()`:

```python
bench.save("bench.yaml")
bench = Bench.load("bench.yaml")
gates = bench.gate_arrays["gates"]  # with its presets
```

If some of its controllers have to be added again by hand (those with a `get_func` or `set_func`), add them and then the array, `bench.add_gate_array("gates", [...], ramp=0.1)`: it gets its presets back. Adding an array a second time, for example by running a notebook cell again, keeps its presets too.

---

### Controller Event Logging

While a background monitor is running, every `bench["param"] = value` call is automatically recorded as a timestamped event. Events are saved to `events.yaml` alongside the data when the monitor finishes.

```python
runner.run_monitor(monitor, background=True)

# These are recorded automatically:
bench["Vgt"] = 0.5    # t=12.3s
bench["Vgt"] = 1.0    # t=45.7s
bench["fac"] = 3000   # t=60.1s

data_dir = runner.stop_monitor()
```

**Reading events back:**

```python
from orchid import read_events

events = read_events(data_dir)
for e in events:
    print(f"t={e['elapsed']:.1f}s  {e['param']} → {e['value']}")
# t=12.3s  Vgt → 0.5
# t=45.7s  Vgt → 1.0
# t=60.1s  fac → 3000
```

Each event dict contains:

| Key       | Description                          |
|-----------|--------------------------------------|
| `time`    | Unix timestamp (float)               |
| `elapsed` | Seconds from monitor start (float)   |
| `param`   | Parameter name (str)                 |
| `value`   | Value that was set                   |

In the live viewer each change is a marker above the plots against time and a row in the **Events** card; see [Monitor runs: the Events card](#monitor-runs-the-events-card).

An [action](#actions) that runs meanwhile is one event with more fields (`kind: action`, and `set` with what it changed). A sweep has an `events.yaml` too if an action ran in it; it holds actions only.

If no events occurred during the run, no `events.yaml` is written.

---

### Background Monitoring

Run monitoring in the background so you can change parameters from other cells:

```python
runner = ExperimentRunner()

# Cell 1: start
runner.run_monitor(monitor, background=True)
```

```python
# Cell 2: change parameters while monitoring
bench["Vgt"] = 0.5
```

```python
# Cell 3: change again
bench["Vgt"] = 1.0
```

```python
# Cell 4: stop and save
data_dir = runner.stop_monitor()
```

### Custom Hooks

Hooks let you inject custom logic at specific points in the experiment:

```python
def ramp_field():
    """Ramp magnet before experiment starts."""
    magnet.set_field(1.0)
    time.sleep(10)

def log_point(index):
    """Print every 100th point."""
    if sum(index) % 100 == 0:
        print(f"Point {index}: Vgt={bench['Vgt']:.3f}")

proc = Procedure(
    name="with_hooks",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(0, 1, 500))],
    readouts=["lockin_X"],
    before_experiment=ramp_field,
    after_point=log_point,
)
```

Available hooks:

| Hook                | When called                  | Signature                    |
|---------------------|------------------------------|------------------------------|
| `before_experiment` | Once, before first point     | `() -> None`                 |
| `after_experiment`  | Once, after last point       | `() -> None`                 |
| `before_sweep`      | Before each sweep axis starts| `(axis_index) -> None`       |
| `after_sweep`       | After each sweep axis ends   | `(axis_index) -> None`       |
| `before_point`      | Before each measurement      | `(index_tuple) -> None`      |
| `after_point`       | After each measurement       | `(index_tuple) -> None`      |

All hooks support both sync and async callables.

#### Stepping a value that only a hook uses

To load electrons before every row with a different voltage each time, step a *parameter*: a controller that only stores a number. Setting it moves nothing; the hook reads it and does the work.

```python
# doc-test
params = {"V_load": 0.0}
bench.add_controller("V_load", unit="V",
                     get_func=lambda: params["V_load"],
                     set_func=lambda v: params.update(V_load=v))

def fire_pulse():
    """Your own trigger, e.g. awg.trigger()."""

def load_electrons(axis):
    if axis == 1:                        # the inner sweep: once before each row
        bench["Vbg"] = bench["V_load"]   # this row's loading voltage
        fire_pulse()
        bench["Vbg"] = 0.35              # back to the value to measure at

loading = Procedure(
    name="loading",
    bench=bench,
    sweeps=[Sweep("V_load", np.linspace(0.2, 0.8, 7)),
            Sweep("Vgt", np.linspace(-0.5, 0.5, 11))],
    readouts=["signal"],
    before_sweep=load_electrons,
)
data_dir = ExperimentRunner().run(loading)
```

The data and the plots have a `V_load` axis. Use `before_sweep` for this: the row's `V_load` is already set when it runs, while `after_sweep` still sees the value of the row that just ended.

To do something different in each row, step a number the same way and let the hook choose, for example `recipes[int(bench["recipe"])]()` with `recipes = [load_short, load_long, load_twice]` and `Sweep("recipe", [0, 1, 2])`.

**A `before_sweep` hook may move a controller that is swept further out.** Orchid sets it back to the sweep's value when the hook ends, so the row is measured where the data says. It notices changes made with `bench["Vbg"] = ...` or a gate array, not commands sent straight to the instrument: put those back in the hook. The other hooks are left alone: what `before_point` or `after_point` sets stays until the sweep next sets that controller.

### Actions

An action is a named command that has no value to read back: fire a pulse, load electrons, bring some gates to zero. Define it once on the bench, then run it by name from a notebook, from a hook or with a button on the [control panel](#actions-on-the-panel):

```python
# doc-test
@bench.action("load electrons")
def load():
    bench["Vbg"] = bench["V_load"]
    fire_pulse()
    bench["Vbg"] = 0.35

bench.do("load electrons")               # load() does the same

def load_before_rows(axis):
    if axis == 1:                        # the inner sweep: once before each row
        bench.do("load electrons")

loading.before_sweep = load_before_rows
data_dir = ExperimentRunner().run(loading)
```

For a function you already have, use `bench.add_action("fire", awg.trigger)`. The names are in `bench.actions`, and `bench.remove_action(name)` removes one.

- The function takes no arguments. Keep a value that changes in a controller, like `V_load` above; then it can also be swept.
- It can be `async`. `bench.do` waits for it; in async code, `await bench.ado(name)` waits without blocking.
- An action may call another one. It can't start a run; use it in the hooks of a run instead.
- An action and a controller can't have the same name. Defining a name again replaces the action.
- If it fails, the error is raised where it was called. In a hook that stops the sweep, and the data so far is kept. Values the action had already set stay as they are.
- `bench.do` in a notebook runs at once, also while a run is going, like `bench["Vgt"] = 1`.

#### What a run writes down

Each time an action runs during a sweep, a monitor or `record()`, one entry goes into `events.yaml` of that run:

```yaml
- kind: action
  param: load electrons
  value: done            # or: failed
  time: 1798412531.2
  elapsed: 14.6          # seconds since the run started
  duration: 0.8
  point: [3, 0]          # sweeps only: the point being measured, or the next one
  set:
  - [Vbg, 0.5]
  - [Vbg, 0.35]
```

- `set` lists every value the action set through the bench, in order and after limits. A gate array ramp is listed as its final values only; a loop of your own is listed step by step.
- A failed action also has `error`, and `set` then ends where it failed. An action that called others has `calls` with their names; there is one entry, for the outer one.
- `point` is a position in the saved data, also on the reversed rows of a snake scan. It is left out in `before_experiment` and `after_experiment`.
- In a monitor `elapsed` counts from the first sample, so it is negative for an action in `before_experiment`.
- In a monitor this entry takes the place of the single changes the action made. What someone else changes meanwhile, on the panel or in another thread, stays an event of its own.
- The code of all the bench's actions is in `procedure.yaml`, under `actions`.

**What is not written down.** A command sent straight to an instrument, such as `awg.trigger()`, is not in `set`; you only see it in the saved code. In a sweep, values that a hook sets outside an action are not logged either: put them in an action if you want them in the file.

### Mixed Readouts (Scalar + Trace)

Record different data types in a single experiment:

```python
bench.add_readout("lockin_X", kind="scalar", get_func=lockin.read_x, unit="V")
bench.add_readout("S21", kind="trace", shape=(1601,), get_func=vna.get_trace, unit="dB")
bench.add_readout("frame", kind="image", shape=(480, 640), get_func=camera.snap, unit="counts")

proc = Procedure(
    name="mixed",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(0, 1, 50))],
    readouts=["lockin_X", "S21", "frame"],
)
# Resulting shapes in vault:
#   lockin_X -> (50,)
#   S21      -> (50, 1601)
#   frame    -> (50, 480, 640)
```

### Async Usage

For use inside Jupyter notebooks or async applications:

```python
runner = ExperimentRunner()

# In a notebook cell:
data_dir = await runner.arun(proc)

# Or for monitoring:
data_dir = await runner.arun_monitor(monitor)
```

Async instrument drivers are supported natively — if your get/set functions are `async def`, orchid will `await` them directly instead of wrapping in a thread.

### Inspecting a Procedure

#### Before running — print summary manually

```python
proc.summary()
```

```
Experiment     gate_sweep
Tags           cooldown_3
──────────────────────────────────────────────────────────────────
Sweeps 2D      5,000 pts
[0] Vbias      -1 → 1         100 pts                            V
[1] Vgt        -3 → 3         50 pts                             V
──────────────────────────────────────────────────────────────────
Readouts
lockin_X       scalar                                            V
lockin_Y       scalar                                            V
──────────────────────────────────────────────────────────────────
Settings
write_mode     sweepwise
settle_time    10 ms
error_policy   stop_and_save
est. duration  ~50 s
──────────────────────────────────────────────────────────────────
Hooks
after_point    auto_phase     "Re-phases lockin every 10 rows."
```

Call `proc.summary()` at any time to print the table. Pass `print_summary=True` to `runner.run()` to print it automatically before each run.

#### After running — read from data directory

```python
from orchid import read_procedure

# Prints summary and returns dict
d = read_procedure("./data/0042")

# Access specific fields
print(d["total_points"])                # 5000
print(d["settings"]["settle_time"])     # 0.01
print(d["sweeps"][0]["min"])            # -1.0
print(d["hooks"]["after_point"]["doc"]) # "Re-phases lockin every 10 rows."
```

#### Hook source in procedure.yaml

If a named function (not a lambda) is registered as a hook, its full source is captured:

```yaml
# procedure.yaml (excerpt)
hooks:
  after_point:
    name: auto_phase
    doc: Re-phases lockin every 10 rows.
    source: |
      def auto_phase(index):
          """Re-phases lockin every 10 rows."""
          if index[-1] == 0:
              lockin.auto_phase()
  before_experiment: null
  after_experiment: null
```

Lambdas are noted but not serialised:

```yaml
  before_point:
    name: "<lambda>"
    note: "lambda — source not recorded"
```

Source extraction works for functions defined in `.py` files and in Jupyter notebook cells (IPython keeps cell source in memory). If source is unavailable, the function name and module are recorded as a fallback.

### Saving and Loading Bench Configuration

`bench.save()` / `Bench.load()` persist the entire bench setup as a human-readable YAML file, so you can reconnect to instruments and recreate all controllers and readouts in one line — no copy-pasting setup code between notebooks.

#### What is and isn't serialized

| Thing | Serialized | On load |
|---|---|---|
| Instrument class + connection args | ✅ | Auto-connected via `importlib` |
| Controllers (`instrument + attr`) | ✅ | Fully wired |
| Readouts (`instrument + attr`) | ✅ | Fully wired |
| Custom `get_func` / `set_func` | ⚠️ source hint | Collected as stub — re-register manually |
| [Gate arrays](#gate-arrays) with their presets | ✅ | Restored; if a controller is missing, add it and the array again |
| [Actions](#actions) | ⚠️ source hint | Collected as stub — define them again |
| `__main__` instruments | ⚠️ stub | Collected as stub — update YAML `class` field |
| Failed connections | ⚠️ stub | Collected as stub — fix address and reload |

Stubs are collected silently during `load()`. A single summary line tells you how many there are, and `bench.show_stubs()` displays them in a compact table.

#### Full round-trip example

```python
# ── Session 1: first setup ─────────────────────────────────────────
from pymeasure.instruments.keithley import Keithley2400
from qcodes.instrument_drivers.stanford_research import SR830

smu  = Keithley2400("GPIB::24")
lockin = SR830("lockin", "GPIB::8")

bench = Bench(data_root="./data", metadata={"sample": "chip_A1"})

bench.add_instrument("smu",   smu,   args=["GPIB::24"])
bench.add_instrument("lockin", lockin, args=["lockin", "GPIB::8"])

bench.add_controller("Vbias", instrument="smu",   attr="source_voltage", unit="V",  limits=(-1, 1))
bench.add_controller("fac",   instrument="lockin", attr="frequency",      unit="Hz")
bench.add_readout(   "X",     kind="scalar", instrument="lockin", attr="x", unit="V")

bench.save("bench.yaml")   # ← write once
```

```python
# ── Session 2 onwards: one-liner ──────────────────────────────────
bench = Bench.load("bench.yaml")
# Bench loaded ← bench.yaml

bench["Vbias"] = 0.1
bench.snapshot()
```

#### Generated YAML

```yaml
bench:
  data_root: data
  metadata:
    sample: chip_A1
instruments:
  smu:
    class: pymeasure.instruments.keithley.Keithley2400
    args:
    - GPIB::24
    kwargs: {}
    backend: pymeasure
  lockin:
    class: qcodes.instrument_drivers.stanford_research.SR830
    args:
    - lockin
    - GPIB::8
    kwargs: {}
    backend: qcodes
controllers:
  Vbias:
    instrument: smu
    attr: source_voltage
    unit: V
    limits:
    - -1
    - 1
    limit_policy: warn
  fac:
    instrument: lockin
    attr: frequency
    unit: Hz
    limits: null
    limit_policy: warn
readouts:
  X:
    kind: scalar
    shape: null
    unit: V
    trailing_dims: null
    instrument: lockin
    attr: x
```

#### Stubs — entries that need manual re-registration

`load()` is quiet: it collects everything it cannot auto-wire as a *stub* and prints a single summary line:

```
Bench loaded ← bench.yaml  ·  3 stubs — call bench.show_stubs()
```

Call `bench.show_stubs()` to see a compact table. Source strings for custom callables are truncated to the first line by default:

```python
bench.show_stubs()
```

```
Name    Kind        Reason                       Info          Source (hint)
------  ----------  ---------------------------  ------------  ----------------------------------------
smu     instrument  connection failed: No VISA   —             —
fac     controller  custom get_func/set_func     Hz  100…1e6   get: lambda: lockin.driver.frequency…
                                                               set: lambda v: setattr(lockin.driver…
power   readout     custom get_func              scalar  W     get: lambda: smu.current * smu.voltage…
  (pass full_source=True to see complete source)
```

Pass `full_source=True` to unfold multiline source in full:

```python
bench.show_stubs(full_source=True)
```

For programmatic access:

```python
bench.stubs          # dict keyed by name
bench.stubs["fac"]   # {'kind': 'controller', 'get_func_src': '...', ...}
```

#### Re-registering stubs

After reviewing `show_stubs()`, re-add custom callables by hand:

```python
# Re-add a controller with custom get/set (unit and limits from the YAML hint)
bench.add_controller("fac",
    get_func=lambda: lockin.driver.frequency,
    set_func=lambda v: setattr(lockin.driver, "frequency", v),
    unit="Hz", limits=(100, 1e6))

# Re-add a custom readout
bench.add_readout("power", kind="scalar",
    get_func=lambda: smu.current * smu.voltage, unit="W")
```

#### `__main__` instruments

Instruments defined inline in a Jupyter notebook have `class = __main__.MyClass`, which cannot be imported. `bench.save()` records a stub in the YAML:

```yaml
instruments:
  vs:
    class: null
    args: []
    kwargs: {}
    backend: custom
    _note: Class '__main__.VS' is not importable. Set 'class' to the full module path
      before calling Bench.load().
```

Move the class to an importable `.py` module, update the `class` field, and `Bench.load()` will connect it automatically on the next load.

---

### Interactive Control Panel

`ControlPanel` opens a Dash browser window with one vertical strip per controller, grouped by instrument. Writes are queued through a dedicated setter thread so the UI never blocks on slow instrument I/O.

```python
from orchid import ControlPanel

panel = ControlPanel(bench, port=8051)
panel.start()
# prints "Control panel started at http://localhost:8051"; open_browser=True also opens a tab
```

#### Layout

Each controller gets a vertical strip containing (top to bottom):

- **Header** — colour-coded dot, controller name, unit
- **LCD display** — 7-segment readback (DSEG7 font), shown when `readback=True`
- **SP row** — current setpoint with `+`/`−` sign prefix
- **Vertical slider** — for controllers with `limits`; sets on mouse release only
- **Limit warning** — `⚠ NEAR LIMIT` / `⚠ OUT OF LIMIT` when close to or beyond bounds
- **Value field** — type a value and press Enter; values beyond the limits are clamped
- **Step chips** — click to change the active step size (auto-computed from range), for controllers with `limits`
- **Nudge buttons** — `−` / `+` move the controller by the active step, from the value it has now

A [toggle or a choice](#toggles-and-choices) has an OFF / ON switch or a list instead of everything from the slider down. Neither side of the switch is lit while the state is not known.

Strips are grouped by instrument. A separator line divides groups in the rack.

#### Instrument tabs

Tabs appear automatically in the header — one per instrument, plus an `ALL` tab:

```
[ALL] [lockin] [vna] [smu]
```

Clicking a tab shows only the strips for that instrument. `ALL` shows everything. Tab switching is clientside (instant, no server round-trip).

#### Selecting controllers

```python
# Show all controllers registered in bench (default)
panel = ControlPanel(bench)

# Show a specific subset
panel = ControlPanel(bench, controllers=["Vgt", "Vbg", "fac"])
```

#### Values changed elsewhere

The slider, the field and the setpoint follow the controller, whoever sets it: a notebook line, a sweep, another open page, or, with readback on, someone at the instrument itself. `−` and `+` first read the instrument and step from there, not from what the page shows. Two cases go by the value last set through orchid instead: a controller that cannot be read, and one whose reading has not reached the set value yet (a magnet still ramping), so steps add up to the target. If neither is known, a step is refused until you set a value.

#### While a run goes

| Run | The panel |
|-----|-----------|
| Sweep, `record()` | Locked: every change is refused with a message, and the instruments are not read. The values the sweep sets are still shown. It unlocks when the run ends, also after an error or an interrupt. |
| Monitor | Works. The panel and the run take turns: a change waits until the sample being measured is finished, and the next sample waits for the change. Every change is in the run's event log. |

This holds for the panel only. A notebook line such as `bench["Vgt"] = 1` still sets the controller at once, also during a sweep.

#### Actions on the panel

Each [action](#actions) of the bench is a button in a row above the strips. Beside it is how it went: `running`, `done 14:02:11` or `failed 14:02:11`. The line under the header says why it failed, and later the pointer on `failed` does.

- While an action runs, whoever started it, the other controls are locked. There is no Stop button.
- `bench.add_action(name, func, ask_first=True)`, or `@bench.action(name, ask_first=True)`, makes the button ask before it runs the action. `bench.do` never asks.
- During a sweep the buttons are locked too. During a monitor an action waits for the sample being measured, and the next sample waits for the action: one that takes 2 s leaves a gap of 2 s in the data.
- Actions you define in the notebook later appear by themselves. A `read_only` panel has no buttons.

#### Step sizes

Step chips are auto-computed from each controller's range: its decade (the largest power of ten below `hi - lo`), a tenth and a hundredth of it — a range of 0–5 V gives 0.01, 0.1 and 1 V. Override per controller:

```python
panel = ControlPanel(bench, steps={"Vgt": 0.01, "freq": 1e6})
```

#### Readback

By default the panel polls each controller's current value every 2 s and shows it on the LCD. Disable if reads are slow:

```python
panel = ControlPanel(bench, readback=False)
panel = ControlPanel(bench, readback=True, readback_interval=5000)  # 5 s
```

#### Set-only controllers

Controllers without a getter (a `set_func` and no instrument or `get_func`) are detected automatically. Their LCD mirrors the last value you set rather than polling the instrument, and the SP row is replaced by a **NO RDBACK** badge. Virtual controllers (including those from `add_controller_binding`) show a **VIRTUAL** badge and read back their last setpoint. No configuration required.

#### Appearance

The **APPEARANCE** button in the header opens a dropdown with:

- **Theme** — Dark / Light
- **LCD accent** — 6 colour swatches (Blue, Red, Amber, Green, Cyan, Magenta); drives the LCD digits, slider track, active tab highlight, and step chip borders via a single `--accent` CSS variable

Theme and accent choice persist across browser refreshes via `localStorage`.

#### Status LEDs

| LED | Meaning |
|-----|---------|
| **PWR** | Solid green — panel server is running |
| **RUN** | Pulsing green — idle; pulsing amber — setter queue has pending writes |
| **FAULT** | Off — no errors; pulsing red — the last change was not made; the line under the header says why (clears on the next successful change) |

#### Programmatic set

`panel.set()` and `panel.step()` are safe to call from any thread:

```python
panel.set("Vgt", 0.5)
panel.step("Vgt", 0.01)   # 0.01 up from where it is
```

Both raise `orchid.bench_control.ControlRefused` during a sweep and on a `read_only` panel.

#### Stopping

```python
panel.stop()
print(panel.is_running)  # False
```

#### Integration with the live viewer

`panel.set()` and the page's controls write with `bench[name] = val`, so while a monitor runs every change is logged as an event and shows in the live viewer, without any extra wiring:

```python
bench.serve()
runner.run_monitor(monitor, background=True)

panel = ControlPanel(bench)
panel.start()
# Adjust Vgt in the panel → a marker appears in the viewer
```

#### From another computer

The panel listens on this computer only. `host="0.0.0.0"` lets other computers on the network open it at `http://<this computer's address>:8051`:

```python
panel = ControlPanel(bench, host="0.0.0.0")
```

The panel has no password: anyone who can reach that address can change your controllers. Add `read_only=True` to only show values; such a panel refuses every change.

### Live Viewer Recipes

All of these assume `bench.serve()` has been called and `orchid-viewer` is running (see [Step 7](#step-7-following-a-run-in-the-live-viewer)).

#### Watch a monitor and mark what you change

```python
# doc-test
def nudge(sample_index, data):
    if sample_index == 10:
        bench["Vgt"] = 0.5                 # logged as an event, with the controller's unit
    if sample_index == 30:
        bench["Vbg"] = 1.0

mon = MonitorProcedure(name="drift", bench=bench, readouts=["signal"],
                       interval=0.05, duration=2, after_point=nudge)
ExperimentRunner().run_monitor(mon)
```

Each change shows as a marker above the time series and as a row in the **Events** card. Select two or more rows to compare the reading before and after, in *Settled* mode. To change controllers by hand while a monitor runs, start it with `run_monitor(mon, background=True)` and use the next notebook cell; `runner.stop_monitor()` (or the viewer's Stop button) ends it with status `"stopped"`.

#### Look at slices of a 3D scan

```python
proc = Procedure(name="cube", bench=bench, readouts=["signal", "S21"], sweeps=[
    Sweep("B",   np.linspace(0, 1, 5)),
    Sweep("Vsd", np.linspace(-5, 5, 21)),
    Sweep("Vgt", np.linspace(-1, 1, 41)),
])
```

The default heatmap shows the plane of the newest point and follows it. Untick *latest* under a plot to pin an axis and move its slider, or add a heatmap of `S21` with `freq` on x and `B` on y. Next time you run a procedure called `"cube"` your plots are there already.

#### Use another port

```python
bench.serve(port=9000)
```

```bash
orchid-viewer --endpoint ws://127.0.0.1:9000
```

or set `ORCHID_PORT=9000` in both places. Use this when two benches run on the same machine (only one can hold a port).

#### Read the stream yourself

```python
# doc-test
from orchid.live.client import LiveClient

with LiveClient() as client:                       # follows the endpoint on this machine
    client.wait(lambda c: c.connection == "connected")
    ExperimentRunner().run(proc)                   # or a run started anywhere else
    client.wait(lambda c: c.run is not None and c.run.status is not None)
    print(client.run.name, client.run.status, client.run.data("signal").shape)
```

`client.run` is a `LiveRun` that fills in as data arrives: the same arrays the saved vault ends up with (NaN where a point has not been measured yet).

---

## API Reference

### InstrumentAdapter

```python
from orchid import InstrumentAdapter
```

Thin wrapper normalizing pymeasure/qcodes/custom instruments into a uniform interface.

| Constructor        | Description                                     |
|--------------------|-------------------------------------------------|
| `InstrumentAdapter(name, driver, backend="custom")` | Direct construction |
| `.from_pymeasure(name, instrument)` | Wrap a pymeasure instrument   |
| `.from_qcodes(name, instrument)`    | Wrap a qcodes instrument     |
| `.from_custom(name, obj)`           | Wrap any Python object        |
| `.auto(name, instrument)`           | Auto-detect backend from MRO  |

| Attribute         | Type   | Description                                           |
|-------------------|--------|-------------------------------------------------------|
| `name`            | `str`  | Human-readable instrument name                        |
| `driver`          | `Any`  | Raw instrument object                                 |
| `backend`         | `str`  | `"pymeasure"`, `"qcodes"`, or `"custom"`              |
| `connection_info` | `dict` | Serialization metadata: `{"class": "...", "args": [...], "kwargs": {...}}`. Populated by `Bench.add_instrument()` when `args`/`kwargs` are provided; used by `bench.save()`. |

| Method                          | Description                                  |
|---------------------------------|----------------------------------------------|
| `get(attr) -> Any`              | Read attribute value (sync)                  |
| `set(attr, value) -> None`      | Write attribute value (sync)                 |
| `await aget(attr) -> Any`       | Read attribute value (async)                 |
| `await aset(attr, value) -> None` | Write attribute value (async)              |

**Backend behavior:**

| Backend    | `get(attr)`                     | `set(attr, val)`                  |
|------------|---------------------------------|-----------------------------------|
| pymeasure  | `getattr(driver, attr)`         | `setattr(driver, attr, val)`      |
| qcodes     | `driver.attr.get()`             | `driver.attr.set(val)`            |
| custom     | `getattr(driver, attr)`         | `setattr(driver, attr, val)`      |

---

### Controller

```python
from orchid import Controller
```

A named control parameter mapped to an instrument channel.

| Argument       | Type                            | Default             | Description                                      |
|----------------|---------------------------------|---------------------|--------------------------------------------------|
| `name`         | `str`                           | required            | Short label (e.g. `"Vgt"`)                       |
| `instrument`   | `InstrumentAdapter` or `None`   | `None`              | Instrument this controller uses                  |
| `attr`         | `str` or `None`                 | `None`              | Attribute name on instrument                     |
| `get_func`     | `callable` or `None`            | `None`              | Custom getter (overrides adapter)                |
| `set_func`     | `callable` or `None`            | `None`              | Custom setter (overrides adapter)                |
| `unit`         | `str` or `None`                 | `None`              | Physical unit                                    |
| `limits`       | `tuple[float, float]` or `None` | `None`              | `(lo, hi)` inclusive bounds. `None` = unconstrained. |
| `limit_policy` | `LimitPolicy`                   | `LimitPolicy.WARN`  | Response to limit violations — see `LimitPolicy`. |
| `kind`         | `ControllerKind` or `str`       | `"number"`          | `"number"`, `"toggle"` or `"choice"` — see [Toggles and choices](#toggles-and-choices). |
| `choices`      | `list`, `dict` or `None`        | `None`              | The values of a choice, or `{value: what the instrument gets}`; for a toggle only `{True: ..., False: ...}`. |

| Method                        | Description                                              |
|-------------------------------|----------------------------------------------------------|
| `get() -> Any`                | Read current value (no clamping)                         |
| `set(value) -> None`          | Clamp to limits (if set) then apply                      |
| `await aget() -> Any`         | Async read                                               |
| `await aset(value) -> None`   | Async clamp + apply                                      |
| `clear_limit_log() -> None`   | Reset violation log and warn-once flag. Called automatically by the runner at the start of each run. |

| Property      | Type               | Description                              |
|---------------|--------------------|------------------------------------------|
| `limit_log`   | `list[LimitEntry]` | All violations recorded since last reset |

**Precedence:** `get_func`/`set_func` override `instrument.get(attr)`/`instrument.set(attr)`.

---

### LimitPolicy

```python
from orchid import LimitPolicy
```

| Value               | Behaviour                                                                   |
|---------------------|-----------------------------------------------------------------------------|
| `LimitPolicy.WARN`  | Clamp the value; emit a `warnings.warn` on the **first** violation per run, then log silently. Default. |
| `LimitPolicy.RAISE` | Raise `ValueError` immediately — use for hard safety limits.                |
| `LimitPolicy.LOG`   | Clamp silently and record every violation; inspect via `controller.limit_log`. |

Each violation is stored as a `LimitEntry(index, requested, clamped)` named tuple where `index` is the sweep position (e.g. `(42,)` for 1D, `(3, 17)` for 2D, `()` for manual calls).

---

### PhysicalReadout

```python
from orchid import PhysicalReadout  # also importable as Readout
```

A read-only measurement channel backed by a real instrument. Supply either `get_func` **or** `instrument + attr`; the latter is fully serializable by `bench.save()` / `Bench.load()`.

| Argument     | Type                          | Default  | Description                            |
|--------------|-------------------------------|----------|----------------------------------------|
| `name`       | `str`                         | required | Label (e.g. `"S21"`)                   |
| `kind`       | `DataKind`                    | required | `SCALAR`, `TRACE`, or `IMAGE`          |
| `get_func`   | `callable` or `None`          | `None`   | Acquisition function. Mutually exclusive with `instrument + attr`. |
| `instrument` | `InstrumentAdapter` or `None` | `None`   | Instrument to read from. Used together with `attr`. |
| `attr`       | `str` or `None`               | `None`   | Attribute name on the instrument. Used together with `instrument`. |
| `shape`      | `tuple` or `None`             | `None`   | Required for `TRACE` and `IMAGE`       |
| `unit`       | `str` or `None`               | `None`   | Physical unit of the data (one string)  |
| `trailing_dims` | `list[TrailingDim]` or `None` | `None` | One `TrailingDim` per trailing axis, in order: axes (`unit`, numeric `values`) and layers (labels, `data_units`). See [Trailing dimensions](#trailing-dimensions-the-axes-inside-a-trace-or-image) |

| Method                              | Description            |
|-------------------------------------|------------------------|
| `read() -> ndarray or float`        | Acquire measurement    |
| `await aread() -> ndarray or float` | Async acquire          |

`Readout` is a backward-compatible alias for `PhysicalReadout`.

---

### VirtualReadout

```python
from orchid import VirtualReadout
```

A derived measurement channel computed from already-measured physical readout data. The runner measures all `PhysicalReadout` entries first, then calls each `VirtualReadout`'s `transform` with the measured data as a dict. This keeps derived quantities (fits, unit conversions, combined channels) in the same dataset as the raw data that produced them.

**Constraints:**
- All `sources` must be `PhysicalReadout` entries registered on the bench (no virtual-to-virtual chaining).
- Every source must also appear in `proc.readouts` — the runner validates this at run time and raises `ValueError` if any source is missing. This ensures the user explicitly controls what is recorded. A virtual readout with a `setup` callable is exempt: the runner calls `setup()` and then reads its sources itself.
- `VirtualReadout` has no `read()` method. Use `compute(data)` / `acompute(data)`.

| Argument    | Type                          | Default    | Description                                   |
|-------------|-------------------------------|------------|-----------------------------------------------|
| `name`      | `str`                         | required   | Label (e.g. `"res_freq"`)                     |
| `kind`      | `DataKind`                    | required   | `SCALAR`, `TRACE`, or `IMAGE`                 |
| `sources`   | `list[str]`                   | required   | Physical readout names whose data is passed to `transform` |
| `transform` | `callable`                    | required   | `f(data: dict) -> Any`. May be a coroutine.   |
| `shape`     | `tuple` or `None`             | `None`     | Required for `TRACE` and `IMAGE` output        |
| `unit`      | `str` or `None`               | `None`     | Physical unit of the computed result           |
| `setup`     | `callable` or `None`          | `None`     | Called before the transform; the sources are then read again (with the settings `setup` made) and need not be in `proc.readouts` |
| `trailing_dims` | `list[TrailingDim]` or `None` | `None`  | Axes and layers of a trace or image result, as for `PhysicalReadout` |

| Method                                    | Description                       |
|-------------------------------------------|-----------------------------------|
| `compute(data: dict) -> Any`              | Compute from a dict of source data |
| `await acompute(data: dict) -> Any`       | Async compute                     |

**Example — fit resonance frequency from VNA trace:**

```python
bench.add_readout("S21", kind=DataKind.IMAGE, shape=(3, 1601), get_func=vna.get_trace,
    trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])])

def fit_resonance(data):
    f   = data["S21"][0]   # frequency axis
    mag = data["S21"][1]   # transmission magnitude
    idx = np.argmin(mag)
    # crude linewidth estimate from 3dB points
    dip = mag[idx]
    half = np.where(mag < dip + 3)[0]
    linewidth = f[half[-1]] - f[half[0]] if len(half) > 1 else np.nan
    return np.array([f[idx], linewidth])  # (freq, linewidth)

bench.add_virtual_readout(
    "res_fit",
    sources=["S21"],
    transform=fit_resonance,
    kind=DataKind.TRACE,
    shape=(2,),
    unit="Hz",
    trailing_dims=[TrailingDim("component", values=["resonance_freq", "linewidth"])],
)
```

Then include both in the procedure readouts so the fit is saved alongside the raw trace:

```python
proc = Procedure(
    name="vna_resonance",
    bench=bench,
    sweeps=[Sweep("Vgt", np.linspace(-1, 1, 50))],
    readouts=["S21", "res_fit"],   # S21 must be listed so the virtual can use it
)
```

---

### DataKind

```python
from orchid import DataKind
```

| Value            | Meaning                          |
|------------------|----------------------------------|
| `DataKind.SCALAR` | Single number per point          |
| `DataKind.TRACE`  | 1D array per point (shape `(N,)`) |
| `DataKind.IMAGE`  | 2D array per point (shape `(H, W)`) |

---

### Bench

```python
from orchid import Bench
```

Central container for the entire lab bench configuration.

| Argument    | Type              | Default   | Description                        |
|-------------|-------------------|-----------|------------------------------------|
| `data_root` | `str` or `Path`   | `"./data"`| Root directory for saved data      |
| `metadata`  | `dict`            | `{}`      | User metadata (sample, operator, etc.) |
| `fridge`    | `str` or `None`   | `None`    | Name of the fridge or setup; every run records it |
| `save_controllers` | `bool`     | `True`    | Read all controllers as a run starts and [save their values](#controller-values-saved-with-a-run) |

| Attribute      | Type                             | Description            |
|----------------|----------------------------------|------------------------|
| `instruments`  | `dict[str, InstrumentAdapter]`   | Registered instruments |
| `controllers`  | `dict[str, Controller]`          | Registered controllers |
| `readouts`     | `dict[str, PhysicalReadout \| VirtualReadout]` | Registered readouts |
| `data_root`    | `Path`                           | Data output root       |
| `metadata`     | `dict`                           | User metadata          |

#### Methods

**`serve(port=None, **options) -> EndpointServer`**

Start the [live endpoint](#live-endpoint-and-viewer): viewers on this machine (`orchid-viewer`, or a `LiveClient`) can then follow every run of this bench. Listens on `127.0.0.1` only, on `port`, else `$ORCHID_PORT`, else 8765. Creates `~/.orchid/token` on first use. Calling it again while serving returns the same server. Raises `EndpointError` if the port is taken (for example by another bench that is serving). Options: `token=` (use this token instead of the saved one; it is not saved), `batch_interval=` (seconds to let a burst of points gather into one message, default 0.05). The returned server has `.url`, `.port`, `.token`, `.running` and `.close()`.

**`stop_serving() -> None`**

Stop the endpoint and disconnect its viewers. Every viewer is first sent what it has not been told yet (for up to 2 s), so a script that ends right after its run still delivers the end of it. Does nothing if not serving. At interpreter exit a serving bench is closed the same way.

**`add_instrument(name, instrument, backend="auto", *, class_path=None, args=None, kwargs=None) -> None`**

Register an instrument. `backend` can be `"auto"`, `"pymeasure"`, `"qcodes"`, or `"custom"`. Pass `args` and/or `kwargs` to record how the instrument was constructed — this enables `bench.save()` / `Bench.load()` to reconnect it automatically. `class_path` overrides the auto-detected fully-qualified class name (useful when the detected path is wrong).

**`add_controller(name, instrument=None, attr=None, get_func=None, set_func=None, unit=None, limits=None, limit_policy=LimitPolicy.WARN, kind="number", choices=None) -> None`**

Register a control parameter. `instrument` can be an `InstrumentAdapter` object or the string name of a registered instrument. `limits` is an optional inclusive `(lo, hi)` range and `limit_policy` controls clamp, raise, or log behavior. `kind` and `choices` make it a [toggle or a choice](#toggles-and-choices).

**`add_controller_binding(name, gate_names, *, unit=None, limits=None, limit_policy=LimitPolicy.WARN) -> None`**

Register a virtual controller that fans out to all controllers in `gate_names` with weight 1.0 — equivalent to `add_virtual_controller(name, binding={g: 1.0 for g in gate_names})`. No readback — read individual bound controllers via `bench.controllers["name"].get()`. If `unit` is omitted it is inferred from bound controllers.

**`add_readout(name, kind, get_func=None, instrument=None, attr=None, shape=None, unit=None, trailing_dims=None) -> None`**

Register a physical measurement readout. `kind` can be a `DataKind` enum or string (`"scalar"`, `"trace"`, `"image"`). Supply either `get_func` **or** `instrument + attr` (the latter is fully serializable by `bench.save()` / `Bench.load()`). `instrument` can be an `InstrumentAdapter` object or the string name of a registered instrument. `trailing_dims` is a list of `TrailingDim`, one per trailing axis in order (see [Trailing dimensions](#trailing-dimensions-the-axes-inside-a-trace-or-image)); layer labels in a `"component"` dimension enable named `y_col`/`z_col` lookup in `PlotSpec`. `unit` is one string. `contains=`, dicts in `trailing_dims` and a list `unit` were removed and raise `TypeError` with the replacement.

**`add_virtual_readout(name, sources, transform, *, kind=DataKind.SCALAR, shape=None, unit=None, setup=None, trailing_dims=None) -> VirtualReadout`**

Register a derived readout computed from physical readout data. `sources` is a list of physical readout names whose measured data is passed to `transform` as a dict. `transform` must be `f(data: dict) -> Any` (coroutine functions are supported). All sources must be `PhysicalReadout` entries — virtual-to-virtual chaining is not supported. When used in a procedure, every source must also appear in `proc.readouts`; the runner validates this at setup time. The transform cannot be serialized by `bench.save()` — a stub is written and a warning is emitted.

**`remove_instrument(name) -> None`**

Remove an instrument and **all controllers that depend on it**. Raises `KeyError` if not found.

**`remove_controller(name) -> None`**

Remove a controller. Raises `KeyError` if not found.

**`remove_readout(name) -> None`**

Remove a readout. Raises `KeyError` if not found.

**`add_action(name, func, *, ask_first=False) -> None`**

Define a named command without a value; see [Actions](#actions). `func` takes no arguments and may be async. `ask_first` makes the control panel ask before it runs it. Raises `ValueError` if `name` is a controller or `func` needs arguments.

**`@bench.action(name, *, ask_first=False)`**

The same as a decorator. Calling the function then runs the action.

**`do(name)`**, **`await ado(name)`**

Run an action, wait until it is done and return what its function returns. An error in it is raised. `KeyError` if there is no such action, `RuntimeError` if the action tries to start a run.

**`remove_action(name) -> None`**

Remove an action. Raises `KeyError` if not found.

**`bench[name]`** — Get current value (calls `parameter.get()` or `readout.read()`).

**`bench[name] = value`** — Set parameter value (calls `parameter.set(value)`).

**`snapshot(names=None, *, include_readouts=False) -> None`**

Print a formatted table of current values using `tabulate`. By default reads only controllers (fast). Pass `include_readouts=True` to also acquire readout values.

| Argument           | Type                  | Default | Description                                                      |
|--------------------|-----------------------|---------|------------------------------------------------------------------|
| `names`            | `list[str]` or `None` | `None`  | Explicit name list; `None` = all (uses `include_readouts` flag)  |
| `include_readouts` | `bool`                | `False` | When `names=None`, also read registered readouts. Ignored when `names` is given. |

**`save(path) -> None`**

Write the bench configuration to a YAML file. Instruments are stored by fully-qualified class path + constructor `args`/`kwargs`. Controllers and `instrument + attr` readouts are fully serialized. Custom `get_func` / `set_func` callables are not executable after load, but their source text is saved as a human-readable hint (`get_func_src` / `set_func_src` fields). Instruments defined in `__main__` emit a `UserWarning` and are written as a stub with `class: null`.

**`Bench.load(path) -> Bench`** *(classmethod)*

Reconstruct a bench from a YAML file saved by `save()`. Each instrument is instantiated by importing its class and calling it with the stored `args`/`kwargs`. Controllers and readouts are wired automatically. Entries that cannot be auto-loaded (custom callables, failed connections, `__main__` stubs) are collected silently in `bench._stubs`. A single summary line is printed if any stubs exist.

```python
bench.save("bench.yaml")
bench = Bench.load("bench.yaml")
# Bench loaded ← bench.yaml  ·  2 stubs — call bench.show_stubs()
```

**`show_stubs(*, full_source=False) -> None`**

Print a compact table of all entries that need manual re-registration after `load()`. Each row shows the name, kind (`instrument` / `controller` / `readout` / `action`), reason it was skipped, metadata (unit, limits, shape), and a source hint. Source strings are truncated to the first line by default; pass `full_source=True` to print them in full.

```python
bench.show_stubs()                 # compact — first line of source only
bench.show_stubs(full_source=True) # full multiline source
```

**`stubs`** *(property)* → `dict`

Raw dict of stub entries keyed by name. Each value has at least `"kind"` and `"reason"`. Controller stubs include `"get_func_src"` / `"set_func_src"` when source was recorded at `save()` time.

---

### GateArray

```python
from orchid import GateArray   # direct import
# or via bench:
gates = bench.add_gate_array("gates", ["P1", "B1", "B2"])
```

Named group of bench controllers with compound operations and config presets. Do not call the constructor directly from user code — use `bench.add_gate_array()` so the array is registered and persisted via `bench.save()`.

#### Constructor (internal — use `bench.add_gate_array()`)

| Argument   | Type        | Default    | Description                                |
|------------|-------------|------------|--------------------------------------------|
| `bench`    | `Bench`     | required   | Bench whose controllers this array manages |
| `channels` | `list[str]` | required   | Ordered list of bench controller names     |
| `name`     | `str`       | `"gates"`  | Display name                               |
| `ramp`     | `float` or `None` | `None` | Speed of the array's ramps in the channels' unit per second; `ramp_speed` changes it later |

#### Methods

| Method | Signature | Description |
|--------|-----------|-------------|
| `get` | `(names=None) -> dict[str, float]` | Read all or a subset of channels from bench |
| `set` | `(values: dict) -> None` | Set channels immediately; events fire normally; limits checked |
| `ramp` | `(targets, *, steps=None, dt=None, log_events=True, start=None) -> None` | Interleaved linear ramp, at `ramp_speed` unless `steps` or `dt` is given (without a speed: 100 steps, 0.01 s); events suppressed during ramp, one summary event per channel emitted at end |
| `aramp` | same args, `async def` | Async version; uses `asyncio.sleep` |
| `add_preset` | `(name, values=None, *, base=None, **overrides) -> None` | Store a preset — from explicit dict, inherited preset, or current state; per-channel keyword overrides applied last |
| `get_preset` | `(name) -> dict[str, float]` | Return a copy of a preset without applying it |
| `apply_preset` | `(name, *, ramp=None, **ramp_kwargs) -> None` | Apply a preset by setting or ramping; `ramp=None` ramps if the array has a `ramp_speed` |
| `ramp_to_preset` | `(name, **ramp_kwargs) -> None` | Shorthand for `apply_preset(name, ramp=True)` |
| `list_presets` | `() -> list[str]` | Preset names in insertion order |
| `show_presets` | `() -> None` | Print a comparison table: channels × presets, with current bench values in the first column |
| `delete_preset` | `(name) -> None` | Remove a preset |
| `to_multisweep` | `(targets, n_pts, *, start=None) -> MultiSweep` | Build a `MultiSweep` along a linear trajectory; `start=None` reads bench live |
| `summary` | `() -> None` | Print channel / value / unit / limits table |
| `save` | `(path) -> None` | Write configs to a YAML file |
| `load` | `(path) -> None` | Merge configs from a YAML file |

**Partial configs** — all operation methods accept dicts that cover only a subset of the array's channels. Unspecified channels are silently left unchanged.

**Limit checking** — `set()` and `ramp()` call `_check_limits()` before touching any instrument. A `ValueError` is raised immediately listing all violations; no channels are modified.

**Event suppression** — `ramp()` / `aramp()` call `bench.suppress_events()` internally so intermediate steps don't appear in the monitor event log. One final event per channel is fired after the ramp completes (suppressed when `log_events=False`).

#### `Bench` integration

| Method / Property | Description |
|-------------------|-------------|
| `bench.add_gate_array(name, channels, *, ramp=None)` | Create, register, and return a `GateArray`; one of the same name passes its presets on |
| `bench.gate_arrays` | `dict[str, GateArray]` of all registered arrays |
| `bench.suppress_events()` | Context manager to silence event logging for any bulk operation |
| `bench._fire_event(param, value)` | Fire one event entry unconditionally (for post-ramp summary) |

The channels, presets and ramp speed are written to `bench.yaml` under a `gate_arrays:` key on `bench.save()` and restored on `Bench.load()`. `gate_array.save(path)` writes the presets of one array to a file of their own.

---

### Sweep

```python
from orchid import Sweep
```

Defines a sweep over one controller.

| Argument     | Type                   | Default  | Description                           |
|--------------|------------------------|----------|---------------------------------------|
| `controller` | `Controller` or `str`  | required | Controller to sweep (or its name)     |
| `values`     | `array-like`           | required | Sweep values                          |
| `reverse`    | `bool`                 | `False`  | Append reversed values (hysteresis)   |

| Property  | Type  | Description                         |
|-----------|-------|-------------------------------------|
| `length`  | `int` | Number of sweep points              |

When `reverse=True`, the values array is doubled: `[forward, reversed]`.

---

### MultiSweep

```python
from orchid import MultiSweep
```

Sweep multiple controllers simultaneously along a shared axis. All controllers step together at each point.

| Argument      | Type                      | Default  | Description                                          |
|---------------|---------------------------|----------|------------------------------------------------------|
| `controllers` | `list[Controller or str]` | required | Controllers to sweep simultaneously                  |
| `values`      | `list[array-like]`        | required | One values array per controller, all the same length |
| `reverse`     | `bool`                    | `False`  | Append reversed values (hysteresis) on all arrays    |

```python
proc = Procedure(
    name="gate_pair_sweep",
    bench=bench,
    sweeps=[
        MultiSweep(
            controllers=["Vgt", "Vbg"],
            values=[np.linspace(0, 1, 100), np.linspace(0, 5, 100)],
        )
    ],
    readouts=["lockin_X"],
)
# At point i: Vgt = linspace(0,1,100)[i]  AND  Vbg = linspace(0,5,100)[i]
# Result shape: lockin_X -> (100,)
```

Can be freely mixed with regular `Sweep` in the same procedure:

```python
proc = Procedure(
    sweeps=[
        Sweep("power", np.linspace(-30, 0, 20)),            # outer: slow axis
        MultiSweep(["Vgt", "Vbg"], [vgt_vals, vbg_vals]),   # inner: fast axis
    ],
    ...
)
# Result shape: lockin_X -> (20, 100)
```

| Property     | Description                                      |
|--------------|--------------------------------------------------|
| `values`     | First controller's values array (for iteration)  |
| `all_values` | List of all controllers' value arrays            |
| `length`     | Number of points                                 |
| `name`       | Combined name, e.g. `"Vgt+Vbg"`                 |
| `controller` | First controller (for axis labelling)            |

---

### Procedure

```python
from orchid import Procedure
```

Experiment procedure for sweep-based measurements.

| Argument           | Type                        | Default              | Description                                 |
|--------------------|-----------------------------|----------------------|---------------------------------------------|
| `name`             | `str`                       | required             | Experiment name                             |
| `bench`            | `Bench`                      | required             | Lab bench configuration                     |
| `sweeps`           | `list[Sweep or MultiSweep]` | `[]`                 | Sweep axes (outer-first ordering)           |
| `readouts`         | `list[str]`                 | `[]`                 | Readout names to record                     |
| `settle_time`      | `float`                     | `0.0`                | Seconds to wait after set, before read      |
| `readout_time`     | `float`                     | `0.0`                | Expected seconds per point for the instrument queries; only used by the duration estimate |
| `snake`            | `bool`                      | `False`              | Alternate inner sweep direction (not for a sweep with `reverse=True`, which comes back by itself) |
| `write_mode`       | `WriteMode`                 | `POINTWISE`          | When to flush data to disk                  |
| `error_policy`     | `ErrorPolicy`               | `STOP_AND_SAVE`      | How to handle measurement errors            |
| `max_retries`      | `int`                       | `3`                  | Retries for `RETRY_AND_SKIP` policy         |
| `tags`             | `list[str]`                 | `[]`                 | Free-form tags for metadata                 |
| `metadata`         | `dict`                      | `{}`                 | Additional metadata to save                 |
| `before_experiment`| `callable` or `None`        | `None`               | Hook `()`: once before start                |
| `after_experiment` | `callable` or `None`        | `None`               | Hook `()`: once after finish                |
| `before_point`     | `callable` or `None`        | `None`               | Hook `(index_tuple)`: before each measurement |
| `after_point`      | `callable` or `None`        | `None`               | Hook `(index_tuple)`: after each measurement  |
| `before_sweep`     | `callable` or `None`        | `None`               | Hook `(axis_index)`: before each sweep axis   |
| `after_sweep`      | `callable` or `None`        | `None`               | Hook `(axis_index)`: after each sweep axis    |

| Property  | Type            | Description                    |
|-----------|-----------------|--------------------------------|
| `ndim`    | `int`           | Number of sweep axes           |
| `shape`   | `tuple[int,...]`| Sweep grid shape               |

| Method        | Description                                                                          |
|---------------|--------------------------------------------------------------------------------------|
| `summary()`   | Print a formatted table of sweeps, readouts, settings, and hooks. Called automatically by the runner before each experiment. |
| `to_dict()`   | Serialize to a plain dict. Saved as `procedure.yaml` in the data directory. Read back with `read_procedure()`. |

---

### MonitorProcedure

```python
from orchid import MonitorProcedure
```

Time-series monitoring procedure (no sweeps).

| Argument           | Type                | Default              | Description                                 |
|--------------------|---------------------|----------------------|---------------------------------------------|
| `name`             | `str`               | required             | Session name                                |
| `bench`            | `Bench`              | required             | Lab bench configuration                     |
| `readouts`         | `list[str]`         | `[]`                 | Readout names to record                     |
| `interval`         | `float`             | `1.0`                | Seconds between reads                       |
| `duration`         | `float` or `None`   | `None`               | Total duration; `None` = run until stopped  |
| `stop_condition`   | `callable` or `None`| `None`               | `(data_dict) -> bool`; return `True` to stop|
| `chunk_size`       | `int`               | `256`                | Samples buffered in memory before flushing to disk. Smaller = safer on crash, more I/O. |
| `tags`             | `list[str]`         | `[]`                 | Free-form tags                              |
| `metadata`         | `dict`              | `{}`                 | Additional metadata                         |
| `before_experiment`| `callable` or `None`| `None`               | Hook `()`: once before start                |
| `after_experiment` | `callable` or `None`| `None`               | Hook `()`: once after finish                |
| `after_point`      | `callable` or `None`| `None`               | Hook `(sample_index, data_dict)`: after each read |

Data is saved via zarro's `StreamingWriter` with a `_time` timestamp array. Samples are buffered
in memory and flushed to disk in batches of `chunk_size` to minimise I/O overhead. A final flush
happens on `close()`, so no data is lost on normal exit or `Ctrl+C`.

| Method        | Description                                                                          |
|---------------|--------------------------------------------------------------------------------------|
| `summary()`   | Print a formatted table of readouts, settings, and hooks. Called automatically by the runner before each monitor run. |
| `to_dict()`   | Serialize to a plain dict. Saved as `procedure.yaml` in the data directory. Read back with `read_procedure()`. |

---

### ControlPanel

```python
from orchid import ControlPanel
```

Standalone Dash browser UI for interactively adjusting bench controllers. Displays one vertical strip per controller, grouped by instrument with tab switching. All instrument writes are routed through a dedicated setter thread with last-value-wins semantics, so the UI never blocks on slow instrument I/O.

```python
panel = ControlPanel(bench, port=8051)
panel.start()           # opens http://localhost:8051
panel.set("Vgt", 0.5)  # programmatic write from any thread
panel.stop()
```

#### Constructor parameters

| Argument            | Type                        | Default | Description                                                                      |
|---------------------|-----------------------------|---------|----------------------------------------------------------------------------------|
| `bench`             | `Bench`                     | required | The lab bench whose controllers this panel controls                             |
| `read_only`         | `bool`                      | `False` | Only show the controllers' values: no controls, and every change is refused      |
| `host`              | `str`                       | `"127.0.0.1"` | Address to listen on; `"0.0.0.0"` lets other computers on the network in, [without a password](#from-another-computer) |
| `port`              | `int`                       | `8051`  | TCP port for the Dash server                                                     |
| `controllers`       | `list[str]` or `None`       | `None`  | Names to show; `None` shows all controllers in `bench`                           |
| `open_browser`      | `bool`                      | `False` | Open a browser tab automatically on `start()`                                   |
| `readback`          | `bool`                      | `True`  | Poll each controller's current value periodically and display on the LCD        |
| `readback_interval` | `int`                       | `2000`  | Readback poll period in milliseconds. One controller is read at a time; nothing is read during a sweep. |
| `steps`             | `dict[str, float]` or `None`| `None`  | Override the default active step size per controller (used by slider and nudge buttons) |

#### Methods and properties

| Method / Property   | Description                                               |
|---------------------|-----------------------------------------------------------|
| `start()`           | Start the setter thread and Dash server                   |
| `stop()`            | Drain the setter queue and shut down the server           |
| `set(name, value)`  | Queue a controller write. Safe to call from any thread. Raises `ControlRefused` during a sweep or if `read_only`. |
| `step(name, delta)` | Queue a move by `delta` from the controller's present value; same rules as `set`. Returns a future with the new value. |
| `do(name)`          | Queue an [action](#actions) of the bench; same rules as `set`. The future raises the action's error. |
| `is_running`        | `True` while the Dash server thread is alive              |

#### UI behaviour

- **Instrument tabs** — auto-generated from `ctrl.instrument.name`; controllers with no instrument appear under `"Custom"`. Clientside switching (instant).
- **Bounded controllers** (`limits` set) — vertical slider (sets on mouse release) + step chips + nudge `−`/`+` buttons + value field.
- **Unbounded controllers** — value field and nudge buttons; the step is set with `steps=`.
- **Toggles and choices** — an OFF / ON switch or a drop-down list; no slider, field or steps.
- **Step chips** — 4 options auto-computed from the range; click to change the active step for slider snapping and nudge size. Override with `steps=`.
- **LCD readback** — 7-segment DSEG7 font; polled every `readback_interval` ms, one controller at a time.
- **Limit warnings** — `⚠ NEAR LIMIT` (within 5 % of a bound) and `⚠ OUT OF LIMIT` displayed below the slider.
- **Last-value-wins** — if the same controller is changed multiple times before the setter thread drains, only the final value is applied. Steps add up.
- **Status LEDs** — PWR (always green), RUN (amber while queue has pending writes), FAULT (red on setter exception, clears on next success).
- **Appearance menu** — dark/light theme toggle + 6 accent colour swatches; persists via `localStorage`.

#### Event log integration

`ControlPanel` writes via `bench[name] = val`, which fires the bench event log. While a monitor runs, every adjustment appears as an event in the live viewer.

#### Dependencies

```bash
pip install dash
```

No `dash-daq` required.

---

### Live Viewer (orchid-viewer)

```bash
orchid-viewer [--port PORT] [--endpoint URL] [--token TOKEN] [--theme THEME] [--keep-runs N] [--no-browser]
python -m orchid.live.viewer ...            # the same, without the installed command
```

A web page (default `http://127.0.0.1:8054`) that follows the runs of a bench that called [`bench.serve()`](#bench). See [Step 7](#step-7-following-a-run-in-the-live-viewer) for the tour.

| Option | Default | Description |
|--------|---------|-------------|
| `--port` | `8054` | Port of the viewer's web page |
| `--endpoint` | `ws://127.0.0.1:$ORCHID_PORT` (8765) | The bench's endpoint |
| `--token` | contents of `~/.orchid/token` | The endpoint's token |
| `--theme` | `orchid` | `orchid`, `orchid-dark`, `t1000`, `vitsoe`, `modern`, `console` |
| `--keep-runs` | `5` | Earlier runs you can keep in memory; `0` turns earlier runs off |
| `--no-browser` | off | Do not open the page |

| Environment variable | Meaning |
|----------------------|---------|
| `ORCHID_PORT` | Port of the endpoint, for `bench.serve()` and for the viewer (default 8765) |
| `ORCHID_HOME` | Folder for orchid's per-user files (default `~/.orchid`) |

| File | Written by | Content |
|------|-----------|---------|
| `~/.orchid/token` | `bench.serve()` (first time) | The random token viewers must present (mode 0600) |
| `~/.orchid/viewer/<name>-<hash>.json` | the viewer | The plot layout, column count and hidden readouts of one procedure name |

#### Plot types and what they need

| `kind` | Draws | Needs | Index on |
|--------|-------|-------|----------|
| `line` | the value against `x` | one dimension to choose (every readout of a sweep or monitor has one) | x |
| `multiline` | one line against `x` per value of `y` (`y` is never a stacked axis) | two dimensions that do not move together | x |
| `heatmap` | the value against `x` and `y` | two dimensions that do not move together | x, y |

A panel is `PanelSpec(id, kind, title, readout, x=None, y=None, component=None, index_axes=(), slices={}, window=None, colormap=None, reverse=False, centre=False, waterfall=False, spacing=None, scales={}, directions={})`. `x` and `y` are dimension ids: `axis:<controller>`, `dim:<name>` (the readout's own dimension; `dim:#<position>` without a name), `stack:<outer>,<inner>` (two sweep axes joined), `time` or, for the x of a monitor's line, `readout:<name>` or `readout:<name>:<component>`. `component` is required for a readout with a `"component"` dimension and refused otherwise. `slices` pins sliders by the same ids (a sweep axis by the first controller on its dimension). `window` (seconds) needs time on an axis or a readout on x; time cannot be an index. `colormap` (one of `COLORMAPS`: Viridis, Cividis, Inferno, Magma, Plasma, Greys, RdBu, Balance, Twilight; None for the theme's scale), `reverse` apply to heatmaps and multi-line plots (the lines' colours), `centre` to heatmaps only; `waterfall` and `spacing` (a positive number in the readout's unit, None for automatic; needs `waterfall`) to multi-line plots only; `scales` holds `"linear"` or `"log"` for `x`, `y` (of a line and a multi-line plot: the values) and `z` (a heatmap's colours), and an axis that is not in it is automatic, measured values linear; `directions` holds `"forward"`, `"backward"` or `"difference"` for a line's `x` or a heatmap's `x` or `y` that shows only that of a there-and-back sweep (both when it is not in it; a difference cannot be log); an unknown name in a saved layout falls back to the theme's scale. A saved layout entry has these fields (format version 2); layouts of the earlier plot types (version 1, `axes` and `layer`) are translated on load.

### Data Browser (orchid-databrowser)

A web page for finding saved runs and plotting them, separate from the live viewer. It is a package of its own, [orchid-databrowser](https://github.com/eeroqlab/orchid-databrowser), which reads the run folders and doesn't need orchid, so it also runs on a computer that only has the data:

```bash
pip install -e ".[data]"        # from the orchid folder; or: pip install git+https://github.com/eeroqlab/orchid-databrowser.git
orchid-databrowser ~/data       # opens http://127.0.0.1:8055 (orchid-data is the same command)
```

Its [guide](https://github.com/eeroqlab/orchid-databrowser/blob/main/docs/guide.md) covers both pages (Browse and Plot), the processing functions, options and files. What a run folder holds, and how to write one without orchid, is in [data-format.md](https://github.com/eeroqlab/orchid-databrowser/blob/main/docs/data-format.md).

Python copied from it while it was part of orchid still runs once the package is installed: `orchid.databrowser.runs`, `orchid.databrowser.process`, `orchid.databrowser.create_app` and `python -m orchid.databrowser` pass on to `orchid_databrowser`. Without the package they say what to install.

### LiveClient

```python
from orchid.live.client import LiveClient
```

The viewer's connection to an endpoint, usable on its own. It connects in a background thread, reconnects by itself (with back-off), and keeps the last run in `client.run` while disconnected.

| Argument | Type | Default | Description |
|----------|------|---------|-------------|
| `url` | `str` | `ws://127.0.0.1:$ORCHID_PORT` | The endpoint |
| `token` | `str` | read from `~/.orchid/token` | The endpoint's token |
| `role` | `str` | `"viewer"` | `"viewer"` or `"panel"` |
| `reconnect` | `bool` | `True` | Reconnect after a lost connection |
| `retry_delay`, `max_retry_delay` | `float` | `0.5`, `5.0` | Back-off between attempts, in seconds |
| `keep_runs` | `int` | `0` | How many runs `keep()` can hold; above 0 the run before `run` also stays (`previous`) |

| Attribute | Description |
|-----------|-------------|
| `run` | The current `LiveRun`, or `None` before the first run |
| `connection` | `"connecting"`, `"connected"` or `"disconnected"` |
| `info` | The server's greeting (`orchid_version`, `run_state`) |
| `error` | The last problem worth showing, or `None` |
| `version`, `last_update` | A counter that grows with every change, and when something last arrived |
| `kept` | The runs kept with `keep()`, in the order they were kept |

| Method | Description |
|--------|-------------|
| `start()` / `close()` | Start or stop the background thread (also a context manager) |
| `wait(predicate, timeout=10.0)` | Block until `predicate(client)` is true (checked after every change); `False` on timeout |
| `send_stop()` | Ask the experiment to stop; `False` if not connected |
| `keep(run_id)` | Keep the current run in memory (an unkept run is let go when the next one starts); `ValueError` when it is gone or `keep_runs` runs are kept already (nothing is dropped to make room) |
| `release(run_id)`, `clear()` | Stop keeping one run (returns it) or all (returns them) |
| `restore(runs)` | Keep released runs again, as far as there is room (undo) |
| `held_runs()`, `find(run_id)`, `is_kept(run_id)` | Every run in memory once (current, then kept); one by id; whether it is kept |

`LiveRun` (in `orchid.live.state`) has `kind` (`"sweep"` or `"monitor"`), `name`, `axes`, `readouts`, `shape`, `status` (`None` while running, then `"completed"`, `"stopped"`, `"error"` or `"interrupted"`), `done`, `total`, `last_index`, `events`, `nbytes` (memory its arrays take), `data(name)` (the readout's array, NaN where not measured yet), `time` (monitor timestamps) and `written` (a sweep's mask of measured points). Hold `run.lock` while reading arrays that are still being filled.

### WriteMode

```python
from orchid import WriteMode
```

Controls when data is flushed to disk during a sweep. Maps to zarro `WriteType`.

| Value                | zarro method     | Min. sweeps | Behavior                                                    |
|----------------------|------------------|-------------|-------------------------------------------------------------|
| `WriteMode.POINTWISE`| `write_point()`  | 1           | Write after every measurement point (safest, most I/O)      |
| `WriteMode.SWEEPWISE`| `write_trace()`  | 1           | Buffer innermost sweep, write after it completes            |
| `WriteMode.PLANEWISE`| `write_image()`  | 2           | Buffer two innermost sweeps, write after they complete      |
| `WriteMode.ALL`      | `write_all()`    | 1           | Buffer entire experiment, write once at the end (fastest)   |
| `WriteMode.NONE`     | —                | 1           | No data written; the live viewer still follows the run |

---

### ErrorPolicy

```python
from orchid import ErrorPolicy
```

| Value                         | Behavior                                           |
|-------------------------------|----------------------------------------------------|
| `ErrorPolicy.STOP_AND_SAVE`   | Stop experiment, save collected data, re-raise error |
| `ErrorPolicy.RETRY_AND_SKIP`  | Retry up to `max_retries` times, skip point with NaN on failure |
| `ErrorPolicy.IGNORE`          | Log error, fill NaN, continue                      |

---

### ExperimentRunner

```python
from orchid import ExperimentRunner
```

Executes procedures and manages data flow to zarro. Internally delegates sweep execution to a **write strategy** class selected by `procedure.write_mode`.

| Argument             | Type   | Default | Description                           |
|----------------------|--------|---------|---------------------------------------|
| `use_experiment_id`  | `bool` | `True`  | Auto-number output directories        |

#### Methods

| Method / Property                       | Description                              |
|-----------------------------------------|------------------------------------------|
| `run(procedure, *, print_summary=False) -> Path or None` | Run sweep experiment (sync) |
| `await arun(procedure, *, print_summary=False) -> Path` | Run sweep experiment (async) |
| `stop()`                                | Stop a running sweep after the current point — data saved |
| `run_monitor(procedure, *, background=False, print_summary=False) -> Path or None` | Run time-series monitor |
| `await arun_monitor(procedure, *, print_summary=False) -> Path` | Run monitor (async) |
| `stop_monitor() -> Path or None`        | Stop a background monitor and return its data path (None if there was none) |
| `is_monitoring` *(property)*            | `True` if a background monitor is currently running |
| `record(bench, *readouts, values=None, name="record", tags=(), meta=None) -> Path or None` | Save one reading without a sweep: reads `readouts` now and/or saves `values` (`{readout: value}`) as a one-point run (`kind: record`), with a `controllers` snapshot and `meta` in `metadata.yaml`. See [Recording a single reading](#recording-a-single-reading). |

The run methods return the `Path` to the output data directory, or `None` when a run was interrupted before its directory existed; `run_monitor(..., background=True)` returns `None` at once (`stop_monitor()` gives the path).

**`run` / `arun` shared parameters:**

| Argument        | Type                    | Default | Description                                   |
|-----------------|-------------------------|---------|-----------------------------------------------|
| `procedure`     | `Procedure`             | required| The sweep procedure                           |
| `print_summary` | `bool`                  | `False` | If `True`, print the procedure summary table before running. |

**`run_monitor` parameters:**

| Argument        | Type                    | Default | Description                                    |
|-----------------|-------------------------|---------|------------------------------------------------|
| `procedure`     | `MonitorProcedure`      | required| The monitoring procedure                       |
| `background`    | `bool`                  | `False` | If `True`, run in background thread and return immediately. Use `bench["Vgt"] = 0.5` to change parameters, `runner.stop_monitor()` to stop. |
| `print_summary` | `bool`                  | `False` | If `True`, print the procedure summary table before running. |

**Stopping experiments:**

| Method | When to use | Metadata status |
|--------|-------------|-----------------|
| `runner.stop()` | Stop a sweep cleanly from code or browser button — current point finishes, data saved | `"stopped"` |
| `runner.stop_monitor()` | Stop a background monitor | `"stopped"` |
| `Ctrl+C` | Emergency interrupt — saves collected data, no further teardown | `"interrupted"` |

#### Write strategies

The runner dispatches sweep execution to a strategy class based on `write_mode`:

```python
strategy = _STRATEGY_MAP[proc.write_mode](proc, writer, pbar)
await strategy.execute()
```

| `WriteMode`  | Strategy class       | Description                                    |
|--------------|----------------------|------------------------------------------------|
| `POINTWISE`  | `PointwiseStrategy`  | Recursive loop, `write_point()` at each leaf   |
| `SWEEPWISE`  | `SweepwiseStrategy`  | Buffer innermost axis, `write_trace()` per row |
| `PLANEWISE`  | `PlanewiseStrategy`  | Buffer two innermost axes, `write_image()` per plane |
| `ALL`        | `AllStrategy`        | Buffer everything, single `write_all()`        |
| `NONE`       | `PointwiseStrategy` + `_NullWriter` | Full sweep loop, all write calls are no-ops; no directory created |

All strategies inherit from `WriteStrategy`, which provides shared helpers:

| Method               | Description                                           |
|----------------------|-------------------------------------------------------|
| `_maybe_snake()`     | Reverse sweep values on odd parent index (snake scan), unless they come back by themselves |
| `_safe_read()`       | Read with error policy (retry/skip/ignore)            |
| `_nan_value()`       | NaN placeholder matching readout shape                |
| `_allocate_buffers()` | Pre-allocate numpy arrays for all readouts           |
| `_outer_loop()`      | Generic recursive loop through outer sweep axes       |

**Monitor execution flow** (not strategy-based — handled directly by ExperimentRunner):

```
loop:
  read all readouts
  append(data)
  check stop_condition / duration
  sleep(interval)
```

---

### Utility Functions

```python
from orchid import apply_theme, PALETTE, read_events, read_limit_log, read_metadata, read_procedure, update_metadata
```

**`apply_theme(palette="vivid", colorscale="Inferno", name="sw_clean", base="simple_white") -> str`**

Register a Plotly template and set it as the global default. Called automatically when
`orchid` is imported (with default arguments), so plots look consistent without
any extra setup. Call again to switch themes.

| Argument     | Type              | Default          | Description                                          |
|--------------|-------------------|------------------|------------------------------------------------------|
| `palette`    | `str` or `list[str]` | `"vivid"`     | Colour cycle. Key from `PALETTE` or a custom list of CSS/hex strings. |
| `colorscale` | `str`             | `"Inferno"`      | Plotly colorscale for heatmaps (e.g. `"RdBu_r"`, `"Plasma"`). |
| `name`       | `str`             | `"sw_clean"`     | Template name registered in `pio.templates`.         |
| `base`       | `str`             | `"simple_white"` | Base Plotly template to stack under the orchid template. |

Returns the full template string set as default (e.g. `"simple_white+sw_clean"`).

```python
from orchid import apply_theme, PALETTE

apply_theme()                                   # defaults (vivid palette, Inferno heatmap)
apply_theme(palette="muted")                    # switch colour cycle
apply_theme(palette=PALETTE["pastel"], colorscale="RdBu_r")
apply_theme(base="plotly_dark", colorscale="Plasma")   # dark theme
```

**`PALETTE`** — `dict[str, list[str]]`

Built-in named colour cycles for use with `apply_theme`:

| Key       | Description                                         |
|-----------|-----------------------------------------------------|
| `"vivid"` | Vivid but balanced — good for presentations (default) |
| `"muted"` | Desaturated — reads well in print and on screen     |
| `"pastel"`| Soft tones — nice for dense overlapping traces      |
| `"minimal"`| 4-colour high-contrast set, works in greyscale     |

```python
from orchid import PALETTE

apply_theme(palette=PALETTE["muted"])
# or build your own:
apply_theme(palette=["#003049", "#D62828", "#2FA084"])
```

---

**`read_procedure(data_dir, print_summary=True) -> dict`**

Read `procedure.yaml` from an experiment directory. By default also prints the same formatted summary table that was shown before the experiment ran.

```python
d = read_procedure("./data/0042")              # prints summary + returns dict
d = read_procedure("./data/0042", print_summary=False)  # silent

# Useful fields
d["kind"]                        # "sweep" or "monitor"
d["name"]                        # procedure name
d["total_points"]                # e.g. 5000
d["shape"]                       # e.g. [100, 50]
d["settings"]["write_mode"]      # e.g. "sweepwise"
d["settings"]["settle_time"]     # in seconds
d["estimated_duration_s"]        # lower-bound estimate
d["sweeps"][0]["controller"]      # first sweep's controller name
d["sweeps"][0]["min"]            # sweep start value
d["sweeps"][0]["max"]            # sweep end value (the turning point with reverse=True)
d["hooks"]["after_point"]        # None, or dict with "name", "doc", "source"
```

For a `MonitorProcedure` the dict contains `kind="monitor"`, `settings["interval"]`, `settings["duration"]`, `settings["chunk_size"]`, and no `sweeps` key.

**`read_limit_log(data_dir) -> list[dict]`**

Read controller limit violations recorded during an experiment. Returns a list of dicts with keys `controller`, `index`, `requested`, `clamped`. Returns `[]` if no violations occurred or `limit_log.yaml` does not exist.

```python
entries = read_limit_log("./data/0005")
for e in entries:
    print(f"{e['controller']}[{e['index']}]: {e['requested']} → {e['clamped']}")
```

---

**`read_events(data_dir) -> list[dict]`**

Read the events of a run: the changes made during a monitor, and the [actions](#what-a-run-writes-down) that ran during a monitor or a sweep. Returns a list of dicts with keys `time`, `elapsed`, `param`, `value`; actions have more. Returns `[]` if no events were recorded or `events.yaml` does not exist.

```python
events = read_events("./data/0005")
for e in events:
    print(f"t={e['elapsed']:.1f}s  {e['param']} → {e['value']}")
```

**`update_metadata(data_dir, **kwargs) -> dict`**

Add or overwrite fields in an experiment's `metadata.yaml`. Returns the full updated dict.

```python
update_metadata("./data/0001", notes="good data", quality="A", T_mc=0.015)
```

**`read_metadata(data_dir) -> dict`**

Read an experiment's `metadata.yaml`. Raises `FileNotFoundError` if missing.

```python
meta = read_metadata("./data/0001")
```

---

## Data Backend (zarro)

Orchid uses [zarro](https://github.com/eeroqlab/zarro) for all data persistence. Here is how orchid maps to zarro concepts:

| Orchid concept               | zarro class                     |
|------------------------------|---------------------------------|
| `Sweep`                      | `ControlVar` + `AxisSpecs`      |
| `Readout`                    | `ReadoutSpecs`                  |
| `Procedure` sweeps + readouts| `MeasurementSchema`             |
| Sweep experiment data        | `ZarrWriter.write_point()`      |
| Monitor data                 | `StreamingWriter.append()`      |
| Output numbering             | `ExperimentID`                  |

**Output files per run:**

```
data/0001/
  vault.zarr/            # Zarr v3 group with all arrays
    Vgt/                 # control values
    lockin_X/            # measurement data
    S21/                 # trace data
  metadata.yaml          # status, date, schema, tags, user metadata
  procedure.yaml         # full procedure spec: sweeps, readouts, settings, hook source
  events.yaml            # changes during a monitor, and actions during any run (only if any occurred)
  limit_log.yaml         # controller limit violations (only if any occurred)
```

**Metadata includes:** date (ISO 8601), schema, tags, and all user metadata from both the context and the procedure.

**Points not written yet.** In runs written with zarro a1e18d1 or later, float readouts are filled with NaN, so a point the run never reached (a stopped or failed run, or a run still going) reads as NaN in any reader, and `written_mask()` is exact. Runs written before hold `0.0` there; `orchid.vault.open_run(path).written_mask(name)` estimates which points were written.

**Opening a run with plain xarray.** New vaults record xarray dimension names and units, so they open without orchid or zarro:

```python
import xarray as xr

ds = xr.open_zarr("data/0001/vault.zarr")
```

| In the run | Dimension in xarray | Coordinates |
|------------|---------------------|-------------|
| a sweep axis with one controller | its name, e.g. `B` | `B` |
| several controllers on one axis (`MultiSweep`) | `dim<axis>`, e.g. `dim1` | each controller, e.g. `Vgt`, `Vbg` |
| a readout's own dimension | `<readout>.<name>`, e.g. `S21.freq`; unnamed: `S21.sample`, or `S21.row` / `S21.col` | its values |
| a `"component"` dimension | `S21.component` | the labels, e.g. `mag`, `phase` |
| a monitor's samples | `time` | `_time` (Unix seconds) |

Readout and axis units are the variables' `units` attribute. A readout's per-component units (`data_units`) are not visible there yet. orchid's own reader keeps the short names: `open_run(path).to_xarray("S21")` gives `freq`, `component`, `time`.

Older vaults need `zarro.upgrade_vault(path)` first (it adds the names and units and leaves the data and its `0.0` fill alone). Do not run it on snake scans written by orchid versions without `vault_layout` in `procedure.yaml`: those store every other row reversed, which `open_run` corrects on the fly but plain xarray would not.

---

## Architecture

```
                     +-----------------------+
                     |   InstrumentAdapter   |
                     |  pymeasure / qcodes   |
                     |      / custom         |
                     +-----------+-----------+
                                 |
                    +------------+------------+
                    |                         |
              +-----+------+          +------+-----+
              | Controller |          |   Readout  |
              |  (get/set) |          | (read-only)|
              +-----+------+          +------+-----+
                    |                         |
                    +------------+------------+
                                 |
                     +-----------+-----------+
                     |         Bench        |
                     |  bench["Vgt"] = 0.4  |
                     |  bench["S21"]        |
                     |  bench.snapshot()    |
                     +-----------+-----------+
                                 |
                    +------------+------------+
                    |                         |
              +-----+------+       +----------+---------+
              |  Procedure |       | MonitorProcedure   |
              | (1D/2D/3D) |       | (time-series)      |
              +-----+------+       +----------+---------+
                    |                         |
                    +------------+------------+
                                 |
                     +-----------+-----------+
                     |  ExperimentRunner     |
                     |  .run() / .arun()    |
                     |  .run_monitor()      |
                     +-----------+-----------+
                                 |
              +------------------+------------------+
              |                  |                   |
    +---------+------+ +--------+--------+ +--------+--------+
    | WriteStrategy  | | SweepwiseSt.    | | AllStrategy     |
    | (base class)   | | PlanewiseSt.    | | (buffer all)    |
    | PointwiseSt.   | | (buffer inner)  | |                 |
    +--------+-------+ +--------+--------+ +--------+--------+
              |                  |                   |
              +------------------+------------------+
                                 |
                     +-----------+-----------+
                     |       zarro          |
                     |  ZarrWriter          |
                     |  StreamingWriter     |
                     |  vault.zarr +        |
                     |  metadata.yaml       |
                     +-----------------------+
```

### Live endpoint and viewer

```
  your process (notebook / script)                      another process
 ┌──────────────────────────────────────────┐        ┌─────────────────────────────┐
 │ ExperimentRunner ──► Publisher            │        │ orchid-viewer (Dash page)   │
 │   (tells it of         │  LiveRun state   │  WS    │   ViewerState (layouts)     │
 │    every point)        ▼  + one cursor    │◄──────►│   LiveClient ─► LiveRun     │
 │                  EndpointServer           │ 127.0.0.1   (same arrays, rebuilt   │
 │   bench.serve()  token, 1 thread/viewer   │        │    from the messages)       │
 └──────────────────────────────────────────┘        └─────────────────────────────┘
```

* **Where the code is.** All of it is in `src/orchid/live/`: the connection (`protocol.py`, `state.py`, `publisher.py`, `server.py`, `client.py`) and the viewer (`viewer/`, with its themes and styles). Nothing in that folder uses the rest of orchid, so that it can become a package of its own; a test checks this. What the viewers are told about a procedure is put together outside it, in `src/orchid/bench_publisher.py`.
* **The viewer's page.** `viewer/app.py` makes the Dash app and puts the page together. What the page looks like is in `viewer/page/`, what it does in `viewer/callbacks/`, one file per part (header, runs, plots, layouts, form, strip) with the same name in both, so the Runs card is drawn in `page/runs.py` and its clicks are handled in `callbacks/runs.py`. Figures (`figures.py`), the plots' definitions (`model.py`) and the viewer's state (`state.py`) know nothing about the page.
* **The publisher.** `bench.serve()` gives the bench a `Publisher`, and the runner tells it when a run begins, every point or block measured, every event and how the run ended. It keeps the run in a `LiveRun`: arrays filled with NaN and a mask of the points written for a sweep, growing arrays for a monitor, the events, and the schema. It never raises into the experiment: if it fails it warns once and goes quiet for the rest of the run.
* **Cursors, not queues.** Each connected viewer is a cursor into the run's state. A slow or stuck viewer finds, on its next turn, everything that changed meanwhile (or a full snapshot); it can neither slow the experiment nor grow a backlog.
* **The stream equals the vault.** The arrays a viewer rebuilds from the messages are identical to what the run saves, in every write mode, for snake scans, 3D scans, monitors, and runs that are stopped, fail or are interrupted. A test per case compares them.
* **Wire format.** WebSocket on localhost. JSON text frames for control messages and events; one binary frame for messages that carry arrays: `[4-byte header length][JSON header][raw little-endian arrays]`. No pickle. Messages: `hello` (token, role), `stop`, `resync` from the viewer; `hello_ok`, `error`, `run_started`, `snapshot`, `points`, `monitor_samples`, `event`, `run_finished` from the endpoint. A gap in the sequence numbers makes the viewer ask for a `resync`.
* **Access.** A random token in `~/.orchid/token`, compared in constant time; connections that carry a web `Origin` are refused; the listening socket is exclusive, so a second endpoint on the port fails clearly.
* **Viewer state.** The plots and layouts live in the viewer process (`ViewerState`), shared by every open browser tab and saved per procedure name; the event selection and the window size live in the browser tab.
