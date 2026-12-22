# Data Browser: to do

## Plot page: read only the part shown (step 2 of 2-D traces per point)

**Now (step 1, done):** the 2D page reads a readout whole (`plot2d._Ctx.raw` → `run.values`, float64) and keeps
recent readouts in a cache of up to 1 GB (`CACHE_BYTES`). A readout of more than `MAX_VALUES` (25 M) values is
listed as "too large · 55 M values" and not plotted. That covers a 1-axis sweep of 2-D traces per point
(e.g. 401 points × 41 gate × 801 freq = 13 M) but not a 2-axis sweep of them (41 × 41 × 41 × 801 = 55 M).

**Step 2:** read only the plane or line a plot shows, so a readout of any size plots.

- Read with a selection: zarro's `Vault.read(name, selection)` (and orchid's `Run.read`) take an index, so a
  plane at fixed slider positions is `read(name, (i, slice(None), j, slice(None)))`. NaN where not written comes
  from `written_mask` on the same selection (what `values()` does for the whole readout). Snake scans written
  before zarro a1e18d1 are stored in visiting order: `Run.read` reorders them by reading the whole readout
  first, so for those runs a selection saves nothing (keep the limit for them, or reorder per plane).
- Label axes (`component`, I/Q, re/im): select the label in the same read instead of reading all labels.
- Cache planes, not whole readouts: key (run, version, readout, label, the fixed indices). A slider drag then
  reads one plane per new position; keep the byte budget.
- Steps that run along an axis need only the plane they run in, except a step along an axis that a plot fixes
  with a slider (none today: steps run along the plot's own axes). Normalize runs over the plane.
- Measurements over a map need only its plane. Multi-line: its plane. Cuts: their map's plane.
- Chunking decides the cost: a vault written point by point keeps each point's trace in its own chunk, so a
  plane across the sweep at one gate reads every chunk of that sweep. Measure on the 801-point example
  (`scratchpad` runs `fast/0002`, 26 M values) before choosing the default plane.
- A run still recording: today the whole readout is read again whenever the version changes (about every
  second). With planes, only the plotted planes are read again.
- Copy Python: read the same selection (`run.read(...)`), not `run.values(...)`, when the readout is over the
  limit, so the copied code doesn't load gigabytes either.
- Then lift `MAX_VALUES` (or keep it only for plots that need the whole readout, if any) and drop the "too large"
  reason and note from the page (`plot2d.readouts`, `plotdata._nothing`, `assets/js/plot/left.js` "Not yet").
- Tests: a readout over the old limit plots a plane and a line that match numpy on a written fixture; the cache
  stays under its budget across slider moves; Copy Python reads a selection.

Open questions: should `MAX_VALUES` become a setting until step 2 lands? Is a re/im → magnitude/phase step wanted
on the page, or is that done when measuring?
