# Examples

Run everything from the repository root, with orchid installed (`pip install -e .`).

| File | What it is |
|------|------------|
| `live_viewer_scenarios.py` | Simulated experiments for trying the **live viewer**: 1D, 2D (snake), 3D with sliders, parametric axes, traces, images, monitors with events, Stop, failures, a stress test. `python examples/live_viewer_scenarios.py list`, then run one and start `orchid-viewer` in a second terminal. |
| `example_1d_sweep.py` | The smallest complete example: a mock instrument, a bench, a 1D sweep, reading the data back. |
| `demo_plot_scenarios.py` | One complete experiment per `PlotSpec` scenario for the built-in `DashPlotter` (`python examples/demo_plot_scenarios.py 8`). |
| `demo_dummy.ipynb` | A notebook tour: sweeps, monitors, live plotting, the control panel. |
| `demo_browse_history.ipynb` | Browsing saved runs with `DashPlotter.browse()`. |

Data from the scripts goes to a `data` or `example_data` folder next to where you run them (git ignores both).

## The live viewer scenarios

```bash
python examples/live_viewer_scenarios.py events      # a monitor that sets controllers and an RF switch
orchid-viewer                                         # in another terminal
```

| Scenario | What to look at |
|----------|-----------------|
| `line`, `spectra` | line plots; add a *Current trace* or a *Trace map* |
| `heatmap` | a snake scan filling row by row |
| `cube` | a 3D scan: sliders, *latest*, and the layout coming back on the next run |
| `parametric` | two controllers moving together on one axis |
| `images` | image readouts (listed in the schema, not plottable yet) |
| `monitor`, `events` | time series; the event strip, the Events tab, selecting and comparing |
| `long` | progress and time left; **Stop**, or `--stop-after 5` |
| `error` | a run that fails part-way and keeps its data |
| `big` | 150 × 150 points as fast as possible |
| `playlist` | several runs in a row, layouts per procedure name |

Options: `--repeat`, `--speed 0.2` (faster), `--quick` (smaller), `--stop-after SECONDS`, `--wait SECONDS`, `--data-root DIR`, `--port N`.
