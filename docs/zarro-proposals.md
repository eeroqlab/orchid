# Proposals for zarro: what orchid's reader does that zarro could do itself

**For:** your review. Nothing here is changed in zarro; each proposal says what would change and where.
**Written:** 2026-12-17, against zarro `547f7e1` and orchid `niyaz/databrowser`.
**Decided (2026-12-17):** Z1 records the scan as a single word; Z2 and Z3 land together; events stay in orchid
(Z4 becomes an orchid-only change). Each decision is under its proposal.

## Why

The Data Viewer reads runs through `orchid.vault.Run`, a 166-line subclass of `zarro.Vault`. Installing the
viewer therefore pulls in all of orchid, including qcodes, pymeasure and dash.

Some of what `Run` adds is orchid history, and that should stay in orchid. Most of it is general: any reader of a
zarro vault needs it, and today only readers that go through orchid get it right. If zarro did that part, three
things follow:

- `Run` shrinks to the orchid-only part (`procedure.yaml`, old snake runs);
- Qimchi and plain `open_vault` read running runs correctly;
- the viewer can depend on zarro plus a small orchid format module instead of on orchid.

The proposals are ordered by value. Z1 and Z2 are the ones that matter; Z3 and Z4 tidy up the writer side.

| # | Proposal | Fixes | Size |
|---|---|---|---|
| Z1 | Record the scan order (snake) in the manifest | Wrong "measured" mask for running snake runs outside orchid | small |
| Z2 | Run outcome on `Vault`: `status`, `started`, `finished`, `duration`, `is_complete` | Every reader re-implements it | small |
| Z3 | Writer: metadata at start, and a `finish()` call | orchid toggles `overwrite=True` to get the end metadata written | small |
| Z4 | ~~Events in `StreamingWriter`~~: **decided to stay in orchid**; the runner appends `events.yaml` as it goes | `events.yaml` is written only at the end, by orchid | small, orchid only |

Not proposed for zarro is [listed at the end](#kept-in-orchid), with the reasons.

---

## Z1. Record the scan order in the manifest

### Problem

In a snake scan, every other row runs backwards. Orchid's runner stores every point at its coordinate position
(`vault_layout: 2`), so the data is right, but the **order** the points were measured in isn't recorded in the
vault. It is only in orchid's `procedure.yaml` (`settings.snake`).

`Vault.written_mask` needs that order. While a run is going, it marks as measured every point visited before the
last point found (`reader.py:390-393`). That catches real values equal to the fill value. By default it assumes C
order (`reader.py:391`).

For a running snake scan, that is wrong. Here is a 3 × 5 snake run, with row 0 done and row 1 measured from the
right (2 points so far), checked on 2026-12-17:

```
zarro alone (open_vault):      orchid Run (reads procedure.yaml):
[[1 1 1 1 1]                   [[1 1 1 1 1]
 [1 1 1 1 1]   ← 10 points      [0 0 0 1 1]   ← 7 points, correct
 [0 0 0 0 0]]                   [0 0 0 0 0]]
```

So anyone reading through zarro alone (Qimchi, a notebook) gets the wrong mask. They see a progress figure that is
too high, and NaN points drawn as if measured. Orchid works around this with `_snake_positions` and `_scan_order`
(`orchid/vault.py:106-125`), which it passes to `written_mask(order=…)`.

### Proposal

1. **Schema.** `MeasurementSchema` gets `scan: str = "raster"`, which can be `"raster"` or `"snake"`. The manifest
   gets one new key:

   ```json
   {"version": 2, "kind": "sweep", "scan": "snake", "axes": [...], "readouts": [...]}
   ```

2. **The rule, as orchid's runner applies it.** Grid axis `k > 0` runs backwards while the loop counter of axis
   `k − 1` (the one just outside it) is odd. Axis 0 always runs forwards. For a 3-D grid, the middle axis flips
   with the outer counter and the inner axis flips with the middle counter.

3. **Reader.** `Vault.scan` returns the manifest's value (`"raster"` when the key is missing). A new
   `Vault.scan_order()` returns, for each grid position, the step at which it is visited. This is what
   `orchid/vault.py:_scan_order` computes today, and it moves over almost unchanged. `written_mask(name)` then uses
   `scan_order()` when no `order` is given.

4. **Orchid.** `_build_schema` passes `scan="snake" if proc.snake else "raster"`. Orchid's
   `Run._scan_order`/`_snake_positions` go away, except for the old-layout reorder (see
   [Kept in orchid](#kept-in-orchid)).

### Compatibility

- **Old vaults** have no `scan` key and read as `"raster"`, exactly as today. Orchid keeps a fallback for them:
  `procedure.yaml`'s `settings.snake` when the manifest has no `scan` key.
- **New vaults read by an older zarro:** the unknown key is ignored and the mask is C order, the same as today
  without orchid.
- **The manifest version can stay 2.** The key is optional and additive.

### Decided: a single word

`scan` is a word, `"raster"` or `"snake"`, with the rule above. A per-axis list of which axes alternate
(`"alternate": [1]`) would also cover "snake only the inner axis" in a 3-D scan, which orchid doesn't do. It can be
added later as another optional key if someone needs it; `"snake"` keeps its meaning.

---

## Z2. Run outcome on `Vault`

### Problem

How a run ended is in `metadata.yaml`: `status`, `started`, `finished`, `duration_s`. Zarro already reads that file
and merges it into `Vault.metadata` (`reader.py:212`), but it doesn't interpret it, so every reader does that for
itself:

- **orchid `Run`** has `status`, `is_complete`, `started`, `finished`, `duration` and `fridge`
  (`orchid/vault.py:84-98`);
- **the viewer's `index.py`** reads the same keys from the YAML again, for listing;
- **`written_mask`** in orchid returns "all measured" for a completed run (`orchid/vault.py:150`). Zarro's own
  `written_mask` can't do that, because it doesn't know the run completed, so it estimates even for finished
  runs.

### Proposal

1. **`Vault` properties:**

   | Property | From `metadata` | Value |
   |---|---|---|
   | `status` | `status` | `"completed"`, `"stopped"`, `"error"`, `"interrupted"`, or `None` = still running, or died before recording an end |
   | `is_complete` | | `status == "completed"` |
   | `started`, `finished` | `started`, `finished` | timezone-aware `datetime`, or `None` (ISO 8601 text in the file) |
   | `duration` | `duration_s` | seconds as `float`, or `None` |

2. **`written_mask`:** returns all-`True` when `is_complete`, as orchid's override does now.

3. **Documented vocabulary.** These keys and status values become zarro's documented convention, so other writers
   use the same words. Orchid already writes exactly these, and [data-format.md](data-format.md) already
   documents them.

4. **Orchid** drops these from `Run`. It keeps `fridge` there, because "fridge" is a lab word: the fallback to
   `procedure.yaml` is orchid's.

### Compatibility

Purely additive. Vaults without these keys give `None`.

### Decided: Z2 lands together with Z3

With Z3's `meta=` at start, `metadata.yaml` has `started` from the first moment, so `Vault.started` never needs
`procedure.yaml`. Zarro doesn't read `procedure.yaml` at all. For runs written before Z3, orchid's `Run` falls
back to `procedure.yaml`'s `started` (see [What `Run` looks like](#what-run-looks-like-after-z1z3)).

---

## Z3. Writer: metadata at start, and a `finish()` call

### Problem

- **`ZarrWriter`:**
  - At start, `metadata.yaml` holds only tags and the schema (`core.py:603-608`).
  - `write_metadata()` at the end calls `write_yaml()`, which skips with a warning when the file exists and
    `overwrite=False` (`core.py:598-600`). So orchid sets `writer.overwrite = True` before each end-of-run write
    (`orchid/runner.py:879, 1032, 1044`).
  - `overwrite` also controls whether arrays are re-created, so flipping it mid-run is fragile: one flag does two
    jobs.
- **`StreamingWriter`** writes no `metadata.yaml` until `close()` (`core.py:856-876`). A running monitor has none,
  so a viewer has no sample, operator or start time for it.
- **Orchid works around both** by writing `started` and `fridge` into `procedure.yaml` at start
  (`orchid/runner.py:736-738`), so a run whose process dies still has them.

### Proposal

1. **`ZarrWriter(..., meta={...})` and `StreamingWriter(..., meta={...})`:** metadata known at start (`started`,
   `sample`, `operator`, `fridge` and so on) goes into `metadata.yaml` and the group attributes at
   initialisation.
2. **`ZarrWriter.finish(status, **meta)` and `StreamingWriter.close(status=…, **meta)`:**
   - always update `metadata.yaml` and the attributes, merging into what is there, never skipping;
   - add `finished` and `duration_s`, measured from the writer's own start;
   - never touch the arrays.

   `write_metadata` stays for compatibility.
3. **`points_written`:** `finish()` records it when the writer counted the points (`write_point`/`write_trace`
   calls). Orchid passes it in today.
4. **Orchid** passes its start metadata to the writer. It removes the `overwrite = True` toggles. It stops writing
   `started` and `fridge` into `procedure.yaml` for new runs, though it keeps reading them there for old runs.

### Compatibility

Additive. Existing callers that use `write_metadata` keep working.

---

## Z4 (optional). Events in `StreamingWriter`

### Problem

During a monitor run, orchid's bench logs parameter changes. The runner writes them to `events.yaml` only after the
run ends (`orchid/runner.py:1391-1397`). So:

- a run whose process dies loses all its events;
- the file has no units: the viewer guesses them from controllers of the same name in other runs.

### Proposal

1. **Writer.** `StreamingWriter.log_event(param, value, *, time=None, unit=None)`:
   - `time` defaults to now (Unix seconds, the same clock as `_time`);
   - `elapsed` is computed from the writer's start;
   - buffered and appended to `events.yaml` on each `flush()`, so the file grows as samples do.

   `value` can be a number, a bool or a string. The format is exactly today's `events.yaml` (a YAML list), with an
   optional `unit`.
2. **Reader.** `Vault.events` returns the list, or `None` when there is no file. This is today's
   `orchid.utils.read_events`.
3. **Orchid:** the bench calls `writer.log_event(...)` instead of collecting a list, and passes the controller's
   unit.

### Why optional

It makes zarro own a concept (parameter changes during a monitor) that is arguably orchid's. The alternative is to
keep events in orchid and only change the runner to append to `events.yaml` on each flush. That gets the
crash benefits without touching zarro. **I'd do that alternative first**, and move it into zarro only if Qimchi or
another tool wants events.

### Decided: events stay in orchid

The zarro part above (`log_event`, `Vault.events`) is **not** proposed for now. Instead, orchid's runner appends
new events to `events.yaml` whenever the monitor flushes samples, so the file survives a crash. It keeps today's format and reader (`orchid.utils.read_events`), and adds the controller's `unit` to each
event so the viewer stops guessing. Reconsider moving it into zarro if Qimchi or another tool wants events.

---

## Kept in orchid

These stay out of zarro, in the small orchid format module (today `orchid/vault.py`):

- **Old snake layout (`vault_layout` 1).** Orchid versions before layout 2 stored snake rows in visiting order
  (odd rows reversed on disk). Zarro never wrote that layout, so reading it is orchid's history. The alternative is
  a one-off orchid script that rewrites those runs into layout 2. That rewrites real data, so it would be your
  call, run by you, never automatic.
- **`procedure.yaml`.** The runner's plan: name, sweeps, settings, hooks. It is orchid's file. `Run` keeps reading
  it for `name`, the unit fallbacks and the axes fallback for vaults without a manifest.
- **Units from other runs** for events. That is a viewer feature: it looks across a data root.

## What `Run` looks like after Z1–Z3

```python
class Run(Vault):
    """zarro.Vault plus orchid's procedure.yaml and old snake runs."""
    def __init__(self, path):
        self.procedure = load_yaml(Path(path) / "procedure.yaml")
        super().__init__(path, control=..., readouts=...)        # fallback for vaults without a manifest
        self.name = self.procedure.get("name") or self.path.name
        self.fridge = self.metadata.get("fridge") or self.procedure.get("fridge")
        self.started = self.started or _moment(self.procedure.get("started"))   # runs from before Z3
        self.control_units = ...                                  # unit fallbacks from procedure.yaml
        self._legacy_snake = ...                                  # layout 1 only
    # read(): reorders layout-1 snake runs (unchanged)
    # scan: falls back to procedure.yaml settings.snake for vaults without "scan"
```

That is about 60 lines instead of 166, and it depends only on zarro, numpy and pyyaml.

## Suggested order

1. **Z1** in zarro, then orchid's `_build_schema` passes `scan`.
2. **Z2 + Z3 together** in zarro, then orchid's runner uses `meta=` and `finish()` and drops the `overwrite`
   toggles.
3. **Orchid:** shrink `Run`, and add a test that the viewer imports nothing from orchid except the format module.
4. **Events (orchid only, any time):** the runner appends `events.yaml` during the run, with units. The Data
   Viewer is unchanged. This needs no zarro change, so it can go first.

Each step leaves both repos working on their own. The orchid side should require the zarro commit that adds the
feature it uses, the same way the `pyproject.toml` comment pins zarro for `TrailingDim` today.
