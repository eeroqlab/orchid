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
  - [Step 7: Live Plotting](#step-7-live-plotting)
  - [Step 8: Following a Run in the Live Viewer](#step-8-following-a-run-in-the-live-viewer)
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
  - [Post-Experiment Analysis Overlay](#post-experiment-analysis-overlay)
  - [Experiment Browser](#experiment-browser)
  - [Background Monitoring](#background-monitoring)
  - [Custom Hooks](#custom-hooks)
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
  - [PostResult](#postresult)
  - [PlotSpec](#plotspec)
  - [PlotterBase](#plotterbase)
  - [DashPlotter / LivePlotter](#dashplotter--liveplotter)
  - [BrowseApp](#browseapp)
  - [ControlPanel](#controlpanel)
  - [Live Viewer (orchid-viewer)](#live-viewer-orchid-viewer)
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

Installing creates the `orchid-viewer` command for the [live viewer](#step-8-following-a-run-in-the-live-viewer). If you update orchid in an existing environment, run `pip install -e . --no-deps` once so the command appears (`python -m orchid.viewer` works without it).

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

Layer labels in a dimension named `"component"` let the `LivePlotter` select a layer by name with `y_col` or `z_col` (there the layers must be the first trailing axis) — see [Trace heatmap (VNA)](#trace-heatmap-vna) and [`z_col`](#z_col--column-extraction-for-heatmap-and-trace_heatmap-color-axis) below — and let `run.read("S21", component="mag")` pick one layer when reading the data back.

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

With `WriteMode.NONE` no output directory is created and no files are written. The plotter still receives all updates and shows a **NOT SAVING** badge in the header so the absence of recording is visually obvious.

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
- `metadata.yaml` gets the bench's metadata, `controllers` (the value and unit of every controller at that moment; `null` for one that cannot be read) and then `meta`, whose keys win. `procedure.yaml` says `kind: record`.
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

Every saved run records its times and fridge. As the run starts, `procedure.yaml` gets `started` and `fridge`, so even a run whose process died says when it began, and `metadata.yaml` gets `started`, `fridge` and the bench's and procedure's `metadata` (sample, operator, ...), so a run that is still going shows them in the [Data Browser](#data-browser-orchid-data). However it ends (completed, stopped, error or interrupted), `metadata.yaml` gets:

```yaml
fridge: bluefors
started: '2026-12-06T14:02:11+01:00'    # local time with its UTC offset, to the second
finished: '2026-12-06T14:07:43+01:00'
duration_s: 332.418                      # sweeps: measured by the runner; monitors: by zarro's writer
status: completed
points_written: 41                       # sweeps: grid points measured; monitors record count instead
```

`points_written` against `total_points` in `procedure.yaml` says how far a stopped or failed sweep got; the [Data Browser](#data-browser-orchid-data) shows it as "stopped · 20%". Runs from before it was recorded don't have it.

`open_run(path)` reads them back as `run.started` and `run.finished` (timezone-aware `datetime`s), `run.duration` (seconds), `run.status` and `run.fridge`. All but `fridge` come from zarro's reader (zarro 0.2.6 or newer); `duration` is `duration_s`, else `finished` − `started`. A run that never recorded its end has `started` (from `metadata.yaml`, which zarro writes as the run starts, else from `procedure.yaml`) and `finished = None`; runs from before these were recorded have `None` for all four. (The vault's own `date` attribute is when its metadata was last written, which is the end of the run, not its start.)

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

### Step 7: Live Plotting

Orchid provides built-in live plotting using a Dash server that opens in a **separate browser window**. The plots update in real time as data is acquired. Create a `DashPlotter` (or its alias `LivePlotter`) with one or more `PlotSpec` objects and pass it to the runner.

The plotter architecture separates data logic from the display backend: `PlotterBase` holds all figure-building and data-update code; `DashPlotter` adds the Dash/Werkzeug server on top.

#### Scenarios at a glance

Every combination of procedure type, readout kind, and plot style is covered. The table below shows what `PlotSpec` to write for each scenario. All `update_every` values are auto-resolved when left as `None` (the default).

| # | Procedure | `DataKind` | Plot type | `x` | `y` | `y_col` | `z` / `z_col` |
|---|-----------|------------|-----------|-----|-----|---------|---------------|
| 1 | 1D sweep | `SCALAR` | line | sweep param | readout name | — | — |
| 2 | 1D sweep | `TRACE` | line (col extraction) | sweep param | readout name | `int` or `str` | — |
| 3 | 1D sweep | `TRACE` | multi-line | sweep param | readout name | `[col1, col2]` | — |
| 4 | 1D sweep | `SCALAR` × N | multi-line (legacy) | sweep param | `[name1, name2]` | — | — |
| 5 | 1D sweep | `TRACE` | live_trace | **array** (e.g. freqs) | readout name | — | — |
| 6 | 1D sweep | `IMAGE` | live_trace (col) | **array** | readout name | `int` or `str` | — |
| 7 | 1D sweep | `IMAGE` | live_trace multi-col | **array** | readout name | `[col1, col2]` | — |
| 8 | 2D sweep | `SCALAR` | heatmap | inner param | outer param | — | readout / — |
| 9 | 1D sweep | `TRACE` | trace_heatmap | sweep param | **array** | — | readout / — |
| 10 | 1D sweep | `IMAGE` | trace_heatmap (col) | sweep param | **array** | — | readout / `str` or `int` |
| 11 | Monitor | `SCALAR` | line vs time | `"_time"` | readout name | — | — |
| 12 | Monitor | `TRACE` | line vs time (col) | `"_time"` | readout name | `int` or `str` | — |
| 13 | Monitor | `TRACE` | multi-line vs time | `"_time"` | readout name | `[col1, col2]` | — |
| 14 | Monitor | `TRACE` | live_trace | **array** | readout name | — | — |
| 15 | Monitor | `IMAGE` | live_trace (col) | **array** | readout name | `int` or `str` | — |
| 16 | Monitor | `SCALAR` × N | readout vs readout | readout name | readout name | — | — |
| 19 | 2D sweep | `TRACE` | heatmap + z_col | inner param | outer param | — | readout / `int` or `str` |

> **Runnable demos:** `examples/demo_plot_scenarios.py` contains one complete simulated experiment per scenario above.
> Run any of them with:
> ```
> python examples/demo_plot_scenarios.py <N>      # N = 1 … 19
> python examples/demo_plot_scenarios.py list     # print the menu
> ```

---

#### `y_col` — column extraction from TRACE and IMAGE readouts

`y_col` selects one or more channels from a non-scalar readout for use in **line** and **live_trace** plots. It has no effect on `SCALAR` readouts.

| `y_col` value | Behaviour |
|---------------|-----------|
| `None` (default) | Not used for SCALAR; use whole array for TRACE live_trace |
| `int` | Zero-based channel index |
| `str` | Layer name, looked up in the readout's `TrailingDim("component", values=[...])` (which must be the first trailing axis) |
| `[col1, col2, …]` | Multiple channels → one trace per channel on the same subplot |

For `TRACE` shape `(N,)`: `y_col` indexes elements → one scalar per sweep point → line plot.
For `IMAGE` shape `(N_ch, N_pts)`: `y_col` indexes the channel (first) axis → one spectrum per sweep point → live_trace.

```python
# Lock-in returning [X, Y] as TRACE shape (2,) — plot X component only
bench.add_readout("lockin", kind="trace", shape=(2,),
    trailing_dims=[TrailingDim("component", values=["X", "Y"])], get_func=lockin.read_xy)

plotter = LivePlotter([PlotSpec(x="Vgt", y="lockin", y_col="X")])

# Same readout, plot both components as two traces in one subplot
plotter = LivePlotter([PlotSpec(x="Vgt", y="lockin", y_col=["X", "Y"])])

# VNA returning (freq, mag, phase) as IMAGE shape (3, N_freq) — live spectrum
bench.add_readout("vna", kind="image", shape=(3, 1601),
    trailing_dims=[TrailingDim("component", values=["freq", "mag", "phase"])], get_func=vna.get_trace)

plotter = LivePlotter([PlotSpec(x=flist, y="vna", y_col="mag")])
```

#### `z_col` — column extraction for heatmap and trace_heatmap color axis

`z_col` selects one element or channel from a non-scalar readout for the color (z) axis. The same `int`/`str` semantics as `y_col` apply.

| Plot type | Readout kind | `z_col` behaviour |
|-----------|--------------|-------------------|
| `trace_heatmap` | `TRACE` | Not needed — the whole 1D array IS the y-axis; `z_col` is ignored |
| `trace_heatmap` | `IMAGE` | Selects which channel (row) becomes the color column; without it row 0 is used, with a warning |
| `heatmap` | `SCALAR` | Not applicable |
| `heatmap` | `TRACE` | Selects which element of the 1D trace becomes the cell color. Defaults to index `0` when `None` |

```python
# trace_heatmap — IMAGE readout, pick the magnitude channel
plotter = LivePlotter([
    PlotSpec(x="Vgt", y=flist, z="vna", z_col="mag"),
])

# heatmap — TRACE readout, pick element by name per cell
bench.add_readout("lockin", kind="trace", shape=(2,),
    trailing_dims=[TrailingDim("component", values=["X", "Y"])], get_func=lockin.read_xy)

# Default update_every="sweep": one full row written per inner sweep
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="fac", z="lockin", z_col="X"),
    PlotSpec(x="Vgt", y="fac", z="lockin", z_col="Y"),
])

# update_every="point" also works: each cell fills as the data arrives
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="fac", z="lockin", z_col="X", update_every="point"),
    PlotSpec(x="Vgt", y="fac", z="lockin", z_col="Y", update_every="point"),
])
```

**Demo:** `python examples/demo_plot_scenarios.py 19`

---

#### 1D sweep — line plot

```python
from orchid import LivePlotter, PlotSpec

plotter = LivePlotter([PlotSpec(x="Vgt", y="lockin_X")])
runner.run(proc, plotter=plotter)
```

#### 2D sweep — heatmap

For 2D scans, specify `x` (inner/fast sweep), `y` (outer/slow sweep), and `z` (readout for color). The heatmap fills row-by-row as each inner sweep completes:

```python
plotter = LivePlotter([PlotSpec(x="fac", y="Vgt", z="lockin_X")])
runner.run(proc_2d, plotter=plotter)
```

#### Multiple subplots

```python
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="lockin_X"),
    PlotSpec(x="Vgt", y="lockin_Y"),
])
runner.run(proc, plotter=plotter)
```

#### Multiple traces in one subplot

**Two named readouts (both SCALAR):**

```python
plotter = LivePlotter([
    PlotSpec(x="Vgt", y=["lockin_X", "lockin_Y"]),   # overlay on one subplot
])
```

**One TRACE readout, multiple columns via `y_col`:**

```python
# Lock-in returns [X, Y] as a single TRACE readout
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="lockin", y_col=["X", "Y"]),
])
```

Mix single and multi-trace subplots freely:

```python
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="lockin", y_col=["X", "Y"]),   # XY on top
    PlotSpec(x="Vgt", y="temperature"),                  # temperature below
])
```

#### Heatmap colorscale

Override the default colorscale per subplot with the `colorscale` argument
(any Plotly colorscale name or custom list). Leave it as `None` to use the
active template default (set by `apply_theme`):

```python
plotter = LivePlotter([
    PlotSpec(x="fac", y="Vgt", z="lockin_X", colorscale="RdBu_r"),
    PlotSpec(x="fac", y="Vgt", z="lockin_Y", colorscale="Viridis"),
])
```

#### Live trace (VNA / spectrum at each step)

When `x` is a fixed array (e.g. a frequency list), the plot type auto-detects as `live_trace` — a line plot whose y values are **overwritten** at each sweep step to show the most recent trace.

```python
flist = np.linspace(4e9, 8e9, 1601)

# Plain TRACE readout (1D array) — whole spectrum shown, no y_col needed
bench.add_readout("mag", kind="trace", shape=(1601,), get_func=vna.get_magnitude)
plotter = LivePlotter([PlotSpec(x=flist, y="mag")])

# IMAGE readout (freq, mag, phase) — select one channel with y_col
bench.add_readout("S21", kind="image", shape=(3, 1601),
    get_func=vna.get_trace, trailing_dims=[TrailingDim("component", values=["freq", "mag", "phase"])])
plotter = LivePlotter([PlotSpec(x=flist, y="S21", y_col="mag")])

# Show magnitude and phase in separate subplots simultaneously
plotter = LivePlotter([
    PlotSpec(x=flist, y="S21", y_col="mag"),
    PlotSpec(x=flist, y="S21", y_col="phase"),
])
runner.run(proc_power_sweep, plotter=plotter)
```

#### Trace heatmap (VNA)

When `y` is a fixed array (e.g. frequencies) and `x` is a sweep parameter, the plot auto-detects as `trace_heatmap` — a heatmap that **accumulates** one column per sweep step. The x-axis is the sweep parameter and the y-axis is the fixed array.

```python
flist = np.linspace(4e9, 8e9, 1601)

# Plain TRACE readout — no z_col needed
bench.add_readout("mag", kind="trace", shape=(1601,), get_func=vna.get_magnitude)
plotter = LivePlotter([PlotSpec(x="vna_power", y=flist, z="mag")])

# IMAGE readout — pick the magnitude channel with z_col
bench.add_readout("S21", kind="image", shape=(3, 1601),
    get_func=vna.get_trace, trailing_dims=[TrailingDim("component", values=["freq", "mag", "phase"])])
plotter = LivePlotter([
    PlotSpec(x="vna_power", y=flist, z="S21", z_col="mag"),
])
runner.run(proc_power_sweep, plotter=plotter)
```

> **Note on axes:** `x` is the sweep parameter — it maps to the *x-axis* of the heatmap (each step adds a new column). `y` is the fixed array — it maps to the *y-axis*. This matches how VNA waterfall plots are normally displayed (frequency on y, power on x, color = magnitude).

Combine `live_trace` and `trace_heatmap` in one plotter for a complete VNA dashboard:

```python
plotter = LivePlotter([
    PlotSpec(x=flist, y="S21", y_col="mag"),               # current trace
    PlotSpec(x="vna_power", y=flist, z="S21", z_col="mag"), # waterfall
])
runner.run(proc_power_sweep, plotter=plotter)
```

#### Plotting against time

When `x="_time"`, the x-axis shows elapsed time starting from zero. The axis label auto-scales: seconds (s) for < 2 min, minutes (min) for < 2 hr, hours (hr) beyond that.

```python
# Scalar readout vs time
plotter = LivePlotter([PlotSpec(x="_time", y="temperature")])
runner.run_monitor(monitor, plotter=plotter)

# TRACE readout — extract one component vs time
plotter = LivePlotter([PlotSpec(x="_time", y="lockin", y_col="X")])

# TRACE readout — plot both components as two rolling lines
plotter = LivePlotter([PlotSpec(x="_time", y="lockin", y_col=["X", "Y"])])

# IMAGE readout — live spectrum (single channel) that refreshes every sample
plotter = LivePlotter([PlotSpec(x=flist, y="vna", y_col="mag")])
runner.run_monitor(monitor_vna, plotter=plotter)

# TRACE readout — live spectrum (whole array) that refreshes every sample
plotter = LivePlotter([PlotSpec(x=flist, y="mag")])
runner.run_monitor(monitor_vna, plotter=plotter)
```

**Readout vs readout** — when `x` is a readout name (not `"_time"` and not an array), each sample plots `(x_readout, y_readout)` as a trajectory point. Both readouts must be measured each sample. Useful for IQ plots and Lissajous-style traces:

```python
# Lock-in X vs Y — traces a circle in IQ space as the resonance is swept
plotter = LivePlotter([PlotSpec(x="lockin_X", y="lockin_Y")])
runner.run_monitor(monitor, plotter=plotter)
```

With background mode — change parameters while monitoring:

```python
plotter = LivePlotter([PlotSpec(x="_time", y="lockin_X")])
runner.run_monitor(monitor, plotter=plotter, background=True)

# In the next cell:
bench["Vgt"] = 0.5   # change gate voltage while monitoring

# When done:
data_dir = runner.stop_monitor()
```

#### `update_every` — when the plot refreshes

`update_every` controls which runner event triggers a plot update. The default (`None`) is **auto-resolved** from the plot type and sweep depth:

| Plot type | Default `update_every` |
|-----------|------------------------|
| `line` | `"point"` |
| `live_trace` | `"point"` |
| `trace_heatmap` | `"point"` |
| `heatmap` (2D) | `"sweep"` |
| `heatmap` (3D+) | `"plane"` |

Override when needed:

```python
# Save per sweep (fast I/O), but plot every point (real-time visual)
proc = Procedure(..., write_mode=WriteMode.SWEEPWISE)
plotter = LivePlotter([PlotSpec(x="Vgt", y="sig")])          # auto → "point"
runner.run(proc, plotter=plotter)

# Explicitly slow the plot refresh down to once per inner sweep
plotter = LivePlotter([PlotSpec(x="Vgt", y="sig", update_every="sweep")])

# Multiple subplots with different update rates
plotter = LivePlotter([
    PlotSpec(x="Vgt", y="lockin_X"),                         # auto → "point"
    PlotSpec(x="fac",  y="Vgt", z="lockin_X"),               # auto → "sweep"
])
```

| `update_every` value | Updates on |
|----------------------|------------|
| `"point"` | Every measurement point |
| `"sweep"` | Each inner sweep completion |
| `"plane"` | Each 2D plane completion (3D scans) |
| `None` (default) | Auto-determined from plot type and sweep depth |

Note that `update_every` is **independent** of `write_mode` — you can save data in large batches while still seeing every point appear live.

#### Custom update function

When `update_func` is set on a `PlotSpec`, the default line/heatmap logic is skipped entirely. Your function is called every time a matching event fires:

| Argument | Type | Description |
|----------|------|-------------|
| `fig` | `dict` | The Plotly figure dict. `fig["data"][0]` is the first trace. |
| `index` | `tuple` | Current sweep index, e.g. `(3,)` for 1D, `(2, 5)` for 2D. Monitor: `sample_idx` (int). |
| `data` | `dict` | Readout name → value(s) just measured. |

```python
import numpy as np

def plot_s21_mag(fig, index, data):
    s21 = data["S21"]
    fig["data"][0]["y"] = (20 * np.log10(np.abs(s21))).tolist()

plotter = LivePlotter([PlotSpec(x="freq", y="S21", update_func=plot_s21_mag)])
runner.run(proc, plotter=plotter)
```

#### Configuration

```python
plotter = DashPlotter(
    [PlotSpec(x="Vgt", y="sig")],
    port=8050,            # Dash server port (default 8050)
    height=400,           # pixels per subplot row
    width=800,            # figure width
    open_browser=True,    # auto-open browser tab
    update_interval=500,  # poll interval in ms (default 500)
    theme="orchid",       # UI colour theme (see below)
    rail_readouts=["T_mc"],            # scalar readouts shown in the side rail
    instrument_info={"SR830": "GPIB::8"},  # instrument labels in the side rail
)
```

The Dash server runs on a background daemon thread. After the experiment completes, the plot freezes (zoom/pan preserved) but the server stays alive for inspection. Free the port when done with:

```python
plotter.stop()
```

A `DashPlotter` can be reused across experiments — `setup()` resets all state without restarting the server:

```python
plotter = DashPlotter([PlotSpec(x="Vgt", y="sig")])

runner.run(proc1, plotter=plotter)  # first experiment
runner.run(proc2, plotter=plotter)  # fresh plot, same browser tab
```

#### Early browser open

Call `prepare(proc)` before the runner to start the server (and, with `open_browser=True`, open the browser tab) while instruments warm up or pre-checks run:

```python
plotter = DashPlotter([PlotSpec(x="_time", y="lockin_X")], open_browser=True)
plotter.prepare(monitor)      # server starts, browser opens now

# ... instrument warmup, baseline checks, etc. ...

runner.run_monitor(monitor, plotter=plotter)   # runner detects prepare() was called,
                                               # skips setup, resets elapsed timer
```

The elapsed timer always starts from the true experiment start, not from when `prepare()` was called.

#### Themes

Six built-in colour schemes, switchable live from the **Appearance** menu in the browser:

| Key        | Name       | Style                    |
|------------|------------|--------------------------|
| `orchid`   | Orchid     | Default · light · warm (cream, deep green; gold only for attention) |
| `orchid-dark` | Dark Orchid | The same palette on black · gold accent, green for live, amber for attention |
| `t1000`    | T1000      | Braun homage · warm cream |
| `vitsoe`   | Vitsœ      | Office calm · oxblood    |
| `modern`   | Functional | Modern neutral · green   |
| `console`  | Console    | Dark lab · amber         |

```python
plotter = DashPlotter([PlotSpec(x="Vgt", y="sig")], theme="console")
```

#### Side rail

When sweeps are defined, a side panel shows sweep parameters automatically. Additional readouts and instrument labels can be added:

```python
plotter = DashPlotter(
    [PlotSpec(x="Vgt", y="lockin_X")],
    rail_readouts=["T_mc", "pressure"],          # live scalar values
    instrument_info={"SR830": "GPIB::8", "Keithley 2400": "USB0::..."},
)
```

`rail_readouts` must be `DataKind.SCALAR` readouts registered on the bench.

#### Snapshot

The **Snapshot** button in the header captures the full browser page (plots, header, and rail) as a PNG and downloads it immediately. No server-side dependencies — the capture runs entirely in the browser via `html2canvas`.

### Step 8: Following a Run in the Live Viewer

The **live viewer** is a separate program that plots your experiment while it runs. Your notebook or script keeps owning the bench and running the experiment; the viewer is a second window that only *listens*. It never reads files, so it costs the experiment nothing and keeps working when the notebook is busy.

There are three things to do, in this order (the order does not matter, the viewer connects by itself):

```python
# doc-test
bench.serve()                                   # in your notebook or script, once per session

proc = Procedure(name="gate_sweep", bench=bench,
                 sweeps=[Sweep("Vgt", np.linspace(0, 1, 101))], readouts=["signal"])
ExperimentRunner().run(proc)                    # the viewer follows it; no plotter argument needed
```

```bash
orchid-viewer                                   # in a terminal; opens http://127.0.0.1:8054
```

`bench.serve()` starts a small server inside your process (see [Architecture](#live-endpoint-and-viewer)). From then on **every run of that bench is streamed to the viewer**: sweeps, monitors, successful or not. If you run an experiment without calling `bench.serve()`, orchid prints a one-line hint the first time.

> **Not seeing `orchid-viewer`?** The command is created when the package is installed. After updating orchid run `pip install -e . --no-deps` once, or use `python -m orchid.viewer`, which does the same thing.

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

Each tab shows **one run at a time**: the live one, or an earlier run the viewer still holds in memory (next section). The viewer never reads saved data. Use [`BrowseApp`](#browseapp) or the zarro reader for older runs.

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

* **+ Add plot** (next to the card's title, or in an empty slot of the layout) opens a small form, filled in from the top: **Plot type** (*Line*, *Multi-line* or *Heatmap*), **Readout**, **Component** (only for a readout with a `"component"` dimension), **X axis** and, for a heatmap, **Y axis** (for a multi-line plot, **One line per**), each with an *index* toggle, **Show** (the time window) when time is on an axis, **Colours** for a heatmap or a multi-line plot, and, for a multi-line plot, **Lines** (*waterfall* and its *spacing*). *Add* closes the form once the plot is added.
* The **⋯** menu at the end of a plot's row in the Plots list has **Edit…** (the same form for that plot), **Duplicate** (a copy right after it, to try other settings) and **Remove**. When editing, **Apply** changes the plot and keeps the form open (the button reads *✓ Applied* until you change a field), so you can try several settings in a row; **Close** puts the form away.
* **Removing a plot** is immediate, while a run goes too (nothing stops the live plots to ask): a note at the bottom offers **Undo** for 8 seconds and puts the plot back where it was.

There are three plot types: a **line** draws the readout's value against x, a **multi-line** plot draws one line against x for each value of y, and a **heatmap** draws the value against x and y. What can go on x and y depends on the run and the readout:

| Run | Choices for x and y |
|-----|---------------------|
| sweep | every controller swept (both controllers of a parametric sweep), the readout's own dimensions (`freq`, a camera's `x` and `y`; unnamed ones are `index`, or `row` and `column`), then two sweep axes stacked into one (`Vsd ▸ Vgt`) |
| monitor | `time`, then the readout's own dimensions |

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

**Colours.** A heatmap uses its theme's colour scale until you pick another in **Colours**. On *Orchid* and *Dark Orchid* that is a diverging green–cream–gold (green–dark–gold on Dark Orchid) for all data: centred on 0 when the data has both signs, so zero gets the middle colour, otherwise spread over the data's range. The maps: Viridis, Cividis, Inferno, Magma, Plasma or Greys (sequential, for a magnitude), RdBu or Balance (diverging, for signed data), Twilight (cyclic, for a phase). *reverse* flips the scale; *centre on 0* makes the colour range symmetric around zero, so zero always gets the middle colour (white on RdBu) — use it with the diverging maps; on data that is all positive it only uses the upper half of the scale. The choice is per plot and saved with the layout. On the dark *console* theme, maps whose low end is near black (Inferno, Magma) blend into the background where the data is low.

**Components.** A readout with a trailing dimension named `"component"` (at any position: `S21` with `mag` and `phase`, a lock-in with `X` and `Y`) shows one component at a time; pick it in the **Component** field. Axis titles and colour bars use the component's own unit from `data_units`, e.g. `S21 · mag (dB)`. A dimension of labels with another name is an ordinary dimension: labelled ticks on an axis, or a slider, with the chosen label shown next to its slider.

**Index.** Tick *index* next to X or Y to draw that axis against the point number instead of its coordinate values (titles say `freq index`, `Vgt index`). Use it when the values are missing, change from run to run, or are stored as a component of the data rather than as an axis (an old `["f", "mag", "phase"]` image, where the frequency is itself a component: plot `mag` against the index, or `f` as its own component). Time has no index option.

Plot type, component, axes, index choices, pins, window, colours and the waterfall are saved with the layout. A derived value (the minimum of a trace, a ratio of two components) is still a [virtual readout](#virtual-readouts):

```python
bench.add_virtual_readout("S21_min", sources=["S21"], transform=lambda d: float(d["S21"][0].min()), unit="dB")
```

List the image too (`readouts=["S21", "S21_min"]`): a virtual readout's sources must be recorded. The `images`, `vna_scan`, `camera` and `layers` scenarios of the examples show all of this.

**Sliders and "Latest".** Every dimension a plot does not show gets a slider under the plot's title, one line each, with the value it selects next to it. A sweep axis (and a monitor's time) also gets a **Latest** checkbox (its tooltip says *Follow the latest row*, or *sample*): ticked, the slider moves with the newest row and the plot follows it; dragging the slider unticks it and pins the plot to that row; ticking it again jumps back to the newest row. A sweep axis's slider reaches only as far as the rows measured so far. A readout's own dimension (`freq`) cannot follow: its slider starts at the first point. While the run goes, a line marks its newest point with a dot in the theme's live colour. The title's tooltip says where all the slices are at once, for example `B = 0.5 T · Vsd = 2 mV (latest) · freq = 6e+09 Hz`. A plot never spills out of its card: in a small layout slot the slider bar scrolls first, then the plot gets smaller.

**Layouts are remembered per procedure name.** Every change is saved in `~/.orchid/viewer/` (or `$ORCHID_HOME/viewer/`), so the next run with the same name opens your plots. Plots that do not fit the new run (a readout or axis that is gone, a sweep plot for a monitor) are left out with a note at the top of the Plots card (a layout that could not be saved is reported there too); if none fit, the defaults are used. No message is ever inserted above the plots, so the page never shifts under you: run state is in the header, connection details behind the status, notes about plots in the Plots card, and one-off messages at the bottom. Hidden readouts in the rail are saved the same way.

#### Monitor runs: the Events card

During a monitor run, every controller change you make (`bench["Vgt"] = 0.5`, from a hook or from the next notebook cell) is an **event**. The viewer shows them in two places:

* a **strip above every line against time**: one marker per event (a diamond for a setpoint, ▲ for ON, ▽ for OFF), one colour per controller; hover for the value and time;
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

`examples/live_viewer_scenarios.py` runs simulated experiments built to exercise the viewer: 1D, 2D (snake), 3D with sliders, parametric axes, traces, images with components, camera frames, a lock-in's components, monitors with traces and events, a slow run to try Stop, a failing run, and a stress test. In one terminal:

```bash
python examples/live_viewer_scenarios.py list
python examples/live_viewer_scenarios.py events        # or: cube, heatmap, long, playlist, ...
```

and `orchid-viewer` in another. Options: `--repeat`, `--speed 0.2`, `--quick`, `--stop-after 5`, `--wait 10`.

#### Limits and troubleshooting

* **Same machine only.** The endpoint listens on localhost. There is no remote viewer yet.
* **One bench, one endpoint, one run at a time** in the viewer.
* **Windows:** the exclusive port binding, the firewall prompt on the first `serve()`, and the permissions of the token file have not been verified there yet. macOS and Linux are tested.
* The old `DashPlotter` still works. The viewer needs no `plotter=` argument; if you pass one anyway it runs next to the viewer.

| What you see | Why, and what to do |
|--------------|--------------------|
| *Not connected. No endpoint found* | `bench.serve()` has not been called in the process that runs the experiment, or it is on another port. Print what it returned: `print(bench.serve().url)` and pass that to `--endpoint`. |
| *The server refused the connection: wrong token* | The viewer read a different `~/.orchid/token` (another user, or another `ORCHID_HOME`). Give it the right one with `--token`. The viewer does not retry. |
| `port 8765 is already in use` when serving | Another bench is serving on this machine, or an old session still is. Call `stop_serving()` there, or use `bench.serve(port=...)`. |
| `orchid-viewer: command not found` | `pip install -e . --no-deps`, or use `python -m orchid.viewer`. |
| The plots of an old run are still there | By design: the last run stays until the next one starts. |
| A plot asks to *choose one* of the components | The readout has a `"component"` dimension; pick one in **Edit** → *Component*. |
| A heatmap title says `freq binned ×3` | The heatmap had more than 250 000 cells, so neighbouring points of that axis are averaged; plot fewer points (a smaller stack, or one block) to see every point. |
| The x axis of a trace jumps from run to run | Its values change between runs; tick *index* next to the axis in **Edit**. |
| Plots saved before the line/heatmap form | Translated when the layout is loaded (a "current trace" becomes a line against the trace's axis, a "trace map" a heatmap, and so on) and saved in the new form at the next change. |
| A saved plot is missing, with a note | Its readout or axis is not in this run, so it was left out; add it again or *Reset layout*. |
| Stop seems to do nothing | The experiment stops after the current point (or monitor sample). A long single readout delays it. |
| The page misbehaves after upgrading orchid | Reload the browser tab; an open page keeps the old callbacks. |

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

Runs saved by older versions stored snake scans in visiting order, so their odd rows are reversed. New runs record `vault_layout: 2` in `procedure.yaml`; analysis code that flips odd rows by hand should only do so when that key is missing. `orchid.vault.open_run()` handles both. The vault itself also records the visiting order (`"scan": "snake"` or `"raster"` in its zarro manifest), so `zarro.open_vault(path).scan` and `.scan_order()` give it without orchid.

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
gates.apply_preset("pinchoff")
gates.apply_preset("pinchoff", ramp=True, steps=150)
gates.ramp_to_preset("near_pinchoff", steps=100, dt=0.01)

# Clean up
gates.delete_preset("wide_open")
```

Presets are **partial by design** — a preset that specifies only `P1` will only touch `P1` when applied; all other channels are left unchanged.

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

Presets are kept in memory and are **not** written to `bench.yaml` (which only stores the channel list). Save and reload them explicitly:

```python
gates.save("gates_presets.yaml")   # write to file
gates.load("gates_presets.yaml")   # merge into existing presets
```

#### Bench registration and save/load

`bench.add_gate_array()` registers the array; `bench.gate_arrays` gives access to all registered arrays. The channel list is saved in `bench.yaml` and restored on `Bench.load()` with empty presets:

```python
bench.save("bench.yaml")
bench = Bench.load("bench.yaml")
gates = bench.gate_arrays["gates"]  # channels restored, presets empty
gates.load("gates_presets.yaml")    # reload presets separately
```

---

### Controller Event Logging

While a background monitor is running, every `bench["param"] = value` call is automatically recorded as a timestamped event. Events are saved to `events.yaml` alongside the data when the monitor finishes.

```python
runner.run_monitor(monitor, plotter=plotter, background=True)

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

**Live plot integration:**

If a `DashPlotter` is passed with a `PlotSpec(x="_time", ...)`, each parameter change is shown in the event UI:

- A **diamond marker** appears in a thin strip above the plot, coloured per parameter.
- An **event log** entry appears in the side rail showing the timestamp, parameter name, and value.
- **Clicking** a diamond or a log row highlights it: a vertical guide line appears on the plot and the row is marked as selected. Shift-click to range-select; click again or press Esc to deselect.

```python
plotter = DashPlotter([PlotSpec(x="_time", y="lockin_X")])
runner.run_monitor(monitor, plotter=plotter, background=True)

bench["Vgt"] = 0.5   # diamond appears in the strip; event logged in the rail
```

Each parameter gets its own colour from the built-in palette, used for its diamonds and for its guide line when the event is selected.

If no events occurred during the run, no `events.yaml` is written.

---

### Post-Experiment Analysis Overlay

Run your own analysis after the sweep completes and overlay the results on the live plot — the Dash server keeps running after `runner.run()` returns.

```python
import numpy as np
from scipy.optimize import curve_fit
from orchid import DashPlotter, PlotSpec, PostResult, ExperimentRunner

plotter = DashPlotter([PlotSpec(x="Vgt", y="signal")], open_browser=True)
data_dir = runner.run(proc, plotter=plotter)

# ── Your analysis (load data, fit, etc.) ──────────────────────────────
import zarr
z = zarr.open(str(data_dir / "vault.zarr"))
x_data = z["Vgt"][:]
y_data = z["signal"][:]

def lorentzian(x, x0, w, amp):
    return amp / (1 + ((x - x0) / w) ** 2)

(x0, w, amp), _ = curve_fit(lorentzian, x_data, y_data, p0=[-0.5, 0.1, 1.0])
fit_x = np.linspace(x_data[0], x_data[-1], 400)
fit_y = lorentzian(fit_x, x0, w, amp)
ss_res = np.sum((y_data - lorentzian(x_data, x0, w, amp)) ** 2)
r2 = 1 - ss_res / np.sum((y_data - y_data.mean()) ** 2)

# ── Overlay results on the live plot ──────────────────────────────────
plotter.show_analysis([
    PostResult(
        name="Lorentzian Fit",
        traces=[{"x": fit_x, "y": fit_y, "name": "fit", "dash": "dot"}],
        vlines=[{"name": "peak",  "x": x0}],
        hlines=[{"name": "½ max", "y": amp / 2}],
        points=[{"name": "peak",  "x": x0, "y": amp}],
        boxes= [{"name": "FWHM",  "x0": x0 - w, "x1": x0 + w,
                                  "y0": 0.0,     "y1": amp / 2}],
        railpanel={"peak x": round(x0, 4), "FWHM": round(2 * w, 4), "R²": round(r2, 4)},
    ),
])
```

The plot updates in the browser within 500 ms. The rail shows the **Lorentzian Fit** section with sub-groups for VLines, HLines, Points, Boxes, and the KV rows from `railpanel`.

**Multiple results on different subplots:**

```python
plotter.show_analysis([
    PostResult(name="Fit",       subplot=0, traces=[...], railpanel={"R²": 0.997}),
    PostResult(name="Threshold", subplot=1, hlines=[{"name": "limit", "y": 3.0}]),
])
```

Each `PostResult` gets its own colour (auto-assigned from the palette) and its own collapsible section in the rail. Calling `show_analysis()` again replaces the overlay entirely — safe to call in a loop while iterating fits.

**Demo:** `python examples/demo_plot_scenarios.py 17`

---

### Experiment Browser

`DashPlotter.browse()` opens a standalone gallery that scans a directory tree for all saved experiment runs and displays them in a two-panel Dash app — a scrollable sidebar on the left and the full interactive figure on the right. It requires no zarr dependency: every figure is loaded from the `figure.json.gz` snapshot written at run time.

```python
from orchid import DashPlotter

browser = DashPlotter.browse("~/experiments/")
# Browser opens at http://localhost:8053 showing all runs under ~/experiments/
```

The left sidebar lists every experiment found under the root directory, sorted newest-first. Each entry shows the experiment name, date/time, and elapsed duration. A real-time search box filters by name or path as you type. Experiments that are currently live (their port is still serving) display a pulsing indicator.

Clicking an entry loads its figure into the right panel, together with the **event log** and **analysis overlays** that were active when the experiment ended — both are restored from the saved `plotter_config.yaml` (the runner saves it as the run ends; overlays added with `show_analysis()` afterwards are kept only if you call `plotter.save(data_dir)` again). Event selection (click / shift-click / Esc) works exactly as in the live plotter.

```python
# Keep the browser running and inspect; shut it down when done
browser.stop()
```

**Opening on a different port** (e.g. alongside a live experiment on port 8050):

```python
browser = DashPlotter.browse("~/experiments/", port=8054)
```

**Switching themes:** The Appearance menu in the browser header works the same as in the live plotter; the selected theme applies to both the chrome and the loaded figure.

**Programmatic stop / restart:**

```python
browser = DashPlotter.browse("~/experiments/")
# ...
browser.stop()

# Calling browse() again on the same port auto-stops the previous instance:
browser = DashPlotter.browse("~/experiments/")
```

---

### Background Monitoring

Run monitoring in the background so you can change parameters from other cells:

```python
runner = ExperimentRunner()
plotter = LivePlotter([PlotSpec(x="_time", y="lockin_X")])

# Cell 1: start
runner.run_monitor(monitor, plotter=plotter, background=True)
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
- **Numeric input** — free-type value, respects `min`/`max` when limits are set
- **Step chips** — click to change the active step size (auto-computed from range)
- **Nudge buttons** — `−` / `+` bump the value by the active step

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
| **FAULT** | Off — no errors; pulsing red — last instrument write threw an exception (clears on next successful write) |

#### Programmatic set

`panel.set()` is safe to call from any thread:

```python
panel.set("Vgt", 0.5)
```

#### Stopping

```python
panel.stop()
print(panel.is_running)  # False
```

#### Integration with live plots

Because `panel.set()` writes via `bench[name] = val`, every change fires the bench event log automatically. If a `DashPlotter` with `x="_time"` is running alongside, parameter changes appear as diamond markers in the event strip and entries in the event log, without any extra wiring.

```python
plotter = LivePlotter([PlotSpec(x="_time", y="lockin_X")])
runner.run_monitor(monitor, plotter=plotter, background=True)

panel = ControlPanel(bench)
panel.start()
# Adjust Vgt in the browser → a diamond appears in the live plot's event strip
```

### Live Viewer Recipes

All of these assume `bench.serve()` has been called and `orchid-viewer` is running (see [Step 8](#step-8-following-a-run-in-the-live-viewer)).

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
from orchid.endpoint.client import LiveClient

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

**`add_controller(name, instrument=None, attr=None, get_func=None, set_func=None, unit=None, limits=None, limit_policy=LimitPolicy.WARN) -> None`**

Register a control parameter. `instrument` can be an `InstrumentAdapter` object or the string name of a registered instrument. `limits` is an optional inclusive `(lo, hi)` range and `limit_policy` controls clamp, raise, or log behavior.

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

Print a compact table of all entries that need manual re-registration after `load()`. Each row shows the name, kind (`instrument` / `controller` / `readout`), reason it was skipped, metadata (unit, limits, shape), and a source hint. Source strings are truncated to the first line by default; pass `full_source=True` to print them in full.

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

#### Methods

| Method | Signature | Description |
|--------|-----------|-------------|
| `get` | `(names=None) -> dict[str, float]` | Read all or a subset of channels from bench |
| `set` | `(values: dict) -> None` | Set channels immediately; events fire normally; limits checked |
| `ramp` | `(targets, *, steps=100, dt=0.01, log_events=True, start=None) -> None` | Interleaved linear ramp; events suppressed during ramp, one summary event per channel emitted at end |
| `aramp` | same args, `async def` | Async version; uses `asyncio.sleep` |
| `add_preset` | `(name, values=None, *, base=None, **overrides) -> None` | Store a preset — from explicit dict, inherited preset, or current state; per-channel keyword overrides applied last |
| `get_preset` | `(name) -> dict[str, float]` | Return a copy of a preset without applying it |
| `apply_preset` | `(name, *, ramp=False, **ramp_kwargs) -> None` | Apply a preset by setting or ramping |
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
| `bench.add_gate_array(name, channels)` | Create, register, and return a `GateArray` |
| `bench.gate_arrays` | `dict[str, GateArray]` of all registered arrays |
| `bench.suppress_events()` | Context manager to silence event logging for any bulk operation |
| `bench._fire_event(param, value)` | Fire one event entry unconditionally (for post-ramp summary) |

The channel list is written to `bench.yaml` under a `gate_arrays:` key on `bench.save()` and restored on `Bench.load()` with empty configs. Configs are saved separately with `gate_array.save(path)`.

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
| `snake`            | `bool`                      | `False`              | Alternate inner sweep direction             |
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

### PostResult

```python
from orchid import PostResult
```

Describes one post-experiment analysis result to overlay on a live plot after `runner.run()` completes. Pass a list of `PostResult` objects to `plotter.show_analysis()`.

| Argument     | Type                    | Default  | Description |
|--------------|-------------------------|----------|-------------|
| `name`       | `str`                   | required | Section header in the rail panel and label for this analysis |
| `subplot`    | `int`                   | `0`      | Default subplot index (0-based) for all elements. Individual elements can override with their own `"subplot"` key |
| `color`      | `str` or `None`         | `None`   | Colour for all elements. Auto-assigned from the built-in 8-colour palette by result index when `None` |
| `traces`     | `list[dict]` or `None`  | `None`   | Overlay line traces. Each dict: `{"x", "y", "name"?, "subplot"?, "dash"?, "width"?, "mode"?}` |
| `vlines`     | `list[dict]` or `None`  | `None`   | Vertical lines. Each dict: `{"name": str, "x": float, "subplot"?: int}`. A chip annotation with the name and x-value appears at the top of the subplot |
| `hlines`     | `list[dict]` or `None`  | `None`   | Horizontal lines. Each dict: `{"name": str, "y": float, "subplot"?: int}`. A chip annotation with the name and y-value appears at the left edge of the subplot |
| `points`     | `list[dict]` or `None`  | `None`   | Scatter points. Each dict: `{"name": str, "x": float, "y": float, "subplot"?: int}`. The list index (0, 1, 2…) is shown as a label on the plot marker |
| `boxes`      | `list[dict]` or `None`  | `None`   | Filled rectangles. Each dict: `{"name": str, "x0", "x1", "y0", "y1": float, "subplot"?: int}`. The list index is shown as a label at the box centre |
| `railpanel`  | `dict` or `None`        | `None`   | Arbitrary `{label: value}` rows shown at the bottom of the rail section |

All geometric elements (vlines, hlines, points, boxes, traces) work on any subplot type — line, heatmap, live_trace, or trace_heatmap — because they are drawn in axis coordinate space.

Calling `show_analysis()` a second time cleanly replaces the previous overlay.

**Example:**

```python
from orchid import PostResult

fit_x = np.linspace(-1.0, 0.0, 300)
fit_y = lorentzian(fit_x, x0=-0.40, width=0.08)

plotter.show_analysis([
    PostResult(
        name="Lorentzian Fit",
        traces=[{"x": fit_x, "y": fit_y, "name": "fit", "dash": "dot"}],
        vlines=[{"name": "peak",      "x": -0.40}],
        hlines=[{"name": "½ max",     "y": 0.50}],
        points=[{"name": "peak",      "x": -0.40, "y": 1.00}],
        boxes =[{"name": "FWHM",      "x0": -0.48, "x1": -0.32, "y0": 0.0, "y1": 0.5}],
        railpanel={"peak x": -0.40, "FWHM": 0.16, "R²": 0.998},
    ),
])
```

---

### PlotSpec

```python
from orchid import PlotSpec
```

Describes one subplot in a `LivePlotter`.

| Argument      | Type                               | Default   | Description                                      |
|---------------|------------------------------------|-----------|--------------------------------------------------|
| `x`           | `str` or `array-like`              | required  | **str**: sweep parameter name, readout name, or `"_time"` (monitor). **array**: fixed axis values (e.g. frequency list) — triggers `live_trace` auto-detection. |
| `y`           | `str`, `list[str]`, or `array-like`| required  | **str**: readout name. **list[str]**: multiple readout names overlaid on one subplot. **array**: fixed axis values (e.g. frequency list) — triggers `trace_heatmap` auto-detection. Heatmap: outer sweep parameter name (string). |
| `z`           | `str` or `None`                    | `None`    | Readout name for color values. Required for `"heatmap"` and `"trace_heatmap"`. |
| `y_col`       | `int`, `str`, `list`, or `None`    | `None`    | Column selector for TRACE or IMAGE readouts on `"line"` and `"live_trace"` plots: `int` = zero-based channel, `str` = layer name from the `"component"` trailing dimension, a list overlays several. `None`: the scalar itself, or the whole trace for `live_trace`. |
| `z_col`       | `int`, `str`, or `None`            | `None`    | Column selector for the color (z) axis. `int` = zero-based index. `str` = layer name looked up in the readout's `"component"` trailing dimension. `None` behaviour depends on context: ignored for `SCALAR`; uses the whole 1D array for `TRACE trace_heatmap`; defaults to column `0` for `TRACE heatmap`; for `IMAGE` readouts selects one channel/row (row 0, with a warning, when `None`). |
| `plot_type`   | `str`                              | `"auto"`  | `"line"`, `"heatmap"`, `"live_trace"`, `"trace_heatmap"`, or `"auto"` (infer from types of `x` and `y`). |
| `update_every`| `str` or `None`                    | `None`    | `"point"`, `"sweep"`, or `"plane"`; `None` chooses: `"point"` for line, live_trace and trace_heatmap, `"sweep"` for a heatmap (`"plane"` with three or more sweeps) |
| `update_func` | `callable` or `None`               | `None`    | Custom `(fig_dict, index, data) -> None`         |
| `colorscale`  | `str`, `list`, or `None`           | `None`    | Plotly colorscale name (heatmaps only). `None` uses the active template default. |

**Auto-detection rules** (when `plot_type="auto"`):

| `x`    | `y`    | procedure ndim | resolved type    |
|--------|--------|----------------|------------------|
| str    | str    | any, no `z`    | `line`           |
| str    | str    | ≥ 2, `z` set   | `heatmap`        |
| array  | str    | any            | `live_trace`     |
| str    | array  | any            | `trace_heatmap`  |

---

### PlotterBase

```python
from orchid import PlotterBase
```

Abstract base class for live plotters. Holds all figure-building and data-update logic — no server code. Subclass it to add a new display backend; you only need to implement three things:

```python
class MyPlotter(PlotterBase):
    def _start_server(self) -> None: ...   # start your server
    def stop(self, _silent=False) -> None: ...   # stop it
    @property
    def is_running(self) -> bool: ...      # check if alive
```

Override `on_data_changed()` to push updates to your server after each data write:

```python
    def on_data_changed(self) -> None:
        # e.g. increment a version counter that the browser polls
        self._data_version += 1
```

#### Lifecycle methods (called by the runner)

| Method / Property                              | Description                                                                 |
|------------------------------------------------|-----------------------------------------------------------------------------|
| `setup(proc)`                                  | Reset state, build figure dict, call `_start_server()` if not running      |
| `update_point(index, data, sweep_values)`      | After every measurement point                                               |
| `update_sweep(outer_index, data, sweep_values)`| After each inner sweep completes                                            |
| `update_plane(outer_index, data, sweep_values)`| After each 2D plane completes                                               |
| `update_monitor(sample_idx, data, timestamp)`  | After each monitor sample. `x="_time"` auto-scales to s/min/hr from zero.  |
| `notify_event(timestamp, param, value)`        | Add a diamond marker to the event strip and log entry to the rail sidebar   |
| `show_analysis(results)`                       | Overlay post-experiment analysis on the plot. No-op in base; `DashPlotter` overrides. See [`PostResult`](#postresult). |
| `finalize()`                                   | Freeze the plot: latch elapsed time, stop live updates. Server stays up.    |
| `stop()`                                       | *(abstract)* Stop server, free resources                                    |
| `is_running` *(property)*                      | *(abstract)* `True` if the server is running                                |
| `on_data_changed()`                            | Hook called after every write to `_fig_dict`. No-op in base; override for push/poll. |

#### Data helpers (available to subclasses)

| Method                                          | Description                                         |
|-------------------------------------------------|-----------------------------------------------------|
| `build_figure_dict(proc, n) -> dict`            | Build initial Plotly figure as a plain dict         |
| `dispatch(event, index, data, sweep_values)`    | Route update to matching subplots by `update_every` |
| `update_line(spec_idx, spec, index, data, sweep_values)` | Update a line trace buffer                        |
| `update_heatmap(spec_idx, spec, index, data)`   | Fill one row/cell of a heatmap                      |
| `update_live_trace(spec_idx, spec, data)`       | Overwrite a live trace                              |
| `update_trace_heatmap(spec_idx, spec, index, data)` | Fill one column of a trace heatmap              |
| `resolve_col(z_col, readout) -> int or None`    | Resolve `z_col` string/int/None to a column index   |
| `extract_col(raw, z_col, readout) -> ndarray`   | Extract one channel from a raw readout array        |
| `format_elapsed(seconds) -> (value, unit)`      | *(static)* Scale seconds to s/min/hr                |
| `unit_divisor(unit) -> float`                   | *(static)* Seconds per display unit                 |

#### Constructor parameters

| Argument          | Type                       | Default             | Description                          |
|-------------------|----------------------------|---------------------|--------------------------------------|
| `plots`           | `list[PlotSpec]`           | required            | Subplot specifications               |
| `height`          | `int`                      | `350`               | Height in pixels per subplot         |
| `width`           | `int`                      | `700`               | Figure width in pixels               |
| `open_browser`    | `bool`                     | `False`             | Open a browser tab when the server starts (otherwise the address is printed) |
| `max_display_pts` | `int`                      | `5000`              | Rolling window size for monitor line plots |

---

### DashPlotter / LivePlotter

```python
from orchid import DashPlotter   # preferred
from orchid import LivePlotter   # backward-compat alias: LivePlotter = DashPlotter
```

Concrete implementation of `PlotterBase` using a Dash/Werkzeug server. The browser polls for updates every `update_interval` milliseconds.

Adds these constructor arguments on top of `PlotterBase`:

| Argument           | Type              | Default    | Description                                              |
|--------------------|-------------------|------------|----------------------------------------------------------|
| `port`             | `int`             | `8050`     | Dash server port                                         |
| `update_interval`  | `int`             | `500`      | Browser polling interval in milliseconds                 |
| `theme`            | `str`             | `"orchid"` | Initial UI colour theme; switchable live in the browser  |
| `rail_readouts`    | `list[str]`       | `None`     | Scalar readout names to display in the side rail         |
| `instrument_info`  | `dict[str, str]`  | `None`     | `{name: detail}` entries for the Instruments rail group  |

All `PlotterBase` constructor arguments (`plots`, `height`, `width`, `open_browser`, `max_display_pts`) are also accepted.

Available `theme` values: `"orchid"` (default), `"t1000"`, `"vitsoe"`, `"modern"`, `"console"`.

#### Additional methods

| Method / Property | Description                                                                                     |
|-------------------|-------------------------------------------------------------------------------------------------|
| `prepare(proc)`   | Build the figure and start the server *before* calling the runner. See [Early browser open](#early-browser-open). |
| `stop()`          | Shut down the Dash server and free the port.                                                    |
| `is_running`      | `True` if the Dash server thread is alive                                                       |
| `set_run_info(data_dir, experiment_id=None)` | Called automatically by the runner to display the save path in the header. Pass `None` for `write_mode=NONE`. |
| `show_analysis(results)` | Overlay post-experiment analysis on the live plot. `results` is a `list[PostResult]`. See [Post-experiment analysis](#post-experiment-analysis-overlay). |
| `save(data_dir)`  | Save the complete figure, event log, analysis results, and plotter config to `data_dir`. Called automatically by the runner at experiment end. See [Static quickview](#static-quickview). |
| `DashPlotter.load(data_dir, *, port=8052)` | *(classmethod)* Reload a saved figure and serve it on `port` (`None`: the port it was saved with); a tab opens if the run used `open_browser=True`. Event log and analysis overlays are restored. See [Static quickview](#static-quickview). |
| `DashPlotter.browse(root_dir, *, port=8053, theme="orchid")` | *(classmethod)* Open a standalone experiment gallery for all runs under `root_dir`. Returns a `BrowseApp` instance. See [Experiment Browser](#experiment-browser) and [`BrowseApp`](#browseapp). |

**Reusable across experiments:** `setup()` resets figure state but keeps the server alive, so the browser reconnects without a page reload. Call `stop()` manually to free the port entirely.

#### Stop button

The header shows a **⏹ Stop** button in both sweep and monitor modes. Clicking it signals the measurement loop to stop after the current point completes, then freezes the plot — identical to the experiment finishing naturally. Collected data is saved with `status: "stopped"`. The plot remains interactive (theme switching, zoom/pan) and the server keeps running. The button changes to **✓ Stopped** and disables itself.

You can also stop a running sweep programmatically from code:

```python
runner.stop()   # sweep exits cleanly after the current point
```

#### Time axis formatting

When `x="_time"` is used (monitoring mode), the x-axis shows elapsed time from zero with auto-scaling units:

| Elapsed time | x-axis unit | Label      |
|--------------|-------------|------------|
| < 2 minutes  | seconds     | Time (s)   |
| < 2 hours    | minutes     | Time (min) |
| ≥ 2 hours    | hours       | Time (hr)  |

The label updates automatically. Existing data points are rescaled when the unit changes.

#### Event strip (monitor mode)

When a `DashPlotter` is used with a monitor procedure, every `bench["param"] = value` call fires an event that appears in two places:

- **Strip** — a row of coloured diamond markers above the plot, one per event. Each unique parameter name gets a distinct colour from the built-in 8-colour palette.
- **Event log** — a scrollable list in the side rail showing `MM:SS / param / value` for every event, newest first.

**Interaction:**
- Click a diamond or a log row to select it — a vertical guide line appears on the plot and the row highlights.
- Click again to deselect, or Shift-click a second row to range-select.
- Press Esc or click **Clear** to clear all selections.

The x-coordinates of diamonds and guide lines are kept in sync with the time axis unit (s → min → hr).

#### Usage

```python
from orchid import DashPlotter, PlotSpec

plotter = DashPlotter([PlotSpec(x="Vgt", y="lockin_X")])
runner.run(proc, plotter=plotter)
# Served at http://localhost:8050 (a tab opens with open_browser=True); plot freezes when run completes

plotter.stop()  # free the port when done (optional)
```

Requires `plotly` and `dash` (included in the default dependencies).

#### Post-experiment analysis overlay

After `runner.run()` returns, call `show_analysis()` to overlay fit curves, annotated lines, scatter points, and shaded regions on the existing live plot. The server is still running — the browser updates on the next 500 ms poll.

```python
data_dir = runner.run(proc, plotter=plotter)

fit_x, fit_y = compute_fit(data_dir)   # your analysis code

plotter.show_analysis([
    PostResult(
        name="Peak Fit",
        traces=[{"x": fit_x, "y": fit_y, "name": "fit", "dash": "dot"}],
        vlines=[{"name": "peak",  "x": x0}],
        hlines=[{"name": "½ max", "y": amp / 2}],
        points=[{"name": "peak",  "x": x0, "y": amp}],
        boxes= [{"name": "FWHM",  "x0": x0 - w, "x1": x0 + w,
                                  "y0": 0.0, "y1": amp / 2}],
        railpanel={"peak x": x0, "FWHM": 2 * w, "R²": r2},
    ),
])
```

**What appears on the plot:**

| Element  | Rendered as | Annotation |
|----------|-------------|------------|
| `traces` | Dashed overlay scatter | Legend entry |
| `vlines` | Dashed vertical line spanning subplot height | Chip at top: name + x-value |
| `hlines` | Dashed horizontal line spanning subplot width | Chip at left: name + y-value |
| `points` | Scatter markers with list-index text labels | — |
| `boxes`  | Filled rectangle (15 % opacity) with list-index label at centre | — |

**What appears in the rail:** A section per `PostResult`, showing sub-groups for each element type, individual entries with their coordinates, and any `railpanel` KV rows at the bottom. Chip and dot colours match the `color` assigned to that `PostResult`.

**Multiple results** stack as separate rail sections and can target different subplots:

```python
plotter.show_analysis([
    PostResult(name="Fit",  subplot=0, traces=[...], railpanel={"R²": 0.998}),
    PostResult(name="QC",   subplot=1, hlines=[{"name": "threshold", "y": 3.0}]),
])
```

Calling `show_analysis()` again replaces the entire previous overlay cleanly.

#### Static quickview

At the end of every run the runner automatically calls `plotter.save(data_dir)`, which writes two files into the experiment's data directory:

| File | Contents |
|------|----------|
| `plotter_config.yaml` | Plotter constructor args, `PlotSpec` list, internal bookkeeping (resolved types, trace offsets, monitor flag, elapsed time), event log, parameter colours, and post-experiment analysis results. Human-readable. |
| `figure.json.gz` | Complete Plotly figure dict — layout **and** all trace data — gzip-compressed. Self-contained; no zarr dependency at load time. |

To reopen any saved figure in a new notebook or script:

```python
from orchid import DashPlotter

plotter = DashPlotter.load("path/to/data_dir")
# serves the saved figure at http://localhost:8052 (a tab opens if the run used open_browser=True)
```

The plot opens in a frozen **Done** state — identical to how it looked when the experiment ended. Theme switching, zoom/pan, and event selection all remain interactive. The event log and any `show_analysis()` overlays that were present at experiment end are fully restored.

**Opening an old run while an experiment is live:**

```python
# live experiment already occupying port 8050
old = DashPlotter.load("path/to/data_dir", port=8051)
# serves it at http://localhost:8051, next to the live one
```

**Opening multiple old runs side by side:**

```python
r1 = DashPlotter.load("run_001", port=8051)
r2 = DashPlotter.load("run_002", port=8055)
```

**Replacing a previously loaded figure** (no `port` conflict handling needed):

```python
p = DashPlotter.load("run_001")
# ... browse ...
p = DashPlotter.load("run_002")   # auto-stops the previous server on port 8052
```

Repeated `load()` calls on the same port silently stop the previous server first — the browser tab refreshes automatically.

---

### BrowseApp

```python
from orchid import BrowseApp       # or: DashPlotter.browse(...)  → BrowseApp
```

Standalone experiment gallery server returned by `DashPlotter.browse()`. Scans a root directory tree recursively for saved experiment runs (identified by `plotter_config.yaml`) and renders them in a two-panel Dash interface.

Do **not** construct `BrowseApp` directly — use `DashPlotter.browse()`.

#### Constructor (internal — use `DashPlotter.browse()`)

| Argument   | Type            | Default      | Description                             |
|------------|-----------------|--------------|-----------------------------------------|
| `root_dir` | `str` or `Path` | required     | Root directory to scan                  |
| `port`     | `int`           | required     | TCP port for the gallery server (`DashPlotter.browse` passes 8053) |
| `theme`    | `str`           | `"orchid"`   | Initial UI colour theme                 |

#### Methods and properties

| Method / Property | Description |
|-------------------|-------------|
| `stop()` | Shut down the gallery server and free the port. |

#### UI layout

```
┌─ header ──────────────────────────────────────────────────────┐
│  Orchid  Experiment Browser            [Appearance ▾]         │
├─ sidebar ────────────────┬─ main ─────────────────────────────┤
│  Experiments  (42)       │  [name · date · elapsed · path]    │
│  ┌─ search ────────────┐ │  ┌─────────────────────────────┐   │
│  └─────────────────────┘ │  │                             │   │
│  ┌─ entry (selected) ──┐ │  │      figure.json.gz         │   │
│  │ MyExperiment        │ │  │                             │   │
│  │ 2026-05-21  04:32   │ │  │   (zoom / pan / hover)      │   │
│  └─────────────────────┘ │  │                             │   │
│  ┌─ entry ─────────────┐ │  └─────────────────────────────┘   │
│  │ ...                 │ │                                    │
│  └─────────────────────┘ │  [event log + analysis rail]       │
└──────────────────────────┴────────────────────────────────────┘
```

- **Sidebar** — sorted newest-first; a real-time search box filters by name or path.
- **Figure panel** — loads `figure.json.gz` from the selected experiment. Theme switching updates both chrome and plot immediately.
- **Rail** — shows the restored event log and `PostResult` analysis overlays. Event selection (click / shift-click / Esc) is fully interactive.
- **Live indicator** — entries whose port is still serving show a pulsing dot.
- **Auto-refresh** — sidebar rescans and updates every 4 s, picking up new experiments automatically.

#### Example

```python
from orchid import DashPlotter

browser = DashPlotter.browse("~/experiments/")
# Opens http://localhost:8053

browser.stop()   # shut down when done
```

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
| `read_only`         | `bool`                      | `False` | Show the controllers' values only: no sliders or set controls                    |
| `port`              | `int`                       | `8051`  | TCP port for the Dash server                                                     |
| `controllers`       | `list[str]` or `None`       | `None`  | Names to show; `None` shows all controllers in `bench`                           |
| `open_browser`      | `bool`                      | `False` | Open a browser tab automatically on `start()`                                   |
| `readback`          | `bool`                      | `True`  | Poll each controller's current value periodically and display on the LCD        |
| `readback_interval` | `int`                       | `2000`  | Readback poll period in milliseconds. Reads run in parallel via a thread pool.  |
| `steps`             | `dict[str, float]` or `None`| `None`  | Override the default active step size per controller (used by slider and nudge buttons) |

#### Methods and properties

| Method / Property   | Description                                               |
|---------------------|-----------------------------------------------------------|
| `start()`           | Start the setter thread and Dash server                   |
| `stop()`            | Drain the setter queue and shut down the server           |
| `set(name, value)`  | Queue a controller write. Safe to call from any thread.   |
| `is_running`        | `True` while the Dash server thread is alive              |

#### UI behaviour

- **Instrument tabs** — auto-generated from `ctrl.instrument.name`; controllers with no instrument appear under `"Custom"`. Clientside switching (instant).
- **Bounded controllers** (`limits` set) — vertical slider (sets on mouse release) + step chips + nudge `−`/`+` buttons + numeric input.
- **Unbounded controllers** — numeric input only.
- **Step chips** — 4 options auto-computed from the range; click to change the active step for slider snapping and nudge size. Override with `steps=`.
- **LCD readback** — 7-segment DSEG7 font; polled every `readback_interval` ms via a thread pool.
- **Limit warnings** — `⚠ NEAR LIMIT` (within 5 % of a bound) and `⚠ OUT OF LIMIT` displayed below the slider.
- **Last-value-wins** — if the same controller is changed multiple times before the setter thread drains, only the final value is applied.
- **Status LEDs** — PWR (always green), RUN (amber while queue has pending writes), FAULT (red on setter exception, clears on next success).
- **Appearance menu** — dark/light theme toggle + 6 accent colour swatches; persists via `localStorage`.

#### Event log integration

`ControlPanel` writes via `bench[name] = val`, which fires the bench event log. If a `LivePlotter` with `x="_time"` is running, every manual panel adjustment automatically appears as an annotated vertical line on the plot.

#### Dependencies

```bash
pip install dash
```

No `dash-daq` required.

---

### Live Viewer (orchid-viewer)

```bash
orchid-viewer [--port PORT] [--endpoint URL] [--token TOKEN] [--theme THEME] [--keep-runs N] [--no-browser]
python -m orchid.viewer ...            # the same, without the installed command
```

A web page (default `http://127.0.0.1:8054`) that follows the runs of a bench that called [`bench.serve()`](#bench). See [Step 8](#step-8-following-a-run-in-the-live-viewer) for the tour.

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

A panel is `PanelSpec(id, kind, title, readout, x=None, y=None, component=None, index_axes=(), slices={}, window=None, colormap=None, reverse=False, centre=False, waterfall=False, spacing=None)`. `x` and `y` are dimension ids: `axis:<controller>`, `dim:<name>` (the readout's own dimension; `dim:#<position>` without a name), `stack:<outer>,<inner>` (two sweep axes joined) or `time`. `component` is required for a readout with a `"component"` dimension and refused otherwise. `slices` pins sliders by the same ids (a sweep axis by the first controller on its dimension). `window` (seconds) needs time on an axis; time cannot be an index. `colormap` (one of `COLORMAPS`: Viridis, Cividis, Inferno, Magma, Plasma, Greys, RdBu, Balance, Twilight; None for the theme's scale), `reverse` apply to heatmaps and multi-line plots (the lines' colours), `centre` to heatmaps only; `waterfall` and `spacing` (a positive number in the readout's unit, None for automatic; needs `waterfall`) to multi-line plots only; an unknown name in a saved layout falls back to the theme's scale. A saved layout entry has these fields (format version 2); layouts of the earlier plot types (version 1, `axes` and `layer`) are translated on load.

### Data Browser (orchid-data)

```bash
orchid-data [ROOT ...] [--port PORT] [--workers N] [--no-browser] [--quiet]
python -m orchid.databrowser ...       # the same, without the installed command
```

A web page (default `http://127.0.0.1:8055`) for finding saved runs (the **Browse** screen) and plotting one (the **Plot** screen). Point it at one or more data roots laid out as `<root>/<date>/<fridge>/<run_id>/` (runs one or two levels down also list). It is a separate app from the live viewer and doesn't need a bench. It imports nothing from orchid outside `orchid.databrowser` and reads runs with its own reader, `orchid.databrowser.runs` (the same as `orchid.vault`), so it can become a package of its own, `orchid-databrowser` (import `orchid_databrowser`); `pip install orchid[data]` lists what it needs (Flask and plotly, besides zarro, zarr, numpy and pyyaml). The run folders it reads are described in `docs/data-format.md`. Its tests need no data of yours and no orchid outside it: they write the demo runs they use into a temporary folder for each test session (`tests/databrowser_data.py`, from the run list in `tests/databrowser_demo.json`: 20 runs over three days and two fridges, about 15 MB, in about a second), plus small sweeps and monitors of their own written the same way, and `tests/test_runner_to_viewer.py` checks that orchid's runner writes what those tests write.

- **Data roots:** the page remembers its roots. The open one is the card at the top of the left pane: its icon (a drive for local, stacked drives for a NAS), `parent/folder`, and under it `local · 2 roots` (for a NAS a green dot and `NAS`, or a grey dot and `offline`); hover it for the full path. Click it (or ↓ when it has focus) for the root menu: every root with its icon, name and kind, ✓ on the open one; ↑/↓ move, Enter opens a root, Esc closes. Add one with **Add root…** (the menu's last item; the field opens in the menu): paste a folder path (quotes from Finder or Explorer's "Copy as path", `~`, `file://` and a trailing slash are fine) and the page says what it found ("local · 3 days, 19 runs found"), or why it can't be added (no folder there, no permission, already a root, inside or around a root you have, a network share that didn't answer within 2 s). Remove one with **Remove** on its row in the menu (shown on hover, or Delete when the row has focus): that only forgets it, the folder and its thumbnails are left alone, its stars come back if it's added again, and **Undo** in the toast puts it back for 8 s. Each root shows as `parent/folder` (more levels if two read the same) with `local` or `NAS`; a NAS root that isn't mounted shows a grey dot and `offline` (the center says it isn't mounted and how to reconnect) and comes back by itself once it is. While the open root lists no runs, the days and the Show tracks are hidden. `ROOT`s on the command line are added to the remembered ones, never replace them; with none at all the page opens on "Add a data root". Adding and removing work only from the machine the App runs on.
- **Left:** top to bottom: the root card; **Starred** and **All days** with their counts (thousands with a thin space, `6 214`); the days; and **Show** at the bottom.
  - **Days**, newest first: `Today` and `Yesterday` with the weekday and date (`Wed 12-16`), then weekdays for the rest of the last seven days (`Monday 12-14`), then the date itself (`2026-12-09`), each with its run count. Under each day a strip of 24 bars, one per hour by the runs' start times (the time the run recorded, as the list shows it), each bar as tall as that hour's runs against the day's busiest hour, an empty hour a grey stub; hover a bar for `14:00–15:00 · 38 runs`, click it to choose the day and bring that hour's group to the top of the list. A click on a day chooses it and opens it to its fridges; a second click closes it again (the chevron only opens and closes, without choosing). The fridges each have their icon in the fridge's colour and its count; there is nothing below a fridge. Today is open the first time a root is shown; after that days stay open or closed as you left them (for this browser tab). About two weeks are listed at first; scrolling to the end of the list, or clicking `Earlier: 2026-12-02 … 11-02 ↓`, lists more. The days are a tree for the keyboard: ↑/↓ move, → opens a day (again: to its first fridge), ← closes it (on a fridge: back to its day), Enter does what a click does.
  - **Go to date** (the key beside `Days`) opens a month calendar inside the left pane, as wide as the root card (‹ › for months, Monday first). Days with runs are shaded by how many (darkest on the month's busiest day; the count on hover), days without are muted and can't be picked; today has a thin outline, the chosen day an orange ring. Picking a day lists down to it, opens and chooses it, and closes the calendar; arrows move between days with runs, Page Up / Page Down change the month, Esc closes.
  - **Show:** two sunken tracks, Type (`All 312 | Sweep 290 | Monitor 22`) and Status (`All | ● 296 | ● 11 | ● 5`, dots in the status colours, the names on hover), counting the chosen day or fridge, each count with the other track's choice applied. Arrow keys move along a track and choose.
  - One thing is chosen at a time: the chosen row has a light orange tint and a short orange bar on its left edge, rounded on its right side. The same mark shows the selected run in the list and the selected plot in the Plot screen's list.
- **Center:** for a day, or one fridge of it, the runs in groups by the hour they started (`14:00  38 runs`), newest hour first (oldest first with Oldest first), and within an hour by start time (the sort menu then offers Newest first and Oldest first, both by start time). The list is one card, and each group's heading is a row inside it, with no gap; the group heading stays at the top while its runs scroll under it. With all of a day's fridges in the list, each row shows its fridge under its run ID. Starred and All days list in sections per day and fridge, as before. The list draws only the rows on screen, so a day of several hundred runs scrolls smoothly, and thumbnails are asked for only for the rows shown. Each run is a row with a 120 × 40 preview strip, its name and grid, readouts, start time and duration, and size. The sort menu orders runs by run ID, newest or oldest first, or by start time. Back-to-back runs with the same procedure and grid fold into one series (`cube × 2`) that opens to show its runs; in an hour group a series folds per hour (a run belongs to the hour it started), so `vna_scan × 80` from 13:20 to 15:20 shows as three folds. A long series shows its newest five status squares and `+N`. Stopped and failed runs show how much was written.
- **Right:** the selected run: preview, grid, readouts and run details. The preview names its readout in a badge (`current · nA`, or what a derived preview shows, `s21 · mag, min over freq`); hover it for the data range. The path reads `root › path in the root`; hover it for the absolute path. At desktop widths this pane scrolls on its own with the run header pinned. The action row: **Open in Plot** (the Plot screen below; Enter) and four icon keys: Star, Copy path (the absolute path), **Copy Python** and Reveal in Finder / Show in Explorer (only when the page is open on the App's machine). Copy Python copies a few lines that open the run with zarro's `open_vault` when zarro reads it the same way (the vault records its structure and, for a snake scan, its visiting order: runs since zarro 0.2.6), else with the Data Browser's reader `orchid.databrowser.runs.open_run` (older snake runs in grid order, structure from `procedure.yaml`). Either gives the run's status and times. For example:

  ```python
  from zarro import open_vault
  run = open_vault(r"/data/2026-12-04/iceox/0001")
  # readouts: current (nA), spectrum (dB, freq)
  # axes: B (T, 5), Vsd (mV, 21), Vgt (V, 41)
  current = run.to_xarray("current")  # xarray.DataArray; run.read("current") gives numpy
  ```
- The URL holds the view (day, fridge, filters, selection, open series), so a link or a reload comes back to the same place. Keys: Tab to move, Enter to open in Plot, S to star.

#### Plot (1D workspace)

**Open in Plot** opens the run in the Plot screen (`/plot?root=<id>&run=<path>`). It plots runs with one sweep axis (both controllers of a parametric axis are offered) and monitors of numbers (against `time`, seconds from the first sample). A run where some readout has two or more dimensions (two sweep axes, one sweep axis and a trace, or a monitor's time and a trace) opens in the **2D workspace** below instead.

- **Plots (left):** a list of plots, each one quantity against another: a controller of the sweep axis, a scalar readout, or one component of a component readout (`lockin.X`); x can be a readout too (R against T). Trace and image readouts (`spectrum` against freq) are listed greyed, `trace · in 2D`. The run opens with one plot per plottable readout against the first controller (at most four). Rows read `Plot 1`, `Plot 2`, … with the Plot type's glyph in the plot's colour on the left and the description underneath (`current vs Vgt`, plus `· points`, `· lines` or `· both` when Draw as isn't Auto); the `⋯` menu has Edit…, Swap x and y, Duplicate, Move up/down and Remove. **+ Add plot** (a row under the list) adds a plot at once (the next readout not yet plotted, against the first controller) and opens the form on it; **Edit…** opens the form on an existing plot. Every pick in the form changes the plot right away; **Done** keeps the changes, **Cancel** (or Esc) puts the plot back as it was, or removes the new plot. The form is the live plotter's, the same in 1D and 2D. **Plot type** is a sunken track of four glyphs (*Line*, *Line cut*, *Multi-line*, *Heatmap*; the chosen one raised, its name at the right of the label line; arrow keys move between them; in 1D only Line: the others are greyed, "Needs two swept dimensions" on hover). Every other field is one sunken row with its name inside on the left, then the value, its unit on the right and a chevron (a read-only field has no chevron); its list opens as wide as the field, the chosen item pressed in with ✓. The fields: **Readout**, (each readout once; trace and image readouts greyed with their reason), **Component** (only for a readout with components, `lockin` → `X`, `Y`), then **X axis**, listing the Sweep axis (controllers, or `time`) and the Readouts, with a swap key (⇅), and under it a **Plot against index** checkbox (plot against the point number; the X field then shows `index`). ⇅ puts the sweep axis on y, and the Readout field then shows it; picking a readout puts one back. Then Colour (seven swatches: the Okabe–Ito blue, amber, pink, sky, green and vermilion, then ink; default the readout's colour, blue, amber and pink for the run's first three readouts, ink when y is the sweep axis) and Draw as (Auto: lines against the sweep axis, time or index; points with a faint line against a readout; points only for a derivative against a readout; a line of 25 points or fewer, lines and 5 px points). Picking for x what y shows swaps them; a swap turns index off.
- **Plots (center):** the run ID, a Live badge while the run is being written (the unmeasured part of the sweep axis hatched; data refreshes every second), and keys for **View** (a menu of three checkboxes: **Values under cursor** (H), the cursor line, dot and chips; **Selection outline** (O), a small orange tab on the left edge of the selected plot's data frame, and the short orange bar on its row in the list (the row's tint stays); **Raw data behind** (R), the unprocessed data in grey behind while the unit is unchanged; under a hairline, **Reset plots to defaults**, which puts plots, transforms, layout and view back to how a new run opens, Ctrl+Z undoing it), **Layout** (nine layouts: Single, 2 stacked, 2 side by side, 3 stacked, 1 over 2, 1 beside 2, 2 × 2, 3 side by side, 3 × 2; an empty slot is plain with a **+ Add plot** row in its middle, which does what the left pane's does, extra plots go below at full width; the layout fills the pane's height; a center narrower than 640 px stacks them), Reset zoom, **Export** (one PNG or SVG of all plots as laid out, without the selection outline, or a CSV with one column per plotted quantity, processed) and **Copy Python**. The frame wraps each plot's data area; every plot has axis labels that follow the processing (`dcurrent/dVgt (nA/V)`). Hovering picks the nearest measurement point and every plot marks the same point (← and → move it); chips show the value and x there, and the steps applied (the steps chip makes way for the value chip: top right, else bottom right, else shortened to `2 steps` with the full text on hover). Drag a box to zoom; plots with the same x zoom together; double-click resets. Click a plot anywhere (title, axes or data) to select it, as its row on the left does; a drag only zooms.
- **Right panel, one section at a time:** a menu at the top of the right panel picks the section shown under it: **Processing**, **Measurements**, **Pinned cuts** (only when the page has a map) and **Events** (only for a run with `events.yaml`), so a plain 1D sweep shows two. The open item is raised, with its icon in orange and its name; the others show the icon alone (hover for the name). ←/→ (Home/End) move between the items and Enter or Space opens one. The open tab names the section, so each section starts with one row: the selected plot on the left (`Plot 1 · current vs time`, muted) and the section's action on the right (Copy on Measurements, Clear all on Pinned cuts); on Events the row gives the count instead (`262 of 262 events`). Each section can use the panel's full height. The open section is remembered per run (in the URL and `workspace.json`, `panel`); one that doesn't apply (no map, no events) opens Processing. Two things switch it for you: the page's first pin opens Pinned cuts (later pins don't), and clicking a tick in an event strip opens Events. Switching never changes the selected plot or event.
- **Processing (right):** headed with the selected plot (`Processing · Plot 2 · current vs phase`). Steps belong to the plot: they apply to its y against its x (along the sweep axis when x is the sweep axis or time; against a readout x in measurement order, so a derivative against `phase` is dcurrent/dphase, with gaps where phase barely moves; against the point index with Index), and never to another plot or to x. With the sweep axis on y (after Swap) there is nothing to process; the steps come back when it is swapped again. Steps: Smooth (moving average, window 3–21), Subtract background (constant or linear fit on the outer N % of the x range at each end), Derivative (central differences), Normalize (to 0…1, unit `a.u.`), Offset / scale (`a·y + b`). **+ Add transform** adds a step, or under **Copy steps from**, replaces this plot's steps with a copy of another plot's (Plot 2, `2 steps`); **Duplicate** copies a plot with its steps. Each copy is the plot's own from then on. Toggle, reorder (drag a step by its grip, or Alt+↑/↓ on the focused grip), and open a step for its settings: sliders with the setting's name inside the track and the value on the right (drag anywhere on the track, or use the arrow keys), the background Model, and how Derivative and Normalize compute; changes apply while dragging.
- **Measurements:** of the selected plot. A switch per plot picks what to find: **Auto** (the point furthest from the baseline, up or down), **Peak** (the highest point) or **Dip** (the lowest); raw and processed are measured the same way. Rows: Peak at / Peak height (or Dip at / Dip depth, positive), FWHM (only against the sweep axis) and Baseline (median of the outer 15 % of points), with a Δ vs raw column when the plot has steps on and they keep the unit. On a derivative the rows are **Zero crossing** (the sign change nearest the raw peak or dip), **Max slope at**, **Max slope** (the largest |dy/dx|, signed) and Baseline, without the switch. Copy as tab-separated text (the header says `peak`, `dip` or `derivative`).
- **Preview in Browse:** Plot 1 is always the run's preview. When Plot 1 changes (its quantities, steps, or a reorder that puts another plot first), it and its steps go into `<run>/.orchid/preview.json` as `spec`, and Browse draws its thumbnail from it. Opening a run writes nothing. Going back to Browse (its tab, or the browser's Back) shows the new thumbnail; a Browse tab left open picks it up when you return to it.
- The page keeps its state (plots, steps, selection, cursor, zoom, layout, the View checkboxes) in the URL, so reload, Back and links keep the view. **The workspace is saved with the run**, in `<run>/.orchid/workspace.json` (about a second after a change, written atomically): plots (type, y, x, index, Draw as, colour, steps, Auto / Peak / Dip), layout, the View checkboxes, the open right-panel section and the selected plot; not the cursor, zoom or an open form or menu. Opening a run restores it (a URL with a state wins over the file; opening writes nothing); a saved plot whose quantity the run no longer has is skipped with a line under the run ID ("1 saved plot was skipped: `lockin.Y` isn't in this run"). When the run's folder can't be written, the View menu says so and changes last until the app is closed. Live runs are saved the same way. The Plot tab goes back to the run last opened in Plot, and Browse comes back with its selection, filters and scroll (both for this browser tab only). Ctrl+Z undoes the last change; Esc closes the form or goes back to Browse.

#### Plot (2D workspace)

A run where a readout has two or more dimensions (sweep axes or a monitor's time, plus the readout's own axes such as `freq`) opens in the 2D workspace. Anything not described here works as in 1D. A trace plots in a sweep of any number of axes: the cube's `spectrum` (B × Vsd × Vgt × freq) can be a map of any two of its dimensions (freq × Vgt, or Vgt × Vsd at one freq, or a stacked axis) with sliders for the others, a cut, a line or Multi-line. A monitor with a trace opens here too, with `time` (seconds from the first sample) as its sweep axis: its `spectrum` is a map of freq × time (a spectrogram), with cuts at one time or one freq, and its numbers (`current`, `phase`) are lines against time. Copy Python reads time as `run.time - run.time[0]`. Two traces with different frequency points keep their own axes (`freq` and `freq·vna`). A readout with two axes of its own, a 2-D trace per point such as a fast readout's gate × freq `(41, 801)` or a camera frame, works the same way: on a 1-axis sweep, `fastread` is a map of gate × freq at one sweep point (the sweep a slider), of Vsd × freq at one gate, or Vsd × gate at one freq, with cuts, lines and Multi-line per gate. An axis of text labels, `component` or any other (I/Q, re/im), gives one quantity per label (`s21.re`, `s21.im`; on the 1D page `iq.I`, `iq.Q` for a pair of numbers per point), each with its unit; Copy Python takes a label with `np.take(run.values('s21'), 0, axis=-2)`. An own axis stored without values (or a readout declared without axes, `dim0`) runs over the point index. The page reads a readout whole, so one of more than 25 M values (8 bytes each, about 200 MB) is listed under **Not yet** as "too large to plot yet (55 M values)", and a run with nothing else to plot says so in the middle ("Nothing here can be plotted yet: fastread (too large, 26 M values)."); reading only the part shown is planned (`src/orchid/databrowser/TODO.md`). Raw readouts are kept between requests up to 1 GB. Frequency coordinates in Hz show in GHz (or MHz) on ticks, chips, sliders, pins and typed values, and so do the CSV export (the unit is in each header) and Copy Python (`/ 1e9`).

- **Defaults:** a heatmap of the first readout with two swept dimensions over its two innermost axes (X the inner one), a line cut along each, and one slider per remaining axis, at its middle value. A cube (`current` over B × Vsd × Vgt) opens on `current · Vgt × Vsd` at B = 0.5 T; a VNA run on `s21.mag · freq × Vgt`. Components are listed per component (`s21.mag`, `s21.phase`).
- **Heatmap:** drawn cell by cell (no smoothing) under the plot's axes, with a colour bar on the right (its middle label, 0 on a signed map, is left out when it would sit within 14 px of an end label). **Auto colours**: both signs substantial (`min(-min, max) > 0.1 · max(|min|, |max|)`) → the signed map, symmetric around 0; mostly negative (`max ≤ 0.1 · |min|`, a magnitude in dB) → the magnitude map reversed, so near zero is light and a resonance is dark; otherwise light → dark over the range. The key above the bar sets the **range**: Auto, Full (min – max), Clip 1–99 % (ignores spikes), Symmetric around 0, Log (greyed unless every value is positive). Drag a handle on the bar for a custom range. **Colours** in the form is a dropdown (name on the left, a strip of the map on the right): Auto, then the live plotter's maps — Viridis, Cividis, Inferno, Magma, Plasma, Greys (sequential), RdBu, Balance (diverging; pick Symmetric around 0 for them) and Twilight (cyclic, for a phase). **Reverse colours** (a checkbox under it) flips the map, and the strips show it flipped. A saved workspace with a name it doesn't know opens with Auto.
- **Map cursor:** hovering the map moves a crosshair with a chip (`Vgt -0.4 V · Vsd 1 mV · 0.2259 nA`), and every cut follows it. Leaving the map hides the crosshair, the chips and the live cut lines; measurements at the cursor show `—`. Arrow keys move the cursor one point, Enter pins there, Delete unpins the nearest pin. Opening a run puts the cursor in the middle. The cursor isn't saved.
- **Pins:** click the map to pin both cuts at that point, Shift+click to pin only the X cut (a vertical line), Alt+click only the Y cut. Each pin has its own colour (amber, pink, sky, green, vermilion, blue, skipping colours its other pins or the cut lines already use); its lines are dashed on the map and its cut lines are drawn in the cut plots. Within 6 px of a pin line the line turns solid ("hot", pointer cursor): click to unpin that direction, drag to move it (snapping to measured points). **Pinned cuts** in the right pane lists the selected map's pins (the page's first pin opens that section), one sunken bar per pin: its colour and number, its Y and X values (greyed in a direction it doesn't cut), and a delete button on the right. Click a value to type one (in the unit shown, `6.2` on a GHz axis); Clear all removes them all.
- **Line cuts** follow the map cursor and its pins, along the map's X or Y. Their y range is fixed to the whole plane, so it doesn't jump while the cursor moves. Hovering a cut shows its own point under the pointer (a line, a dot on the live line and on each pinned line, and their values), without moving the map cursor; off the cut it shows the map cursor's point again. Hover is linked by axis value: hovering a line plot puts a dashed guide at that x in every other line plot with the same x (the plots whose zoom is linked), and the map cursor puts one on each independent plot whose x is one of the map's axes. A guide moves no cursor: hovering a cut or an independent plot never moves the map's. A cut belongs to one heatmap (its **Map** in the form, when there are two or more) and shows that map's readout: changing the map's readout or component changes its cuts too, and swapping the map's axes keeps each cut along an axis of it. Removing a heatmap turns its cuts into independent plots at the cursor, each with a copy of the map's steps. Changing a cut's Plot type to Line does the same for one cut; Line cut makes an independent plot a row of a map again.
- **Independent plots:** any readout against any of its axes, with their own sliders for the other axes and their own cursor. On the VNA run, `s21.phase` against freq has sliders Vsd and Vgt; against Vsd, sliders freq and Vgt.
- **Multi-line plots** (as in the live plotter): one line of the readout against X for each value of **One line per**, both dimensions of the readout; every other dimension has a slider. On the VNA run, `s21.mag` against freq with one line per Vgt overlays the traces at one Vsd. A line is coloured by where its value sits along One line per, on the readout's colour from light to dark (Auto) or the map picked in Colours; the title has a legend (`Vgt −1 ▬ 1 V`) and the plot list counts the lines drawn (`s21.mag vs freq · 41 lines`). On Auto the lightest line is 45 % of the way from white to the readout's colour, so it stays visible. Above 60 lines every k-th is drawn (by its place, plus the last), and the legend says so (`every 4th Vgt`). Hovering picks the line nearest the pointer and names its value, x and the measured value (`Vgt −0.2 V · −4.011 dB`). **Waterfall** lifts each line by its place along One line per times the spacing: auto is half the median peak-to-peak height of the drawn lines, per step; a typed number is per step in the readout's unit. The y axis then has no tick labels and its title gives the spacing (`s21.mag (dB) · +7.47 dB per Vgt step`); hover and measurements still give the measured values, and so do the CSV and Copy Python. Steps run along X on each line (Normalize over all of them). Measurements are for the last line hovered (`On the line at Vgt −0.2 V, Vsd 0 mV`).
- **Stacked axes:** `Vsd ▸ Vgt` joins two dimensions of a readout into one axis of `len(Vsd) × len(Vgt)` points, the first (outer) in blocks and the second (inner) within each block, so a cube fits in one heatmap (`current` over `Vsd ▸ Vgt` × B, or all of a VNA scan's traces over `Vsd ▸ Vgt` × freq). Both orders of every pair are offered; a readout's own axis (freq) is never stacked. The axis is the combined index: ticks at the block starts give the outer value without its unit, never rotated (`−5`, `−4.5`, …), and the title carries the unit (`Vsd (mV) ▸ Vgt`); when the labels would overlap, only every k-th block start is labelled, k following the plot's size and zoom. A faint full-height line marks each labelled block start and a 6 px tick on the axis edge every other block boundary. The chips name both values (`Vsd 0 mV · Vgt 0 V · B 0.5 T · 0.2969 nA`). A heatmap's other axis can't share a dimension with it: picking `Vsd ▸ Vgt` for X moves Y to the dimension left. Steps run on the plane before the join, along either part (`Smooth along Vgt`), so a derivative never crosses a block edge. A map with a stacked axis keeps its cuts: a cut across it is a column of the joined plane, measured as usual; a cut along it is a row, drawn like a line along a stacked axis but not measured. A **line along a stacked axis** draws one trace per outer value, with a gap between blocks, coloured along the readout's colour from light to dark with a legend in the title; its steps run on each block against the inner axis, and its measurements are for the last block hovered (`On the block at Vsd 4 mV, B 0.5 T`; Peak at in Vgt). The map cursor is shared by a stacked axis and its two dimensions, so a map over `Vsd ▸ Vgt` and one over `Vgt × Vsd` show the same point. A stacked axis is saved as its id, `stack:Vsd,Vgt`; Copy Python joins the plane with `reshape` after its steps (`z1 = z1.reshape(5, 861)  # Vsd ▸ Vgt joined`) and gives the axis as `np.arange` with how to split it.
- **+ Add plot** adds an independent line plot and opens the form on it, as in 1D. The form follows the live plotter's: **Plot type** (*Line*, *Line cut*, *Multi-line*, *Heatmap*; Line cut greyed until there's a heatmap, "Add a heatmap first"), **Readout** (each readout once: `s21`), **Component** (only for a readout with components: `mag`, `phase`), then the type's fields. Line: X axis (the readout's axes, or another readout with the same axes, with ⇅), Colour, Draw as. Line cut: Map (Plot N, with two or more heatmaps), the readout and component read only ("from Plot 1"), **Along** the map's X or Y, Colour, Draw as. Heatmap: X axis with ⇅, Y axis, Colours and Reverse. Multi-line: X axis with ⇅, **One line per** (another dimension of the readout), Colours and Reverse (Auto is the readout's colour from light to dark), and **Lines**: *waterfall* and its *spacing* (empty is auto). The X and Y lists of Line and Heatmap end with a *Stacked* group (`Vsd ▸ Vgt`, see below). A readout or component without two swept dimensions is greyed for a heatmap. The `⋯` menu has Edit…, Swap x and y (heatmaps), Duplicate, Move up/down and Remove; Detach and Follow are now the Plot type.
- **Sliders** are timeline lanes under each plot: the axis name, ticks at each value with minor ticks about 8 px apart, a playhead you drag or move with the arrow keys, and the value. Each plot's sliders are its own.
- **Processing:** a heatmap's steps run along its X or Y: each step card has an **along** key (`Smooth along Vgt`), and the chips say so (`smoothed along Vsd → d/dVsd`); a derivative's label follows the axis (`dcurrent/dVsd (nA/mV)`), and Normalize works over the map. A line cut is a row or column of its map, so it shows the map's steps, read only, with **Edit on Plot 1**; changing its Plot type to Line gives the plot a copy of them, which runs against its x from then on. An independent plot's steps run against its x, as in 1D. Changing a map's steps changes only the map and its cuts.
- **Measurements:** for a heatmap, Max and Max at, Min and Min at over the plane, and the value at the cursor (on a stacked axis by both values: `Vsd 5 mV · Vgt 0.5 V, B 0.5 T`; the names never wrap, a long value only at `·` and `,`); for a cut, as in 1D at the cursor's line; for a multi-line plot, the last line hovered; for a line along a stacked axis, the last block hovered.
- **Export** includes the heatmaps and their colour bars. **Copy Python** gives the planes, cuts and lines with numpy indexing and the steps with `axis=`, for example:

  ```python
  current = run.values('current')                       # nA; B × Vsd × Vgt

  # Plot 1: current nA over Vgt × Vsd; rows Vsd, columns Vgt
  z1 = current[2, :, :]                                 # Vsd × Vgt at B = 0.5 T
  z1 = P.smooth(z1, window=5, axis=1)                   # along Vgt
  ```
- **Preview in Browse:** a Plot 1 that is a heatmap (or a cut, through its heatmap) gives a map preview, a Multi-line plot a map of its lines, with the same Auto colours, and an independent plot as a line with its steps and what they run `against` (its x); a 2D run without a saved preview shows its first map, coloured the same way.
- **Saved workspace:** `workspace.json` version 2 added heatmaps (colour map, reversed, range), cuts, slider positions per plot and pins; version 3 (written now) gives each plot its `steps` and has no shared `stacks`, and a cut its `map` (the index of its heatmap in `plots`; a cut without one belongs to the first heatmap, as older files and links had it). Older files still open: a version 1 file's plots become line plots, the Design-era `b` / `fix` slider fields become slider positions, and a readout's shared steps are copied into each plot that used them (a plot's own steps stay its own). A map gets its readout's, a cut none (it shows its map's), an independent plot a copy against its x; in 1D, shared steps ran along the sweep axis and now run against the plot's x, which differs only where x is a readout. Links made before (a `#s=` state) are read the same way. A file or link from another version can hold steps this one doesn't know, or settings out of range (a smoothing window of 0): those steps are skipped and the run opens as usual with a toast, `Skipped 1 step this version doesn't know`; any other field of a saved plot that doesn't fit takes its default. Colours saved before the Okabe–Ito palette (2026-12-15) open as the colour in the same place of the new list: blue → blue, ochre `#AD7E00` → amber `#E69F00`, magenta → pink, green → sky, violet → green, teal → vermilion, brown → ink.

#### Events (monitor runs)

A monitor whose procedure sets controllers while it records (an `after_point` hook doing `bench["Vgt"] = 0.25`) writes each change to `<run>/events.yaml` (`time`, `elapsed`, `param`, `value`). The Plot screen shows them on every plot against time, in 1D and 2D alike (bluefors 0002: 262 events of Vgt, RF, Vsd and B). Runs without `events.yaml`, and sweeps, show none of this.

- **Colours:** each parameter gets an Okabe–Ito colour that no plotted line uses (with current blue and phase amber plotted: Vgt sky, RF green, Vsd vermilion, B pink). When the free colours run out, the next parameter is ink (`#181817`) and any after that grey (`#8E8E88`); colours never repeat otherwise. A parameter keeps its colour from its first appearance: colours are saved with the workspace (`events.colors`), so they don't change while you edit plots, between visits, or when a parameter is added. Text is never drawn in a parameter's colour except its lane name.
- **Event strip:** a 14 px strip above each plot against time, with one tick per event in its parameter's colour. Hover a tick for `5.01 s · Vgt −0.5 → 0.25 V`; click it to select the event. The strip follows zoom and linked zoom.
- **State lanes:** one 26 px lane per parameter, after all the plots against time (lines and time maps): inside the lowest of them, between its data and its time axis, whose tick labels move down to make room. That plot is taller by as much (in the layout, its row; the others share the rest). Numbers are a step line with the range at the right (`−0.5 … 0.5 V`, or `constant 0.3 T`); on/off is shown as bands where it is on; text is shown as labelled segments (`G1`, `G2`, …) in two alternating tints, cut with … when narrow. Hover a lane's range text to see where its unit came from (`unit from 2026-12-04/bluefors/0001`).
- **Events section** (the last item of the right panel's menu; a click on a strip's tick opens it; the list fills the panel and is at least 320 px tall): one chip per parameter with its count (`Vgt 98`); click a chip to hide or show that parameter's ticks, lane, rows and column. **Show state lanes under the plots** turns the lanes off or on. **List | State** switches the view:
  - **List:** time, a parameter pill, from → to (a parameter's first event has no from; a value equal to the one before is muted; on/off as a switch).
  - **State:** the value of every parameter after each event. The changed value is boxed, the others are faint, a parameter not set yet is empty, and on/off shows only on the row where it changed.
  - The footnote counts the rows shown (`164 of 262 events`).
  - ↑/↓, Home and End step through the events.
- **Selecting an event** (a tick, a row or a key) draws a 2 px line in its parameter's colour through every time plot and the lanes. The value chips move to the data point nearest the event, drawn over the line; each plot keeps its own x chip. One event chip, `t 5.01 s · Vgt −0.5 → 0.25 V`, sits under the time axis of the lowest time plot (under the lanes and that axis). The zoom never changes: a zoomed plot scrolls, keeping its width, so the event is in view. Esc clears the selection (a second Esc goes back to Browse).
- **Time and units:** `t` is the event's `time` minus the first sample's, the zero of the plots' time axis (on bluefors 0002 this differs from `elapsed` by 1.5 ms). Units are looked up in this order:
  1. a `unit` on the event;
  2. this run's `procedure.yaml`;
  3. the newest run in the same root that sweeps a controller of that name, on the same fridge first (Vgt V and Vsd mV from bluefors 0001; B T from iceox 0003).
  On/off and text have no unit.
- **Saved:** the selected event, List or State, the hidden parameters, lanes on/off and the parameters' colours go into the URL and into `workspace.json` under `events`.
- **Export:** PNG and SVG include the strips and lanes. CSV also downloads `<run>-events.csv` (`t_s,param,value`). Copy Python adds `events = yaml.safe_load(open(<run>/events.yaml))` (plain pyyaml; `t` on the plots is `e['time'] - run.time[0]`).
- **Browse:** the inspector has a row `events  262 · Vgt, RF, Vsd, B` under Run (the Grid row no longer says `with events`).

The processing is plain numpy in `orchid.databrowser.process`, the same functions the page uses on the server, so Copy Python gives the page's arrays. The run opens with zarro's `open_vault`, or with `orchid.databrowser.runs.open_run` for older runs zarro doesn't read the same way (snake scans from before zarro 0.2.6, vaults without a manifest); `process` is imported only when a plot has steps, so a plot without steps needs zarro alone:

```python
from zarro import open_vault
from orchid.databrowser import process as P

run = open_vault(r"/data/2026-12-03/iceox/0001")
current = run.values('current')               # nA, NaN where not measured
Vgt = run.axes['Vgt'].values                  # sweep axis (V)

# Plot 1: dcurrent/dVgt (nA/V) against Vgt (V)
x1 = Vgt
y1 = current
y1 = P.smooth(y1, window=5)
y1 = P.derivative(y1, x1)                     # a plot's steps run against its x
```

| Function | Description |
|----------|-------------|
| `smooth(y, window=5, axis=-1)` | Moving average over each unbroken run of measured points (NaN gaps are never bridged), along `axis` of an array |
| `subtract_background(y, x, mode="linear", region=15, axis=-1)` | Fit (`"linear"` or `"constant"`) on the points whose x is in the outer `region` % of x's range at each end, and subtract it; unchanged if no point is there |
| `derivative(y, x, axis=-1)` | dy/dx along `axis` by central differences (one-sided at the ends of a measured run); NaN where x barely moves (under 1 % of its range and well below the usual step) |
| `normalize(y, axis=None)` | min → 0, max → 1 (over `axis`, or the whole array) |
| `offset_scale(y, a=1, b=0)` | `a·y + b` |
| `apply(steps, y, x)` | The steps in order (`{"op": "smooth", "window": 5}`, …; `"on": False` skips one) |
| `apply(steps, a, axes={"Vgt": (1, Vgt), "Vsd": (0, Vsd)}, plane=(0, 1))` | On a plane or block: each step along the axis its `"along"` names; Normalize over `plane` |
| `describe(steps, name, unit, along, along_unit)` | The label and unit after the steps: `("dcurrent/dVgt", "nA/V")` |
| `measure(y, x, sweep=True, baseline_region=15, find="auto")` | `{"at", "height", "fwhm", "baseline", "dip"}` as in Measurements above; `find` is `auto`, `peak` or `dip` |
| `measure_slope(y, x, near, baseline_region=15)` | On a derivative: `{"zero", "slope_at", "slope", "baseline"}`, the zero crossing nearest `near` |
| `measure_map(z, x, y)` | A plane's `{"max", "max_x", "max_y", "min", "min_x", "min_y"}` |
| `auto_colours(values)` | The Auto colour map: `{"map": "signed" \| "mag-r" \| "mag", "lo", "hi"}` |
| `auto_cells(z)` | A map as thumbnail cells 0–99 with that colouring: `(cells, cmap, lo, hi)` |

Listing reads only `procedure.yaml`, `metadata.yaml` and `vault.zarr/zarr.json` of each run. New runs appear within a few seconds; a run with no `status` yet shows as running. Thumbnails are computed in the background for the runs on screen only, from strided reads of one readout, and cached next to the run.

| Option | Default | Description |
|--------|---------|-------------|
| `--port` | `8055` | Port of the page |
| `--workers` | `2` | Threads that compute thumbnails |
| `--no-browser` | off | Do not open the page |
| `--quiet` | off | Log warnings only (the thumbnail queue logs at INFO otherwise, logger `orchid.databrowser.thumbs`) |

| File | Written by | Content |
|------|-----------|---------|
| `<run>/.orchid/preview.json` | the Data Browser | The run's cached thumbnail, recomputed when `zarr.json` or `metadata.yaml` changes; also the preview chosen on the Plot screen (`spec`: `{"kind": "line", "q", "readout", "component", "x", "index", "steps", "along"}`, or for a 2D run `{"kind": "map" | "line2d", "q", "readout", "component", "at", "plane", "x", "y", "steps"}`). A map thumbnail carries its colour map (`cmap`). Readable by everyone who can open the run; a read-only folder keeps them in memory instead. |
| `<run>/.orchid/workspace.json` | the Data Browser | The Plot screen's workspace for the run (`{"version": 3, "plots", "layout", "hover", "outline", "raw", "meas", "sel"}`, each plot with its `steps` and a cut with its `map`; versions 1 and 2 files are read), as above. |
| `$ORCHID_HOME/databrowser/starred.json` | the Data Browser | Your starred runs, per root |
| `$ORCHID_HOME/databrowser/prefs.json` | the Data Browser | The data roots in order, each `{"id", "path", "label", "kind"}`: `kind` is `local` or `nas`, decided when the root is added (the mount table on macOS and Linux; a `\\server\share` path or a mapped network drive on Windows) and kept, so an unmounted share still shows as NAS. `id` comes from the path and names the root in the page's URL. Older files with plain paths are read and rewritten in this form; an old `view` key is ignored. |

From Python: `orchid.databrowser.create_app(roots)` returns the Flask app (`roots` are added to the remembered ones).

### LiveClient

```python
from orchid.endpoint.client import LiveClient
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

`LiveRun` (in `orchid.endpoint.state`) has `kind` (`"sweep"` or `"monitor"`), `name`, `axes`, `readouts`, `shape`, `status` (`None` while running, then `"completed"`, `"stopped"`, `"error"` or `"interrupted"`), `done`, `total`, `last_index`, `events`, `nbytes` (memory its arrays take), `data(name)` (the readout's array, NaN where not measured yet), `time` (monitor timestamps) and `written` (a sweep's mask of measured points). Hold `run.lock` while reading arrays that are still being filled.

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
| `WriteMode.NONE`     | —                | 1           | No data written; plotter still receives all updates. Shows **NOT SAVING** badge in the DashPlotter header. |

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
| `run(procedure, plotter=None, print_summary=False, save_plot=True) -> Path or None` | Run sweep experiment (sync) |
| `await arun(procedure, plotter=None, print_summary=False, save_plot=True) -> Path` | Run sweep experiment (async) |
| `stop()`                                | Stop a running sweep after the current point — data saved, plot frozen |
| `run_monitor(procedure, plotter=None, background=False, print_summary=False, save_plot=True) -> Path or None` | Run time-series monitor |
| `await arun_monitor(procedure, plotter=None, print_summary=False, save_plot=True) -> Path` | Run monitor (async) |
| `stop_monitor() -> Path or None`        | Stop a background monitor and return its data path (None if there was none) |
| `is_monitoring` *(property)*            | `True` if a background monitor is currently running |
| `record(bench, *readouts, values=None, name="record", tags=(), meta=None, plotter=None) -> Path or None` | Save one reading without a sweep: reads `readouts` now and/or saves `values` (`{readout: value}`) as a one-point run (`kind: record`), with a `controllers` snapshot and `meta` in `metadata.yaml`. See [Recording a single reading](#recording-a-single-reading). |

The run methods return the `Path` to the output data directory, or `None` when a run was interrupted before its directory existed; `run_monitor(..., background=True)` returns `None` at once (`stop_monitor()` gives the path).

**`run` / `arun` shared parameters:**

| Argument        | Type                    | Default | Description                                   |
|-----------------|-------------------------|---------|-----------------------------------------------|
| `procedure`     | `Procedure`             | required| The sweep procedure                           |
| `plotter`       | `PlotterBase` or `None` | `None`  | Live plotter (any `PlotterBase` subclass)     |
| `print_summary` | `bool`                  | `False` | If `True`, print the procedure summary table before running. |
| `save_plot`     | `bool`                  | `True`  | If `True`, call `plotter.save()` at experiment end so the figure can be reloaded with `DashPlotter.load()`. Set to `False` to skip (e.g. quick tests). |

**`run_monitor` parameters:**

| Argument        | Type                    | Default | Description                                    |
|-----------------|-------------------------|---------|------------------------------------------------|
| `procedure`     | `MonitorProcedure`      | required| The monitoring procedure                       |
| `plotter`       | `LivePlotter` or `None` | `None`  | Live plotter                                   |
| `background`    | `bool`                  | `False` | If `True`, run in background thread and return immediately. Use `bench["Vgt"] = 0.5` to change parameters, `runner.stop_monitor()` to stop. |
| `print_summary` | `bool`                  | `False` | If `True`, print the procedure summary table before running. |
| `save_plot`     | `bool`                  | `True`  | If `True`, call `plotter.save()` at experiment end. Set to `False` to skip. |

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
| `_maybe_snake()`     | Reverse sweep values on odd parent index (snake scan) |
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
`orchid.plotting` is imported (with default arguments), so plots look consistent without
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
d["sweeps"][0]["max"]            # sweep end value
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

Read parameter change events recorded during a monitor run. Returns a list of dicts with keys `time`, `elapsed`, `param`, `value`. Returns `[]` if no events were recorded or `events.yaml` does not exist.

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
  events.yaml            # parameter changes during monitor runs (only if any occurred)
  limit_log.yaml         # controller limit violations (only if any occurred)
  plotter_config.yaml    # plotter constructor args, PlotSpec list, event log, analysis results
  figure.json.gz         # complete Plotly figure dict (layout + data), gzip-compressed
```

`plotter_config.yaml` and `figure.json.gz` are written by `plotter.save()`, called automatically by the runner at experiment end (requires `save_plot=True`, the default). They are the source for `DashPlotter.load()` and `DashPlotter.browse()`.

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

Older vaults need `zarro.upgrade_vault(path)` first (it adds the names and units and leaves the data and its `0.0` fill alone). Do not run it on snake scans written by orchid versions without `vault_layout: 2` in `procedure.yaml`: those store every other row reversed, which `open_run` corrects on the fly but plain xarray would not.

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

Live plotting (optional, passed to runner as plotter=...):

              +----------------------------+
              |       PlotterBase          |
              |  build_figure_dict()       |
              |  update_line/heatmap/...   |
              |  on_data_changed() [hook]  |
              |  _start_server() [abstract]|
              +-------------+--------------+
                            |
              +-------------+--------------+
              |
    +---------+----------+
    |    DashPlotter      |
    |  (LivePlotter)      |
    |  Werkzeug + Dash    |
    |  dcc.Interval poll  |
    |  .save(data_dir)   |
    |  .load(data_dir)   |
    |  .browse(root_dir) |----> BrowseApp
    +---------------------+       (gallery server,
                                   no zarr needed,
                                   loads figure.json.gz)
```

### Live endpoint and viewer

```
  your process (notebook / script)                      another process
 ┌──────────────────────────────────────────┐        ┌─────────────────────────────┐
 │ ExperimentRunner ──► Publisher            │        │ orchid-viewer (Dash page)   │
 │   (plotter interface   │  LiveRun state   │  WS    │   ViewerState (layouts)     │
 │    + begin/end)        ▼  + one cursor    │◄──────►│   LiveClient ─► LiveRun     │
 │                  EndpointServer           │ 127.0.0.1   (same arrays, rebuilt   │
 │   bench.serve()  token, 1 thread/viewer   │        │    from the messages)       │
 └──────────────────────────────────────────┘        └─────────────────────────────┘
```

* **The publisher is a plotter.** `bench.serve()` gives the bench a `Publisher`, and the runner drives it through the same interface a `DashPlotter` uses (plus `begin()` and `end(status)`), next to any plotter you pass. It keeps the run in a `LiveRun`: arrays filled with NaN and a mask of the points written for a sweep, growing arrays for a monitor, the events, and the schema. It never raises into the experiment: if it fails it warns once and goes quiet for the rest of the run.
* **Cursors, not queues.** Each connected viewer is a cursor into the run's state. A slow or stuck viewer finds, on its next turn, everything that changed meanwhile (or a full snapshot); it can neither slow the experiment nor grow a backlog.
* **The stream equals the vault.** The arrays a viewer rebuilds from the messages are identical to what the run saves, in every write mode, for snake scans, 3D scans, monitors, and runs that are stopped, fail or are interrupted. A test per case compares them.
* **Wire format.** WebSocket on localhost. JSON text frames for control messages and events; one binary frame for messages that carry arrays: `[4-byte header length][JSON header][raw little-endian arrays]`. No pickle. Messages: `hello` (token, role), `stop`, `resync` from the viewer; `hello_ok`, `error`, `run_started`, `snapshot`, `points`, `monitor_samples`, `event`, `run_finished` from the endpoint. A gap in the sequence numbers makes the viewer ask for a `resync`.
* **Access.** A random token in `~/.orchid/token`, compared in constant time; connections that carry a web `Origin` are refused; the listening socket is exclusive, so a second endpoint on the port fails clearly.
* **Viewer state.** The plots and layouts live in the viewer process (`ViewerState`), shared by every open browser tab and saved per procedure name; the event selection and the window size live in the browser tab.
