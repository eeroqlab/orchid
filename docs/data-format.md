# Run folder format for the Data Browser

This document lists what a folder must hold for the Data Browser (`orchid-data`) to list it and plot it.
Orchid's runner writes this format. You can also write it from any program with `zarr` (v3) and `pyyaml`;
see [the example](#writing-a-run-without-orchid) at the end.

There are two kinds of run:

- **sweep**: readouts measured on a grid of controller values (1D, 2D, 3D and more);
- **monitor**: readouts sampled over time, with an optional log of parameter changes (`events.yaml`).

## The run folder

```
<run>/
├── vault.zarr/            required: the data (a zarr v3 group)
│   ├── zarr.json          required: group attributes, including the "zarro" manifest
│   ├── <controller>/      sweep: one coordinate array per controller
│   ├── _time/             monitor: sample times
│   ├── <readout>/         one array per readout
│   └── <readout>.<dim>/   optional: coordinates of a readout's own axis (e.g. s21.freq)
├── procedure.yaml         recommended: what was planned (name, sweeps, settings)
├── metadata.yaml          recommended: how it went (status, times, sample, operator)
├── events.yaml            optional, monitors only: parameter changes during the run
└── .orchid/               written by the Data Browser itself (see the end)
```

**What makes a folder a run:** it holds `vault.zarr/zarr.json`. Nothing else is required to list the run.
To open it, the reader also needs to know the axes. That comes from the manifest in `zarr.json` or, failing
that, from `procedure.yaml` (see [Without a manifest](#without-a-manifest)).

**What each file is used for:**
- **Listing a run (Browse):** reads only `procedure.yaml`, `metadata.yaml` and `vault.zarr/zarr.json`. It
  never reads the data arrays, so a root with thousands of runs, or a root on a NAS, lists quickly.
- **Opening a run (Plot):** reads the arrays.
- **Rescans:** a run is reread only when one of those three files changes, or when `events.yaml` appears.

## Where runs go under a data root

You add a **data root** in the viewer. Runs are looked for 1 to 3 folders deep:

| Path under the root | Day shown | Fridge shown |
|---|---|---|
| `<date>/<fridge>/<run_id>/` (the lab layout) | `<date>` | `<fridge>` |
| `<date>/<run_id>/` | `<date>` | `fridge:` from the yaml, else `—` |
| `<run_id>/` | `—` | `fridge:` from the yaml, else `—` |

- Folders whose names start with `.` are skipped. A `vault.zarr` folder is never searched inside.
- **Day:** the folder name is shown as it is. Use `YYYY-MM-DD` so days sort and the "Go to date" control works.
- **Run number:** the leading digits of `<run_id>` (`0012` → 12, `0007_cooldown` → 7).
- **Series:** runs on the same day and fridge with consecutive numbers, the same procedure `name` and the
  same grid fold into one series in the list.

## `vault.zarr`: the data

A zarr **v3** group (`"zarr_format": 3`). Arrays sit directly in the group, with no subgroups.

### Group attributes (`vault.zarr/zarr.json` → `attributes`)

The structure of the run is described by one key, `zarro` (the manifest). The other keys are the same
fields as `metadata.yaml`, and `metadata.yaml` wins where both exist.

```json
{
  "zarr_format": 3,
  "node_type": "group",
  "attributes": {
    "zarro": {
      "version": 2,
      "kind": "sweep",
      "axes": [
        {"name": "Vsd", "dim": 0, "unit": "mV"},
        {"name": "Vgt", "dim": 1, "unit": "V"}
      ],
      "readouts": [
        {"name": "current", "kind": "scalar", "shape": [], "unit": "nA", "trailing_dims": []},
        {"name": "s21", "kind": "image", "shape": [2, 801], "unit": null,
         "trailing_dims": [
           {"name": "component", "values": ["mag", "phase"], "data_units": ["dB", "deg"]},
           {"name": "freq", "unit": "Hz"}
         ]}
      ]
    },
    "status": "completed",
    "started": "2026-12-06T21:52:40-06:00"
  }
}
```

**`zarro.scan`** (sweeps, optional): `"snake"` or `"raster"`, the order the grid was visited in. Data is stored at
its coordinate position either way, so the viewer doesn't need it; orchid records it from zarro 0.2.6 on.

**`zarro.axes`:** one entry per controller. A sweep must have at least one; a monitor has `[]`.

| Key | Meaning |
|---|---|
| `name` | Name of the controller. A 1-D array of that name must exist in the group, holding its values. |
| `dim` | Index of the grid dimension it runs along, `0` = outermost (slowest) loop. Two controllers swept together (a multi-controller sweep, e.g. `Vgt` and `Vbg` stepped at once) share the same `dim`. |
| `unit` | Unit text, or `null`. |

The grid shape is the length of one controller per `dim`, in `dim` order.

**`zarro.readouts`:** one entry per readout, in the order the viewer lists them and gives them colours.

| Key | Meaning |
|---|---|
| `name` | Name of the readout array. Entries whose array is missing are skipped. |
| `kind` | `scalar` (one value per point), `trace` (1-D per point), `image` (2-D per point), `volume` or `array`. Only used for labels; the shape decides how it plots. |
| `shape` | The readout's own shape per point: `[]` for a scalar, `[801]` for a trace, `[2, 801]` for the s21 example. |
| `unit` | Unit text, or `null` when units come per label (`data_units` below). |
| `trailing_dims` | One entry per axis in `shape`, in order (see below). |

**`trailing_dims` entries** (the readout's own axes, after the grid axes):

| Key | Meaning |
|---|---|
| `name` | Axis name, e.g. `freq`, `component`, `quadrature`. |
| `unit` | Unit of this axis's coordinate values (e.g. `Hz` for `freq`). |
| `values` | Text labels for a label axis, e.g. `["mag", "phase"]` or `["I", "Q"]`. These can also be stored as a string array named `<readout>.<name>`. |
| `data_units` | For a label axis: the unit of the data at each label, e.g. `["dB", "deg"]`. |

- **Coordinates of a numeric own axis** go in a 1-D array named `<readout>.<dim name>`, e.g. `s21.freq`.
  Without it, the axis runs over the index `0…n-1`.
- **A label axis** (text `values`, or an axis named `component`) splits the readout into one plottable
  quantity per label: `s21.mag`, `s21.phase`. A readout can have at most one label axis.

### Arrays

| Array | Shape | dtype | Notes |
|---|---|---|---|
| `<controller>` (sweep) | `(n,)` | float | The controller's values along its `dim`. |
| `_time` (monitor) | `(n_samples,)` | float64 | Unix time in seconds, one per sample. **Its presence is what makes a run a monitor.** |
| `<readout>` (sweep) | `grid shape + shape` | float (or int) | e.g. `(21, 41, 2, 801)` for s21 above. |
| `<readout>` (monitor) | `(n_samples,) + shape` | float (or int) | Grows along the first axis while the run is going. |
| `<readout>.<dim>` | `(len,)` | float, or string for labels | Coordinates of a readout's own axis. |

**Recommended in each array's `zarr.json`:**
- `dimension_names` (e.g. `["Vsd", "Vgt", "s21.component", "s21.freq"]`, and `["time", ...]` for
  monitors). Plain `xarray.open_zarr` then reads the vault too. The viewer doesn't need them.
- `attributes.units`.

**Fill value:** use `NaN` for float readouts. A point that still holds `NaN` counts as **not measured yet**.
This is how a running sweep shows its progress and draws only the measured part. Older vaults used `0.0`;
the reader then falls back to checking which chunk files exist.

**Data order:** every point is stored at its coordinate position, i.e. `data[i, j]` belongs to
`Vsd[i], Vgt[j]`. That holds for snake scans too.

**Size:** a readout larger than 25 million values is listed but not plotted ("too large").

### Without a manifest

If `attributes.zarro` is missing, the structure is rebuilt from `procedure.yaml`, from its `sweeps` for the
axes and `readouts` for the readouts. Readout kind and shape are inferred from the arrays when not given. If
neither the manifest nor `procedure.yaml` sweeps exist, a sweep run can't be opened ("no control axes").
Write the manifest.

## `procedure.yaml`: what was planned

Written when the run starts. Every key is optional; missing ones just leave a field empty.

```yaml
kind: sweep                    # sweep | monitor; else taken from the manifest; default sweep
name: line                     # procedure name: the run's title in the list and series grouping
                               # (default: the folder name)
started: '2026-12-06T21:52:40-06:00'   # ISO 8601, with the UTC offset; used if metadata.yaml lacks it
fridge: iceox                  # used when the folder layout doesn't give a fridge
total_points: 201              # sweeps: points in the grid; gives "x % written" for unfinished runs
vault_layout: 2                # 2 = points stored at their coordinate position (write 2)
sweeps:                        # sweeps: one entry per grid dimension, outer to inner
- axis: 0
  type: single                 # one controller
  controller: Vgt
  unit: V
  min: -1.0
  max: 1.0
  n: 201
- axis: 1
  type: multi                  # several controllers stepped together
  n: 31
  controllers:
  - {name: Vgt, unit: V, min: -1.0, max: 1.0}
  - {name: Vbg, unit: V, min: 0.0,  max: 3.0}
readouts:                      # optional: the manifest is used when this is missing
- {name: current, kind: scalar, unit: nA, shape: null}
- name: spectrum
  kind: trace
  unit: dB
  shape: [61]
  trailing_dims:               # optional: names, units and ranges shown in the run's details
  - {name: freq, unit: Hz, n: 61, min: 4.0e9, max: 8.0e9}
settings:
  snake: false                 # sweeps: shown as "· snake" in the grid text
  write_mode: pointwise        # sweeps: shown in the run's details
  interval: 0.005              # monitors: seconds between samples ("every 5 ms")
```

**The Browse card's grid text** (`Vsd 41 × Vgt 101 · snake`, `B 15 × (Vgt, Vbg) 31`) comes from `sweeps`.
Without `sweeps`, the card shows no grid, but the run still opens.

Orchid's runner also writes other keys here (`hooks`, `estimated_duration_s`, `settle_time` and more).
The viewer ignores them.

## `metadata.yaml`: how it went

Written at the start (with `started`, `fridge`, `sample`, `operator` and the other values known then) and
updated when the run ends. It overrides the same keys in the zarr attributes.

```yaml
status: completed       # completed | stopped | error | interrupted; missing = running
started: '2026-12-06T21:52:40-06:00'
finished: '2026-12-06T21:52:41-06:00'
duration_s: 0.755       # shown as the run's duration
sample: QD-17           # shown in the run's details and in the day's heading
operator: sim           # shown in the run's details
fridge: iceox           # used when the folder layout doesn't give one
tags: [gate, cooldown3] # read, not shown yet
points_written: 120     # sweeps: measured points of an unfinished run (with total_points: "60 %")
count: 5252             # monitors: number of samples (the card's "5252 samples")
```

**`status`:**
- **Missing:** the run is **running**. The Plot page then follows it live, re-reading as points arrive.
- **Set:** the run is finished.
- A run that died without writing a status stays "running". Write `interrupted` (or `error`) if you know better.

**Times:**
- Use ISO 8601 with the UTC offset.
- The list groups runs by the hour **as written** (local time of the lab), so `14:05-06:00` shows under 14:00.

## `events.yaml`: parameter changes during a monitor run

Optional, monitors only. It is a YAML **list**, one entry per change, in time order:

```yaml
- time: 1796615705.893627   # Unix seconds (same clock as vault.zarr/_time)
  elapsed: 0.144            # seconds since the run started; used when time is missing
  param: Vgt                # parameter name (required; entries without it are skipped)
  value: 0.25               # number, true/false, or text
  unit: V                   # optional
- time: 1796615706.04316
  elapsed: 0.294
  param: RF
  value: true
- time: 1796615706.2
  elapsed: 0.45
  param: Config
  value: G2
```

**Where an event sits on the time axis:** at `time − _time[0]` (seconds from the first sample), or at
`elapsed` when `time` is missing.

**A parameter's kind decides how its lane is drawn:**
- `bool`: every value is `true`/`false`. Drawn as on/off bands.
- `text`: any value is a string. Drawn as labelled segments.
- `number`: anything else. Drawn as steps.

**A number parameter's unit** is the first of:
1. a `unit` on one of its events;
2. a controller or readout of the same name in this run;
3. a sweep controller of that name in the newest other run under the same root, on the same fridge first.

The page reads at most 100,000 events.

## `.orchid/`: written by the viewer

The viewer writes `<run>/.orchid/preview.json` (the Browse thumbnail) and `<run>/.orchid/workspace.json`
(the plots and settings of the Plot page). You never need to create them. If a run folder is read-only,
thumbnails are kept in memory and the Plot page says its workspace could not be saved; everything else works. Opening a run writes nothing; only changing the Plot page does.

## How a run opens on the Plot page

| Run | Page |
|---|---|
| Sweep with one grid dimension and scalar (or label-only) readouts | 1D: lines against the controller |
| Monitor with scalar readouts | 1D: lines against time, with events if `events.yaml` exists |
| Any readout with 2 or more dimensions in all (2D/3D sweep, or a trace on a 1D sweep or a monitor) | 2D: maps, line cuts, sliders for the other dimensions |
| Nothing plottable (every readout too large, or two label axes) | A note saying why |

## Reading a run outside the viewer

The viewer reads runs with `orchid.databrowser.runs.open_run`: zarro's `Vault`, plus what `procedure.yaml` adds
(name, fridge, a structure for vaults without a manifest) and the grid order of old orchid snake runs (before
`vault_layout: 2`, odd rows were stored reversed). A run whose vault has the manifest, and for a snake scan records
`scan: snake`, reads the same with zarro alone (`zarro.open_vault(path)`); Copy Python then uses that.

## Writing a run without orchid

This writes a 1D sweep and a monitor with events, using only `numpy`, `zarr` (≥ 3) and `pyyaml`. Runs written
this way list, open and plot in the viewer. This example was checked against the viewer on 2026-12-17.

```python
from pathlib import Path
import numpy as np, yaml, zarr


def new_run(run, manifest, **attrs):
    run.mkdir(parents=True)
    g = zarr.open_group(str(run / "vault.zarr"), mode="w", zarr_format=3)
    g.attrs.update({"zarro": {"version": 2, **manifest}, **attrs})
    return g


def put(g, name, data, dims, unit=None):
    a = g.create_array(name, shape=data.shape, dtype=data.dtype, dimension_names=dims,
                       fill_value=np.nan if data.dtype.kind == "f" else None)
    a[...] = data
    if unit:
        a.attrs["units"] = unit


def write_yaml(path, obj):
    path.write_text(yaml.safe_dump(obj, sort_keys=False))


root = Path("data")

# A 1D sweep: current against Vgt
run = root / "2026-12-17" / "myfridge" / "0001"
vgt = np.linspace(-1, 1, 101)
g = new_run(run, {"kind": "sweep",
                  "axes": [{"name": "Vgt", "dim": 0, "unit": "V"}],
                  "readouts": [{"name": "current", "kind": "scalar", "shape": [], "unit": "nA",
                                "trailing_dims": []}]})
put(g, "Vgt", vgt, ["Vgt"], "V")
put(g, "current", (1 / (1 + (vgt / 0.2) ** 2)).astype("float32"), ["Vgt"], "nA")
write_yaml(run / "procedure.yaml", {
    "kind": "sweep", "name": "gate_sweep", "total_points": 101, "vault_layout": 2,
    "sweeps": [{"axis": 0, "type": "single", "controller": "Vgt", "unit": "V",
                "min": -1.0, "max": 1.0, "n": 101}]})
write_yaml(run / "metadata.yaml", {
    "status": "completed", "started": "2026-12-17T10:00:00-06:00", "duration_s": 12.0,
    "sample": "S-1", "operator": "me"})

# A monitor: current over time, with three events
run = root / "2026-12-17" / "myfridge" / "0002"
t0 = 1797523200.0                              # Unix seconds of the first sample
t = t0 + 0.05 * np.arange(400)
g = new_run(run, {"kind": "monitor", "axes": [],
                  "readouts": [{"name": "current", "kind": "scalar", "shape": [], "unit": "nA",
                                "trailing_dims": []}]})
put(g, "_time", t, ["time"], "s (unix epoch)")
put(g, "current", np.sin(np.arange(400) / 20).astype("float32"), ["time"], "nA")
write_yaml(run / "procedure.yaml", {"kind": "monitor", "name": "watch", "settings": {"interval": 0.05}})
write_yaml(run / "metadata.yaml", {"status": "completed", "count": 400,
                                   "started": "2026-12-17T10:05:00-06:00"})
write_yaml(run / "events.yaml", [            # plain floats: yaml can't write numpy numbers
    {"time": t0 + 5.0, "param": "Vgt", "value": 0.25, "unit": "V"},
    {"time": t0 + 9.0, "param": "RF", "value": True},
    {"time": t0 + 14.0, "param": "Config", "value": "G2"}])
```

**For a trace readout:**
1. give it `shape: [n]` and a `trailing_dims` entry with `name` and `unit`;
2. store it as `grid shape + (n,)`;
3. store its axis values as `<readout>.<name>`.

**For a label axis** (e.g. magnitude and phase), add a `trailing_dims` entry with `values` and `data_units`, as
in the s21 example above.
