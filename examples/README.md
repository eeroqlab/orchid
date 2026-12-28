# Examples

Run everything from the repository root, with orchid installed (`pip install -e .`).

| File | What it is |
|------|------------|
| `live_viewer_scenarios.py` | Simulated experiments for trying the **live viewer**: 1D, 2D (snake), 3D with sliders, parametric axes, traces, images with components, camera frames, monitors with events, Stop, failures, a stress test. `python examples/live_viewer_scenarios.py list`, then run one and start `orchid-viewer` in a second terminal. |
| `monitor_with_actions.py` | **Toggles, choices and actions** in a monitor run: click them in the control panel and watch the signal and the Events card in the viewer. `python examples/monitor_with_actions.py`, and `orchid-viewer` in a second terminal; `--demo` makes the changes by itself. |
| `example_1d_sweep.py` | The smallest complete example: a mock instrument, a bench, a 1D sweep, reading the data back. |
| `demo_dummy.ipynb` | A notebook tour: sweeps, monitors, the live viewer, the control panel. |

Data from the scripts goes to a `data` or `example_data` folder next to where you run them (git ignores both).

## The live viewer scenarios

```bash
python examples/live_viewer_scenarios.py events      # a monitor that sets controllers and an RF switch
orchid-viewer                                         # in another terminal
```

| Scenario | What to look at |
|----------|-----------------|
| `line`, `spectra` | line plots; add a heatmap of the spectrum (`freq` × `Vgt`) |
| `heatmap` | a snake scan filling row by row |
| `logscan` | a 2D scan of power and frequency in decades (`np.geomspace`): both axes are log by themselves; in **Edit…**, *Log* under **Colours** shows the values over five decades |
| `hysteresis` | the field is swept up and back at each temperature (`reverse=True`): one map, the way there and the way back meeting at the turn; in **Edit…**, *Direction* shows one of them or their *Difference*; a line of `hall` against `B` has the two directions in two colours |
| `cube` | a 3D scan: sliders, *latest*, and the layout coming back on the next run |
| `parametric` | two controllers moving together on one axis |
| `images` | an image with components (VNA `mag`/`phase`) as a line against `freq` and a lock-in's `X`/`Y` as lines against `Vgt`; pick another *Component*, or tick *index*, in **Edit** |
| `lockin` | a 1D sweep of `Vgt` with a scalar `current` and a lock-in trace of components (`X`, `Y`), no image: in the Data Browser the form's *Component* on a 1D run |
| `vna_scan` | a 2D scan (`Vsd` × `Vgt`) of a VNA readout `s21`, a `(2, 801)` image (`mag`, `phase`) over frequency: the `mag` trace with a slider per axis; add a heatmap of `freq` × `Vgt` (`Vsd` on a slider) with *Component* `phase`, a line against `Vgt` at one frequency, or every trace at once: a heatmap with Y = `Vsd ▸ Vgt` |
| `camera` | a 2-D frame per point as a heatmap of its `x` and `y`, with sliders |
| `layers` | an image's `mag` component plotted directly and through a virtual readout, and its minimum as a line (virtual readouts are for derived values) |
| `monitor`, `events` | lines against time and the latest trace (add a heatmap of `freq` × `time`); the event strip, the Events tab, selecting and comparing |
| `loop` | a monitor of a lock-in: in **Edit…** of *Lockin · Y vs time*, set **X axis** to `lockin · X` to see the loop, coloured by time |
| `long` | progress and time left; **Stop**, or `--stop-after 5` |
| `error` | a run that fails part-way and keeps its data |
| `big` | 150 × 150 points as fast as possible |
| `playlist` | several runs in a row, layouts per procedure name |

Options: `--repeat`, `--speed 0.2` (faster), `--quick` (smaller), `--stop-after SECONDS`, `--wait SECONDS`, `--data-root DIR`, `--port N`.
