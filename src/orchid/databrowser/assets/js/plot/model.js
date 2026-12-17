// The Plot page's model: quantities, plots, defaults, the add/edit form's rules (a draft is never invalid), labels
// and colours. Pure functions over the run description from /api/plot/run. Same rules and names as the live
// plotter's sidebar (docs/design/reference/live-plotter-plots.md); titles are "Plot N" here by decision.

// Line colours (colour.md "Line colours", 2026-12-15): Okabe–Ito as published, then ink. Readout slots are the
// first three (server: plotdata.SLOTS), the Colour row all seven, pins the six from amber on.
export const PALETTE = [
  ['#0072B2', 'blue'], ['#E69F00', 'amber'], ['#CC79A7', 'pink'], ['#56B4E9', 'sky'],
  ['#009E73', 'green'], ['#D55E00', 'vermilion'], ['#181817', 'ink'],
];
export const INK = '#181817';
// The colours before 2026-12-15, in their old order: a saved one becomes the colour at the same place in PALETTE.
const OLD_COLOURS = ['#257DE0', '#AD7E00', '#D6578F', '#5E8F2A', '#7B61D9', '#16998A', '#9A5B2E'];
// A saved line or pin colour as now: an old one mapped, one of the palette kept, anything else null (the default).
export function savedColour(c) {
  if (typeof c !== 'string') return null;
  const k = c.toUpperCase(), old = OLD_COLOURS.indexOf(k);
  if (old >= 0) return PALETTE[old][0];
  return PALETTE.some(([v]) => v === k) ? k : null;
}
export const RAW = '#B9B9B4';
export const MAX_DEFAULT = 4;
export const DRAWS = [['auto', 'Auto'], ['lines', 'Lines'], ['points', 'Points'], ['both', 'Both']];

export const STEPS = {                      // op -> name, default settings (process.OPS on the server)
  smooth: { name: 'Smooth', settings: { window: 5 } },
  background: { name: 'Subtract background', settings: { mode: 'linear', region: 15 } },
  derivative: { name: 'Derivative', settings: {} },
  normalize: { name: 'Normalize', settings: {} },
  offset_scale: { name: 'Offset / scale', settings: { a: 1, b: 0 } },
};

// ── quantities ───────────────────────────────────────────────────────

// Everything a plot can use, by id: the sweep axis controllers (or time) and the plottable readouts. A 2D run: its
// swept dimensions (grid axes, a trace's freq) with their values, and readouts with their `dims`.
// Stacked axes (`stack:Vsd,Vgt`, named `Vsd ▸ Vgt`) are axes too, with the combined index as their values and
// their two dimensions as `parts`.
const cats = new WeakMap();
export function catalogue(run) {
  if (cats.has(run)) return cats.get(run);
  const axis = run.two_d
    ? run.dims.map(d => ({ id: d.id, name: d.name, unit: d.unit, kind: 'axis', color: '#181817', plot: true, values: d.values, n: d.n }))
    : run.controllers.map(c => ({ id: c.id, name: c.name, unit: c.unit, kind: 'axis', color: '#181817', plot: true }));
  const stacks = (run.stacks || []).map(d => ({ id: d.id, name: d.name, unit: null, kind: 'axis', stack: true, parts: d.parts,
    color: '#181817', plot: true, n: d.n, values: Float64Array.from({ length: d.n }, (_, i) => i) }));
  const readouts = run.quantities.map(q => ({ ...q, kind: 'readout' }));
  const byId = new Map([...axis, ...stacks, ...readouts].map(q => [q.id, q]));
  const cat = { axis, stacks, readouts, byId };
  cats.set(run, cat);
  return cat;
}

export const qName = (cat, id) => cat.byId.get(id)?.name ?? id;
export const isAxis = (cat, id) => cat.byId.get(id)?.kind === 'axis';

// ── plots ────────────────────────────────────────────────────────────

let serial = 0;
export const newId = () => `p${Date.now().toString(36)}${(serial++).toString(36)}`;

export function makePlot(y, x, extra = {}) {
  return { id: newId(), type: 'line', y, x, index: false, draw: 'auto', color: null, steps: [], ...extra };
}

export function makeHeat(z, x, y, extra = {}) {
  return { id: newId(), type: 'heat', z, x, y, at: {}, cmap: 'auto', rev: false, range: 'auto', crange: null, pins: [], steps: [], ...extra };
}

// One plot per single-value quantity in procedure order, against the first controller, at most four.
export function defaults(run) {
  if (run.two_d) return defaults2d(run);
  if (!run.one_d) return [];
  const cat = catalogue(run);
  const x = run.controllers[0]?.id;
  return cat.readouts.filter(q => q.plot).slice(0, MAX_DEFAULT).map(q => makePlot(q.id, x));
}

export function colorOf(cat, plot) {
  return plot.color || cat.byId.get(plot.y)?.color || INK;
}

// Lines when x is the sweep axis, time or the index; points (with a faint line) when x is a readout.
// Auto: lines along a sweep axis or the index, points against a readout; a short line (≤ SHORT points, polish-01 P7)
// both, so its few samples show. `n`: the number of points, when known.
export const SHORT = 25;
export function drawMode(cat, plot, n = 0) {
  if (plot.draw !== 'auto') return plot.draw;
  if (n > 0 && n <= SHORT) return 'both';
  return plot.index || isAxis(cat, plot.x) ? 'lines' : 'points';
}

export const xKey = plot => (plot.index ? `index` : plot.x);

export function describe(cat, plot) {
  if (plot.type === 'heat') return `${qName(cat, plot.z)} · ${qName(cat, plot.x)} × ${qName(cat, plot.y)}`;
  if (plot.type === 'multi') return `${qName(cat, plot.y)} vs ${qName(cat, plot.x)} · per ${qName(cat, plot.per)}${plot.waterfall ? ' · waterfall' : ''}`;
  return `${qName(cat, plot.y)} vs ${plot.index ? 'index' : qName(cat, plot.x)}${plot.cut ? ' · cut' : ''}`;
}

// The plot list's line: `current vs Vgt`, plus the drawing only when it isn't Auto (polish-01 P1); a multi-line plot
// `s21.mag vs freq · 41 lines`, the count drawn (polish-01 P4; its legend names the per axis).
export function subtitle(cat, plot) {
  if (plot.type === 'multi') {
    const n = lineRows(dimOf(cat, plot.per)?.n || 0).length;
    return `${qName(cat, plot.y)} vs ${qName(cat, plot.x)} · ${n} line${n === 1 ? '' : 's'}${plot.waterfall ? ' · waterfall' : ''}`;
  }
  return `${describe(cat, plot)}${plot.draw && plot.draw !== 'auto' ? ` · ${plot.draw}` : ''}`;
}

// ── the form ─────────────────────────────────────────────────────────

// A new plot: the next readout not plotted yet, against the first controller.
export function newPlot(run, plots) {
  const cat = catalogue(run);
  const used = new Set(plots.map(p => p.y));
  const q = cat.readouts.find(r => r.plot && !used.has(r.id)) || cat.readouts.find(r => r.plot);
  return makePlot(q?.id ?? run.controllers[0]?.id, run.controllers[0]?.id);
}

// The plot's fields after one pick in the form, kept valid (polish-01 P3). Picking for one axis what the other
// shows swaps them; the index belongs to x only, so a swap (or picking an x) turns it off.
export function change(run, plot, field, value) {
  const cat = catalogue(run);
  // The form's Readout and Component pick y: the readout's current component when it has it, else its first.
  if (field === 'readout' || field === 'component') {
    const cur = cat.byId.get(plot.y);
    const q = field === 'readout' ? pickQuantity(cat, value, cur?.component, r => r.plot)
      : pickQuantity(cat, groupOf(cat, plot.y), value, r => r.plot && r.component === value);
    return q ? change(run, plot, 'y', q.id) : change(run, plot, null);
  }
  const d = { y: plot.y, x: plot.x, index: plot.index, draw: plot.draw, color: plot.color };
  if (field === 'swap') {
    [d.y, d.x] = [d.x, d.y];
    d.index = false;
  } else if (field === 'y' || field === 'x') {
    const q = cat.byId.get(value);
    if (!q || !q.plot) return d;
    if (field === 'y') {
      if (!d.index && d.x === value) d.x = d.y;
      d.y = value;
    } else {
      if (d.y === value) d.y = d.x;
      d.x = value;
      d.index = false;
    }
  } else if (field === 'index') d.index = !!value;
  else if (field === 'draw' && DRAWS.some(([k]) => k === value)) d.draw = value;
  else if (field === 'color') d.color = value || null;
  if (d.x === d.y) d.x = run.controllers.find(c => c.id !== d.y)?.id ?? cat.readouts.find(r => r.plot && r.id !== d.y)?.id ?? d.x;
  return d;
}

// ── steps ────────────────────────────────────────────────────────────

export const newStep = op => ({ op, on: true, ...structuredClone(STEPS[op].settings) });

// What a saved step's settings may be (polish-01 B1): anything else, or an op this version doesn't know, and the
// step is dropped on load.
const STEP_CHECKS = {
  smooth: { window: v => Number.isInteger(v) && v >= 1 && v <= 999 },
  background: { mode: v => v === 'constant' || v === 'linear', region: v => Number.isFinite(v) && v > 0 && v <= 100 },
  offset_scale: { a: Number.isFinite, b: Number.isFinite },
};
// Saved steps as page steps: known ops with good settings (missing ones take their defaults, unknown keys go);
// `dropped` counts the rest.
export function cleanSteps(list) {
  const steps = [];
  let dropped = 0;
  for (const st of Array.isArray(list) ? list : []) {
    const op = st && typeof st === 'object' ? st.op : null;
    const checks = STEP_CHECKS[op] || {};
    const bad = !Object.hasOwn(STEPS, op) || ('on' in st && typeof st.on !== 'boolean') || ('along' in st && typeof st.along !== 'string')
      || Object.entries(checks).some(([k, ok]) => k in st && !ok(st[k]));
    if (bad) { dropped++; continue; }
    const step = newStep(op);
    for (const k of Object.keys(checks)) if (k in st) step[k] = st[k];
    if ('on' in st) step.on = st.on;
    if (st.along) step.along = st.along;
    steps.push(step);
  }
  return { steps, dropped };
}

// Steps belong to a plot. A map's run along its X or Y (`along`); a line's run against its x (no `along`); a cut has
// none of its own and shows its map's. `stepsFor` copies a list for another plot: Duplicate's copy, a cut turned into a Line, "Copy
// steps from Plot N" and old workspaces' shared steps.
export function stepsFor(steps, plot, cat = null) {
  const out = structuredClone(steps || []);
  const parts = d => cat?.byId.get(d)?.parts || [d];
  const ok = plot.type === 'heat' ? [...parts(plot.x), ...parts(plot.y)] : [];
  for (const st of out) {
    if (plot.type !== 'heat') delete st.along;
    else if (['smooth', 'background', 'derivative'].includes(st.op) && !ok.includes(st.along)) st.along = parts(plot.x).at(-1);
  }
  return out;
}

// The steps a plot shows: its own, or its map's for a cut.
export function shownSteps(cat, plots, plot) {
  if (plot.cut) return mapFor(cat, plots, plot)?.steps || [];
  return plot.steps || [];
}
export const activeCount = steps => (steps || []).filter(s => s.on !== false).length;

// `twoD`: steps on a plane name their axis (`along Vgt · 3 pts`, brief plot-2d §6a).
export function summary(step, along, twoD = false) {
  const a = twoD && step.along ? step.along : along;
  switch (step.op) {
    case 'smooth': return twoD && step.along ? `along ${a} · ${step.window} pts` : `window ${step.window} pts`;
    case 'background': return twoD && step.along ? `${step.mode} along ${a} · outer ${step.region} %` : `${step.mode} in ${along} · outer ${step.region} %`;
    case 'derivative': return `d/d${a}`;
    case 'normalize': return twoD ? '0 … 1 · whole map' : 'min → 0, max → 1';
    case 'offset_scale': return `a = ${fmtNum(step.a)}, b = ${fmtNum(step.b)}`;
    default: return '';
  }
}

// ── numbers ──────────────────────────────────────────────────────────

const MINUS = '−';
// Four significant digits, a real minus sign.
export function fmtNum(v, digits = 4) {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—';
  if (v === 0) return '0';
  const a = Math.abs(v);
  const text = a >= 1e5 || a < 1e-3 ? a.toExponential(digits - 1).replace('e+', 'e') : String(+a.toPrecision(digits));
  return (v < 0 ? MINUS : '') + text;
}
export const withUnit = (v, unit) => (Number.isFinite(v) ? `${fmtNum(v)}${unit ? ` ${unit}` : ''}` : '—');
export const label = (name, unit) => (unit ? `${name} (${unit})` : name);


// ── 2D (brief plot-2d) ───────────────────────────────────────────────

// Colour maps (colour.md, the Design's CMAPS): signed and magnitude for Auto, then the live plotter's maps (plotly's
// stops, sampled at nine points; Viridis, Greys and Twilight keep the Design's).
export const CMAPS = {
  signed: ['#123E73', '#257DE0', '#A9C8EF', '#F2F2EF', '#F7C9A2', '#F4511E', '#8A2410'],
  mag: ['#FBF6EF', '#F7C9A2', '#F4511E', '#8A2410', '#1E1413'],
  viridis: ['#440154', '#3B528B', '#21918C', '#5EC962', '#FDE725'],
  cividis: ['#00224E', '#173870', '#424E6C', '#60646F', '#7D7C76', '#9B9476', '#BCAD6C', '#DDC957', '#FEE838'],
  inferno: ['#000004', '#210C46', '#56106C', '#892268', '#BA3853', '#E25B31', '#F88F0E', '#F8CA36', '#FCFFA4'],
  magma: ['#000004', '#1E0F44', '#501379', '#832580', '#B63878', '#E45464', '#FA8965', '#FEC488', '#FCFDBF'],
  plasma: ['#0D0887', '#4C03A0', '#7D07A6', '#A82395', '#CB4778', '#E56C5C', '#F89640', '#FDC528', '#F0F921'],
  greys: ['#FBFBFA', '#BDBDB8', '#7C7C77', '#3C3C39', '#181817'],
  rdbu: ['#67001F', '#BB2A34', '#E58267', '#FBCDB6', '#F7F7F7', '#C1DDEC', '#6BACD0', '#2A71B2', '#053061'],
  balance: ['#171C42', '#1E4AA0', '#3786BA', '#96B9C5', '#DCD5D3', '#D7A491', '#BE573F', '#8C1926', '#3C0911'],
  twilight: ['#E2D9E2', '#7E8EBF', '#5E3C99', '#2F1436', '#7D2B54', '#C2715B', '#E2D9E2'],
};
// The Colours menu: [key, name, group (the first of each), hint].
export const CMAP_MENU = [['auto', 'Auto', '', 'Orange for one sign; blue–orange centred on 0 when both'],
  ['viridis', 'Viridis', 'Sequential'], ['cividis', 'Cividis'], ['inferno', 'Inferno'], ['magma', 'Magma'], ['plasma', 'Plasma'],
  ['greys', 'Greys'], ['rdbu', 'RdBu', 'Diverging', 'For signed data; pick Symmetric around 0 in the range menu'],
  ['balance', 'Balance', '', 'For signed data; pick Symmetric around 0 in the range menu'], ['twilight', 'Twilight', 'Cyclic', 'For phase']];
export const cmapStops = (k, rev = false) => {
  const st = k === 'auto' || !CMAPS[k] ? CMAPS.signed : CMAPS[k];
  return rev ? [...st].reverse() : st;
};
export const UNWRITTEN = '#D6D6D1';
export const PIN_COLORS = ['#E69F00', '#CC79A7', '#56B4E9', '#009E73', '#D55E00', '#0072B2'];   // amber, pink, sky, green, vermilion, blue
export const MAX_PINS = 6;
export const RANGES = [['auto', 'Auto'], ['full', 'Full range', 'min – max'], ['clip', 'Clip 1–99 %', 'ignores spikes'],
  ['sym', 'Symmetric around 0', ''], ['log', 'Log', '']];

export const dimOf = (cat, id) => (cat.byId.get(id)?.kind === 'axis' ? cat.byId.get(id) : null);
export const dimsOf = (cat, rid) => cat.byId.get(rid)?.dims || [];
// The dimensions of an axis: a stacked axis's two, else the axis itself.
export const partsOf = (cat, d) => cat.byId.get(d)?.parts || [d];
export const isStack = (cat, d) => !!cat.byId.get(d)?.stack;
// The axes a readout runs along: its dimensions, then the stacked axes of two of them.
export const axesOf = (cat, rid) => {
  const ds = dimsOf(cat, rid);
  return [...ds, ...cat.stacks.filter(t => t.parts.every(d => ds.includes(d))).map(t => t.id)];
};
const fitsAxis = (cat, rid, d) => axesOf(cat, rid).includes(d);
// Two axes of a readout that share no dimension: a map's X and Y.
export const apart = (cat, rid, x, y) => fitsAxis(cat, rid, x) && fitsAxis(cat, rid, y) && !partsOf(cat, x).some(d => partsOf(cat, y).includes(d));
const mid = (cat, d) => Math.floor((dimOf(cat, d)?.n || 1) / 2);
export const atIndex = (cat, plot, d) => {
  const n = dimOf(cat, d)?.n || 1, v = plot.at?.[d];
  return Number.isInteger(v) ? Math.max(0, Math.min(n - 1, v)) : mid(cat, d);
};

// A heatmap whose axes fit its readout.
export const isMap = (cat, p) => p?.type === 'heat' && apart(cat, p.z, p.x, p.y);
export const mapsOf = (cat, plots) => plots.filter(p => isMap(cat, p));

// The first map: where the map cursor starts, and what an independent plot's defaults follow.
export function mapOf(cat, plots) {
  return plots.find(p => isMap(cat, p)) || null;
}

// The map a cut belongs to: the heatmap it names (`map`, a plot id), else the first map.
export function mapFor(cat, plots, plot) {
  const named = plot?.map && plots.find(q => q.id === plot.map);
  return isMap(cat, named) ? named : mapOf(cat, plots);
}

// ── readouts and components (the form's Readout and Component) ───────

// The readouts by name, in run order, each with its quantities (one per component, or the readout itself).
export function readoutGroups(cat) {
  const out = new Map();
  for (const q of cat.readouts) {
    const k = q.readout ?? q.id;
    if (!out.has(k)) out.set(k, { name: k, color: q.color, items: [] });
    out.get(k).items.push(q);
  }
  return [...out.values()];
}

export const groupOf = (cat, id) => cat.byId.get(id)?.readout ?? id;

// A quantity of readout `name` that passes `ok`: the component `comp` when it does, else the first that does.
export function pickQuantity(cat, name, comp, ok = () => true) {
  const items = cat.readouts.filter(q => (q.readout ?? q.id) === name && ok(q));
  return items.find(q => q.component === comp) || items[0] || null;
}

// The dimension an independent plot runs along: x itself, or for a readout x the map's X (else the innermost).
export function lineDim(cat, plot, plots) {
  if (dimOf(cat, plot.x)) return plot.x;
  const ds = dimsOf(cat, plot.y), m = mapOf(cat, plots);
  return m && ds.includes(m.x) ? m.x : ds.at(-1);
}

// The dimensions a plot has a slider for (its `at`).
export function hiddenOf(cat, plot, plots) {
  const on = (...axes) => axes.flatMap(a => partsOf(cat, a));
  if (plot.type === 'heat') { const used = on(plot.x, plot.y); return dimsOf(cat, plot.z).filter(d => !used.includes(d)); }
  const ds = dimsOf(cat, plot.y);
  if (plot.type === 'multi') return ds.filter(d => d !== plot.x && d !== plot.per);
  if (plot.cut) { const m = mapFor(cat, plots, plot); if (!m) return []; const used = on(m.x, m.y); return ds.filter(d => !used.includes(d)); }
  const used = on(lineDim(cat, plot, plots));
  return ds.filter(d => !used.includes(d));
}

const mapable = cat => cat.readouts.filter(q => q.plot && q.map);

// Plot 1 the first readout's map over its two innermost dimensions (X the innermost), its two cuts below.
function defaults2d(run) {
  const cat = catalogue(run);
  const q = mapable(cat)[0];
  if (!q) return [];
  const [x, y] = q.dims.slice(-2).reverse();
  const h = makeHeat(q.id, x, y);
  return [h, makePlot(q.id, x, { cut: true, map: h.id, at: {} }), makePlot(q.id, y, { cut: true, map: h.id, at: {} })];
}

// A cut of map `m` (keeping the plot's id, colour and drawing): the map's readout along `x` (its X by default),
// the map's sliders, no steps of its own.
function cutOf(cat, plots, plot, m, x) {
  const d = makePlot(m.z, x === m.y ? m.y : m.x, { id: plot.id, cut: true, map: m.id, at: {}, color: plot.color ?? null, draw: plot.draw || 'auto', find: plot.find || 'auto' });
  d.at = Object.fromEntries(hiddenOf(cat, d, plots).map(k => [k, Number.isInteger(m.at?.[k]) ? m.at[k] : atIndex(cat, d, k)]));
  return d;
}

// Keep every cut a row of its map (after the maps changed): the map's readout, along its X or Y, sliders for the
// rest. A cut whose map is gone becomes an independent plot at the cursor, with a copy of the map's steps.
export function settleCuts(run, plots, cursor = {}, gone = null) {
  const cat = catalogue(run);
  return plots.map(p => {
    if (!p.cut) return p;
    const named = p.map && plots.find(q => q.id === p.map);
    const m = isMap(cat, named) ? named : !p.map ? mapOf(cat, plots) : null;
    if (!m) {
      const d = { ...p, cut: false, map: undefined };
      delete d.map;
      d.at = fixedAt(cat, d, plots, cursor);
      d.steps = stepsFor(gone?.steps, d);
      return d;
    }
    const x = p.x === m.y ? m.y : m.x;
    if (p.y === m.z && p.x === x && p.map === m.id) return p;
    const d = { ...p, y: m.z, x, map: m.id, index: false, steps: [] };
    d.at = Object.fromEntries(hiddenOf(cat, d, plots).map(k => [k, Number.isInteger(p.at?.[k]) ? p.at[k] : Number.isInteger(m.at?.[k]) ? m.at[k] : atIndex(cat, d, k)]));
    return d;
  });
}

// A new plot from the "+ Add plot" menu (§4b). `cursor`: the map cursor ({dim: index}).
export function newPlot2d(run, plots, kind, cursor = {}) {
  const cat = catalogue(run), m = mapOf(cat, plots);
  if (kind === 'heat') {
    const used = new Set(plots.filter(p => p.type === 'heat').map(p => p.z));
    const q = mapable(cat).find(r => !used.has(r.id)) || mapable(cat)[0];
    const [x, y] = q.dims.slice(-2).reverse();
    return makeHeat(q.id, x, y);
  }
  if (kind === 'cut' && m) return cutOf(cat, plots, { id: newId() }, m, m.x);
  const used = new Set(plots.map(p => (p.type === 'heat' ? p.z : p.y)));
  const q = cat.readouts.find(r => r.plot && !used.has(r.id) && (!m || r.dims.includes(m.x))) || (m && cat.byId.get(m.z)) || cat.readouts.find(r => r.plot);
  const x = m && q.dims.includes(m.x) ? m.x : q.dims.at(-1);
  const p = makePlot(q.id, x, { cut: false, at: {} });
  p.at = fixedAt(cat, p, plots, cursor);
  return p;
}

// Slider positions for an independent plot: the map cursor on the map's axes, the map's sliders elsewhere.
export function fixedAt(cat, plot, plots, cursor = {}) {
  const m = mapOf(cat, plots), at = {};
  for (const d of hiddenOf(cat, { ...plot, cut: false }, plots)) {
    if (Number.isInteger(cursor[d])) at[d] = cursor[d];
    else if (m && Number.isInteger(m.at?.[d])) at[d] = m.at[d];
    else at[d] = Number.isInteger(plot.at?.[d]) ? plot.at[d] : mid(cat, d);
  }
  return at;
}

// The form's Plot type of a plot: heat, cut, multi or line.
export const kindOf = p => (p.type === 'heat' || p.type === 'multi' ? p.type : p.cut ? 'cut' : 'line');

// A multi-line plot: one line of `y` against `x` for each value of `per` (two dimensions of y), coloured along a map.
export function makeMulti(y, x, per, extra = {}) {
  return { id: newId(), type: 'multi', y, x, per, at: {}, cmap: 'auto', rev: false, waterfall: false, spacing: null, steps: [], ...extra };
}

// The lines of a multi-line plot by default: along y's innermost dimension (a trace's freq), one per the next.
function multiOf(cat, q, plot = {}) {
  const ds = q.dims;
  const x = ds.includes(plot.x) ? plot.x : ds.at(-1);
  const per = ds.includes(plot.per) && plot.per !== x ? plot.per : [...ds].reverse().find(d => d !== x);
  return { x, per };
}

// More than this many lines: every k-th is drawn (by its place along per), as the live plotter does, and the last.
export const MAX_LINES = 60;
export function lineRows(ny) {
  const stride = Math.max(1, Math.ceil(ny / MAX_LINES)), rows = [];
  for (let r = 0; r < ny; r += stride) rows.push(r);
  if (ny && rows.at(-1) !== ny - 1) rows.push(ny - 1);
  return rows;
}
// A multi-line plot's colour map: its own, else Auto, the readout's colour from light to dark.
export function lineStops(cat, plot) {
  if (plot.cmap && plot.cmap !== 'auto' && CMAPS[plot.cmap]) return plot.rev ? [...CMAPS[plot.cmap]].reverse() : CMAPS[plot.cmap];
  const c = cat.byId.get(plot.y)?.color || PALETTE[0][0];
  // the floor (P3): the lightest line is 45 % of the way from white to the readout's colour
  const st = [mix(c, '#FFFFFF', 0.55), c, mix(c, '#000000', 0.55)];
  return plot.rev ? st.reverse() : st;
}
const hex = v => v.toString(16).padStart(2, '0');
function mix(a, b, t) {
  const A = rgb(a), B = rgb(b);
  return `#${A.map((v, i) => hex(Math.round(v + (B[i] - v) * t))).join('')}`;
}
// The colour at t (0..1) along stops.
export function stopAt(stops, t) {
  const f = Math.max(0, Math.min(1, t)) * (stops.length - 1), i = Math.min(stops.length - 2, Math.floor(f));
  return mix(stops[i], stops[i + 1], f - i);
}

// The fields of a 2D plot after one pick in the form, kept valid. `cursor` as for newPlot2d.

export function change2d(run, plots, plot, field, value, cursor = {}) {
  const cat = catalogue(run);
  const others = plots.filter(p => p.id !== plot.id);
  const m = plot.cut ? mapFor(cat, plots, plot) : mapOf(cat, others);
  const d = structuredClone(plot);
  // Readout and Component pick a quantity, then act as Value (a map) or Y axis (a line). A cut's is its map's.
  if (field === 'readout' || field === 'component') {
    if (d.cut) return d;
    const cur = cat.byId.get(d.type === 'heat' ? d.z : d.y);
    const name = field === 'readout' ? value : groupOf(cat, cur?.id), comp = field === 'component' ? value : cur?.component;
    const q = pickQuantity(cat, name, comp, d.type === 'heat' || d.type === 'multi' ? r => r.map : r => r.plot);
    if (!q) return d;
    return change2d(run, plots, plot, d.type === 'heat' ? 'z' : 'y', q.id, cursor);
  }
  if (field === 'type' || field === 'kind') {
    const now = kindOf(d);
    if (value === now) return d;
    if (value === 'heat' || value === 'multi') {
      const src = cat.byId.get(d.type === 'heat' ? d.z : d.y);
      const q = src?.map ? src : pickQuantity(cat, groupOf(cat, src?.id), src?.component, r => r.map) || mapable(cat)[0];
      if (!q) return d;
      if (value === 'multi') {
        // from a map: its X, one line per its Y (when they are dimensions); else y's innermost, per the next
        const { x, per } = multiOf(cat, q, d.type === 'heat' ? { x: d.x, per: d.y } : { x: d.x });
        const out = { ...makeMulti(q.id, x, per, { steps: stepsFor(d.steps, { type: 'multi' }) }), id: d.id };
        out.at = fixedAt(cat, out, plots, cursor);
        return out;
      }
      const [x, y] = q.dims.slice(-2).reverse();
      return { ...makeHeat(q.id, x, y), id: d.id };
    }
    if (value === 'cut') {
      const mm = mapsOf(cat, others)[0];
      return mm ? cutOf(cat, plots, d, mm, d.type === 'heat' ? mm.x : d.x) : d;
    }
    // an independent line: from a cut (Plot type Line, with a copy of the map's steps), from a map (its readout), or from
    // a multi-line plot (its readout against its x, at the middle line)
    const base = now === 'cut' ? { ...d, cut: false } : now === 'multi' ? makePlot(d.y, d.x, { id: d.id, cut: false, at: { ...d.at }, steps: d.steps || [] })
      : makePlot(d.z, isStack(cat, d.x) ? partsOf(cat, d.x).at(-1) : d.x, { id: d.id, cut: false, at: {} });
    delete base.map;
    base.at = fixedAt(cat, base, plots, cursor);
    if (now === 'cut') base.steps = stepsFor(m?.steps, base);
    return base;
  }
  if (field === 'map') {
    const mm = plots.find(q => q.id === value);
    return d.cut && isMap(cat, mm) ? cutOf(cat, plots, d, mm, d.x === m?.y ? mm.y : mm.x) : d;
  }
  if (d.type === 'heat') {
    if (field === 'z' && cat.byId.get(value)?.map) {
      d.z = value;
      if (!apart(cat, d.z, d.x, d.y)) [d.x, d.y] = dimsOf(cat, d.z).slice(-2).reverse();
    } else if (field === 'x' || field === 'y') {
      if (!axesOf(cat, d.z).includes(value)) return d;
      const other = field === 'x' ? 'y' : 'x';
      if (d[other] === value) d[other] = d[field];
      d[field] = value;
      // the other axis shares a dimension with a stacked pick (or is one of its parts): the dimension left over
      if (!apart(cat, d.z, d.x, d.y)) {
        const used = partsOf(cat, d[field]);
        const left = dimsOf(cat, d.z).filter(k => !used.includes(k));
        if (!left.length) return structuredClone(plot);
        d[other] = left.at(-1);
      }
    } else if (field === 'swap') [d.x, d.y] = [d.y, d.x];
    else if (field === 'cmap' && (value === 'auto' || CMAP_MENU.some(([k]) => k === value))) d.cmap = value;
    else if (field === 'rev') d.rev = !d.rev;
    for (const k of Object.keys(d.at || {})) if (!hiddenOf(cat, d, plots).includes(k)) delete d.at[k];
    d.pins = (d.pins || []).filter(q => Number.isFinite(q[d.x]) || Number.isFinite(q[d.y]));
    d.steps = stepsFor(d.steps, d, cat);                              // a step along an axis the map lost: along X
    return d;
  }
  if (d.type === 'multi') {
    const ds = () => dimsOf(cat, d.y);
    if (field === 'y' && cat.byId.get(value)?.map) {
      d.y = value;
      Object.assign(d, multiOf(cat, cat.byId.get(value), d));
    } else if (field === 'x' || field === 'per') {
      if (!ds().includes(value)) return d;
      const other = field === 'x' ? 'per' : 'x';
      if (d[other] === value) d[other] = d[field];
      d[field] = value;
    } else if (field === 'swap') [d.x, d.per] = [d.per, d.x];
    else if (field === 'cmap' && (value === 'auto' || CMAP_MENU.some(([k]) => k === value))) d.cmap = value;
    else if (field === 'rev') d.rev = !d.rev;
    else if (field === 'waterfall') d.waterfall = !d.waterfall;
    else if (field === 'spacing') d.spacing = Number.isFinite(value) && value > 0 ? value : null;
    const keep = hiddenOf(cat, d, plots);
    d.at = Object.fromEntries(keep.map(k => [k, Number.isInteger(d.at?.[k]) ? d.at[k] : Number.isInteger(cursor[k]) ? cursor[k] : atIndex(cat, d, k)]));
    return d;
  }
  if (field === 'y') {
    const q = cat.byId.get(value);
    if (!q || q.kind !== 'readout' || !q.plot || d.cut) return d;
    if (d.x === value) d.x = d.y;
    d.y = value;
    if (!d.cut && !dimOf(cat, d.x) && dimsOf(cat, d.x).join() !== q.dims.join()) d.x = lineDim(cat, { ...d, x: q.dims.at(-1) }, plots);
    if (!d.cut && dimOf(cat, d.x) && !axesOf(cat, q.id).includes(d.x)) d.x = q.dims.at(-1);
  } else if (field === 'x') {
    const q = cat.byId.get(value);
    if (!q || !q.plot) return d;
    if (d.cut && (!m || (value !== m.x && value !== m.y))) return d;
    if (q.kind === 'axis' && !axesOf(cat, d.y).includes(value)) return d;
    if (q.kind === 'readout' && (d.cut || q.dims.join() !== dimsOf(cat, d.y).join())) return d;
    if (value === d.y) return d;
    d.x = value; d.index = false;
  } else if (field === 'swap') {
    if (d.cut || dimOf(cat, d.x)) return d;
    [d.x, d.y] = [d.y, d.x];
  } else if (field === 'index') d.index = !!value;
  else if (field === 'draw' && DRAWS.some(([k]) => k === value)) d.draw = value;
  else if (field === 'color') d.color = value || null;
  if (!d.cut) {
    const keep = hiddenOf(cat, d, plots);
    d.at = Object.fromEntries(keep.map(k => [k, Number.isInteger(d.at?.[k]) ? d.at[k] : Number.isInteger(cursor[k]) ? cursor[k] : atIndex(cat, d, k)]));
  }
  return d;
}

// A pin colour: the first not used by another pin of this map or by the line of a cut plot (§5a).
export function pinColor(cat, plots, pins) {
  const used = new Set([...pins.map(q => q.c), ...plots.filter(p => p.type !== 'heat' && p.cut).map(p => colorOf(cat, p))]);
  return PIN_COLORS.find(c => !used.has(c)) || PIN_COLORS[pins.length % PIN_COLORS.length];
}

// The index of the value nearest v.
export function nearestIndex(values, v) {
  let best = 0, bd = Infinity;
  for (let i = 0; i < values.length; i++) { const d = Math.abs(values[i] - v); if (d < bd) { bd = d; best = i; } }
  return best;
}

// `Vsd 1 mV`, `freq 6.1 GHz`.
export function dimText(cat, d, i, sep = ' ') {
  const q = dimOf(cat, d);
  if (!q) return d;
  if (q.stack) return stackText(cat, d, i, sep);
  return `${q.name}${sep}${fmtNum(q.values[i])}${q.unit ? ` ${q.unit}` : ''}`;
}

// A point of a stacked axis by both its values, `Vsd −4.5 mV · Vgt 0.1 V`: no `#42 ·` index, in chips and
// Measurements alike (polish-01 B4 and its follow-up).
export function stackText(cat, d, i, sep = ' ') {
  const [o, n] = stackAt(cat, d, i);
  const [a, b] = partsOf(cat, d);
  return `${dimText(cat, a, o, sep)} · ${dimText(cat, b, n, sep)}`;
}

// A Measurements value as HTML that wraps only at its ` · ` and `, ` separators (polish-01 B4).
export function wrapAt(text) {
  const nb = t => t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/ /g, '&nbsp;');
  return String(text).split(/( · |, )/).map((t, k) => (k % 2 ? nb(t.trimEnd()) + ' ' : nb(t))).join('');
}
// The (outer, inner) indices of point i of a stacked axis.
export function stackAt(cat, d, i) {
  const inner = dimOf(cat, partsOf(cat, d)[1]).n;
  return [Math.floor(i / inner), i % inner];
}

// A map's colours (§5a): the stops (Auto by the data's sign, reversed when asked), and the range [lo, hi] with how it
// was chosen; `log` when on a log scale. `stats`: process.map_stats from the server.
export function colourScale(plot, stats) {
  const auto = stats?.auto?.map || 'mag';
  let stops = plot.cmap && plot.cmap !== 'auto' && CMAPS[plot.cmap] ? CMAPS[plot.cmap] : CMAPS[auto === 'signed' ? 'signed' : 'mag'];
  if ((plot.cmap === 'auto' || !plot.cmap) && auto === 'mag-r') stops = [...stops].reverse();
  if (plot.rev) stops = [...stops].reverse();
  const lo0 = stats?.min, hi0 = stats?.max;
  if (!Number.isFinite(lo0) || !Number.isFinite(hi0)) return { stops, lo: 0, hi: 1, log: false, label: 'Auto', mode: 'auto' };
  const m = Math.max(Math.abs(lo0), Math.abs(hi0));
  if (plot.crange && Number.isFinite(plot.crange[0]) && Number.isFinite(plot.crange[1]) && plot.crange[1] > plot.crange[0]) {
    return { stops, lo: plot.crange[0], hi: plot.crange[1], log: false, mode: 'custom', label: `${fmtNum(plot.crange[0], 3)} … ${fmtNum(plot.crange[1], 3)}` };
  }
  const mode = plot.range === 'log' && !stats.positive ? 'auto' : plot.range || 'auto';
  if (mode === 'full') return { stops, lo: lo0, hi: hi0, log: false, mode, label: 'Full' };
  if (mode === 'clip') return { stops, lo: stats.p1, hi: stats.p99 > stats.p1 ? stats.p99 : hi0, log: false, mode, label: 'Clip 1–99 %' };
  if (mode === 'sym') return { stops, lo: -m, hi: m, log: false, mode, label: 'Symmetric' };
  if (mode === 'log') return { stops, lo: lo0, hi: hi0, log: true, mode, label: 'Log' };
  return auto === 'signed' ? { stops, lo: -m, hi: m, log: false, mode: 'auto', label: 'Auto' } : { stops, lo: lo0, hi: hi0, log: false, mode: 'auto', label: 'Auto' };
}

function rgb(h) { return [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)); }
// 256 colours along the stops, as little-endian RGBA words (for ImageData), plus the unwritten colour at 256.
export function lut(stops) {
  const cs = stops.map(rgb), out = new Uint32Array(257);
  for (let k = 0; k < 256; k++) {
    const t = k / 255 * (cs.length - 1), i = Math.min(cs.length - 2, Math.floor(t)), f = t - i;
    const [r, g, b] = cs[i].map((c, j) => Math.round(c + (cs[i + 1][j] - c) * f));
    out[k] = 0xff000000 | (b << 16) | (g << 8) | r;
  }
  const [r, g, b] = rgb(UNWRITTEN);
  out[256] = 0xff000000 | (b << 16) | (g << 8) | r;
  return out;
}

// The colour index (0..255, 256 unwritten) of a value on a scale.
export function colourIndex(scale, v) {
  if (!Number.isFinite(v)) return 256;
  let t;
  if (scale.log) t = v > 0 ? (Math.log(v) - Math.log(scale.lo)) / (Math.log(scale.hi) - Math.log(scale.lo)) : 0;
  else t = scale.hi > scale.lo ? (v - scale.lo) / (scale.hi - scale.lo) : 0.5;
  return Math.max(0, Math.min(255, Math.round(t * 255)));
}

export const gradient = (stops, dir = '90deg') => `linear-gradient(${dir}, ${stops.join(', ')})`;
