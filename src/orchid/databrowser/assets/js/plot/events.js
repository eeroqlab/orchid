// Events of a monitor run (brief plot-1d/events, E1–E7): a tick strip above every time plot, state lanes under the
// plots, and the Events section in the right panel. The server sends the run's events with the run
// (`run.events`: {list: [{t, param, value}], params: [{name, kind, unit, count, min, max}], end}); `t` is on the
// plots' time axis. Strips and lanes are our own HTML/SVG, placed from Plotly's x axis after every draw or zoom,
// as the cursor layer is. The pure helpers (colours, state, segments, nearest point, text, CSV) are exported for
// the tests.

import { esc } from '../format.js';
import { colorOf, fmtNum } from './model.js';

export const OKABE = ['#0072B2', '#E69F00', '#CC79A7', '#56B4E9', '#009E73', '#D55E00'];
const STRIP_H = 14;
export const STRIP_SPACE = STRIP_H + 8;            // added to a time plot's top margin: the strip and its gap
const LANE_H = 26, LANE_GAP = 4;
const HIT = 4;                                      // px each side of a tick: a hit area of 8 px
const TINT = '29', BAND = '38', SEG_A = '1f', SEG_B = '3d';     // 16 %, 22 %, 12 %, 24 % as hex alpha
const OFF_DOT = '#B4B4AF';

// ── pure helpers ─────────────────────────────────────────────────────

// After the free Okabe–Ito colours: ink, then grey (every further parameter grey too). Colours never repeat
// otherwise (events follow-up 2).
export const EXTRA = ['#181817', '#8E8E88'];
const HEX = /^#[0-9A-Fa-f]{6}$/;

// E1: one colour per parameter (in order of first appearance) from the Okabe–Ito list with the run's readout-slot
// colours last, skipping colours a plotted line uses and colours already given; then ink, then grey. `saved`
// (workspace.json's events.colors) keeps each parameter's colour from its first appearance: those stay as they are,
// and only a parameter without one gets a new colour. With current (blue) and phase (amber) plotted in a run of
// three readouts: sky, green, vermilion, pink.
export function paramColours(names, plotted, slots, saved = {}) {
  const slot = new Set(slots), used = new Set(plotted);
  const order = [...OKABE.filter(c => !slot.has(c)), ...OKABE.filter(c => slot.has(c))];
  const out = {};
  for (const n of names) if (HEX.test(saved?.[n] || '')) out[n] = saved[n].toUpperCase();
  const taken = new Set(Object.values(out));
  const free = [...order.filter(c => !used.has(c) && !taken.has(c)), ...EXTRA.filter(c => !taken.has(c))];
  for (const n of names) if (!out[n]) out[n] = free.shift() || EXTRA.at(-1);
  return Object.fromEntries(names.map(n => [n, out[n]]));
}

// The line colours on the page: each line's (and multi-line's) colour and every pin's.
export function plottedColours(cat, plots) {
  const out = new Set();
  for (const p of plots) {
    if (p.type === 'heat') { for (const q of p.pins || []) if (q?.c) out.add(q.c); }
    else out.add(colorOf(cat, p));
  }
  return [...out];
}

// Every event with what the list and State views need: the parameter's value before it (`from`, undefined for its
// first event), `first`, and `values`, every parameter's value after it (a parameter not set yet is absent).
export function eventRows(list) {
  const cur = {};
  return list.map((e, i) => {
    const first = !(e.param in cur), from = cur[e.param];
    cur[e.param] = e.value;
    return { i, t: e.t, param: e.param, value: e.value, from, first, values: { ...cur } };
  });
}

// The value of every parameter after event i: the State view's row.
export function stateAt(list, i) {
  const out = {};
  for (let k = 0; k <= i && k < list.length; k++) out[list[k].param] = list[k].value;
  return out;
}

// The State view's cells of one row, for the shown parameters: the value the row's event changed (`changed`),
// the others faint, empty before a parameter is first set; an on/off parameter only on its own row, as the
// switch alone (`switch`), empty on the others.
export function stateCells(row, params) {
  return params.map(p => {
    const mine = row.param === p.name;
    if (p.kind === 'bool') return mine ? { name: p.name, show: 'switch', value: row.values[p.name] } : { name: p.name, show: 'empty' };
    if (!(p.name in row.values)) return { name: p.name, show: 'empty' };
    return { name: p.name, show: mine ? 'changed' : 'faint', value: row.values[p.name] };
  });
}

// A parameter's values held from each of its events to the next (the last to `end`); equal neighbours joined.
export function segments(list, name, end) {
  const own = list.filter(e => e.param === name), out = [];
  own.forEach((e, k) => {
    const t1 = k + 1 < own.length ? own[k + 1].t : Math.max(end, e.t);
    const last = out.at(-1);
    if (last && last.v === e.value) last.t1 = t1;
    else out.push({ t0: e.t, t1, v: e.value });
  });
  return out;
}

// The measured point nearest time t on an ascending time axis X (E5: the value chips move there).
export function nearestK(X, t) {
  if (!X || !X.length || !Number.isFinite(t)) return null;
  let lo = 0, hi = X.length - 1;
  while (lo < hi) { const m = (lo + hi) >> 1; if (X[m] < t) lo = m + 1; else hi = m; }
  let best = null, bd = Infinity;
  for (let i = Math.max(0, lo - 2); i <= Math.min(X.length - 1, lo + 2); i++) {
    if (Number.isFinite(X[i]) && Math.abs(X[i] - t) < bd) { bd = Math.abs(X[i] - t); best = i; }
  }
  if (best === null) for (let i = 0; i < X.length; i++) if (Number.isFinite(X[i]) && Math.abs(X[i] - t) < bd) { bd = Math.abs(X[i] - t); best = i; }
  return best;
}

export const timeText = t => (Number.isFinite(t) ? t.toFixed(2) : '—');

export function valText(v) {
  if (v === undefined) return '';
  if (v === null) return '—';
  if (typeof v === 'boolean') return v ? 'on' : 'off';
  if (typeof v === 'number') return fmtNum(v);
  return String(v);
}

// `5.01 s · Vgt −0.5 → 0.25 V`; an on/off parameter `RF on`; a first event without its from.
export function eventText(row, p) {
  const unit = p?.unit ? ` ${p.unit}` : '';
  if (p?.kind === 'bool') return `${timeText(row.t)} s · ${row.param} ${valText(row.value)}`;
  return `${timeText(row.t)} s · ${row.param} ${row.first ? '' : `${valText(row.from)} → `}${valText(row.value)}${unit}`;
}

// E7: events.csv (`t_s,param,value`).
export function eventsCsv(list) {
  const q = t => (/[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t);
  const v = x => (typeof x === 'boolean' ? String(x) : typeof x === 'number' ? String(x) : x === null || x === undefined ? '' : q(String(x)));
  return ['t_s,param,value', ...list.map(e => `${+e.t.toFixed(6)},${q(e.param)},${v(e.value)}`)].join('\n') + '\n';
}

export const isTimePlot = p => !!p && !p.index && p.x === 'time';

// ── page state ───────────────────────────────────────────────────────

// The Events part of the page state (URL and workspace.json): the selected event (its index in the run's list),
// List or State, the parameters switched off, the lanes on or off and each parameter's colour. Anything else is
// put right.
export function evStateIn(v, ev) {
  const o = v && typeof v === 'object' ? v : {};
  const names = new Set((ev?.params || []).map(p => p.name));
  const n = ev?.list.length || 0;
  const cols = o.colors && typeof o.colors === 'object' ? o.colors : {};
  return {
    sel: Number.isInteger(o.sel) && o.sel >= 0 && o.sel < n ? o.sel : null,
    view: o.view === 'state' ? 'state' : 'list',
    off: Array.isArray(o.off) ? [...new Set(o.off.filter(x => names.has(x)))] : [],
    lanes: o.lanes !== false,
    colors: Object.fromEntries(Object.entries(cols).filter(([k, c]) => names.has(k) && HEX.test(c || '')).map(([k, c]) => [k, c.toUpperCase()])),
  };
}

// Set up once when the page opens: rows, parameters by name and their colours (E1: kept while the page is open;
// saved with the workspace, so they stay between visits).
export function initEvents(app) {
  const ev = app.run.events;
  if (!ev || !ev.list?.length) { app.ev = null; return; }
  const slots = [...new Set((app.run.quantities || []).map(q => q.color).filter(Boolean))];
  const colours = paramColours(ev.params.map(p => p.name), plottedColours(app.cat, app.s.plots), slots, app.s.ev?.colors);
  if (app.s.ev) app.s.ev.colors = colours;
  const byName = new Map(ev.params.map(p => [p.name, { ...p, color: colours[p.name] }]));
  app.ev = { list: ev.list, end: ev.end ?? ev.list.at(-1).t, params: [...byName.values()], byName, rows: eventRows(ev.list) };
}

export const shownParams = app => app.ev.params.filter(p => !app.s.ev.off.includes(p.name));
export const shownRows = app => { const off = new Set(app.s.ev.off); return app.ev.rows.filter(r => !off.has(r.param)); };
export const selectedRow = app => (app.ev && Number.isInteger(app.s.ev.sel) && !app.s.ev.off.includes(app.ev.rows[app.s.ev.sel]?.param) ? app.ev.rows[app.s.ev.sel] : null);

// ── the strip above a time plot (E2) and the event line through it (E5) ──

export function drawStrip(center, c, p) {
  const app = center.app;
  if (!c.ev) return;
  if (!app.ev || !isTimePlot(p) || !c.drawn || !c.gd._fullLayout?.xaxis) { c.ev.innerHTML = ''; return; }
  const xa = c.gd._fullLayout.xaxis, ya = c.gd._fullLayout.yaxis;
  const L = xa._offset, T = ya._offset, W = xa._length, H = ya._length;
  const off = new Set(app.s.ev.off), sel = selectedRow(app);
  let ticks = '';
  const r0 = Math.min(...xa.range), r1 = Math.max(...xa.range);
  for (const r of app.ev.rows) {
    if (off.has(r.param) || r.t < r0 || r.t > r1 || r === sel) continue;
    ticks += `<rect x="${(xa.l2p(r.t) - 0.75).toFixed(2)}" y="3" width="1.5" height="8" fill="${app.ev.byName.get(r.param).color}"/>`;
  }
  let line = '';
  if (sel && sel.t >= r0 && sel.t <= r1) {
    const x = xa.l2p(sel.t), col = app.ev.byName.get(sel.param).color;
    ticks += `<rect x="${(x - 3).toFixed(2)}" y="0" width="6" height="14" fill="#FBFBFA"/><rect x="${(x - 1.5).toFixed(2)}" y="0" width="3" height="14" fill="${col}"/>`;
    line = `<div class="ev-line" style="left:${L + x}px;top:${T}px;height:${H}px;background:${col}"></div>`;
  }
  c.ev.innerHTML = `<div class="ev-strip" style="left:${L}px;top:${T - STRIP_SPACE}px;width:${W}px" data-l="${L}">` +
    `<svg width="${W}" height="${STRIP_H}" viewBox="0 0 ${W} ${STRIP_H}" aria-hidden="true">${ticks}</svg><div class="ev-tip mono" hidden></div></div>${line}`;
}

// The event chip: `● t 5.01 s · Vgt −0.5 → 0.25 V`.
export function chipHtml(app, row) {
  const p = app.ev.byName.get(row.param);
  return `<i style="background:${p.color}"></i>t ${esc(eventText(row, p))}`;
}

// The point of a time line plot nearest the selected event, or null.
export function evPoint(app, c, p) {
  const sel = selectedRow(app);
  return sel && isTimePlot(p) && c.X && c.kind !== 'heat' && !c.rows ? nearestK(c.X, sel.t) : null;
}

// The nearest shown event to a pointer x on a strip, within HIT px.
function eventNear(app, xa, px) {
  const off = new Set(app.s.ev.off);
  let best = null, bd = HIT + 0.5;
  for (const r of app.ev.rows) {
    if (off.has(r.param)) continue;
    const d = Math.abs(xa.l2p(r.t) - px);
    if (d < bd) { bd = d; best = r; }
  }
  return best;
}

export function wireStrip(center, c) {
  const app = center.app;
  const hit = e => {
    const s = e.target.closest?.('.ev-strip');
    if (!s || !app.ev) return null;
    const xa = c.gd._fullLayout?.xaxis;
    if (!xa) return null;
    const r = s.getBoundingClientRect();
    return { s, r, row: eventNear(app, xa, e.clientX - r.left) };
  };
  c.ev.addEventListener('pointermove', e => {
    const h = hit(e);
    if (!h) return;
    const tip = h.s.querySelector('.ev-tip');
    h.s.style.cursor = h.row ? 'pointer' : '';
    if (!h.row) { tip.hidden = true; return; }
    tip.textContent = eventText(h.row, app.ev.byName.get(h.row.param));
    tip.hidden = false;
    const x = c.gd._fullLayout.xaxis.l2p(h.row.t);
    tip.style.left = `${Math.max(0, Math.min(h.r.width, x))}px`;
  });
  c.ev.addEventListener('pointerleave', e => { const t = e.target.closest?.('.ev-strip')?.querySelector('.ev-tip'); if (t) t.hidden = true; }, true);
  c.ev.addEventListener('click', e => {
    const h = hit(e);
    if (h?.row) { e.stopPropagation(); app.openPanel('events'); app.selectEvent(h.row.i); }   // R3: a tick opens Events
  });
}

// ── state lanes under the plots (E3) ─────────────────────────────────

// Follow-up 5: the lanes and the event chip hang from the lowest plot against time (a line or a time heatmap),
// the host: the lanes sit between its data and its time axis (its tick labels moved down to make room), the event
// chip under that axis. The host is the last time plot below the grid, else the grid's time plot whose last row is
// lowest (the widest, then the later one, on a tie); on a narrow page, the last time plot.
export function laneHost(app, slots, narrow) {
  let best = null;
  app.s.plots.forEach((p, i) => {
    if (!isTimePlot(p)) return;
    const below = narrow || i >= slots.length;
    const [, row, cs, rs] = below ? [0, 1e6 + i, 1, 1] : slots[i];
    const key = [row + rs, cs, i];
    if (!best || key[0] > best.key[0] || (key[0] === best.key[0] && (key[1] > best.key[1] || (key[1] === best.key[1] && key[2] > best.key[2])))) best = { i, key };
  });
  return best ? app.s.plots[best.i].id : null;
}

export function lanesShown(app) {
  return !!(app.ev && app.s.ev.lanes && shownParams(app).length && app.s.plots.some(isTimePlot));
}

export function lanesHeight(app) {
  const n = shownParams(app).length;
  return n ? n * LANE_H + (n - 1) * LANE_GAP : 0;
}

export const LANES_GAP = 10;                      // between the host's data and its first lane, and under its last
export const CHIP_SPACE = 32;                     // under the host's time axis, for the event chip

// The room the host plot keeps under its data: the lanes (above the time axis) and the event chip (below it).
export function hostRoom(app) {
  if (!app.ev) return { lanes: 0, chip: 0 };
  return { lanes: lanesShown(app) ? lanesHeight(app) + 2 * LANES_GAP : 0, chip: CHIP_SPACE };
}

export function drawLanes(center) {
  const app = center.app, el = center.lanes, chipEl = center.evChip;
  const ref = center.host ? center.cards.get(center.host) : null;
  const ok = ref && ref.drawn && ref.gd._fullLayout?.xaxis && ref.gd._fullLayout?.yaxis;
  if (ok && el.parentElement !== ref.area) ref.area.append(el, chipEl);
  const show = !!ok && lanesShown(app);
  el.hidden = !show;
  const sel = selectedRow(app);
  chipEl.hidden = !ok || !sel;
  if (ok && sel) {
    const xa = ref.gd._fullLayout.xaxis;
    chipEl.style.left = `${xa._offset}px`;
    chipEl.innerHTML = chipHtml(app, sel);
  }
  if (!show) { el.innerHTML = ''; return; }
  const xa = ref.gd._fullLayout.xaxis, ya = ref.gd._fullLayout.yaxis;
  el.style.top = `${ya._offset + ya._length + LANES_GAP}px`;
  el.style.height = `${lanesHeight(app)}px`;
  const L = xa._offset, W = xa._length;
  const r0 = Math.min(...xa.range), r1 = Math.max(...xa.range);
  const px = t => xa.l2p(Math.max(r0, Math.min(r1, t)));
  el.innerHTML = shownParams(app).map((p, n) => {
    const segs = segments(app.ev.list, p.name, app.ev.end).filter(s => s.t1 >= r0 && s.t0 <= r1);
    let body = '', text = '', right = '';
    if (p.kind === 'number') {
      const lo = p.min, hi = p.max, flat = !(hi > lo);
      const y = v => (flat || !Number.isFinite(v) ? LANE_H / 2 : 4 + (LANE_H - 8) * (1 - (v - lo) / (hi - lo)));
      let d = '';
      for (const s of segs) {
        const x0 = px(s.t0), x1 = px(s.t1), yy = y(typeof s.v === 'number' ? s.v : NaN);
        d += `${d ? `L${x0.toFixed(1)} ${yy.toFixed(1)}` : `M${x0.toFixed(1)} ${yy.toFixed(1)}`}H${x1.toFixed(1)}`;
      }
      body = d ? `<path d="${d}" fill="none" stroke="${p.color}" stroke-width="1.5" stroke-linejoin="miter"/>` : '';
      const u = p.unit ? ` ${esc(p.unit)}` : '';
      right = flat ? `constant ${esc(fmtNum(lo))}${u}` : `${esc(fmtNum(lo))} … ${esc(fmtNum(hi))}${u}`;
    } else if (p.kind === 'bool') {
      for (const s of segs) if (s.v === true) body += `<rect x="${px(s.t0).toFixed(1)}" y="0" width="${Math.max(0.5, px(s.t1) - px(s.t0)).toFixed(1)}" height="${LANE_H}" fill="${p.color}${BAND}"/>`;
      right = 'on/off';
    } else {
      segs.forEach((s, k) => {
        const x0 = px(s.t0), w = Math.max(0.5, px(s.t1) - x0);
        body += `<rect x="${x0.toFixed(1)}" y="0" width="${w.toFixed(1)}" height="${LANE_H}" fill="${p.color}${k % 2 ? SEG_B : SEG_A}"/>`;
        if (w > 14) text += `<span class="ev-seg mono" style="left:${x0}px;width:${w}px">${esc(valText(s.v))}</span>`;
      });
    }
    if (sel && sel.t >= r0 && sel.t <= r1) {
      const x = px(sel.t);
      body += `<rect x="${(x - 1).toFixed(2)}" y="0" width="2" height="${LANE_H}" fill="${app.ev.byName.get(sel.param).color}"/>`;
    }
    return `<div class="ev-lane" style="top:${n * (LANE_H + LANE_GAP)}px">` +
      `<span class="ev-lane-name mono" style="right:calc(100% - ${L - 8}px);color:${p.color}">${esc(p.name)}</span>` +
      `<div class="ev-lane-box" style="left:${L}px;width:${W}px"><svg width="${W}" height="${LANE_H}" viewBox="0 0 ${W} ${LANE_H}" aria-hidden="true">${body}</svg>${text}` +
      `${right ? `<span class="ev-lane-range mono"${unitTip(p) ? ` title="${esc(unitTip(p))}"` : ''}>${right}</span>` : ''}</div></div>`;
  }).join('');
}

// Follow-up 7: where a lane's unit came from, as its range text's tooltip.
export function unitTip(p) {
  if (!p.unit || !p.unit_from) return '';
  if (p.unit_from === 'event') return 'unit from the events';
  if (p.unit_from === 'run') return 'unit from this run';
  return `unit from ${p.unit_from}`;
}

// ── export (PNG, SVG): the strips and lanes as drawn ─────────────────

// SVG of the strips and lanes on the page, positioned against `box` (the plots' box) shifted by (ox, oy).
export function exportSvg(center, box, ox, oy) {
  if (!center.app.ev) return '';
  let out = '';
  const at = el => { const r = el.getBoundingClientRect(); return { x: r.left - box.left + ox, y: r.top - box.top + oy, w: r.width, h: r.height }; };
  for (const c of center.cards.values()) {
    const s = c.ev?.querySelector('.ev-strip');
    if (!s || !c.drawn) continue;
    const r = at(s), svg = s.querySelector('svg');
    out += `<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${STRIP_H}" rx="4" fill="#EFEFEC"/><svg x="${r.x}" y="${r.y}" width="${r.w}" height="${STRIP_H}">${svg.innerHTML}</svg>`;
    const line = c.ev.querySelector('.ev-line');
    if (line) { const q = at(line); out += `<rect x="${q.x - 1}" y="${q.y}" width="2" height="${q.h}" fill="${line.style.background}"/>`; }
  }
  if (!center.lanes.hidden) {
    for (const lane of center.lanes.querySelectorAll('.ev-lane')) {
      const b = at(lane.querySelector('.ev-lane-box')), name = lane.querySelector('.ev-lane-name'), n = at(name);
      out += `<text x="${n.x + n.w}" y="${b.y + LANE_H / 2}" text-anchor="end" dominant-baseline="middle" font-family="Geist Mono, monospace" font-size="12" font-weight="500" fill="${name.style.color}">${esc(name.textContent)}</text>`;
      out += `<rect x="${b.x + 0.5}" y="${b.y + 0.5}" width="${b.w - 1}" height="${LANE_H - 1}" rx="5" fill="#FBFBFA" stroke="rgba(24,24,23,.10)"/>`;
      out += `<svg x="${b.x}" y="${b.y}" width="${b.w}" height="${LANE_H}">${lane.querySelector('svg').innerHTML}`;
      for (const s of lane.querySelectorAll('.ev-seg')) out += `<text x="${parseFloat(s.style.left) + 5}" y="${LANE_H / 2}" dominant-baseline="middle" font-family="Geist Mono, monospace" font-size="11" fill="#181817">${esc(s.textContent)}</text>`;
      out += '</svg>';
      const rg = lane.querySelector('.ev-lane-range');
      if (rg) out += `<text x="${b.x + b.w - 8}" y="${b.y + LANE_H / 2}" text-anchor="end" dominant-baseline="middle" font-family="Geist Mono, monospace" font-size="10" fill="#6F6F6A">${esc(rg.textContent)}</text>`;
    }
  }
  return out;
}

// ── the Events section (E4) ──────────────────────────────────────────

const sw = (on, col) => `<span class="ev-switch${on ? ' on' : ''}" style="${on ? `background:${col}` : ''}"><i></i></span>`;
const pill = p => `<span class="ev-pill" style="background:${p.color}${TINT}">${esc(p.name)}</span>`;

export function sectionHtml(app) {
  const ev = app.ev, s = app.s.ev;
  const off = new Set(s.off);
  const chips = ev.params.map(p => {
    const on = !off.has(p.name);
    return `<button type="button" class="ev-chip${on ? ' on' : ''}" aria-pressed="${on}" data-act="ev-chip" data-name="${esc(p.name)}" data-fid="ev-chip:${esc(p.name)}" title="${on ? 'Hide' : 'Show'} ${esc(p.name)} in the strips, lanes and list">` +
      `<i style="background:${on ? p.color : OFF_DOT}"></i><span>${esc(p.name)}</span><span class="ev-chip-n mono">${p.count}</span></button>`;
  }).join('');
  const lanes = `<button type="button" class="ev-check" role="checkbox" aria-checked="${s.lanes}" data-act="ev-lanes" data-fid="ev-lanes"><span class="cbox${s.lanes ? ' on' : ''}">${s.lanes ? '<svg width="11" height="11" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 6.2l2.4 2.4 4.6-5"/></svg>' : ''}</span><span>Show state lanes under the plots</span></button>`;
  const track = `<div class="pf-track ev-track" role="radiogroup" aria-label="Events view">${[['list', 'List'], ['state', 'State']].map(([k, t]) =>
    `<button type="button" class="pf-seg${s.view === k ? ' on' : ''}" role="radio" aria-checked="${s.view === k}" data-act="ev-view" data-view="${k}" data-fid="ev-view:${k}" tabindex="${s.view === k ? 0 : -1}">${t}</button>`).join('')}</div>`;
  const rows = shownRows(app);
  const body = s.view === 'state' ? stateHtml(app, rows) : listHtml(app, rows);
  // The first row (no plot here): how many events the list shows, moved up from the list's foot.
  const count = `${rows.length} of ${ev.list.length} event${ev.list.length === 1 ? '' : 's'}`;
  return `<header class="rt-head"><h2 class="sr-only" id="rt-ev">Events</h2><p class="plot-sub ev-count">${count}</p></header>
    <div class="ev-chips" role="group" aria-label="Parameters">${chips}</div>${lanes}${track}${body}`;
}

function listHtml(app, rows) {
  const sel = app.s.ev.sel;
  const head = `<div class="ev-lhead" role="presentation"><span>t (s)</span><span></span><span class="r">from</span><span></span><span>to</span><span></span></div>`;
  const items = rows.map(r => {
    const p = app.ev.byName.get(r.param), on = r.i === sel;
    const rep = !r.first && r.from === r.value;
    let vals;
    if (p.kind === 'bool') vals = `<span class="ev-to ev-sw">${sw(r.value === true, p.color)}<span class="mono">${valText(r.value)}</span></span>`;
    else {
      vals = (r.first ? '<span></span><span></span>' : `<span class="ev-from mono">${esc(valText(r.from))}</span><span class="ev-arrow">→</span>`) +
        `<span class="ev-to mono${rep ? ' rep' : ''}">${esc(valText(r.value))}</span><span class="ev-unit mono">${esc(p.unit || '')}</span>`;
    }
    return `<div class="ev-row${on ? ' sel' : ''}${p.kind === 'bool' ? ' bool' : ''}" role="option" id="ev-${r.i}" data-i="${r.i}" aria-selected="${on}"><i class="selbar"></i>` +
      `<span class="ev-t mono">${timeText(r.t)}</span>${pill(p)}${vals}</div>`;
  }).join('');
  return `<div class="ev-list" role="listbox" tabindex="0" aria-label="Events" data-fid="ev-list"${sel !== null && rows.some(r => r.i === sel) ? ` aria-activedescendant="ev-${sel}"` : ''}>${head}${items}</div>`;
}

function stateHtml(app, rows) {
  const sel = app.s.ev.sel, ps = shownParams(app);
  const cols = `44px repeat(${ps.length}, minmax(52px, 1fr))`;
  const head = `<div class="ev-shead" role="presentation" style="grid-template-columns:${cols}"><span class="ev-t">t (s)</span>${ps.map(p => `<span class="ev-sc">${pill(p)}</span>`).join('')}</div>`;
  const items = rows.map(r => {
    const on = r.i === sel;
    const cells = stateCells(r, ps).map(c => {
      const p = app.ev.byName.get(c.name);
      if (c.show === 'empty') return '<span class="ev-sc"></span>';
      if (c.show === 'switch') return `<span class="ev-sc">${sw(c.value === true, p.color)}</span>`;
      if (c.show === 'changed') return `<span class="ev-sc"><span class="ev-box mono" style="background:${p.color}${TINT}">${esc(valText(c.value))}</span></span>`;
      return `<span class="ev-sc faint mono">${esc(valText(c.value))}</span>`;
    }).join('');
    return `<div class="ev-srow${on ? ' sel' : ''}" role="option" id="ev-${r.i}" data-i="${r.i}" aria-selected="${on}" style="grid-template-columns:${cols}"><i class="selbar"></i><span class="ev-t mono">${timeText(r.t)}</span>${cells}</div>`;
  }).join('');
  return `<div class="ev-list ev-state${ps.length > 5 ? ' wide' : ''}" role="listbox" tabindex="0" aria-label="Events, state after each" data-fid="ev-list"${sel !== null && rows.some(r => r.i === sel) ? ` aria-activedescendant="ev-${sel}"` : ''}><div class="ev-sgrid">${head}${items}</div></div>`;
}

// Keep the selected row in view (within the list's own scroll, under its sticky header).
export function revealRow(el, i) {
  const list = el.querySelector('.ev-list'), row = list?.querySelector(`#ev-${i}`);
  if (!list || !row) return;
  const head = list.querySelector('.ev-lhead, .ev-shead')?.offsetHeight || 0;
  const top = row.offsetTop, bottom = top + row.offsetHeight;
  if (top - head < list.scrollTop) list.scrollTop = top - head;
  else if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
}

export function wireSection(el, app) {
  el.addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (b) {
      const act = b.dataset.act;
      if (act === 'ev-chip') app.toggleEvParam(b.dataset.name);
      else if (act === 'ev-lanes') app.setEvLanes(!app.s.ev.lanes);
      else if (act === 'ev-view') app.setEvView(b.dataset.view);
      return;
    }
    const row = e.target.closest('[data-i]');
    if (row) { app.selectEvent(+row.dataset.i); el.querySelector('.ev-list')?.focus({ preventScroll: true }); }
  });
  el.addEventListener('keydown', e => {
    const track = e.target.closest('.ev-track');
    if (track && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {
      e.preventDefault(); e.stopPropagation();
      app.setEvView(app.s.ev.view === 'list' ? 'state' : 'list');
      return;
    }
    if (!e.target.closest('.ev-list')) return;
    const rows = shownRows(app);
    if (!rows.length) return;
    let k = rows.findIndex(r => r.i === app.s.ev.sel);
    if (e.key === 'ArrowDown') k = k < 0 ? 0 : Math.min(rows.length - 1, k + 1);
    else if (e.key === 'ArrowUp') k = k < 0 ? rows.length - 1 : Math.max(0, k - 1);
    else if (e.key === 'Home') k = 0;
    else if (e.key === 'End') k = rows.length - 1;
    else return;
    e.preventDefault(); e.stopPropagation();
    app.selectEvent(rows[k].i);
  });
}
