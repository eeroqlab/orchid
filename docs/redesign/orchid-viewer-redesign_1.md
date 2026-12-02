# Orchid Viewer — layout & plot redesign (implementation brief)

You are working in the Orchid codebase on the **live plotter / viewer**, a Plotly Dash app. This brief describes a redesign that has already been agreed on. Implement it in the existing app. Keep the current data plumbing (run discovery, schema reading, polling) and change layout, styling, plot titles and the line-cut control as described here.

**Reference files that come with this brief:**
- `orchid-redesign.css`: the stylesheet for the new layout. Every class and design variable in this brief is defined there, including the nine layout grids and the narrow-screen rules. Merge it into the app's `assets/`, and map its color variables onto Orchid's theme system (see §2).
- `mockup.html`: a standalone, clickable mockup that uses that stylesheet. Open it in a browser. Its markup shows the intended structure for each component. Its script is for the mockup only (fake data and stand-in charts), but it is a working reference for the layout-picker behavior. The charts in it stand in for `dcc.Graph`; real plots go inside `.ov-figure`.
- `mockup-*.png`: screenshots of the mockup at 1440 × 900: Main + 2 right with the layout menu open, Main + 2 right, 2 × 2 (with an empty slot), Single (with plots below the layout), and phone width.

Where the mockup and this brief disagree, follow the brief.

Before you start, read the existing viewer code. Find where these are built: the layout, the plot panels, the figures, the polling `dcc.Interval`, the theme system, and the "Now" and "Schema" panels. Map each section below onto that code. If something here conflicts with how the app actually works (for example, a field name in the run schema), follow the code and note the difference in your summary.

**Out of scope — do not change:**
- How each plot type reads and plots its data. The multi-line "Line · Vsd ▸ Vgt" plot works correctly; it only gains the coloring option in §6b.
- Axis ranging and units. Plots have their own auto-range, and the Now panel keeps its own value formatting.
- The heatmap's interaction. Don't add a scan-head marker, clickable rows or a selected-row outline to the heatmap; they get in the way of reading the data.

---

## 0. Goals, in priority order

1. **Give every plot a distinct title**, generated from its type and axes. Today all three are titled "current (nA)".
2. **Give the plots most of the screen.** Remove the right column. The live values move into a strip above the plots, and the run schema moves into a collapsed "Run info" section in the left sidebar.
3. **Line plots get a line-cut selector:** a slider for the outer-axis value, plus a "Follow latest row" checkbox.
3b. **Multi-line plots (one trace per outer value) are colored by the outer value**, with a gradient legend, and the live trace is highlighted (§6b).
3c. **A layout picker:** a dropdown in the plot toolbar with nine preset layouts in a 3×3 grid, replacing the "1 column / 2 columns" buttons (§5b).
4. **Live-run aids** in the Now strip: the scan direction and an "updated N s ago" indicator.
5. **Live-update behavior:** keep zoom across updates with `uirevision`. Look into partial updates (`Patch` / `extendData`) only after checking how Orchid updates figures now (see §9).
6. **Polish:** a non-green Stop button that asks for confirmation, a ⋯ menu per plot, readable grey text, a proper minus sign. All of it must work across every Orchid theme.

---

## 1. Page structure

```
Header (full width, panel background, bottom border)
 ├─ Brand: "orchid" / "Viewer"
 ├─ Run name (bold) + data path (mono, muted, ellipsis)
 ├─ Progress: "1614 / 4141 pts · ~01:15 left"   (no % in text; the bar shows it)
 ├─ Elapsed: "00:48"
 ├─ Status pill: ● RUNNING / DONE / STOPPED / ERROR
 ├─ [■ Stop run…]  neutral button, red square icon → ConfirmDialog
 └─ Appearance (the existing theme switcher, kept as is)
Progress bar (3 px, full width, accent fill = fraction done)

Body: flex row, wraps on narrow screens
 ├─ Sidebar (248–280 px)
 │   ├─ Runs card
 │   ├─ Plots card (list + "+ Add plot" secondary button)
 │   └─ Run info card (collapsed by default; holds the old Schema panel)
 └─ Main (flex: 999 1 640px; min-width: 0)
     ├─ Now strip (live values)
     ├─ Plot toolbar (plot count on the left · [▦ Layout: Main + 2 right ▾] on the right, §5b)
     └─ Plot grid (CSS grid driven by the selected layout, §5b)
```

Remove the right-hand column entirely. Keep the left sidebar collapsible (`«` button) if that already exists.

### Dash skeleton

```python
app.layout = html.Div(className="ov-root", children=[
    header(),                               # html.Header(className="ov-header")
    html.Div(className="ov-body", children=[
        html.Aside(className="ov-sidebar", children=[runs_card(), plots_card(), run_info_card()]),
        html.Main(className="ov-main", children=[
            now_strip(),
            plot_toolbar(),
            html.Div(id="plot-grid", className="ov-grid"),   # plot cards rendered into this
        ]),
    ]),
    # keep the existing Interval / Stores; add:
    dcc.ConfirmDialog(id="confirm-stop", message="Stop this run? Points measured so far are kept."),
])
```

---

## 2. Styling and themes

Orchid has several themes. **Don't hardcode colors.** Find the existing theme mechanism (CSS variables, a theme dict, Plotly templates per theme…) and express the new layout in its terms.

The values below are the reference light theme from the mockup. Use them to understand the roles; for each role, map to the existing theme variable or add one to **every** theme.

| Role | Light reference | Used for |
|---|---|---|
| `bg` | `#f4f6f5` | page background |
| `panel` | `#ffffff` | cards, header |
| `border` | `#e2e6e3` | card borders |
| `hair` | `#eef0ee` | row dividers, gridlines |
| `text` | `#17201c` | titles, values |
| `text-2` | `#3f4a45` | secondary labels, control text |
| `muted` | `#5f6b66` | small labels, units, indices — must keep ≥ 4.5:1 contrast on `panel` in every theme |
| `accent` / `accent-ink` / `accent-tint` | `#1f6b4f` / `#165a41` / `#e7f2ec` | selected states, progress bar, Add plot, Follow checkbox |
| `live` | `#1f8a5f` | running dot, status pill dot |
| `warn` | amber | "no new data" state |
| `danger` / `danger-ink` / `danger-border` | `#b8402c` / `#8a2a1c` / `#d9c5c1` | Stop button icon/text/border, ERROR pill |
| `chip` | `#f1f3f2` | chips, icon-button hover, control-bar background |

Layout CSS (theme-independent; put in `assets/` if that's where Orchid's CSS lives):

```css
.ov-body{display:flex;flex-wrap:wrap;gap:16px;padding:20px 24px 32px;align-items:flex-start}
.ov-sidebar{flex:1 1 248px;max-width:280px;min-width:240px;display:flex;flex-direction:column;gap:16px}
.ov-main{flex:999 1 640px;min-width:0;display:flex;flex-direction:column;gap:16px}
.ov-grid{display:grid;gap:16px}                      /* columns/areas come from the layout, §5b */
.ov-card{border-radius:10px;padding:14px 18px 16px;min-width:0}   /* colors from theme vars */
.ov-num{font-family:var(--mono);font-variant-numeric:tabular-nums}
```

Rules:
- Every number (values, indices, counts, paths) uses the monospace font with tabular figures. Labels and titles use the sans font. Keep the fonts Orchid already uses.
- Green / accent means "go, active or selected" only. **Stop is never the accent color**, in any theme.
- Check every theme: muted text contrast, Stop button, status pill, chips, control bar.

---

## 3. Number formatting

```python
MINUS = "−"

def fmt(v: float, decimals: int) -> str:
    s = f"{abs(v):.{decimals}f}"
    return (MINUS if v < 0 and float(s) != 0 else "") + s
```

- Use U+2212 for the minus sign, attached to the number: `−1.25 mV`, never `− 48.2`. The Now panel currently shows a gap between the sign and the value; fix that.
- **Units:** leave as they are. Each plot keeps its own auto-ranging, and the Now panel keeps its own unit choice.

---

## 4. Plot titles (auto-generated)

Each plot config already has a type and axes. Build the titles from those:

| Plot type | Title | Subtitle |
|---|---|---|
| Heatmap (readout vs X × Y) | `Current map` (readout name, title-cased + " map") | `current · Vgt × Vsd` |
| Line at a fixed outer value | `Line cut` | `current vs Vgt at Vsd = −1.25 mV (latest)` |
| Line, all outer values | `Gate sweeps` (inner-axis name + " sweeps"; fall back to `<readout> vs <inner>, all <outer>`) | `current vs Vgt, one trace per Vsd, colored by Vsd` |

Rules:
- If the user renamed a plot, show their name.
- Use the same title in the sidebar Plots list. Each list row gets a small type glyph: a gradient square for a heatmap, a single-line icon for a line plot, a stacked-lines icon for a multi-trace plot.

---

## 5. Plot card anatomy

```
┌───────────────────────────────────────────────────────────┐
│ Title (14/600)                       [chip]   [⋯]        │
│ Subtitle (12, muted)                                      │
│ [optional control bar: chip background, 8 px radius]      │
│ dcc.Graph                                                 │
└───────────────────────────────────────────────────────────┘
```

- Replace **Edit** and **✕** with a single ⋯ menu (`aria-label="<title> options"`) holding: Edit…, Duplicate, Remove. Remove asks for confirmation while a run is live. Use `dbc.DropdownMenu` if dash-bootstrap-components is already a dependency; otherwise a small `html.Details` popover.
- Remove the per-plot Edit/✕ buttons from the sidebar list too. The list is for navigation (click → scroll to the card).
- Use the same Plotly margins on all cards, so axes line up across cards. Pick values that fit the current figures; heatmaps add room on the right for the colorbar.
- Plot rendering itself — traces, colorscales, axis ranges, ticks — is unchanged.

---

## 5b. Layout picker

Replaces the sidebar "Layout" section (1 column / 2 columns / Reset layout).

### Where and what

- In the **plot toolbar**, right-aligned above the plot grid. The trigger is one button: a small icon of the current layout + `Layout: Main + 2 right` + ▾ (`aria-haspopup`, `aria-expanded`).
- Clicking opens a popover (about 250 px wide, anchored to the button's right edge, closes on pick, outside click or Esc):
  - a header row, `Layout`, with the hint `Alt+1…9` on the right;
  - a **3 × 3 grid of icon buttons** (`role="menuitemradio"`, `aria-checked`, `title`/`aria-label` = name + shortcut). The selected one has an accent border and tint;
  - a footer with the current layout's name and slot count, plus a `Reset layout` link.
- Icons are drawn the way your reference screenshot shows: a rounded frame with the slots inside. In "main" layouts the main slot is dark and the secondary slots lighter. Build them from the same slot definitions as the grid (below), as small CSS boxes or inline SVG, so icons and layouts can't drift apart.

### The nine layouts (menu order, left→right, top→bottom; also the Alt+N order)

| # | id | Name | Slots | `grid-template-columns` | `grid-template-areas` | Typical use |
|---|---|---|---|---|---|---|
| 1 | `single` | Single | 1 | `1fr` | `"a"` | One plot, full size |
| 2 | `main2r` | Main + 2 right | 3 | `2fr 1fr` | `"a b" "a c"` | Heatmap + line cut + sweeps (**default**) |
| 3 | `g2x2` | 2 × 2 | 4 | `1fr 1fr` | `"a b" "c d"` | I/Q, amplitude/phase, several readouts |
| 4 | `cols2` | 2 columns | 2 | `1fr 1fr` | `"a b"` | Comparing two readouts/runs |
| 5 | `main2b` | Main + 2 below | 3 | `1fr 1fr` | `"a a" "b c"` | Wide map or time trace with two zooms |
| 6 | `main3r` | Main + 3 right | 4 | `2fr 1fr` | `"a b" "a c" "a d"` | Main measurement + monitors |
| 7 | `rows2` | 2 rows | 2 | `1fr` | `"a" "b"` | Shared x-axis (amplitude & phase vs f) |
| 8 | `cols3` | 3 columns | 3 | `1fr 1fr 1fr` | `"a b c"` | Three readouts of one sweep |
| 9 | `g3x2` | 3 × 2 | 6 | `1fr 1fr 1fr` | `"a b c" "d e f"` | Overview of many readouts |

(Write each `fr` as `minmax(0, Nfr)` so wide plots can't push columns open.)

Define these once, as data:

```python
LAYOUTS = {
  "main2r": dict(name="Main + 2 right", cols="minmax(0,2fr) minmax(0,1fr)",
                 areas=["a b", "a c"], main=True),
  ...
}
```

Both the icon renderer and the grid renderer read from this definition.

### Behavior

- **Fill the window.** In a layout, the grid's height is the viewport height minus header, Now strip and toolbar (`height: calc(100vh - <offset>)`, or flex-grow inside a full-height column), and grid rows are `minmax(0, 1fr)`. Each `dcc.Graph` fills its card (`style={"height": "100%"}` plus `responsive=True`, or a `ResizeObserver`-driven relayout), so a live run can be watched without scrolling.
- **Assigning plots to slots:**
  - Plots fill slots in sidebar-list order.
  - In layouts with a main slot, the first heatmap goes into slot `a`, ahead of list order.
  - Dragging a card's title onto another card swaps them (stretch goal; reordering the sidebar list is enough for v1).
- **More plots than slots:** the extras flow into an ordinary 2-column grid **below** the layout. Put a divider between them: `Single shows 1 · 2 more below`. Page scrolling is allowed only in this case.
- **Fewer plots than slots:** each empty slot shows a dashed outline with a `+ Add plot` button that opens the existing Add plot dialog.
- **Remembering:** store the layout id with the plot configuration (per plot set, or per run type if Orchid has that concept), with `main2r` as the default. Use `dcc.Store(storage_type="local")` as a fallback only.
- **Keyboard:** `Alt+1…9` picks a layout. This needs a small clientside listener on `document` (`keydown`, `e.altKey && e.code === "Digit1"…`) that writes to the layout store. Ignore it while focus is in a text input.
- **Narrow screens (< ~900 px):** every layout collapses to one scrolling column in list order, with empty slots and the "more below" divider hidden.
- Split ratios are fixed for v1 (⅔/⅓, ½/½, ⅓ each). No draggable dividers.

---

## 6. Line-cut selector (line plots at a fixed outer value)

Add a **control bar** at the top of the card, between the subtitle and the graph:

```
Vsd [──────●───] −1.25 mV   ☑ Follow latest row
```

- `dcc.Slider` over the outer-axis indices that have data, with no marks. Show the selected value as a formatted label next to it (mono).
- Checkbox **Follow latest row** replaces today's "latest" checkbox under the plot. Ticked: the cut tracks the active row. Moving the slider unticks it. Ticking it snaps back to the active row.
- While following the live row, mark the newest point with a dot in the accent color.
- Subtitle: `… at Vsd = {fmt(vsd,2)} mV`, plus ` (latest)` when following.
- Keep the state per plot in a `dcc.Store` (pattern-matching IDs if plots are dynamic), e.g. `{"follow": True, "row": None}`. Use `ctx.triggered_id` to tell user actions from interval ticks.
- **The heatmap gets no selector.**

---

## 6b. Multi-line plots colored by the outer axis ("Line · Vsd ▸ Vgt")

For line plots that draw one trace per outer-axis value (e.g. one Vgt sweep per Vsd), color each trace by its outer value instead of drawing them all in one color. The data, axes and trace construction stay as they are now; only trace styling and the legend change.

- **Color scale:** a sequential ramp whose **lightness changes** from one end to the other, so traces can be told apart without relying on hue. Reference (light theme), dark → light:

  ```python
  from plotly.colors import sample_colorscale
  SWEEP = [[0, "#14324f"], [0.33, "#2f6f8f"], [0.67, "#5fa8a0"], [1, "#a8d5b8"]]

  def trace_color(v, vmin, vmax):
      t = 0.0 if vmax == vmin else (v - vmin) / (vmax - vmin)
      return sample_colorscale(SWEEP, [t])[0]
  ```

  - `vmin`/`vmax` come from the **full axis range in the schema** (e.g. −5 → 5 mV), not from the rows measured so far, so a row's color never changes as the run continues.
  - Each theme should define its own ramp (add a `sweep_colorscale` entry, or equivalent, to every theme). On dark themes, run the ramp from dim to bright so the lightest traces don't vanish. Also allow picking a ramp from the plot's Edit dialog if it's cheap; otherwise use the theme's.
- **Completed traces:** `line.width = 1.3`, no markers, `hoverinfo` showing the outer value (`Vsd −2.25 mV`) plus x and y.
- **Live trace** (the row in progress): drawn last so it sits on top, in the theme's accent color, `width = 2.2`. Once the row completes, restyle it to its ramp color.
- **Legend:** turn off Plotly's per-trace legend (`showlegend=False` on every trace) — 41 entries are useless. Put a compact legend in the card header instead, right-aligned next to the title:

  ```
  Vsd −5 mV [════ gradient ════] −1.5 mV     ── live · −1.25 mV
  ```

  - The gradient spans the outer values actually measured so far (first to latest completed row), so the labels match what's on the plot. It's an HTML element: a `linear-gradient` built from the same ramp.
  - The "live" swatch is a short accent-colored line with the live row's value.
  - If an HTML legend is awkward in the current card structure, a Plotly colorbar from a dummy trace works too: `go.Scatter(x=[None], y=[None], mode="markers", showlegend=False, marker=dict(colorscale=SWEEP, cmin=vmin, cmax=vmax, color=[vmin], showscale=True, colorbar=dict(title="Vsd (mV)", orientation="h", thickness=8, len=0.35, x=1, xanchor="right", y=1.02, yanchor="bottom")))`.
- **Many rows:** draw all of them by default. If there are more than about 40 traces, offer "show every k-th row" in the plot's Edit dialog rather than thinning automatically.
- **Plot list glyph:** this plot type's icon in the sidebar shows three stacked lines in three ramp colors.
- **Live updates:** adding a new row means appending a trace. If §9.2 concludes that partial updates are worthwhile, use `Patch().data.append(...)` for the new trace and update the previous live trace's color in the same patch.

---

## 7. Now strip (replaces the right "Now" panel)

A single horizontal card above the plot grid, wrapping on narrow screens:

```
Vsd             Vgt                         │ current        last 40 points         ● updated 0.4 s ago · 8 pts/s
−1.25 mV 16/41  −0.96 V 3/101 [← reverse]   │ −48.2 pA       ╱╲_╱‾╲ (sparkline)
```

- Values are 18 px mono. Indices are 12 px muted.
- **Direction chip** for the fastest axis in snake mode: `← reverse` / `→ forward`. In snake mode the index is a grid position, not progress within the row, so the arrow resolves that ambiguity. Hide the chip for non-snake scans.
- Readouts keep their current formatting and units. Keep the existing "Choose" control for which readouts appear.
- **Sparkline** (optional; skip it if it costs noticeable performance): the last 40 readings in **time order**, in a 160×28 static graph or inline SVG.
- **"updated N s ago · R pts/s"** is computed from the newest point's timestamp. If nothing has arrived for more than 5× the expected interval, switch to the warn color and `no new data for 12 s`. This separates "measurement stalled" from "viewer frozen".

---

## 8. Sidebar and header

**Runs card**
- Title `Runs`, with total size on the right (mono, muted).
- The active run row (tinted `accent-tint`) shows a status dot, name, `Keep run` button, and a mono line `20:44 · running · 55.0 kB`.
- Below it, a sentence explaining retention: `0 of 5 runs kept. Unkept runs are cleared after N newer runs.` Use the real rule from the code.

**Plots card**
- Header: `Plots` + secondary `+ Add plot` button (outlined, accent text — no longer a full-width filled bar).
- The list uses the auto titles (§4) + a type glyph. No Edit/✕ here.
- If the "for 'hea…'" run filter stays, give it enough width or move it into the Add plot dialog.

**Run info card** (the old Schema panel)
- `html.Details` / `html.Summary`, **collapsed by default**.
- Summary line: `Run info` + mono muted `sweep · 41 × 101 · snake`.
- Expanded: key/value rows for Started, Write mode, Scan order, each axis (`1. Vsd  41 pts · −5 → 5 mV`), and the readouts with units.

**Header**
- Progress text: `{done} / {total} pts · ~{mm:ss} left`. Drop the `39%`, because the bar shows it.
- Status pill states: `RUNNING` (accent tint + live dot), `DONE` (neutral), `STOPPED` (neutral), `ERROR` (danger tint).
- **Stop run…**: neutral outlined button, danger-colored square icon and text. Clicking it sets `confirm-stop.displayed=True`, and `submit_n_clicks` then sends the actual stop. Disable it when the run isn't running.
- Appearance: keep the existing theme switcher.

---

## 9. Live-update mechanics — investigate first

1. **`uirevision` (do this):** set it on every figure to a value that only changes when the plot config or run changes (e.g. `f"{run_id}:{plot_id}"`). Zoom and pan then survive data updates. If Orchid already does this, leave it.
2. **Partial updates (verify before changing anything):** read how the viewer refreshes figures now. Answer:
   - Does each tick rebuild whole figures from the full dataset, or already append?
   - How is data read from disk (whole file each tick vs. incremental cursor)? Does the reader support "points after index N"?
   - Is there a measured performance problem (tick duration, payload size, browser lag) at realistic run sizes?

   Report findings first. Only if full rebuilds are measurably slow **and** the reader can supply incremental data, propose a change using `dash.Patch` (heatmap z cells) and `dcc.Graph.extendData` (line traces), keeping full rebuilds for run, config or theme changes. Don't restructure the data path without confirming with the user.
3. **Pause when hidden (optional, low risk):** a clientside callback that skips updates while `document.hidden` is true.
4. **Layout changes** (§5b) only restyle the grid container and card placement. They must not rebuild figures — `uirevision` keeps zoom, and Plotly just resizes.

---

## 10. Responsive behavior

- Below about 900 px the sidebar stacks above the main column (the flex-wrap already handles this), and every layout collapses to one scrolling column (§5b).
- The header wraps. The path truncates with an ellipsis instead of pushing the controls off-screen.
- The Now strip wraps. The "updated" indicator drops to its own line.

---

## 11. Acceptance checklist

- [ ] No two plot cards share a title. The sidebar list matches the card titles.
- [ ] Apart from §6b's trace colors and legend, plot rendering, axis ranges and units are unchanged from before.
- [ ] Zooming into a plot and waiting through 10+ updates keeps the zoom.
- [ ] The line-cut slider selects a row and unticks "Follow latest". Ticking it jumps back to the active row, and the head dot moves as points arrive.
- [ ] The heatmap has no added markers, outlines or click behavior.
- [ ] Multi-line plots: each trace colored by its outer value, colors stay fixed as the run progresses, live trace in accent color on top, gradient legend in the card header, no Plotly per-trace legend, and the ramp is readable in every theme.
- [ ] Stop asks for confirmation and is never the accent color.
- [ ] The right column is gone. Run info is collapsed by default and opens on click.
- [ ] Stopping data (kill the writer) turns the indicator to "no new data for N s" within a few seconds.
- [ ] The layout dropdown sits in the plot toolbar and shows all nine layouts in a 3×3 grid, with the selected one highlighted. Alt+1…9 also switch layouts.
- [ ] In each layout, the plots fill the window with no page scroll, unless there are more plots than slots. Then a "N more below" divider appears. Empty slots show "+ Add plot".
- [ ] With Main + 2 right, the heatmap takes the main slot.
- [ ] Switching layouts keeps zoom and doesn't refetch or rebuild figures.
- [ ] The chosen layout is remembered after reload.
- [ ] Every theme: muted text is readable (≥ 4.5:1), and the Stop button, status pill, chips and control bar look right.
- [ ] Minus signs are U+2212 and attached to the number.
- [ ] A short written report on §9.2 findings comes with the change.

Suggested order: plot titles and card chrome (§4–5) → layout and sidebar (§1, §7, §8) → layout picker (§5b) → line-cut selector (§6) → colored multi-line plots (§6b) → `uirevision` + the §9.2 investigation → theme pass → polish.
