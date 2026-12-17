// The Plot page (brief plot-1d): one state object, kept in the URL hash (reload, Back and links keep the view) and,
// less the cursor and zoom, saved with the run as <run>/.orchid/workspace.json (polish-03 R6), an undo list of states, data requests to /api/plot/data (one in flight, the latest state sent next), polling
// while the run is still being written, and the keyboard.

import { copyText } from '../clip.js';
import { esc } from '../format.js';
import { closeMenu, menuOpen } from '../menu.js';
import { Center, layoutById } from './center.js';
import { renderLeft, wireLeft } from './left.js';
import { CMAPS, MAX_PINS, apart, atIndex, catalogue, change, change2d, defaults, dimOf, dimText, dimsOf, fmtNum, hiddenOf, makeHeat, makeMulti, makePlot, mapFor, mapOf,
  cleanSteps, nearestIndex, newId, newPlot, newPlot2d, newStep, partsOf, pinColor, qName, savedColour, settleCuts, stackAt, stackText, stepsFor, xKey } from './model.js';
import { evStateIn, initEvents, isTimePlot, nearestK } from './events.js';
import { Right, panelOf, sectionsFor } from './right.js';

const $ = s => document.querySelector(s);
const params = new URLSearchParams(location.search);
const ROOT = params.get('root') ?? '0';
const PATH = params.get('run') ?? '';
const MIN_GAP_MS = 60;
const POLL_MS = 1000;
const WS_DEBOUNCE_MS = 1000;
const LAST_PLOT = 'orchid.plot', LAST_BROWSE = 'orchid.browse';   // sessionStorage: this browser tab only

// The Browse page as it was left (its hash holds the selection and filters; its scroll is kept beside it).
function lastBrowse() {
  try { return JSON.parse(sessionStorage.getItem(LAST_BROWSE))?.url || '/'; } catch { return '/'; }
}

const app = {
  run: null, cat: null, s: null, data: null,
  mc: { pos: {}, on: true },              // the map cursor (2D): {dim: index}; `on` false once the pointer leaves the map
  ui: { form: null, open: null, skipped: null, pinHover: null, pinEdit: null },
  saveTrouble: null,                      // why the workspace couldn't be saved (R6), shown in the View menu
  undo: [],
};
window.plotApp = app;                     // for inspection in the browser's console

// ── state ────────────────────────────────────────────────────────────

function fresh() {
  const plots = defaults(app.run);
  const layout = app.run.two_d && plots.length === 3 ? 'over2' : plots.length === 1 ? 'single' : 'stack2';
  return { plots, sel: 0, raw: true, hover: true, outline: true, panel: 'proc', layout, cur: null, zoom: {}, yzoom: {}, ev: evStateIn(null, app.run.events) };
}

const isOk = () => app.run.one_d || app.run.two_d;

// A 2D plot as saved (hash and workspace.json): what the brief's model has, without the page's id. A cut names its
// map by the map's index in `plots`.
function plot2dOut(p, plots = app.s.plots) {
  if (p.type === 'heat') return { type: 'heat', z: p.z, x: p.x, y: p.y, at: p.at || {}, cmap: p.cmap, rev: !!p.rev, range: p.range, crange: p.crange, pins: p.pins || [], steps: p.steps || [] };
  if (p.type === 'multi') return { type: 'multi', y: p.y, x: p.x, per: p.per, at: p.at || {}, cmap: p.cmap, rev: !!p.rev, waterfall: !!p.waterfall, spacing: p.spacing ?? null, steps: p.steps || [], find: p.find || 'auto' };
  const mi = p.cut ? plots.findIndex(q => q.id === p.map) : -1;
  return { type: 'line', y: p.y, x: p.x, cut: !!p.cut, map: mi >= 0 ? mi : undefined, at: p.at || {}, index: !!p.index, draw: p.draw, color: p.color, steps: p.cut ? [] : p.steps || [], find: p.find || 'auto' };
}

// A saved 2D plot as page state, or null when it doesn't fit the run (named in `missing`). Accepts the Design's
// `b` (the one hidden index) and `fix` ({X: i, Y: j}) and turns them into `at`.
function plot2dIn(p, missing) {
  if (!p || typeof p !== 'object') return null;
  const cat = app.cat, ok = q => typeof q === 'string' && cat.byId.get(q)?.plot;
  const at = {};
  const put = (k, v) => { if (dimOf(cat, k) && Number.isInteger(v)) at[k] = v; };
  if (p.at && typeof p.at === 'object') for (const [k, v] of Object.entries(p.at)) put(k, v);
  if (p.fix && typeof p.fix === 'object') for (const [k, v] of Object.entries(p.fix)) put(k, v);
  if (Number.isInteger(p.b)) at.__b = p.b;
  const steps = savedSteps(p);
  if (p.type === 'heat') {
    const gone = [p.z, p.x, p.y].filter(q => !ok(q));
    if (gone.length || !cat.byId.get(p.z)?.map || !apart(cat, p.z, p.x, p.y)) { missing.push(...gone.filter(q => typeof q === 'string')); return null; }
    const h = makeHeat(p.z, p.x, p.y, { cmap: CMAPS[p.cmap] && p.cmap !== 'signed' && p.cmap !== 'mag' ? p.cmap : 'auto', rev: !!p.rev,
      range: ['auto', 'full', 'clip', 'sym', 'log'].includes(p.range) ? p.range : 'auto',
      crange: Array.isArray(p.crange) && p.crange.length === 2 && p.crange.every(Number.isFinite) ? p.crange : null, steps });
    h.pins = [];
    for (const q of (Array.isArray(p.pins) ? p.pins : []).filter(q => q && typeof q === 'object').slice(-MAX_PINS)) {
      h.pins.push({ c: savedColour(q.c) || pinColor(cat, [], h.pins), h: q.h !== false, v: q.v !== false,
        [h.x]: pinValue(h.x, q[h.x]), [h.y]: pinValue(h.y, q[h.y]) });
    }
    h.at = fixAt(at, hiddenOf(cat, h, []));
    return h;
  }
  if (p.type === 'multi') {
    const gone = [p.y, p.x, p.per].filter(q => !ok(q));
    const ds = dimsOf(cat, p.y);
    if (gone.length || !cat.byId.get(p.y)?.map || !ds.includes(p.x) || !ds.includes(p.per) || p.x === p.per) { missing.push(...gone.filter(q => typeof q === 'string')); return null; }
    return makeMulti(p.y, p.x, p.per, { at, cmap: CMAPS[p.cmap] && p.cmap !== 'signed' && p.cmap !== 'mag' ? p.cmap : 'auto', rev: !!p.rev,
      waterfall: !!p.waterfall, spacing: Number.isFinite(p.spacing) && p.spacing > 0 ? p.spacing : null, steps,
      find: ['auto', 'peak', 'dip'].includes(p.find) ? p.find : 'auto' });
  }
  const gone = [p.y, p.x].filter(q => !ok(q));
  if (gone.length || dimOf(cat, p.y)) { missing.push(...gone.filter(q => typeof q === 'string')); return null; }
  const out = makePlot(p.y, p.x, { cut: !!p.cut, at, index: !!p.index, draw: ['auto', 'lines', 'points', 'both'].includes(p.draw) ? p.draw : 'auto',
    color: savedColour(p.color), steps, find: ['auto', 'peak', 'dip'].includes(p.find) ? p.find : 'auto' });
  if (out.cut && Number.isInteger(p.map)) out.mapAt = p.map;
  return out;
}

// Saved 2D plots as page state: each cut's `map` (an index in the saved list) becomes that map's id, then every
// cut is settled on its map (`settleCuts`) and each line's sliders on its axes.
function plots2dIn(list, missing) {
  const ps = (Array.isArray(list) ? list : []).map(p => plot2dIn(p, missing));
  for (const p of ps) {
    if (!p || !('mapAt' in p)) continue;
    if (ps[p.mapAt]?.type === 'heat') p.map = ps[p.mapAt].id;
    delete p.mapAt;
  }
  return settleAt(ps.filter(Boolean));
}

// A saved plot's steps: `steps` (version 3), else what it had as `own` (versions 1–2), else null: the shared steps
// of its readout, filled in by `ownSteps` once every plot is read. Steps this version doesn't know, or with bad
// settings, are dropped and counted in `app.ui.dropped` (a toast says so once the run is open; polish-01 B1).
function savedSteps(p) {
  const list = Array.isArray(p.steps) ? p.steps : Array.isArray(p.own) ? p.own : null;
  if (!list) return null;
  const { steps, dropped } = cleanSteps(list);
  app.ui.dropped = (app.ui.dropped || 0) + dropped;
  return steps;
}

// A saved 1D plot (hash or workspace.json) as page state; fields that don't fit take their defaults.
function plot1dIn(p) {
  return makePlot(p.y, p.x, {
    index: p.index === true, draw: ['auto', 'lines', 'points', 'both'].includes(p.draw) ? p.draw : 'auto',
    color: savedColour(p.color), steps: savedSteps(p), find: ['auto', 'peak', 'dip'].includes(p.find) ? p.find : 'auto',
  });
}

// Versions 1–2 kept a readout's steps shared (`stacks`) by every plot not on its own; now each plot gets a copy.
// 1D: the shared steps ran along the sweep axis, now against the plot's x (the same when x is the sweep axis).
// 2D: a map gets its readout's, a cut none (it shows its map's), an independent plot a copy against its x.
function ownSteps(plots, stacks) {
  const shared = {};
  for (const [k, list] of Object.entries(stacks && typeof stacks === 'object' ? stacks : {})) shared[k] = savedSteps({ steps: list });
  for (const p of plots) {
    if (p.cut) p.steps = [];
    else if (!Array.isArray(p.steps)) {
      const list = shared[p.type === 'heat' ? p.z : p.y];
      p.steps = stepsFor(Array.isArray(list) ? list : [], p, app.cat);
    } else if (app.run.two_d) p.steps = stepsFor(p.steps, p, app.cat);
  }
  return plots;
}

// Pins are saved as values (Q004 Q7), snapped to the nearest point when read.
function pinValue(d, v) {
  const q = dimOf(app.cat, d);
  if (!q || !Number.isFinite(v)) return q ? q.values[Math.floor(q.n / 2)] : NaN;
  return q.values[nearestIndex(q.values, v)];
}

// The Design's `b` is the outer slider: it fills the outermost hidden axis that has no value of its own.
function fixAt(at, hidden) {
  const out = {};
  const order = app.cat.axis.map(q => q.id);                       // outer to inner
  const outer = [...hidden].filter(d => !Number.isInteger(at[d])).sort((a, b) => order.indexOf(a) - order.indexOf(b))[0];
  for (const d of hidden) {
    const n = dimOf(app.cat, d).n;
    if (Number.isInteger(at[d])) out[d] = Math.max(0, Math.min(n - 1, at[d]));
    else if (d === outer && Number.isInteger(at.__b)) out[d] = Math.max(0, Math.min(n - 1, at.__b));
  }
  return out;
}

// After loading: each line's `at` holds exactly the axes it needs (the Design's `b` lands on a cut's hidden axis).
function settleAt(plots) {
  // A cut with no map on the page (a 1D workspace, or a hand edit) opens as an independent plot, as removing its
  // map leaves it; a cut saved before cuts named their map belongs to the first map.
  plots = settleCuts(app.run, plots, app.mc.pos);
  for (const p of plots) if (p.type !== 'heat') p.at = fixAt(p.at || {}, hiddenOf(app.cat, p, plots));
  return plots;
}

// The state as text, short: a plot keeps only what differs from a new plot; plot ids and y zoom aren't kept.
function serial(s = app.s) {
  if (app.run.two_d) {
    const { yzoom, ...rest } = s;
    void yzoom;
    return JSON.stringify({ ...rest, plots: s.plots.map(p => plot2dOut(p, s.plots)) });
  }
  const plots = s.plots.map(p => {
    const o = { y: p.y, x: p.x };
    if (p.index) o.index = true;
    if (p.draw !== 'auto') o.draw = p.draw;
    if (p.color) o.color = p.color;
    if (p.steps?.length) o.steps = p.steps;
    if (p.find && p.find !== 'auto') o.find = p.find;
    return o;
  });
  const { yzoom, ...rest } = s;
  void yzoom;
  return JSON.stringify({ ...rest, plots });
}

function fromHash() {
  const m = location.hash.match(/^#s=(.*)$/);
  if (!m) return null;
  try {
    const s = JSON.parse(decodeURIComponent(m[1]));
    const ok = q => app.cat.byId.get(q)?.plot;
    if (app.run.two_d) s.plots = plots2dIn(s.plots, []);
    else s.plots = (Array.isArray(s.plots) ? s.plots : []).filter(p => p && ok(p.y) && ok(p.x)).map(plot1dIn);
    ownSteps(s.plots, s.stacks);                       // a link made before steps were per plot
    delete s.stacks;
    delete s.preview;                                  // "Use selected plot" in links made before Plot 1 was always it
    delete s.meas;                                     // the Measurements fold, before the section menu
    for (const p of s.plots) delete p.own;
    if (!s.plots.length && app.run.two_d) return null;
    if (!s.plots.length && app.run.one_d) return null;
    return { ...fresh(), ...s, yzoom: {}, ev: evStateIn(s.ev, app.run.events), sel: Math.min(Math.max(0, s.sel | 0), Math.max(0, s.plots.length - 1)), layout: layoutById(s.layout).id };
  } catch { return null; }
}

let hashTimer = 0;
function saveHash(now = false) {
  clearTimeout(hashTimer);
  const put = () => {
    history.replaceState(null, '', `${location.pathname}${location.search}#s=${encodeURIComponent(serial())}`);
    sessionStorage.setItem(LAST_PLOT, location.href);         // the Plot tab in Browse comes back here (R6)
  };
  if (now) put(); else hashTimer = setTimeout(put, 150);
  saveWorkspace();
  writePreview();
}

// ── the workspace saved with the run (polish-03 R6) ──────────────────

// What is saved: the plots (each with its steps), layout, View toggles, the open right-panel section, each plot's
// Auto / Peak / Dip and the selected plot. Not the cursor, zoom, or an open form or menu.
function workspaceOf(s) {
  return {
    version: 3,
    plots: s.plots.map(p => (app.run.two_d ? plot2dOut(p, s.plots) : { type: 'line', y: p.y, x: p.x, cut: false, at: {}, index: !!p.index, draw: p.draw, color: p.color, steps: p.steps || [], find: p.find || 'auto' })),
    layout: s.layout, hover: s.hover, outline: s.outline, raw: s.raw, panel: s.panel, sel: s.sel,
    ...(app.run.events ? { events: s.ev } : {}),                  // E5: the selected event, List/State, chips, lanes
  };
}

// A saved workspace as page state; plots whose quantities the run no longer has are dropped and named in a note.
// Version 1 (1D) files read as line plots (no cut, no sliders); version 2 adds maps, cuts, `at` and pins; version 3
// gives each plot its steps (older ones: see `ownSteps`).
function fromWorkspace(ws) {
  if (!ws || ![1, 2, 3].includes(ws.version) || !Array.isArray(ws.plots)) return null;
  const ok = q => typeof q === 'string' && app.cat.byId.get(q)?.plot;
  const plots = [], missing = [];
  if (app.run.two_d) plots.push(...plots2dIn(ws.plots, missing));
  else for (const p of ws.plots) {
    if (!p || typeof p !== 'object') continue;
    if (p.type === 'heat') { missing.push(p.z); continue; }
    const gone = [p.y, p.x].filter(q => !ok(q));
    if (gone.length) { missing.push(...gone.filter(q => typeof q === 'string')); continue; }
    plots.push(plot1dIn(p));
  }
  const skipped = ws.plots.length - plots.length;
  if (skipped) {
    const names = [...new Set(missing)];
    app.ui.skipped = `${skipped} saved plot${skipped === 1 ? ' was' : 's were'} skipped: ${names.map(q => `<span class="mono">${esc(q)}</span>`).join(', ') || 'unreadable'} ${names.length === 1 ? 'isn’t' : 'aren’t'} in this run.`;
  }
  const base = fresh();
  const flag = (v, d) => (typeof v === 'boolean' ? v : d);
  ownSteps(plots, ws.version < 3 ? ws.stacks : null);
  return { ...base, plots: plots.length || !isOk() ? plots : base.plots, layout: layoutById(ws.layout).id,
    hover: flag(ws.hover, true), outline: flag(ws.outline, true), raw: flag(ws.raw, true), panel: typeof ws.panel === 'string' ? ws.panel : 'proc', ev: evStateIn(ws.events, app.run.events),
    sel: Math.min(Math.max(0, ws.sel | 0), Math.max(0, (plots.length || base.plots.length) - 1)) };
}

let wsSaved = null, wsPending = null, wsTimer = 0;
function saveWorkspace() {
  if (!app.run || !isOk()) return;
  const text = JSON.stringify(workspaceOf(app.s));
  if (text === wsSaved || text === wsPending) return;
  wsPending = text;
  clearTimeout(wsTimer);
  wsTimer = setTimeout(() => putWorkspace(), WS_DEBOUNCE_MS);
}

async function putWorkspace(keepalive = false) {
  const text = wsPending;
  if (text === null) return;
  wsPending = null;
  clearTimeout(wsTimer);
  try {
    const r = await fetch('/api/plot/workspace', { method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive,
      body: `{"root":${JSON.stringify(ROOT)},"path":${JSON.stringify(PATH)},"workspace":${text}}` });
    const j = await r.json();
    app.saveTrouble = j.saved ? null : (j.why || 'not saved');
    if (j.saved) wsSaved = text;
  } catch (err) { app.saveTrouble = String(err.message || err); }
}
window.addEventListener('pagehide', () => { putWorkspace(true); sendPreview(true); });   // leaving within the debounce: still saved

app.resetWorkspace = () => {
  app.checkpoint();
  const s = fresh();
  app.s = { ...s, cur: app.s.cur };
  app.ui.form = null; app.ui.open = null; app.ui.skipped = null;
  changed({ focus: 'view' });
  toast('Plots reset to defaults. Ctrl+Z brings them back.');
};

app.checkpoint = () => {
  const text = serial();
  if (app.undo.at(-1) !== text) app.undo.push(text);
  if (app.undo.length > 100) app.undo.shift();
};

function undo() {
  const text = app.undo.pop();
  if (!text) { toast('Nothing to undo'); return; }
  const was = JSON.parse(text);
  app.s = { ...fresh(), ...was, yzoom: {}, ev: evStateIn(was.ev, app.run.events), plots: app.run.two_d ? plots2dIn(was.plots, []) : was.plots.map(p => makePlot(p.y, p.x, { ...p, steps: p.steps || [] })) };
  app.ui.form = null; app.ui.open = null;
  saveHash(true);
  renderAll();
  request();
}

// ── rendering ────────────────────────────────────────────────────────

let left, center, right;

app.focusFid = fid => requestAnimationFrame(() => document.querySelector(`[data-fid="${CSS.escape(fid)}"]`)?.focus({ preventScroll: true }));

function renderAll() {
  const fid = document.activeElement?.dataset?.fid;
  renderLeft(left, app);
  center.render();
  center.draw();
  right.render();
  if (fid) app.focusFid(fid);
}

// ── the run's quantities ─────────────────────────────────────────────

app.alongName = () => qName(app.cat, app.run.along);

// The readout the selected plot's steps process: a map's z, a line's y (none when y is the sweep axis).
app.editedReadout = () => {
  const p = app.s.plots[app.s.sel];
  const q = p && (p.type === 'heat' ? p.z : p.y);
  return q && app.cat.byId.get(q)?.kind === 'readout' ? q : null;
};

// The selected plot's steps, to edit; null for a cut (it shows its map's) or a plot with no readout on y.
app.stepsEdited = () => {
  const p = app.s.plots[app.s.sel];
  if (!p || p.cut || !app.editedReadout()) return null;
  return (p.steps ||= []);
};

app.editedUnit = () => app.cat.byId.get(app.editedReadout())?.unit || '';

// A map's steps run along its X or Y (the Along control); a line's against its x, so null.
app.alongChoices = () => {
  const p = app.s.plots[app.s.sel];
  return app.run.two_d && p?.type === 'heat' ? [...partsOf(app.cat, p.x), ...partsOf(app.cat, p.y)] : null;
};

app.rawSpan = () => {
  const r = app.data?.ranges?.[app.editedReadout()];
  return r && r[1] > r[0] ? r[1] - r[0] : 1;
};

// ── data ─────────────────────────────────────────────────────────────

let inflight = false, want = null, last = 0, pollTimer = 0;

function request(poll = false) {
  if (!isOk()) return;
  if (inflight) { if (want !== 'full') want = poll ? 'poll' : 'full'; return; }
  const wait = last + MIN_GAP_MS - performance.now();
  if (wait > 0 && !poll) { inflight = true; setTimeout(() => { inflight = false; request(poll); }, wait); return; }
  send(poll);
}

async function send(poll) {
  inflight = true;
  last = performance.now();
  clearTimeout(pollTimer);
  const plots = app.s.plots.map(p => (app.run.two_d ? { id: p.id, ...plot2dOut(p) } : { id: p.id, y: p.y, x: p.x, index: p.index, steps: p.steps || [], find: p.find || 'auto' }));
  const body = { root: ROOT, path: PATH, plots, sel: app.s.sel, measure: true,
    v: poll ? app.data?.version : undefined };
  try {
    const r = await fetch('/api/plot/data', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(await r.text());
    if ((r.headers.get('Content-Type') || '').includes('json')) {
      const j = await r.json();
      if (!j.unchanged) throw new Error('unexpected answer');
    } else {
      const buf = await r.arrayBuffer();
      const n = new DataView(buf).getUint32(0, true);
      const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
      const base = 4 + n;
      const arrays = head.arrays.map(a => new Float32Array(buf, base + a.offset * 4, a.n));
      const byId = new Map(plots.map((p, i) => [p.id, head.plots[i]]));
      app.data = { ...head, arrays, byId };
      if (app.run.two_d) initMapCursor();
      else if (app.s.cur === null) { initCursor(); saveHash(); }
      center.renderHead();
      center.draw();
      right.renderMeasure();
    }
  } catch (err) {
    console.error(err);
    toast(`Couldn't read the run: ${String(err.message || err).slice(0, 120)}`);
  } finally {
    inflight = false;
    const next = want;
    want = null;
    if (next) request(next === 'poll');
    else if (app.data && app.data.status === null) pollTimer = setTimeout(() => request(true), POLL_MS);
  }
}

// The map cursor starts in the middle of the first map (2D).
function initMapCursor() {
  const m = mapOf(app.cat, app.s.plots);
  if (!m) return;
  for (const d of [m.x, m.y]) if (!Number.isInteger(app.mc.pos[d])) app.mc.pos[d] = Math.floor(dimOf(app.cat, d).n / 2);
}

// The cursor starts at the selected plot's peak (or dip).
function initCursor() {
  const p = app.s.plots[app.s.sel], e = p && app.data.byId.get(p.id);
  if (!e?.ok) return;
  const X = app.data.arrays[e.x], at = e.measure?.at;
  let best = null, bd = Infinity;
  for (let i = 0; i < X.length; i++) {
    const d = Number.isFinite(at) ? Math.abs(X[i] - at) : Math.abs(i - X.length / 2);
    if (Number.isFinite(X[i]) && d < bd) { bd = d; best = i; }
  }
  app.s.cur = best;
}

// ── the run's preview in Browse ──────────────────────────────────────

// Plot 1 is always the run's preview. It is written when Plot 1 (or, for a cut, the map it follows) changes, not
// when the page only opens; `previewSent` is what Browse has. Leaving for Browse writes a pending one first, and
// closing the page sends it with keepalive.
let previewTimer = 0, previewSent = null, previewPending = null;
function previewKey() {
  const p = app.s.plots[0];
  if (!p || !isOk()) return null;
  if (!app.run.two_d) return JSON.stringify({ y: p.y, x: p.x, index: !!p.index, steps: p.steps || [] });
  const out = plot2dOut(p), map = Number.isInteger(out.map) ? plot2dOut(app.s.plots[out.map]) : null;
  return JSON.stringify([out, map]);
}

function writePreview() {
  const key = previewKey();
  clearTimeout(previewTimer);
  if (key === null || key === previewSent) { previewPending = null; return; }
  previewPending = key;
  previewTimer = setTimeout(() => sendPreview(), 400);
}

async function sendPreview(keepalive = false) {
  clearTimeout(previewTimer);
  const key = previewPending, p = app.s.plots[0];
  previewPending = null;
  if (key === null || !p) return;
  previewSent = key;
  try {
    const r = await fetch('/api/plot/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, keepalive,
      body: JSON.stringify({ root: ROOT, path: PATH, plot: app.run.two_d ? plot2dOut(p) : p, plots: app.run.two_d ? app.s.plots.map(q => plot2dOut(q)) : undefined }) });
    if (!r.ok) throw new Error(await r.text());
  } catch (err) {
    if (previewSent === key) previewSent = null;
    if (!keepalive) toast(`Couldn't keep the preview: ${String(err.message || err).slice(0, 100)}`);
  }
}

// ── actions: plots ───────────────────────────────────────────────────

// A change of what is plotted: undo point, the hash, a redraw, new data, the preview.
function changed({ fetch = true, focus } = {}) {
  saveHash();                                            // also writes the preview when Plot 1 changed
  renderAll();
  if (fetch) request();
  if (focus) app.focusFid(focus);
}

app.select = i => {
  if (i === app.s.sel || !app.s.plots[i]) return;
  app.s.sel = i;
  app.ui.open = null;
  changed({ focus: `row:${app.s.plots[i].id}` });
};

// The form edits the plot itself (polish-01 P2). Opening it is one undo point; Cancel puts back the plot as it was
// when the form opened, or removes a plot that Add plot made.
// 2D: `kind` from the "+ Add plot" menu (cut, line, heat).
app.addPlot = (kind = 'line') => {
  app.checkpoint();
  app.s.plots.push(app.run.two_d ? newPlot2d(app.run, app.s.plots, kind, app.mc.pos) : newPlot(app.run, app.s.plots));
  app.s.sel = app.s.plots.length - 1;
  app.ui.form = { target: app.s.sel, isNew: true };
  app.ui.open = null;
  changed({ focus: 'f-readout' });
};

app.openForm = i => {
  app.checkpoint();
  app.ui.form = { target: i, isNew: false, snap: structuredClone(app.s.plots[i]), all: structuredClone(app.s.plots) };
  const moved = i !== app.s.sel;
  app.s.sel = i;
  app.ui.open = null;
  changed({ fetch: moved, focus: 'f-readout' });
};

const FIELDS = ['y', 'x', 'index', 'draw', 'color'];

app.formChange = (field, value) => {
  const p = app.s.plots[app.ui.form.target];
  if (app.run.two_d) {
    const before = JSON.stringify(app.s.plots), was = structuredClone(p);
    const d = change2d(app.run, app.s.plots, p, field, value, app.mc.pos);
    for (const k of Object.keys(p)) if (!(k in d)) delete p[k];
    Object.assign(p, d);
    settle(was.type === 'heat' && p.type !== 'heat' ? was : null);     // its cuts follow a map; a map gone frees them
    const focus = document.activeElement?.dataset?.fid || 'f-readout';
    if (before === JSON.stringify(app.s.plots)) { app.focusFid(focus); return; }
    changed({ fetch: !['color', 'draw', 'cmap', 'rev', 'waterfall', 'spacing'].includes(field), focus });
    return;
  }
  const before = JSON.stringify(FIELDS.map(k => p[k]));
  Object.assign(p, change(app.run, p, field, value));
  const focus = { y: 'f-readout', readout: 'f-readout', component: 'f-component', x: 'f-x', swap: 'f-swap', index: 'f-index', draw: `f-draw-${value}` }[field]
    || document.activeElement?.dataset?.fid || 'f-readout';
  if (before === JSON.stringify(FIELDS.map(k => p[k]))) { app.focusFid(focus); return; }
  const what = ['y', 'x', 'swap', 'index', 'readout', 'component'].includes(field);
  changed({ fetch: what, focus });
};

app.doneForm = () => {
  const p = app.s.plots[app.ui.form?.target];
  app.ui.form = null;
  renderLeft(left, app);
  if (p) app.focusFid(`row:${p.id}`);
};

app.cancelForm = () => {
  const f = app.ui.form;
  if (!f) return;
  app.ui.form = null;
  if (f.isNew) {
    app.s.plots.splice(f.target, 1);
    app.s.sel = Math.max(0, Math.min(app.s.sel, app.s.plots.length - 1, f.target - 1));
  } else if (app.run.two_d) {
    app.s.plots = structuredClone(f.all);                     // the form may have moved a map's cuts too
  } else {
    const p = app.s.plots[f.target];
    for (const k of FIELDS) p[k] = f.snap[k];
  }
  if (app.undo.at(-1) === serial()) app.undo.pop();           // nothing changed: no undo point
  const p = app.s.plots[f.isNew ? app.s.sel : f.target];
  changed({ focus: f.isNew ? 'add' : p ? `more:${p.id}` : 'add' });
};

app.swapAxes = i => {
  const p = app.s.plots[i];
  if (!p || p.index) return;
  app.checkpoint();
  if (app.run.two_d) {
    Object.assign(p, change2d(app.run, app.s.plots, p, 'swap', null, app.mc.pos));
    settle();
    app.s.zoom = {}; delete app.s.yzoom[p.id];
    changed({ focus: `more:${p.id}` });
    return;
  }
  Object.assign(p, change(app.run, p, 'swap'));
  changed({ focus: `more:${p.id}` });
};

app.duplicate = i => {
  app.checkpoint();
  app.ui.form = null;
  const p = app.s.plots[i];
  app.s.plots.splice(i + 1, 0, { ...structuredClone(p), id: newId() });
  app.s.sel = i + 1;
  changed({ focus: `more:${app.s.plots[i + 1].id}` });
};

app.move = (i, d) => {
  const j = i + d, ps = app.s.plots;
  if (j < 0 || j >= ps.length) return;
  app.checkpoint();
  const selId = ps[app.s.sel].id;
  [ps[i], ps[j]] = [ps[j], ps[i]];
  app.s.sel = ps.findIndex(p => p.id === selId);
  app.ui.form = null;
  changed({ focus: `more:${ps[j].id}` });
};

app.remove = i => {
  const ps = app.s.plots;
  if (ps.length <= 1) return;
  app.checkpoint();
  const selId = ps[app.s.sel].id;
  const gone = ps.splice(i, 1)[0];
  // A map going: its cuts become independent plots fixed where the cursor was, with a copy of its steps.
  if (app.run.two_d) settle(gone);
  delete app.s.yzoom[gone.id];
  app.s.sel = Math.max(0, ps.findIndex(p => p.id === selId));
  if (gone.id === selId) app.s.sel = Math.min(i, ps.length - 1);
  app.ui.form = null;
  app.ui.open = null;
  toast(`Removed Plot ${i + 1} · Ctrl+Z to undo`);
  changed({ focus: `row:${ps[app.s.sel].id}` });
};

// ── actions: 2D ──────────────────────────────────────────────────────

// Every cut a row of its map again after the maps changed (in place: the page keeps its plot objects). `gone`: a map
// just removed, whose steps its cuts take with them.
function settle(gone = null) {
  const ps = app.s.plots;
  settleCuts(app.run, ps, app.mc.pos, gone).forEach((q, i) => {
    if (q === ps[i]) return;
    for (const k of Object.keys(ps[i])) delete ps[i][k];
    Object.assign(ps[i], q);
  });
}

// A plot's slider moved (a lane): new data for that plot.
app.setAt = (i, d, idx) => {
  const p = app.s.plots[i];
  if (!p) return;
  p.at = { ...(p.at || {}), [d]: idx };
  saveHash();
  request();
};

// The map cursor (hovering a map, or its arrow keys); cuts and the map layers follow without a request.
let mcFrame = 0;
const mcRedraw = () => { cancelAnimationFrame(mcFrame); mcFrame = requestAnimationFrame(() => { center.cursorMoved(); right.renderMeasure(); }); };
app.setMapCursor = pos => {
  if (app.mc.on && Object.entries(pos).every(([d, i]) => app.mc.pos[d] === i)) return;
  Object.assign(app.mc.pos, pos);
  // A stacked axis and its two dimensions are one place: a position on either sets the other, so a map over
  // Vsd ▸ Vgt and one over Vgt × Vsd show the same point.
  for (const [d, i] of Object.entries(pos)) {
    if (!app.cat.byId.get(d)?.stack) continue;
    const [a, b] = partsOf(app.cat, d), [o, n] = stackAt(app.cat, d, i);
    app.mc.pos[a] = o; app.mc.pos[b] = n;
  }
  for (const t of app.cat.stacks) {
    const [a, b] = t.parts;
    if (Number.isInteger(app.mc.pos[a]) && Number.isInteger(app.mc.pos[b])) app.mc.pos[t.id] = app.mc.pos[a] * dimOf(app.cat, b).n + app.mc.pos[b];
  }
  app.mc.on = true;
  mcRedraw();
};

// A line plot hovered (2D): Measurements follow the last line of a multi-line plot (or block of a stacked line) the
// pointer was on, so they stay while the pointer goes to the right pane.
app.hoverLine = (i, row, k) => {
  const p = app.s.plots[i];
  if (!p || (p.type !== 'multi' && !app.cat.byId.get(p.x)?.stack)) return;
  const was = app.lineHover;
  app.lineHover = { id: p.id, row, k };
  if (i !== app.s.sel) return;
  const block = k2 => (Number.isInteger(k2) && app.cat.byId.get(p.x)?.stack ? Math.floor(k2 / dimOf(app.cat, partsOf(app.cat, p.x)[1]).n) : null);
  if (was?.id === p.id && was.row === row && block(was.k) === block(k)) return;
  right.renderMeasure();
};

app.mapLeave = () => {
  if (!app.mc.on) return;
  app.mc.on = false;
  mcRedraw();
};

// Pins (brief §5a): click pins both cuts, Shift only the X cut (h), Alt only the Y cut (v); at most 6.
app.addPin = (i, pos, { h, v }) => {
  const p = app.s.plots[i];
  if (!p || p.type !== 'heat') return;
  app.checkpoint();
  const X = dimOf(app.cat, p.x), Y = dimOf(app.cat, p.y);
  const pins = p.pins || [];
  const pin = { c: pinColor(app.cat, app.s.plots, pins), [p.x]: X.values[pos[p.x]], [p.y]: Y.values[pos[p.y]], h, v };
  p.pins = [...pins, pin].slice(-MAX_PINS);
  app.s.sel = i;
  if (!app.ui.pinned) { app.ui.pinned = true; app.s.panel = 'pins'; }   // R3: only the page's first pin opens Pinned cuts
  pinsDone();
};

// A click on a hot line: a pin pinned both ways loses that direction; a one-way pin goes.
app.unpin = (i, k, dir = null) => {
  const p = app.s.plots[i];
  if (!p?.pins?.[k]) return;
  const q = p.pins[k];
  if (dir && q.h && q.v) q[dir] = false;
  else p.pins.splice(k, 1);
  app.ui.pinHover = null;
  pinsDone();
};

app.removePin = (i, k) => {
  const p = app.s.plots[i];
  if (!p?.pins?.[k]) return;
  app.checkpoint();
  p.pins.splice(k, 1);
  app.ui.pinHover = null;
  pinsDone('pins-help');
};

app.unpinNearest = (i, pos) => {
  const p = app.s.plots[i];
  if (!p?.pins?.length) return;
  const X = dimOf(app.cat, p.x), Y = dimOf(app.cat, p.y);
  let best = -1, bd = Infinity;
  p.pins.forEach((q, k) => {
    const d = Math.abs(nearestIndex(X.values, q[p.x]) - pos[p.x]) / X.n + Math.abs(nearestIndex(Y.values, q[p.y]) - pos[p.y]) / Y.n;
    if (d < bd) { bd = d; best = k; }
  });
  app.checkpoint();
  p.pins.splice(best, 1);
  pinsDone();
};

app.clearPins = i => {
  const p = app.s.plots[i];
  if (!p?.pins?.length) return;
  app.checkpoint();
  p.pins = [];
  pinsDone();
};

// A typed value in the Pinned cuts list: snapped to the nearest point; typing in a dimmed cell pins that direction.
app.setPinValue = (i, k, dir, text) => {
  const p = app.s.plots[i], q = p?.pins?.[k];
  if (!q) return false;
  const v = parseFloat(String(text).replace('−', '-').replace(',', '.'));
  if (!Number.isFinite(v)) return false;
  const d = dir === 'h' ? p.y : p.x, D = dimOf(app.cat, d);
  app.checkpoint();
  q[d] = D.values[nearestIndex(D.values, v)];
  q[dir] = true;
  pinsDone();
  return true;
};

app.hoverPin = k => {
  if (app.ui.pinHover === k) return;
  app.ui.pinHover = k;
  center.cursorMoved();
};

// While a pin is dragged only the layers, the cuts and the list move; on release it is saved.
app.pinsChanged = commit => {
  if (commit) { pinsDone(); return; }
  center.cursorMoved();
  right.renderPins();
};

function pinsDone(focus) {
  saveHash();
  center.cursorMoved();
  right.render();
  renderLeft(left, app);
  if (focus) app.focusFid(focus);
}

// The colour range menu, and the colour bar handles (custom range).
app.setRange = (i, mode) => {
  const p = app.s.plots[i];
  if (!p) return;
  app.checkpoint();
  p.range = mode;
  p.crange = null;
  app.rangeChanged(i, true);
  app.focusFid(`range:${p.id}`);
};

app.rangeChanged = (i, commit) => {
  const p = app.s.plots[i], c = center.cards.get(p?.id);
  if (!c?.drawn) return;
  center.drawHeat(c, p, c.entry);
  if (commit) saveHash();
};

// ── actions: processing ──────────────────────────────────────────────

function stepsChanged(focus) {
  saveHash();
  right.renderProc();
  request();
  if (focus) app.focusFid(focus);
}

// "Copy steps from Plot N" (the Add transform menu): that plot's steps (a cut's: its map's) replace the selected
// plot's, as a copy; each plot keeps its own from then on.
app.copySteps = from => {
  const p = app.s.plots[app.s.sel], q = app.s.plots[from];
  if (!p || !q || !app.stepsEdited()) return;
  app.checkpoint();
  p.steps = stepsFor(q.cut ? mapFor(app.cat, app.s.plots, q)?.steps : q.steps, p, app.cat);
  app.ui.open = null;
  stepsChanged(p.steps.length ? 'step:0' : 'add-step');
  toast(`Copied the steps of Plot ${from + 1}`);
};

app.addStep = op => {
  const steps = app.stepsEdited();
  if (!steps || steps.some(st => st.op === op)) return;
  app.checkpoint();
  const st = newStep(op), along = app.alongChoices();
  if (along && ['smooth', 'background', 'derivative'].includes(op)) st.along = along[0];
  steps.push(st);
  const i = steps.length - 1;
  app.ui.open = op === 'derivative' || op === 'normalize' ? null : i;
  stepsChanged(`step:${i}`);
};

app.toggleStep = i => {
  const st = app.stepsEdited()[i];
  app.checkpoint();
  st.on = st.on === false;
  stepsChanged(`toggle:${i}`);
};

app.removeStep = i => {
  const steps = app.stepsEdited();
  app.checkpoint();
  steps.splice(i, 1);
  if (app.ui.open === i) app.ui.open = null; else if (app.ui.open > i) app.ui.open--;
  stepsChanged(steps.length ? `step:${Math.min(i, steps.length - 1)}` : 'add-step');
};

app.moveStep = (i, j) => {
  const steps = app.stepsEdited();
  if (!steps || j < 0 || j >= steps.length || i === j) return false;
  app.checkpoint();
  const [st] = steps.splice(i, 1);
  steps.splice(j, 0, st);
  if (app.ui.open === i) app.ui.open = j;
  stepsChanged();
  return true;
};

app.setSetting = (i, key, v, structural = false) => {
  const st = app.stepsEdited()[i];
  if (structural) app.checkpoint();
  st[key] = v;
  if (structural) stepsChanged(`mode:${i}:${v}`);
  else { saveHash(); request(); }
};

// ── actions: center ──────────────────────────────────────────────────

// The View menu (P8): values under cursor, selection outline, raw data behind. Part of the URL state.
// The right panel's section menu (right-panel-sections R1–R3): one section at a time, remembered per run. Switching
// never changes the selected plot or event.
app.openPanel = id => {
  if (!sectionsFor(app).includes(id) || app.s.panel === id) return;
  app.s.panel = id;
  saveHash();
  right.show();
  if (id === 'events') right.renderEvents();               // the list scrolls to the selected event once it shows
};

app.setFind = find => {
  const p = app.s.plots[app.s.sel];
  if (!p || (p.find || 'auto') === find) return;
  app.checkpoint();
  p.find = find;
  saveHash();
  request();
  app.focusFid(`find:${find}`);
};

app.toggleView = key => {
  app.s[key] = !app.s[key];
  saveHash();
  if (key === 'hover') center.overlays();
  else if (key === 'raw') center.draw();
  else { center.render(); renderLeft(left, app); }
};

app.setLayout = id => {
  app.checkpoint();
  app.s.layout = id;
  saveHash();
  center.render();
  app.focusFid('layout');
};

app.setCursor = k => {
  app.s.cur = k;
  center.overlays();
  saveHash();
};

app.zoomTo = (key, range) => {
  app.s.zoom[key] = range;
  center.applyZoom(key, range);
  saveHash();
};

// Reset one plot's zoom (and its linked plots'), or every plot's.
app.resetZoom = i => {
  if (i === undefined) { app.s.zoom = {}; app.s.yzoom = {}; }
  else {
    const key = xKey(app.s.plots[i]);
    delete app.s.zoom[key];
    for (const p of app.s.plots) if (xKey(p) === key) delete app.s.yzoom[p.id];
  }
  saveHash();
  center.draw();
};

app.back = async () => {
  if (previewPending !== null) await sendPreview();      // Browse asks for the new thumbnail as it comes back
  if (history.length > 1 && document.referrer.startsWith(location.origin) && !document.referrer.includes('/plot')) history.back();
  else location.href = lastBrowse();
};

app.copyPython = async () => {
  try {
    const plots = app.run.two_d ? app.s.plots.map(q => plot2dOut(q)) : app.s.plots.map(p => ({ y: p.y, x: p.x, index: p.index, steps: p.steps || [] }));
    const r = await fetch('/api/plot/python', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: ROOT, path: PATH, plots, cursor: app.mc.pos }) });
    if (!r.ok) throw new Error(await r.text());
    const { text } = await r.json();
    toast(await copyText(text) ? `Copied Python for ${plots.length} plot${plots.length === 1 ? '' : 's'}` : "Couldn't copy: the browser blocked the clipboard");
  } catch (err) { toast(`Couldn't make the Python: ${String(err.message || err).slice(0, 100)}`); }
};

// 2D: a map as a table (X down the first column, Y across the header); lines as in 1D, a cut's line at the map
// cursor plus one column per pinned cut.
function csv2d() {
  const { data, cat, s } = app;
  const q = t => (/[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t);
  const num = v => (Number.isFinite(v) ? String(+v.toPrecision(7)) : '');
  const blocks = [];
  s.plots.forEach((p, i) => {
    const e = data?.byId.get(p.id), c = center.cards.get(p.id);
    if (!e?.ok) return;
    if (e.type === 'heat' || e.type === 'multi') {                    // a multi-line plot: one column per line
      const XS = data.arrays[e.xs], YS = data.arrays[e.ys], Z = data.arrays[e.z];
      const [zl, zu, yl, yd] = e.type === 'multi' ? [e.y_label, e.y_unit, e.per_label, e.per] : [e.z_label, e.z_unit, e.y_label, e.ay];
      const across = (v, k) => (cat.byId.get(yd)?.stack ? dimText(cat, yd, k) : dimVal(yl, v));
      const lines = [[q(`Plot ${i + 1} ${zl}${zu ? ` (${zu})` : ''}: ${e.x_label} down, ${yl} across`), ...Array.from(YS, (v, k) => q(across(v, k)))].join(',')];
      for (let a = 0; a < e.nx; a++) {
        const row = [num(XS[a])];
        for (let b = 0; b < e.ny; b++) row.push(num(Z[b * e.nx + a]));
        lines.push(row.join(','));
      }
      blocks.push(lines.join('\n'));
      return;
    }
    const X = data.arrays[e.x], cols = [{ head: `Plot ${i + 1} ${e.x_label}${e.x_unit ? ` (${e.x_unit})` : ''}`, a: X },
      { head: `Plot ${i + 1} ${e.y_label}${e.y_unit ? ` (${e.y_unit})` : ''}`, a: c?.Y || data.arrays[e.y] }];
    if (e.type === 'cut') for (const pin of center.cutPins(e)) cols.push({ head: `pinned ${dimText(cat, e.other, pin.j)}`, a: center.cutLine(e, data.arrays[e.z], pin.j) });
    const lines = [cols.map(c2 => q(c2.head)).join(',')];
    for (let r = 0; r < X.length; r++) lines.push(cols.map(c2 => num(c2.a?.[r])).join(','));
    blocks.push(lines.join('\n'));
  });
  return blocks.join('\n\n') + '\n';
}

// One column per plotted quantity (processed), named with its plot, label and unit; the same array once.
app.csv = () => {
  if (app.run.two_d) return csv2d();
  const cols = [], seen = new Set();
  app.s.plots.forEach((p, i) => {
    const e = app.data?.byId.get(p.id);
    if (!e?.ok) return;
    for (const [k, name, unit] of [[e.x, e.x_label, e.x_unit], [e.y, e.y_label, e.y_unit]]) {
      if (seen.has(k)) continue;
      seen.add(k);
      cols.push({ head: `Plot ${i + 1} ${name}${unit ? ` (${unit})` : ''}`, a: app.data.arrays[k] });
    }
  });
  const n = Math.max(0, ...cols.map(c => c.a.length));
  const q = t => (/[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t);
  const lines = [cols.map(c => q(c.head)).join(',')];
  for (let r = 0; r < n; r++) lines.push(cols.map(c => (Number.isFinite(c.a[r]) ? String(+c.a[r].toPrecision(7)) : '')).join(','));
  return lines.join('\n') + '\n';
};

// ── events (brief plot-1d/events) ────────────────────────────────────

// E5: choose an event (null clears it). Its line goes through every time plot and lane; each time plot's value
// chips move to the measured point nearest its time; a zoomed plot scrolls to show it, keeping its zoom width.
app.selectEvent = i => {
  if (!app.ev) return;
  const row = Number.isInteger(i) ? app.ev.rows[i] : null;
  app.s.ev.sel = row ? i : null;
  if (row) {
    const z = app.s.zoom.time;
    if (z) {
      const lo = Math.min(...z), hi = Math.max(...z), w = hi - lo;
      if (row.t < lo || row.t > hi) {
        const a = Math.max(Math.min(0, lo), Math.min(row.t - w / 2, Math.max(app.ev.end, hi) - w));
        app.zoomTo('time', z[0] <= z[1] ? [a, a + w] : [a + w, a]);
      }
    }
    if (!app.run.two_d) {
      const c = [...center.cards.values()].find(q => q.X && isTimePlot(app.s.plots[q.i]));
      const k = c ? nearestK(c.X, row.t) : null;
      if (k !== null) app.s.cur = k;
    } else {
      for (const c of center.cards.values()) {
        const p = app.s.plots[c.i];
        if (c.kind !== 'heat' && !c.rows && c.X && isTimePlot(p)) c.hk = nearestK(c.X, row.t);
      }
    }
  }
  center.overlays();
  center.lanesSoon();
  right.renderEvents();
  saveHash();
};

app.toggleEvParam = name => {
  const off = new Set(app.s.ev.off);
  if (off.has(name)) off.delete(name); else off.add(name);
  app.s.ev.off = app.ev.params.map(p => p.name).filter(n => off.has(n));
  evChanged(`ev-chip:${name}`);
};

app.setEvLanes = on => { app.s.ev.lanes = !!on; evChanged('ev-lanes'); };

app.setEvView = view => {
  if (app.s.ev.view === view) return;
  app.s.ev.view = view === 'state' ? 'state' : 'list';
  saveHash();
  right.renderEvents();
  app.focusFid(`ev-view:${app.s.ev.view}`);
};

// Chips or lanes changed: the strips, the lanes (and the grid's height under them), the section.
function evChanged(focus) {
  saveHash();
  center.layoutGrid();
  center.overlays();
  right.renderEvents();
  if (focus) app.focusFid(focus);
}

// ── measurements ─────────────────────────────────────────────────────

// The Δ vs raw column shows only when the plot has steps on (P15).
// Δ vs raw: only when steps are on and they kept the unit (R5: no column of dashes).
app.showDelta = e => !!(e && (e.has_steps || e.chip.length) && !e.unit_changed && !e.slope);

app.measureNote = (e, find) => {
  if (e.slope) return `Zero crossing = sign change nearest the raw ${e.slope.near_dip ? 'dip' : 'peak'}; max slope = largest |dy/dx|.` +
    (e.sweep_x ? '' : ' Measured in measurement order; x isn’t monotonic.');
  const rule = find === 'auto' ? 'Auto: the largest deviation from the baseline (median of the outer 15 %), up or down.'
    : `${find === 'dip' ? 'Dip = lowest' : 'Peak = highest'} point; baseline = median of the outer 15 %.`;
  return rule + (e.sweep_x ? '' : ' FWHM needs the sweep axis on x.');
};

// The entry Measurements reads for the selected plot: a cut's at the map cursor (`off` while it is off the map); a
// multi-line plot's line under the pointer, a stacked line's block under the pointer (`off` until one is hovered).
app.measureEntry = () => {
  const p = app.s.plots[app.s.sel], e = p && app.data?.byId.get(p.id);
  const h = app.lineHover?.id === p?.id ? app.lineHover : null;
  if (e?.ok && e.type === 'multi') {
    const m = h && Number.isInteger(h.row) ? e.row_measure?.[h.row] : null;
    return m ? { ...e, ...m } : { ...e, off: true };
  }
  if (e?.ok && e.stacked) {
    const m = h && Number.isInteger(h.k) ? e.block_measure?.[stackAt(app.cat, e.line, h.k)[0]] : null;
    const inner = dimOf(app.cat, partsOf(app.cat, e.line)[1]);
    return m ? { ...e, ...m, x_unit: inner?.unit ?? null } : { ...e, off: true };
  }
  if (!e?.ok || e.type !== 'cut') return e;
  if (!app.mc.on || !e.cut_measure) return { ...e, off: true };
  const m = e.cut_measure[app.mc.pos[e.other]];
  return m ? { ...e, ...m } : { ...e, off: true };
};

// Where a 2D plot is measured: "Over this map at B = 0.5 T. …", "On the cut at Vsd 1 mV, B 0.5 T.".
app.whereText = () => {
  const p = app.s.plots[app.s.sel], cat = app.cat;
  const hidden = hiddenOf(cat, p, app.s.plots);
  if (p.type === 'heat') return `Over this map${hidden.length ? ` at ${hidden.map(d => dimText(cat, d, atIndex(cat, p, d), ' = ')).join(', ')}` : ''}. Select a cut plot for peak and width.`;
  const h = app.lineHover?.id === p.id ? app.lineHover : null, at = hidden.map(d => dimText(cat, d, atIndex(cat, p, d)));
  if (p.type === 'multi') {
    if (!h || !Number.isInteger(h.row)) return 'Hover a line to measure it.';
    return `On the line at ${[dimText(cat, p.per, h.row), ...at].join(', ')}.`;
  }
  const e0 = app.data.byId.get(p.id);
  if (e0?.stacked) {
    if (!h || !Number.isInteger(h.k)) return 'Hover a block of the line to measure it.';
    const [o] = stackAt(cat, e0.line, h.k);
    return `On the block at ${[dimText(cat, partsOf(cat, e0.line)[0], o), ...at].join(', ')}.`;
  }
  if (p.cut && app.cat.byId.get(p.x)?.stack) return 'A cut along a stacked axis isn’t measured: hover a block of a line along it instead.';
  if (p.cut) {
    const e = app.data.byId.get(p.id);
    if (!app.mc.on) return 'Move the cursor over the map to measure its cut.';
    const parts = [dimText(cat, e.other, app.mc.pos[e.other]), ...hidden.map(d => dimText(cat, d, atIndex(cat, p, d)))];
    return `On the cut at ${parts.join(', ')}.`;
  }
  return hidden.length ? `On this plot at ${hidden.map(d => dimText(cat, d, atIndex(cat, p, d))).join(', ')}.` : '';
};

const dimVal = (d, v) => { const q = dimOf(app.cat, d); return `${d} ${fmtNum(v)}${q?.unit ? ` ${q.unit}` : ''}`; };

app.mapRows = () => {
  const p = app.s.plots[app.s.sel], e = app.data.byId.get(p.id), m = e.map_measure || {};
  const show = v => (Number.isFinite(v) ? `${fmtNum(v)}${e.z_unit ? ` ${e.z_unit}` : ''}` : '—');
  // a stacked axis's coordinate is its index: named by both its values
  const one = (d, v) => (app.cat.byId.get(d)?.stack ? stackText(app.cat, d, Math.round(v)) : dimVal(d, v));
  const where = (x, y) => (Number.isFinite(x) ? `${one(p.x, x)}, ${one(p.y, y)}` : '—');
  const c = center.cards.get(p.id), i = app.mc.pos[p.x], j = app.mc.pos[p.y];
  const here = app.mc.on && c?.Z && Number.isInteger(i) && Number.isInteger(j) ? c.Z[j * e.nx + i] : NaN;
  return [
    { name: 'Max', value: show(m.max) }, { name: 'Max at', value: where(m.max_x, m.max_y) },
    { name: 'Min', value: show(m.min) }, { name: 'Min at', value: where(m.min_x, m.min_y) },
    { name: 'At the cursor', value: show(here) },
  ];
};

app.measureRows = () => {
  const e = app.measureEntry();
  if (e.off) return ['Peak at', 'Peak height', 'FWHM', 'Baseline'].map(name => ({ name, value: '—', delta: '—' }));
  const show = (v, u) => (Number.isFinite(v) ? `${fmtNum(v)}${u ? ` ${u}` : ''}` : '—');
  if (e.slope) {
    const m = e.slope;
    return [
      { name: 'Zero crossing', value: show(m.zero, e.x_unit), delta: '—' },
      { name: 'Max slope at', value: show(m.slope_at, e.x_unit), delta: '—' },
      { name: 'Max slope', value: show(m.slope, e.y_unit), delta: '—' },
      { name: 'Baseline', value: show(m.baseline, e.y_unit), delta: '—' },
    ];
  }
  const m = e.measure, r = e.measure_raw || {};
  const dip = m.dip;
  const delta = (a, b, u) => {
    if (e.unit_changed || !Number.isFinite(a) || !Number.isFinite(b)) return '—';
    const d = a - b;
    return `${d > 0 ? '+' : ''}${fmtNum(d)}${u ? ` ${u}` : ''}`;
  };
  return [
    { name: dip ? 'Dip at' : 'Peak at', value: show(m.at, e.x_unit), delta: delta(m.at, r.at, e.x_unit) },
    { name: dip ? 'Dip depth' : 'Peak height', value: show(m.height, e.y_unit), delta: delta(m.height, r.height, e.y_unit) },
    { name: 'FWHM', value: show(m.fwhm, e.x_unit), delta: delta(m.fwhm, r.fwhm, e.x_unit) },
    { name: 'Baseline', value: show(m.baseline, e.y_unit), delta: delta(m.baseline, r.baseline, e.y_unit) },
  ];
};

app.copyMeasurements = async () => {
  const p = app.s.plots[app.s.sel];
  if (p.type === 'heat') {
    const text = ['map\tValue', ...app.mapRows().map(r => `${r.name}\t${r.value}`)].join('\n').replace(/−/g, '-');
    toast(await copyText(text) ? 'Copied measurements' : "Couldn't copy: the browser blocked the clipboard");
    return;
  }
  const e = app.measureEntry();
  const rows = app.measureRows(), d = app.showDelta(e);
  const what = e.slope ? 'derivative' : e.measure?.dip ? 'dip' : 'peak';         // R4: the header says which
  const text = [`${what}\tValue${d ? '\tΔ vs raw' : ''}`, ...rows.map(r => `${r.name}\t${r.value}${d ? `\t${r.delta}` : ''}`)].join('\n').replace(/−/g, '-');
  toast(await copyText(text) ? 'Copied measurements' : "Couldn't copy: the browser blocked the clipboard");
};

// ── toast ────────────────────────────────────────────────────────────

let toastTimer = 0;
function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2600);
}
app.toast = toast;

// ── keyboard ─────────────────────────────────────────────────────────

function typing(el) {
  return el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
}

document.addEventListener('keydown', e => {
  if (!app.run || typing(e.target)) return;
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') { e.preventDefault(); closeMenu(false); undo(); return; }
  if (menuOpen() || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    if (app.ui.form) app.cancelForm();
    else if (app.ev && app.s.ev.sel !== null) app.selectEvent(null);            // E5: Esc clears the event first
    else app.back();
  } else if (/^[hor]$/i.test(e.key)) {
    if (!isOk()) return;
    e.preventDefault();
    app.toggleView({ h: 'hover', o: 'outline', r: 'raw' }[e.key.toLowerCase()]);
  } else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && app.data && app.s.hover && !app.run.two_d) {
    if (e.target.closest?.('[role="slider"], [role="radiogroup"], [role="tablist"]')) return;
    e.preventDefault();
    const n = Math.max(0, ...[...app.data.byId.values()].filter(x => x?.ok).map(x => app.data.arrays[x.x].length));
    const k = app.s.cur ?? 0;
    app.setCursor(Math.max(0, Math.min(n - 1, k + (e.key === 'ArrowLeft' ? -1 : 1))));
  }
});

// ── start ────────────────────────────────────────────────────────────

async function start() {
  left = $('#left'); center = new Center($('#center'), app); right = new Right($('#right'), app);
  wireLeft(left, app);
  try {
    const [run, roots] = await Promise.all([
      fetch(`/api/plot/run?root=${encodeURIComponent(ROOT)}&path=${encodeURIComponent(PATH)}`).then(async r => { if (!r.ok) throw new Error(await r.text()); return r.json(); }),
      fetch('/api/roots').then(r => r.json()).catch(() => []),
    ]);
    app.run = run;
    app.cat = catalogue(run);
    const root = (roots || []).find(r => r.id === ROOT || String(r.i) === ROOT);
    $('#crumbs').innerHTML = [root?.name ?? 'Data', run.day, run.fridge, run.id].filter(Boolean)
      .map((t, i, a) => `<span class="${i ? 'mono' : ''}">${esc(t)}</span>`).join('<span class="sep">/</span>');
    document.title = [run.id, run.fridge, 'Plot'].filter(Boolean).join(' · ');
    // A state in the URL (a reload, Back, a link) wins; else the workspace saved with the run; else the defaults.
    app.s = fromHash();
    if (!app.s) { app.ui.dropped = 0; app.s = fromWorkspace(run.workspace) || fresh(); }
    initEvents(app);                                         // E1: parameter colours, fixed while the page is open
    app.s.panel = panelOf(app);                              // R3: a saved section that doesn't apply: Processing
    wsSaved = JSON.stringify(workspaceOf(app.s));           // opening writes nothing; the first change does
    previewSent = previewKey();                              // the same for the preview: a change of Plot 1 writes it
    saveHash(true);
    renderAll();
    if (!window.Plotly) toast("Plotly didn't load: the plots can't be drawn");
    else if (app.ui.dropped) toast(`Skipped ${app.ui.dropped} step${app.ui.dropped === 1 ? '' : 's'} this version doesn’t know`);
    app.ui.dropped = 0;
    request();
  } catch (err) {
    $('#center').innerHTML = `<div class="pane-body"><p class="note warn">Couldn't open this run: ${esc(String(err.message || err).replace(/<[^>]+>/g, ' ').slice(0, 200))}</p><p><a class="key" href="/">Back to Browse</a></p></div>`;
  }
}

$('#tab-browse')?.addEventListener('click', e => { e.preventDefault(); app.back(); });
$('#tab-browse')?.setAttribute('href', lastBrowse());
start();
