// Center: the run header and its keys, the plots in a layout grid (brief §5, §5a), drawn with Plotly.js, with our
// own HTML layer over each plot for the cursor, its chips, the steps chip and the hatching of a run still writing.
// Plotly draws the data and the axes; positions on the layer come from Plotly's axes after every draw or zoom.

import { esc } from '../format.js';
import { icons } from '../icons.js';
import { openMenu } from '../menu.js';
import { STRIP_SPACE, drawLanes, drawStrip, evPoint, eventsCsv, exportSvg, hostRoom, isTimePlot, laneHost, wireStrip } from './events.js';
import { drawTicks, laneHtml, wireLanes } from './lane.js';
import { MAP_MARGIN, barHtml, edges, mapOverlay, paintMap, placeStepsChip, wireMap } from './map.js';
import { MAX_LINES, RAW, atIndex, lineRows, colorOf, colourScale, dimOf, drawMode, fmtNum, gradient, hiddenOf, isAxis, lineStops, mapFor, mapsOf, nearestIndex, partsOf,
  stackText, stopAt, xKey } from './model.js';

const S = (c, r, cs = 1, rs = 1) => [c, r, cs, rs];
export const LAYOUTS = [
  { id: 'single', name: 'Single', cols: 1, rows: 1, slots: [S(1, 1)] },
  { id: 'stack2', name: '2 stacked', cols: 1, rows: 2, slots: [S(1, 1), S(1, 2)] },
  { id: 'side2', name: '2 side by side', cols: 2, rows: 1, slots: [S(1, 1), S(2, 1)] },
  { id: 'stack3', name: '3 stacked', cols: 1, rows: 3, slots: [S(1, 1), S(1, 2), S(1, 3)] },
  { id: 'over2', name: '1 over 2', cols: 2, rows: 2, slots: [S(1, 1, 2, 1), S(1, 2), S(2, 2)] },
  { id: 'beside2', name: '1 beside 2', cols: 2, rows: 2, slots: [S(1, 1, 1, 2), S(2, 1), S(2, 2)] },
  { id: 'grid4', name: '2 × 2', cols: 2, rows: 2, slots: [S(1, 1), S(2, 1), S(1, 2), S(2, 2)] },
  { id: 'side3', name: '3 side by side', cols: 3, rows: 1, slots: [S(1, 1), S(2, 1), S(3, 1)] },
  { id: 'grid6', name: '3 × 2', cols: 3, rows: 2, slots: [S(1, 1), S(2, 1), S(3, 1), S(1, 2), S(2, 2), S(3, 2)] },
];
export const layoutById = id => LAYOUTS.find(l => l.id === id) || LAYOUTS[1];

// A small picture of a layout: blocks with 1.5 px gaps.
export function diagram(l, w, h, fill) {
  const g = 1.5, cw = (w - g * (l.cols - 1)) / l.cols, rh = (h - g * (l.rows - 1)) / l.rows;
  const rects = l.slots.map(([c, r, cs, rs]) => `<rect x="${((c - 1) * (cw + g)).toFixed(2)}" y="${((r - 1) * (rh + g)).toFixed(2)}" width="${(cs * cw + (cs - 1) * g).toFixed(2)}" height="${(rs * rh + (rs - 1) * g).toFixed(2)}" rx="1.5"/>`).join('');
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" fill="${fill}" aria-hidden="true">${rects}</svg>`;
}

const GRID = 'rgba(24,24,23,.06)';
const AXIS_FONT = { family: 'Geist, -apple-system, sans-serif', size: 12, color: '#5E5E59' };
const TICK_FONT = { family: '"Geist Mono", ui-monospace, monospace', size: 11, color: '#6F6F6A' };
const GL_ABOVE = 100000;
// Below this center width every layout is stacked. (The brief's 900 px would stack every layout at 1440 px wide,
// where the center is about 790 px; see Q003.)
const NARROW = 640;
const FOOT_1D = 'Click a plot to select it. Hover follows the same measurement point in every plot. Drag to zoom; plots with the same x zoom together.';
const FOOT_2D = 'Click a plot to select it. Line cuts follow the cursor on the map; an independent plot has its own sliders and cursor. Drag to zoom; line cuts with the same x zoom together.';

export class Center {
  constructor(el, app) {
    this.el = el; this.app = app;
    this.cards = new Map();                    // plot id -> {card, gd, layer, title}
    this.guard = false;
    el.innerHTML = `<div class="pane-body ct"><div class="ct-head"></div><p class="note ct-skipped" hidden></p><div class="ct-grid"></div><div class="ct-extra"></div><div class="ct-note" hidden></div>
      <p class="note ct-foot"></p></div>`;
    this.head = el.querySelector('.ct-head');
    this.skipped = el.querySelector('.ct-skipped');
    this.grid = el.querySelector('.ct-grid');
    this.extra = el.querySelector('.ct-extra');
    // The state lanes and the event chip (events E3, E5): moved into the lowest time plot, the host (follow-up 1, 5).
    this.lanes = Object.assign(document.createElement('div'), { className: 'ct-lanes', hidden: true });
    this.evChip = Object.assign(document.createElement('div'), { className: 'ev-echip mono', hidden: true });
    this.host = null; this.roomKey = '';
    this.note = el.querySelector('.ct-note');
    this.foot = el.querySelector('.ct-foot');
    this.head.addEventListener('click', e => this.headClick(e));
    this.grid.addEventListener('click', e => {                                   // R2: as the left panel's
      const b = e.target.closest('[data-act="add"]');
      if (b) app.addPlot();
    });
    new ResizeObserver(() => {
      const narrow = el.clientWidth < NARROW;
      if (narrow !== this.narrow) { this.narrow = narrow; this.layoutGrid(); }
      this.resizeAll();
    }).observe(el);
    this.laneObs = new ResizeObserver(entries => { for (const en of entries) drawTicks(en.target); });
  }

  // ── header ─────────────────────────────────────────────────────────
  renderHead() {
    const { run, s, data } = this.app;
    const status = data?.status !== undefined ? data.status : run.status;
    const written = data?.written ?? run.written, total = data?.total ?? run.total;
    const ok = run.one_d || run.two_d;
    const live = status === null && ok
      ? `<span class="live well"><i class="live-dot"></i>Live <span class="mono">${total ? `${written} / ${total} pts · ${Math.round(100 * written / total)} %` : `${written} samples`}</span></span>` : '';
    const l = layoutById(s.layout);
    const keys = ok ? `<div class="ct-keys">
      <button type="button" class="key view-key" data-act="view" data-fid="view" aria-haspopup="menu" aria-expanded="false" title="View" aria-label="View">${icons.eye}<span class="chev-r">${icons.chevDown}</span></button>
      <button type="button" class="key layout-key" data-act="layout" data-fid="layout" aria-haspopup="listbox" aria-expanded="false" title="Layout" aria-label="Layout: ${l.name}">${diagram(l, 20, 15, 'currentColor')}<span class="chev-r">${icons.chevDown}</span></button>
      <button type="button" class="key icon" data-act="reset" data-fid="reset" title="Reset zoom" aria-label="Reset zoom">${icons.zoomReset}</button>
      <button type="button" class="key icon" data-act="export" data-fid="export" aria-haspopup="listbox" aria-expanded="false" title="Export" aria-label="Export">${icons.download}</button>
      <button type="button" class="key icon" data-act="python" data-fid="python" title="Copy Python" aria-label="Copy Python">${icons.code}</button>
    </div>` : '';
    this.head.innerHTML = `<button type="button" class="key icon" data-act="back" data-fid="back" title="Back to Browse (Esc)" aria-label="Back to Browse">${icons.back}</button>
      <h1 class="ct-id mono">${esc(run.id)}</h1>${live}${keys}`;
  }

  headClick(e) {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const app = this.app, act = b.dataset.act;
    if (act === 'back') app.back();
    else if (act === 'view') {
      const s = app.s;
      const items = [['hover', 'Values under cursor', 'H'], ['outline', 'Selection outline', 'O'], ['raw', 'Raw data behind', 'R']]
        .map(([value, html, kbd]) => ({ value, html, kbd, checked: !!s[value] }));
      items.push({ sep: true },
        { value: 'reset-all', action: true, icon: icons.resetAll, html: 'Reset plots to defaults', title: 'Plots, transforms, layout and view back to how a new run opens. Ctrl+Z undoes.' },
        { note: app.saveTrouble ? 'Can’t save to this run’s folder; changes last until you close the app.' : 'Plots and transforms are saved with the run and come back when you reopen it.' });
      openMenu(b, items, { checks: true, cls: 'menu-view', align: 'right', label: 'View',
        onPick: v => (v === 'reset-all' ? app.resetWorkspace() : app.toggleView(v)) });
    }
    else if (act === 'reset') app.resetZoom();
    else if (act === 'python') app.copyPython();
    else if (act === 'layout') {
      openMenu(b, LAYOUTS.map(l => ({ value: l.id, current: l.id === app.s.layout,
        html: `${diagram(l, 56, 40, l.id === app.s.layout ? '#181817' : '#9A9A95')}<span>${l.name}</span>` })),
      { grid: 3, cls: 'menu-layouts', align: 'right', label: 'Layout', onPick: v => app.setLayout(v) });
    } else if (act === 'export') {
      openMenu(b, [{ value: 'png', html: 'PNG' }, { value: 'svg', html: 'SVG' }, { value: 'csv', html: 'CSV' }],
        { align: 'right', label: 'Export', onPick: v => this.export(v) });
    }
  }

  // ── cards and the grid ─────────────────────────────────────────────
  render() {
    this.renderHead();
    const { run, s } = this.app;
    const ok = run.one_d || run.two_d;
    this.note.hidden = ok;
    this.foot.hidden = !ok;
    this.foot.textContent = run.two_d ? FOOT_2D : FOOT_1D;
    this.skipped.hidden = !this.app.ui.skipped;
    this.skipped.innerHTML = this.app.ui.skipped || '';
    if (!ok) { this.note.textContent = run.note || 'Nothing to plot.'; }
    const ids = new Set(s.plots.map(p => p.id));
    for (const [id, c] of this.cards) if (!ids.has(id) || c.kind !== (p => p && (p.type === 'heat' ? 'heat' : 'line'))(s.plots.find(q => q.id === id))) {
      window.Plotly?.purge(c.gd); c.card.remove(); this.cards.delete(id);
    }
    s.plots.forEach((p, i) => {
      let c = this.cards.get(p.id);
      if (!c) c = this.makeCard(p);
      c.i = i;
      const range = p.type === 'heat' ? `<button type="button" class="key pc-range" data-act="range" data-i="${i}" data-fid="range:${p.id}" aria-haspopup="menu" aria-expanded="false" title="Colour range"><span>${esc(this.rangeLabel(c, p))}</span>${icons.chevDown}</button>` : '';
      const legend = p.type === 'multi' || isStacked(this.app.cat, p.x) ? '<span class="pc-legend mono"></span>' : '';
      c.title.innerHTML = `<span>Plot ${i + 1}</span>${legend}${range}`;
      c.card.classList.toggle('sel', i === s.sel);
      c.card.classList.toggle('outline', s.outline !== false);
      c.card.setAttribute('aria-label', `Plot ${i + 1}`);
      if (p.type === 'heat') c.area.setAttribute('aria-label', `Plot ${i + 1} map: arrow keys move the cursor one point (Shift: ten), Enter pins both cuts, Delete unpins the nearest pin`);
      this.renderLanes(c, p);
    });
    this.layoutGrid();
  }

  makeCard(p) {
    const card = document.createElement('div');
    card.className = 'pc';
    card.setAttribute('role', 'group');
    card.innerHTML = `<div class="pc-title"></div><div class="pc-area"><div class="pc-bg" hidden></div><canvas class="pc-map" hidden></canvas><div class="pc-plot"></div><div class="pc-frame" hidden></div><div class="pc-ev"></div><div class="pc-layer"></div><div class="pc-cbar" hidden>${barHtml()}</div></div><div class="pc-lanes" hidden></div>`;
    const c = { card, title: card.querySelector('.pc-title'), area: card.querySelector('.pc-area'), gd: card.querySelector('.pc-plot'), layer: card.querySelector('.pc-layer'),
      bg: card.querySelector('.pc-bg'), frame: card.querySelector('.pc-frame'), canvas: card.querySelector('.pc-map'), cbar: card.querySelector('.pc-cbar'),
      lanes: card.querySelector('.pc-lanes'), ev: card.querySelector('.pc-ev'), id: p.id, drawn: false, kind: p.type === 'heat' ? 'heat' : 'line', hk: null };
    card.classList.toggle('heat', c.kind === 'heat');
    this.cards.set(p.id, c);
    this.wireCard(c);
    wireStrip(this, c);
    if (c.kind === 'heat') wireMap(this, c);
    c.title.addEventListener('click', e => { const b = e.target.closest('[data-act="range"]'); if (b) this.rangeMenu(b, c); });
    return c;
  }

  // ── 2D: sliders under a plot, the colour range menu ────────────────
  renderLanes(c, p) {
    const { cat, s, run } = this.app;
    const hidden = run.two_d ? hiddenOf(cat, p, s.plots) : [];
    const key = `${hidden.join()}|${hidden.map(d => atIndex(cat, p, d)).join()}`;
    c.lanes.hidden = !hidden.length;
    if (c.laneKey === key && c.lanes.isConnected) return;
    c.laneKey = key;
    c.lanes.innerHTML = hidden.map(d => laneHtml(`lane:${p.id}:${d}`, dimOf(cat, d), atIndex(cat, p, d))).join('');
    const dims = Object.fromEntries(hidden.map(d => [d, dimOf(cat, d)]));
    wireLanes(c.lanes, dims, { onStart: () => this.app.checkpoint(), onInput: (d, i) => { c.laneKey = null; this.app.setAt(c.i, d, i); } });
    this.laneObs.observe(c.lanes);
  }

  rangeLabel(c, p) {
    return c.entry?.stats ? colourScale(p, c.entry.stats).label : 'Auto';
  }

  rangeMenu(b, c) {
    const app = this.app, p = app.s.plots[c.i], st = c.entry?.stats;
    const sc = st ? colourScale(p, st) : null, autoHint = st?.auto?.map === 'signed' ? 'symmetric' : 'full';
    const items = [['auto', 'Auto', autoHint], ['full', 'Full range', 'min – max'], ['clip', 'Clip 1–99 %', 'ignores spikes'], ['sym', 'Symmetric around 0', ''], ['log', 'Log', st?.positive ? '' : 'needs all values > 0']]
      .map(([value, name, hint]) => ({ value, current: sc && !p.crange && sc.mode === value, disabled: value === 'log' && !st?.positive,
        title: value === 'log' && !st?.positive ? 'Greyed: some values are 0 or less' : '',
        html: `<span>${name}</span>${hint ? `<span class="opt-hint">${hint}</span>` : ''}` }));
    items.push({ note: 'Drag the handles on the colour bar to set your own range.' });
    openMenu(b, items, { cls: 'menu-range', align: 'right', label: 'Colour range', onPick: v => app.setRange(c.i, v) });
  }

  layoutGrid() {
    const { s } = this.app;
    if (!s) return;                                                   // a resize before the run has loaded
    const l = layoutById(s.layout);
    const narrow = this.narrow;
    this.grid.style.gridTemplateColumns = narrow ? '1fr' : `repeat(${l.cols}, minmax(0, 1fr))`;
    this.grid.style.gridTemplateRows = narrow ? '' : `repeat(${l.rows}, minmax(0, 1fr))`;
    this.grid.classList.toggle('narrow', !!narrow);
    const inGrid = narrow ? s.plots.length : Math.min(s.plots.length, l.slots.length);
    this.grid.querySelectorAll('.pc-empty').forEach(n => n.remove());
    s.plots.forEach((p, i) => {
      const c = this.cards.get(p.id);
      if (i < inGrid) {
        const [col, row, cs, rs] = narrow ? [1, i + 1, 1, 1] : l.slots[i];
        c.card.style.gridArea = `${row} / ${col} / span ${rs} / span ${cs}`;
        c.card.classList.remove('extra');
        this.grid.append(c.card);
      } else {
        c.card.style.gridArea = '';
        c.card.classList.add('extra');
        this.extra.append(c.card);
      }
    });
    const ok = this.app.run.one_d || this.app.run.two_d;
    this.grid.hidden = !ok;
    if (!narrow && ok) for (let k = s.plots.length; k < l.slots.length; k++) {
      const [col, row, cs, rs] = l.slots[k];
      // R2: a plain slot with a flat + Add plot row centred in it
      const cell = document.createElement('div');
      cell.className = 'pc-empty';
      cell.style.gridArea = `${row} / ${col} / span ${rs} / span ${cs}`;
      cell.innerHTML = `<button type="button" class="rt-add" data-act="add" data-fid="empty-${k}">${icons.plus}<span>Add plot</span></button>`;
      this.grid.append(cell);
    }
    this.extra.hidden = !this.extra.children.length;
    this.placeRoom(narrow ? [] : l.slots, narrow);
    this.fitHeight();
    this.lanesSoon();
    requestAnimationFrame(() => this.resizeAll());
  }

  // Is plot i in the layout grid (not below it)?
  inGrid(i) {
    const { s } = this.app;
    return this.narrow || i < layoutById(s.layout).slots.length;
  }

  // The state lanes (events, E3), redrawn once per frame after the plots under them moved.
  lanesSoon() {
    if (this.lanesFrame) return;
    this.lanesFrame = requestAnimationFrame(() => { this.lanesFrame = 0; drawLanes(this); });
  }

  // A time plot gets room above its data for the event strip (E2); the host, under its data for the lanes (above its
  // time axis, whose tick labels move down by as much) and under its axis for the event chip.
  topped(M, p) {
    if (!this.app.ev || !isTimePlot(p)) return M;
    const out = { ...M, t: M.t + STRIP_SPACE };
    if (p.id === this.host) { const r = hostRoom(this.app); out.b = M.b + r.lanes + r.chip; }
    return out;
  }

  // The host's x axis: its tick labels (and title, which follows them) below the lanes.
  xRoom(p) {
    return { ticklabelstandoff: p.id === this.host ? hostRoom(this.app).lanes : 0 };
  }

  // Which plot hosts the lanes, and how much room it keeps; a plot that stops or starts hosting is laid out again.
  placeRoom(slots, narrow) {
    const app = this.app;
    const host = app.ev ? laneHost(app, slots, narrow) : null;
    const r = hostRoom(app), key = `${host}|${r.lanes}|${r.chip}`;
    const was = this.host;
    this.host = host;
    if (key === this.roomKey) return;
    this.roomKey = key;
    for (const id of new Set([was, host])) {
      const c = id ? this.cards.get(id) : null;
      if (!c?.drawn || !window.Plotly) continue;
      const b = (c.baseB ?? c.gd._fullLayout.margin.b) + (id === host ? r.lanes + r.chip : 0);
      this.guard = true;
      window.Plotly.relayout(c.gd, { 'margin.b': b, 'xaxis.ticklabelstandoff': id === host ? r.lanes : 0 });
      this.guard = false;
    }
  }

  // The layout fills the pane's height, less the header and the footer note (P9); extra plots go below it.
  // The plot hosting the lanes and the event chip is taller by their room: its grid row (the others share what is
  // left), or its own height below the grid (follow-up 5).
  fitHeight() {
    const { s } = this.app;
    const r = hostRoom(this.app), extra = r.lanes + r.chip;
    const hostCard = this.host ? this.cards.get(this.host) : null;
    for (const c of this.cards.values()) c.card.style.height = c.card.classList.contains('extra') && c === hostCard ? `${240 + extra}px` : '';
    if (!(this.app.run?.one_d || this.app.run?.two_d) || !s) { this.grid.style.height = ''; return; }
    const l = layoutById(s.layout);
    const inHost = hostCard && !hostCard.card.classList.contains('extra') ? s.plots.findIndex(p => p.id === this.host) : -1;
    if (this.narrow) {
      const n = s.plots.length;
      this.grid.style.gridTemplateRows = inHost >= 0 ? Array.from({ length: n }, (_, k) => `${300 + (k === inHost ? extra : 0)}px`).join(' ') : '';
      this.grid.style.height = '';
      return;
    }
    const body = this.grid.parentElement, cs = getComputedStyle(body), gap = parseFloat(cs.rowGap) || 14;
    const avail = body.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom) - this.head.offsetHeight - this.foot.offsetHeight - 2 * gap
      - (this.skipped.hidden ? 0 : this.skipped.offsetHeight + gap);
    const H = Math.max(320 + (inHost >= 0 ? extra : 0), Math.floor(avail));
    this.grid.style.height = `${H}px`;
    if (inHost < 0) { this.grid.style.gridTemplateRows = `repeat(${l.rows}, minmax(0, 1fr))`; return; }
    const [, row, , rs] = l.slots[inHost], last = row + rs - 1;
    const rowGap = parseFloat(getComputedStyle(this.grid).rowGap) || 0;
    const each = (H - (l.rows - 1) * rowGap - extra) / l.rows;
    this.grid.style.gridTemplateRows = Array.from({ length: l.rows }, (_, k) => `${Math.max(0, each + (k + 1 === last ? extra : 0)).toFixed(1)}px`).join(' ');
  }

  resizeAll() {
    this.fitHeight();
    if (!window.Plotly) return;
    for (const c of this.cards.values()) if (c.drawn) window.Plotly.Plots.resize(c.gd);
  }

  // ── 2D drawing ─────────────────────────────────────────────────────
  drawHeat(c, p, e) {
    const { s, data } = this.app;
    c.Z = data.arrays[e.z]; c.R = data.arrays[e.raw]; c.XS = data.arrays[e.xs]; c.YS = data.arrays[e.ys];
    c.nx = e.nx; c.ny = e.ny;
    const ex = edges(c.XS), ey = edges(c.YS);
    const xr = s.zoom[p.x] || [ex.lo, ex.hi], yr = s.yzoom[p.id] || [ey.lo, ey.hi];
    const cat = this.app.cat;
    const M = this.topped(MAP_MARGIN, p), sp = this.stackFirst(c, p.x, p.y, M, xr, yr);
    c.baseB = MAP_MARGIN.b;
    const axis = (name, unit, r, d, ticks) => ({ title: { text: titleOf(cat, d, name, unit), font: AXIS_FONT, standoff: 8 }, showgrid: false, zeroline: false,
      showline: false, ticks: '', tickfont: TICK_FONT, automargin: false, range: r, autorange: false, ...ticks });
    const layout = { margin: M, paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', font: AXIS_FONT, showlegend: false, hovermode: false,
      dragmode: 'zoom', xaxis: { ...axis(e.x_label, e.x_unit, xr, p.x, sp.x), ...this.xRoom(p) }, yaxis: axis(e.y_label, e.y_unit, yr, p.y, sp.y), shapes: sp.shapes };
    const trace = { type: 'scatter', x: [ex.lo, ex.hi], y: [ey.lo, ey.hi], mode: 'markers', marker: { opacity: 0 }, hoverinfo: 'skip' };
    this.guard = true;
    window.Plotly.react(c.gd, [trace], layout, { displayModeBar: false, doubleClick: false, responsive: true, scrollZoom: false, showTips: false });
    this.guard = false;
    c.drawn = true;
    paintMap(c, p);
    mapOverlay(this, c);
    const key = c.title.querySelector('.pc-range span');
    if (key) key.textContent = this.rangeLabel(c, p);
  }

  // A cut's lines from its plane: the row (or column) at the map cursor, and one per pin in its direction.
  cutLine(e, plane, j) {
    const nx = e.nx, ny = e.ny;
    if (!Number.isInteger(j)) return null;
    if (e.dir === 'x') return j < ny ? plane.subarray(j * nx, (j + 1) * nx) : null;
    if (j >= nx) return null;
    const out = new Float32Array(ny);
    for (let r = 0; r < ny; r++) out[r] = plane[r * nx + j];
    return out;
  }

  cutPins(e, p) {
    const { cat, s } = this.app, m = mapFor(cat, s.plots, p);
    if (!m) return [];
    const other = dimOf(cat, e.other), dir = e.dir === 'x' ? 'h' : 'v';
    return (m.pins || []).filter(q => q[dir] && Number.isFinite(q[e.other])).map(q => ({ c: q.c, j: nearestIndex(other.values, q[e.other]) }));
  }

  // Redraw the cuts and the maps' layers after the map cursor or the pins moved (no request: slices of planes).
  cursorMoved() {
    for (const c of this.cards.values()) {
      if (!c.drawn || !c.entry) continue;
      if (c.kind === 'heat') mapOverlay(this, c);
      else if (c.entry.type === 'cut') this.drawOne(c);
      else this.overlay(c);                               // an independent plot: the map cursor's guide line
    }
  }

  // 2D linked hover: where a guide line goes on this line plot, or null. Another line plot hovered with the same x
  // (the linked-zoom key) puts one at its x value; the map cursor puts one on an independent plot whose x is a map
  // axis. A guide marks a value only: it moves no cursor (hovering a plot never moves the map's).
  guideAt(p) {
    const { cat, s, mc } = this.app, h = this.hov;
    if (h && h.id !== p.id && h.key === xKey(p)) return h.v;
    const onMap = mapsOf(cat, s.plots).some(m => p.x === m.x || p.x === m.y);
    if (!p.cut && onMap && mc.on && Number.isInteger(mc.pos[p.x])) return dimOf(cat, p.x)?.values[mc.pos[p.x]] ?? null;
    return null;
  }

  // The hovered line plot changed: redraw the layers of the others with the same x.
  hovered(c, k) {
    const p = this.app.s.plots[c.i];
    const was = this.hov;
    this.hov = k === null || !p ? null : { id: p.id, key: xKey(p), v: c.X[k] };
    const keys = new Set([was?.key, this.hov?.key].filter(Boolean));
    for (const o of this.cards.values()) {
      const q = this.app.s.plots[o.i];
      if (o !== c && o.kind !== 'heat' && q && keys.has(xKey(q))) this.overlay(o);
    }
  }

  drawOne(c) {
    const { s, data } = this.app;
    const p = s.plots[c.i], e = data?.byId.get(p.id);
    if (!e || !e.ok) return;
    this.drawLine(c, p, e);
  }

  // ── drawing ────────────────────────────────────────────────────────
  draw() {
    const { s, data, cat } = this.app;
    if (!data || !window.Plotly) return;
    s.plots.forEach((p, i) => {
      const c = this.cards.get(p.id), e = data.byId.get(p.id);
      if (!c) return;
      if (!e || !e.ok) { window.Plotly.purge(c.gd); c.drawn = false; c.entry = null; c.bg.hidden = c.frame.hidden = true; c.layer.innerHTML = `<div class="pc-why">${esc(e?.why || 'Waiting for data…')}</div>`; return; }
      c.entry = e;
      if (e.type === 'heat') { this.drawHeat(c, p, e); return; }
      c.canvas.hidden = c.cbar.hidden = true;
      this.drawLine(c, p, e);
    });
  }

  drawLine(c, p, e) {
    if (e.type === 'multi') { this.drawMulti(c, p, e); return; }
    const { s, data, cat, mc } = this.app;
    c.rows = null;
    {
      let X = data.arrays[e.x], Y, R, pins = [];
      if (e.type === 'cut') {
        const P = data.arrays[e.z], PR = data.arrays[e.raw];
        const j = mc.on ? mc.pos[e.other] : null;
        Y = this.cutLine(e, P, j) || new Float32Array(X.length).fill(NaN);
        R = this.cutLine(e, PR, j) || new Float32Array(X.length).fill(NaN);
        pins = this.cutPins(e, p).map(q => ({ c: q.c, y: this.cutLine(e, P, q.j) }));
      } else { Y = data.arrays[e.y]; R = data.arrays[e.raw]; }
      c.X = X; c.Y = Y; c.pinYs = pins;
      const col = colorOf(cat, p);
      const mode = drawMode(cat, p, X.length);
      const type = X.length > GL_ABOVE ? 'scattergl' : 'scatter';
      const traces = [];
      // Auto against a readout: points with a faint line in measurement order, except a derivative, where that line
      // is spaghetti across a noisy x: points only (P10).
      const faint = p.draw === 'auto' && mode === 'points' && !e.deriv;
      // Along a stacked axis: a break between blocks, and the line itself one trace per block, coloured along the
      // readout's ramp by the outer value (light to dark), as the live plotter draws it.
      const st = isStacked(cat, p.x) ? dimOf(cat, partsOf(cat, p.x)[1]).n : 0;
      const GX = st ? withGaps(X, st) : X;
      const tr = (y, color, width, size, extra = {}) => {
        const m = mode === 'lines' ? 'lines' : mode === 'points' ? 'markers' : 'lines+markers';
        return { type, x: GX, y: st ? withGaps(y, st) : y, mode: m, line: { color, width }, marker: { color, size }, connectgaps: false, hoverinfo: 'skip', ...extra };
      };
      if (s.raw && e.has_steps && !e.unit_changed) {
        if (faint) traces.push({ type, x: X, y: R, mode: 'lines', line: { color: RAW, width: 1.5 }, opacity: 0.3, connectgaps: false, hoverinfo: 'skip' });
        traces.push(tr(R, RAW, 1.5, 4));
      }
      for (const q of pins) traces.push(tr(q.y, q.c, 2, 4));
      if (faint) traces.push({ type, x: X, y: Y, mode: 'lines', line: { color: col, width: 1.5 }, opacity: 0.3, connectgaps: false, hoverinfo: 'skip' });
      if (st) {
        const nOut = Math.ceil(X.length / st), stops = lineStops(cat, { ...p, cmap: 'auto', rev: false });
        c.blockColours = [];
        for (let b = 0; b < nOut; b++) {
          const colour = stopAt(stops, nOut > 1 ? b / (nOut - 1) : 0.5);
          c.blockColours.push(colour);
          traces.push({ ...tr(Y, colour, 2, 5), x: X.subarray(b * st, (b + 1) * st), y: Y.subarray(b * st, (b + 1) * st) });
        }
        this.legend(c, stops, partsOf(cat, p.x)[0], nOut > 1 ? '' : null);
      } else traces.push(tr(Y, col, 2, 5));
      const xk = xKey(p);
      const sweepAxis = !p.index && isAxis(cat, p.x) && p.x !== 'time';
      let xr = s.zoom[xk] || null;
      if (!xr && sweepAxis) xr = finiteRange(X);
      if (!xr && p.index) xr = [0, Math.max(1, X.length - 1)];
      const yr = s.yzoom[p.id] || (e.type === 'cut' ? (s.raw && e.has_steps && !e.unit_changed ? e.y_range_raw : e.y_range) : e.y_range) || null;
      const M = this.topped({ l: 64, r: 12, t: 8, b: 42 }, p), sp = this.stackFirst(c, p.x, null, M, xr, null);
      c.baseB = 42;
      const layout = {
        margin: M, paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', font: AXIS_FONT,
        showlegend: false, hovermode: false, dragmode: 'zoom',
        xaxis: { title: { text: titleOf(cat, p.x, e.x_label, e.x_unit), font: AXIS_FONT, standoff: 8 }, gridcolor: GRID, zeroline: false, showline: false,
          ticks: '', tickfont: TICK_FONT, automargin: false, ...(xr ? { range: xr, autorange: false } : { autorange: true }), ...sp.x, ...this.xRoom(p) },
        yaxis: { title: { text: axisTitle(e.y_label, e.y_unit), font: AXIS_FONT, standoff: 8 }, gridcolor: GRID, zeroline: false, showline: false,
          ticks: '', tickfont: TICK_FONT, automargin: false, ...(yr ? { range: yr, autorange: false } : { autorange: true }) },
        shapes: sp.shapes,
      };
      this.guard = true;
      window.Plotly.react(c.gd, traces, layout, { displayModeBar: false, doubleClick: false, responsive: true, scrollZoom: false, showTips: false });
      this.guard = false;
      c.drawn = true;
      this.overlay(c);
    }
  }

  // A multi-line plot (§ Multi-line, as the live plotter's): one line per value of `per`, coloured by where the value
  // sits in all of per; more than MAX_LINES lines: every k-th (by its place along per) and the last. Waterfall lifts
  // each line by its place along per times the spacing (its own, else half a typical line's height between drawn
  // neighbours); the y axis then has no tick labels and its title says the spacing.
  drawMulti(c, p, e) {
    const { s, data, cat } = this.app;
    c.stack = null;                                       // never stacked (restack() leaves it alone)
    const X = data.arrays[e.x], P = data.arrays[e.z], YS = data.arrays[e.ys], nx = e.nx, ny = e.ny;
    const stride = Math.max(1, Math.ceil(ny / MAX_LINES)), rows = lineRows(ny);
    const stops = lineStops(cat, p);
    let lo = Infinity, hi = -Infinity;
    for (const v of YS) if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    const step = p.waterfall ? (p.spacing > 0 ? p.spacing : autoSpacing(P, rows, nx, stride)) : 0;
    c.rows = rows.map(r => ({ r, c: stopAt(stops, hi > lo ? (YS[r] - lo) / (hi - lo) : 0.5), y: P.subarray(r * nx, (r + 1) * nx), off: r * step }));
    c.X = X; c.Y = null; c.pinYs = []; c.step = step;
    const type = X.length * c.rows.length > GL_ABOVE ? 'scattergl' : 'scatter';
    const traces = c.rows.map(q => ({ type, x: X, y: step ? q.y.map(v => v + q.off) : q.y, mode: 'lines', line: { color: q.c, width: 1.5 }, connectgaps: false, hoverinfo: 'skip' }));
    let yr = s.yzoom[p.id] || null;
    if (!yr && step) {                                                  // the lifted lines' own range
      let a = Infinity, b = -Infinity;
      for (const q of c.rows) for (const v of q.y) if (Number.isFinite(v)) { a = Math.min(a, v + q.off); b = Math.max(b, v + q.off); }
      if (a < b) yr = [a - (b - a) * 0.04, b + (b - a) * 0.04];
    }
    if (!yr && !step) yr = e.y_range;
    const xr = s.zoom[xKey(p)] || finiteRange(X);
    const per = dimOf(cat, p.per);
    const title = step ? `${axisTitle(e.y_label, e.y_unit)} · +${esc(fmtNum(step, 3))}${e.y_unit ? ` ${esc(e.y_unit)}` : ''} per ${esc(per?.name || p.per)} step` : axisTitle(e.y_label, e.y_unit);
    c.baseB = 42;
    const layout = {
      margin: this.topped({ l: 64, r: 12, t: 8, b: 42 }, p), paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', font: AXIS_FONT,
      showlegend: false, hovermode: false, dragmode: 'zoom',
      xaxis: { title: { text: axisTitle(e.x_label, e.x_unit), font: AXIS_FONT, standoff: 8 }, gridcolor: GRID, zeroline: false, showline: false,
        ticks: '', tickfont: TICK_FONT, automargin: false, ...(xr ? { range: xr, autorange: false } : { autorange: true }), ...this.xRoom(p) },
      yaxis: { title: { text: title, font: AXIS_FONT, standoff: 8 }, gridcolor: GRID, zeroline: false, showline: false, showticklabels: !step,
        ticks: '', tickfont: TICK_FONT, automargin: false, ...(yr ? { range: yr, autorange: false } : { autorange: true }) },
    };
    this.legend(c, stops, p.per, stride > 1 ? `every ${ordinal(stride)} ${per?.name || p.per}` : '', [lo, hi]);
    this.guard = true;
    window.Plotly.react(c.gd, traces, layout, { displayModeBar: false, doubleClick: false, responsive: true, scrollZoom: false, showTips: false });
    this.guard = false;
    c.drawn = true;
    this.overlay(c);
  }

  // The title's legend for lines coloured along a map: `Vgt −1 ▬▬ 1 V`, and which lines are drawn.
  legend(c, stops, d, note, range = null) {
    const el = c.title.querySelector('.pc-legend');
    if (!el) return;
    const q = dimOf(this.app.cat, d);
    const lo = range ? range[0] : q?.values[0], hi = range ? range[1] : q?.values[q.n - 1];
    if (note === null) { el.innerHTML = ''; return; }
    el.innerHTML = `<span>${esc(q?.name || d)} ${esc(fmtNum(lo, 3))}</span><i class="pc-ramp" style="background:${gradient(stops)}"></i><span>${esc(fmtNum(hi, 3))}${q?.unit ? ` ${esc(q.unit)}` : ''}</span>${note ? `<span class="muted">· ${esc(note)}</span>` : ''}`;
  }

  // The line of a multi-line plot nearest the pointer at point k (on screen, lifted as drawn).
  nearestRow(c, k, my) {
    if (!c.rows || k === null) return null;
    const ya = c.gd._fullLayout.yaxis, ly = my - ya._offset;
    let best = null, bd = Infinity;
    for (const q of c.rows) {
      const v = q.y[k];
      if (!Number.isFinite(v)) continue;
      const d = Math.abs(ya.l2p(v + q.off) - ly);
      if (d < bd) { bd = d; best = q.r; }
    }
    return best;
  }

  // ── the HTML layer ─────────────────────────────────────────────────
  overlays() { for (const c of this.cards.values()) this.overlay(c); }

  overlay(c) {
    const { s, data, cat } = this.app;
    const e = c.entry;
    if (!e || !c.drawn) return;
    if (c.kind === 'heat') { mapOverlay(this, c); this.evOverlay(c); return; }
    const fl = c.gd._fullLayout;
    if (!fl || !fl.xaxis || !fl.yaxis) return;
    const xa = fl.xaxis, ya = fl.yaxis;
    const L = xa._offset, T = ya._offset, W = xa._length, H = ya._length;
    // The frame and its fill wrap the data area only; titles, labels and ticks sit outside (P7).
    const box = `left:${L}px;top:${T}px;width:${W}px;height:${H}px`;
    c.bg.style.cssText = box; c.frame.style.cssText = box;
    c.bg.hidden = c.frame.hidden = false;
    const px = v => xa.l2p(v), py = v => ya.l2p(v);
    const p = s.plots[c.i];
    const col = colorOf(cat, p);
    let html = '';
    // Hatching: the part of the sweep axis not measured yet.
    const status = data.status;
    if (!this.app.run.two_d && status === null && data.total && !p.index && isAxis(cat, p.x) && data.written < c.X.length) {
      const from = data.written > 0 ? px(c.X[data.written - 1]) : px(c.X[0]);
      const to = px(c.X[c.X.length - 1]);
      const a = Math.max(0, Math.min(from, to)), b = Math.min(W, Math.max(from, to));
      if (b > a) html += `<div class="hatch" style="left:${a}px;width:${b - a}px"></div>`;
    }
    // The hovered point: the 1D cursor; on a cut, the pointer over it, else the map cursor; on an independent plot,
    // the pointer over it.
    const cut = e.type === 'cut';
    const k = !this.app.run.two_d ? s.cur : cut ? (c.hk ?? (this.app.mc.on ? this.app.mc.pos[p.x] : null)) : (c.hk ?? evPoint(this.app, c, p));   // a saved event: its point
    const xText = xv => (isStacked(cat, p.x) && Number.isInteger(xv) ? stackText(cat, p.x, xv) : `${e.x_label} ${fmtNum(xv)}${e.x_unit ? ` ${e.x_unit}` : ''}`);
    const row = c.rows && c.hrow !== null && c.hrow !== undefined ? c.rows.find(q => q.r === c.hrow) : null;
    if (c.rows && s.hover && row && k !== null && k !== undefined && k >= 0 && k < c.X.length) {
      // a multi-line plot: the hovered line's point, its value of per and the measured value (not the lift)
      const xv = c.X[k], v = row.y[k], x = px(xv), y = py(v + row.off);
      if (x >= 0 && x <= W) html += `<div class="cur-line" style="left:${x}px"></div>`;
      if (Number.isFinite(v) && x >= -4 && x <= W + 4 && y >= -4 && y <= H + 4) html += `<div class="cur-dot" style="left:${x}px;top:${y}px;background:${row.c}"></div>`;
      html += `<div class="chip-x mono" style="left:${Math.max(0, Math.min(W, x))}px">${esc(xText(xv))}</div>`;
      const per = this.app.cat.byId.get(p.per);
      html += `<div class="chip-v mono"><span class="chip-part"><i style="background:${row.c}"></i>${esc(per.name)} ${esc(fmtNum(per.values[row.r]))}${per.unit ? ` ${esc(per.unit)}` : ''}</span><span class="chip-part">${Number.isFinite(v) ? `${esc(fmtNum(v))}${e.y_unit ? ` ${esc(e.y_unit)}` : ''}` : '—'}</span></div>`;
    } else if (c.rows) {
      const g = s.hover ? this.guideAt(p) : null;
      const x = Number.isFinite(g) ? px(g) : NaN;
      if (x >= 0 && x <= W) html += `<div class="cur-guide" style="left:${x}px"></div>`;
    } else if (s.hover && k !== null && k !== undefined && k >= 0 && k < c.X.length) {
      const xv = c.X[k];
      // A cut's lines: the live one (empty while the map cursor is off the map) and one per pin.
      const own = c.blockColours && isStacked(cat, p.x) ? c.blockColours[Math.floor(k / dimOf(cat, partsOf(cat, p.x)[1]).n)] || col : col;
      const lines = [{ y: c.Y, c: own }, ...(cut ? (c.pinYs || []).filter(q => q.y) : [])].filter((q, n) => n > 0 || !cut || Number.isFinite(q.y[k]));
      if (Number.isFinite(xv)) {
        const x = px(xv);
        if (e.sweep_x && x >= 0 && x <= W) html += `<div class="cur-line" style="left:${x}px"></div>`;
        for (const q of lines) {
          if (!Number.isFinite(q.y[k])) continue;
          const y = py(q.y[k]);
          if (x >= -4 && x <= W + 4 && y >= -4 && y <= H + 4) html += `<div class="cur-dot" style="left:${x}px;top:${y}px;background:${q.c}"></div>`;
        }
        html += `<div class="chip-x mono" style="left:${Math.max(0, Math.min(W, x))}px">${esc(xText(xv))}</div>`;
      }
      const val = v => (Number.isFinite(v) ? `${fmtNum(v)}${e.y_unit ? ` ${esc(e.y_unit)}` : ''}` : '—');
      if (lines.length) html += `<div class="chip-v mono">${lines.map(q => `<span class="chip-part"><i style="background:${q.c}"></i>${val(q.y[k])}</span>`).join('')}</div>`;
    } else if (this.app.run.two_d && s.hover) {
      const g = this.guideAt(p);
      const x = Number.isFinite(g) ? px(g) : NaN;
      if (x >= 0 && x <= W) html += `<div class="cur-guide" style="left:${x}px"></div>`;
    }
    if (e.chip.length) html += `<div class="chip-steps mono">${esc(e.chip.join(' → '))}</div>`;
    c.layer.innerHTML = `<div class="pc-clip" style="left:${L}px;top:${T}px;width:${W}px;height:${H}px">${html}</div>`;
    placeStepsChip(c.layer.firstChild, e.chip.length);
    this.evOverlay(c);
  }

  // The event strip and line on a time plot; the lanes follow the plot they hang from.
  evOverlay(c) {
    const p = this.app.s.plots[c.i];
    drawStrip(this, c, p);
    if (this.app.ev && isTimePlot(p)) this.lanesSoon();
  }

  // ── pointer, zoom ──────────────────────────────────────────────────
  wireCard(c) {
    const app = this.app;
    let frame = 0;
    // A click anywhere on the card (title, axes, data) selects the plot; a drag (zoom) doesn't. Plotly covers the
    // page while a drag may start, so the release lands on its cover, not here: it is caught on the window.
    c.card.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest?.('.ev-strip')) return;     // a click on the event strip picks an event
      const x0 = e.clientX, y0 = e.clientY;
      window.addEventListener('pointerup', u => {
        if (Math.hypot(u.clientX - x0, u.clientY - y0) < 4) app.select(c.i);
      }, { once: true, capture: true });
    }, true);
    c.area.addEventListener('pointermove', e => {
      if (!app.s.hover || !c.drawn || e.buttons || c.kind === 'heat') return;
      const r = c.area.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const k = this.nearest(c, mx, my);
        // 2D: the plot's own hover point (a cut's too: hovering a cut doesn't move the map cursor); a multi-line
        // plot's, on the line nearest the pointer. Measurements follow the last line (or block) hovered.
        if (app.run.two_d) {
          const row = c.rows ? this.nearestRow(c, k, my) : null;
          if (k !== c.hk || row !== c.hrow) {
            c.hk = k; c.hrow = row;
            this.overlay(c); this.hovered(c, k);
            if (k !== null) app.hoverLine(c.i, row, k);
          }
          return;
        }
        if (k !== null && k !== app.s.cur) app.setCursor(k);
      });
    });
    c.area.addEventListener('pointerleave', () => {
      if (!app.run.two_d || c.kind === 'heat' || c.hk === null) return;
      cancelAnimationFrame(frame);
      c.hk = evPoint(app, c, app.s.plots[c.i]); c.hrow = null;      // with an event chosen, the chips go back to it
      this.overlay(c);
      this.hovered(c, null);
    });
    c.area.addEventListener('dblclick', () => app.resetZoom(c.i));
    const hook = () => {
      if (c.hooked || !c.gd.on) return;
      c.hooked = true;
      c.gd.on('plotly_relayout', ev => {
        if (this.guard) return;
        const p = app.s.plots[c.i];
        const xr = ev['xaxis.range[0]'] !== undefined ? [ev['xaxis.range[0]'], ev['xaxis.range[1]']] : ev['xaxis.range'];
        const yr = ev['yaxis.range[0]'] !== undefined ? [ev['yaxis.range[0]'], ev['yaxis.range[1]']] : ev['yaxis.range'];
        if (xr) app.zoomTo(xKey(p), xr);
        if (yr) app.s.yzoom[p.id] = yr;
        if (c.kind === 'heat') paintMap(c, p);
        this.overlay(c);
      });
      c.gd.on('plotly_afterplot', () => { if (c.kind === 'heat') paintMap(c, app.s.plots[c.i]); this.overlay(c); this.restack(c); });
    };
    c.hook = hook;
    const obs = new MutationObserver(() => { if (c.gd.on) { hook(); obs.disconnect(); } });
    obs.observe(c.gd, { childList: true });
  }

  // Stacked axes (polish-01 follow-up): which block starts get a label depends on the axis's length on screen and its
  // range. The first draw estimates the length from the card; after each draw (a zoom, a resize) restack() checks it
  // with Plotly's own and relays out the ticks and separators if the spacing changed.
  stackFirst(c, xd, yd, M, xr, yr) {
    const w = c.area.clientWidth - M.l - M.r, h = c.area.clientHeight - M.t - M.b;
    c.stack = { xd, yd };
    const sp = stackParts(this.app.cat, xd, yd, w, xr, h, yr);
    c.stack.key = sp.key;
    return sp;
  }

  restack(c) {
    const fl = c.gd._fullLayout;
    if (!c.stack || !fl?.xaxis || (!isStacked(this.app.cat, c.stack.xd) && !isStacked(this.app.cat, c.stack.yd))) return;
    const sp = stackParts(this.app.cat, c.stack.xd, c.stack.yd, fl.xaxis._length, fl.xaxis.range, fl.yaxis._length, fl.yaxis.range);
    if (sp.key === c.stack.key) return;
    c.stack.key = sp.key;
    const upd = { shapes: sp.shapes };
    for (const [ax, t] of [['xaxis', sp.x], ['yaxis', sp.y]]) for (const [k, v] of Object.entries(t)) upd[`${ax}.${k}`] = v;
    window.Plotly.relayout(c.gd, upd);
  }

  // Apply an x range to every plot with this x key (linked zoom), except the one it came from.
  applyZoom(key, range) {
    if (!window.Plotly) return;
    this.guard = true;
    for (const c of this.cards.values()) {
      const p = this.app.s.plots[c.i];
      if (!p || !c.drawn || xKey(p) !== key) continue;
      const cur = c.gd._fullLayout?.xaxis?.range;
      if (cur && range && Math.abs(cur[0] - range[0]) < 1e-12 && Math.abs(cur[1] - range[1]) < 1e-12) continue;
      window.Plotly.relayout(c.gd, range ? { 'xaxis.range': range, 'xaxis.autorange': false } : { 'xaxis.autorange': true });
    }
    this.guard = false;
  }

  // The measurement point nearest the pointer: by x when x is the sweep axis (or time, or the index), by x and y
  // (on screen) otherwise.
  nearest(c, mx, my) {
    const fl = c.gd._fullLayout, xa = fl.xaxis, ya = fl.yaxis;
    const lx = mx - xa._offset, ly = my - ya._offset;
    if (lx < 0 || lx > xa._length || ly < 0 || ly > ya._length) return null;
    const X = c.X, Y = c.Y || c.rows?.[0]?.y, cut = c.entry.type === 'cut' || !!c.rows;
    let best = null, bd = Infinity;
    if (c.entry.sweep_x) {
      const xv = xa.p2l(lx);
      for (let i = 0; i < X.length; i++) {                 // a cut by x alone: its live line is empty off the map
        if ((!cut && !Number.isFinite(Y[i])) || !Number.isFinite(X[i])) continue;
        const d = Math.abs(X[i] - xv);
        if (d < bd) { bd = d; best = i; }
      }
    } else {
      for (let i = 0; i < X.length; i++) {
        if (!Number.isFinite(Y[i]) || !Number.isFinite(X[i])) continue;
        const dx = xa.l2p(X[i]) - lx, dy = ya.l2p(Y[i]) - ly, d = dx * dx + dy * dy;
        if (d < bd) { bd = d; best = i; }
      }
    }
    return best;
  }

  // ── export ─────────────────────────────────────────────────────────
  async export(kind) {
    const app = this.app;
    const name = `${app.run.id}-plots`;
    if (kind === 'csv') {
      download(new Blob([app.csv()], { type: 'text/csv' }), `${name}.csv`);
      if (app.ev) setTimeout(() => download(new Blob([eventsCsv(app.ev.list)], { type: 'text/csv' }), `${app.run.id}-events.csv`), 300);
      return;
    }
    const cards = [...this.cards.values()].filter(c => c.drawn).sort((a, b) => a.i - b.i);
    if (!cards.length) return;
    const box = this.grid.parentElement.getBoundingClientRect();
    const items = await Promise.all(cards.map(async c => {
      const r = c.card.getBoundingClientRect(), a = c.area.getBoundingClientRect();
      const url = await window.Plotly.toImage(c.gd, { format: kind === 'svg' ? 'svg' : 'png', width: Math.round(a.width), height: Math.round(a.height), scale: kind === 'svg' ? 1 : 2 });
      const xa = c.gd._fullLayout.xaxis, ya = c.gd._fullLayout.yaxis;
      // A map card: its canvas image goes under Plotly's (transparent) plot area, and the colour bar beside it.
      const heat = c.kind === 'heat' && !c.canvas.hidden ? { map: c.canvas.toDataURL('image/png'), bar: barExport(c, a) } : null;
      return { url, title: `Plot ${c.i + 1}`, x: r.left - box.left, y: r.top - box.top, ax: a.left - box.left, ay: a.top - box.top, w: a.width, h: a.height, right: r.right - box.left, bottom: a.bottom - box.top,
        fx: xa._offset, fy: ya._offset, fw: xa._length, fh: ya._length, heat };
    }));
    const lanesBox = !this.lanes.hidden && app.ev ? this.lanes.getBoundingClientRect() : null;
    const W = Math.ceil(Math.max(...items.map(i => i.right)) + 16), H = Math.ceil(Math.max(...items.map(i => i.bottom), lanesBox ? lanesBox.bottom - box.top : 0) + 16);
    const ox = 16 - Math.min(...items.map(i => i.x)), oy = 16 - Math.min(...items.map(i => i.y));
    const evSvg = exportSvg(this, box, ox, oy);                          // the event strips and lanes, as drawn (E7)
    if (kind === 'svg') {
      // The frame is the hairline one: exports never draw the selection outline (P8).
      const body = items.map(i => `<text x="${i.x + ox + 64}" y="${i.y + oy + 14}" font-family="Geist, sans-serif" font-size="14" font-weight="600" fill="#181817">${i.title}</text>` +
        `<rect x="${i.ax + ox + i.fx}" y="${i.ay + oy + i.fy}" width="${i.fw}" height="${i.fh}" rx="8" fill="#FBFBFA"/>` +
        (i.heat ? `<image x="${i.ax + ox + i.fx}" y="${i.ay + oy + i.fy}" width="${i.fw}" height="${i.fh}" preserveAspectRatio="none" style="image-rendering:pixelated" href="${i.heat.map}"/>` + barSvg(i.heat.bar, i.ax + ox, i.ay + oy) : '') +
        `<image x="${i.ax + ox}" y="${i.ay + oy}" width="${i.w}" height="${i.h}" href="${i.url}"/>` +
        `<rect x="${i.ax + ox + i.fx + 0.5}" y="${i.ay + oy + i.fy + 0.5}" width="${i.fw - 1}" height="${i.fh - 1}" rx="7.5" fill="none" stroke="rgba(24,24,23,.10)"/>`).join('');
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><rect width="100%" height="100%" fill="#F7F7F5"/>${body}${evSvg}</svg>`;
      download(new Blob([svg], { type: 'image/svg+xml' }), `${name}.svg`);
      return;
    }
    const k = 2, cv = document.createElement('canvas');
    cv.width = W * k; cv.height = H * k;
    const g = cv.getContext('2d');
    g.scale(k, k);
    g.fillStyle = '#F7F7F5'; g.fillRect(0, 0, W, H);
    for (const i of items) {
      const img = await loadImage(i.url);
      const fx = i.ax + ox + i.fx, fy = i.ay + oy + i.fy;
      g.fillStyle = '#181817'; g.font = '600 14px Geist, sans-serif'; g.fillText(i.title, i.x + ox + 64, i.y + oy + 14);
      g.beginPath(); g.roundRect(fx, fy, i.fw, i.fh, 8); g.fillStyle = '#FBFBFA'; g.fill();
      if (i.heat) {
        g.save(); g.beginPath(); g.roundRect(fx, fy, i.fw, i.fh, 8); g.clip(); g.imageSmoothingEnabled = false;
        g.drawImage(await loadImage(i.heat.map), fx, fy, i.fw, i.fh); g.restore();
        const b = i.heat.bar, bx = i.ax + ox + b.x, by = i.ay + oy + b.y;
        g.save(); g.beginPath(); g.roundRect(bx, by, 12, b.h, 3); g.clip(); g.drawImage(await loadImage(b.url), bx, by, 12, b.h); g.restore();
        g.fillStyle = '#6B6B66'; g.font = '11px "Geist Mono", monospace'; g.textBaseline = 'middle';
        for (const t of b.ticks) g.fillText(t.text, bx + 18, by + t.y);
        g.textBaseline = 'alphabetic';
      }
      g.drawImage(img, i.ax + ox, i.ay + oy, i.w, i.h);
      g.beginPath(); g.roundRect(fx + 0.5, fy + 0.5, i.fw - 1, i.fh - 1, 7.5); g.strokeStyle = 'rgba(24,24,23,.10)'; g.lineWidth = 1; g.stroke();
    }
    if (evSvg) {
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${evSvg}</svg>`;
      g.drawImage(await loadImage(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`), 0, 0, W, H);
    }
    cv.toBlob(b => download(b, `${name}.png`), 'image/png');
  }
}

// The colour bar of a map card, for export: its canvas and labels, placed relative to the card's area.
function barExport(c, a) {
  const col = c.cbar.querySelector('.cb-col canvas'), cb = col.getBoundingClientRect();
  const ticks = [...c.cbar.querySelectorAll('.cb-ticks span')].map(t => { const r = t.getBoundingClientRect(); return { text: t.textContent, y: r.top + r.height / 2 - cb.top }; });
  return { url: col.toDataURL('image/png'), x: cb.left - a.left, y: cb.top - a.top, h: cb.height, ticks };
}

function barSvg(b, x0, y0) {
  const x = x0 + b.x, y = y0 + b.y;
  return `<image x="${x}" y="${y}" width="12" height="${b.h}" preserveAspectRatio="none" href="${b.url}"/>` +
    `<rect x="${x + 0.5}" y="${y + 0.5}" width="11" height="${b.h - 1}" rx="2.5" fill="none" stroke="rgba(24,24,23,.10)"/>` +
    b.ticks.map(t => `<text x="${x + 18}" y="${y + t.y}" dominant-baseline="middle" font-family="Geist Mono, monospace" font-size="11" fill="#6B6B66">${esc(t.text)}</text>`).join('');
}

const isStacked = (cat, d) => !!cat.byId.get(d)?.stack;


// A stacked axis's ticks: at the start of the blocks, naming the outer value (at most about 8 named).
// A stacked axis's labels (polish-01 follow-up): the outer value at a block start, without its unit (the title has
// it: `Vsd (mV) ▸ Vgt`), never rotated; every k-th block start, k chosen so the labels don't overlap at `px` pixels
// for the blocks in `range` (all of them when there's no range).
function stackEvery(cat, d, which, px, range) {
  const [a, b] = cat.byId.get(d).parts.map(k => dimOf(cat, k));
  const slot = which === 'x' ? Math.max(...a.values.map(v => fmtNum(v, 3).length)) * 6.8 + 16 : 22;
  const blocks = range ? Math.abs(range[1] - range[0]) / b.n : a.n;
  return Math.max(1, Math.ceil(blocks * slot / Math.max(px, 1)));
}

function stackTicks(cat, d, every) {
  const [a, b] = cat.byId.get(d).parts.map(k => dimOf(cat, k)), vals = [], text = [];
  for (let o = 0; o < a.n; o += every) { vals.push(o * b.n); text.push(fmtNum(a.values[o], 3)); }
  return { tickmode: 'array', tickvals: vals, ticktext: text, tickangle: 0 };
}

// The blocks of a stacked axis (`which`: the axis it is on), polish-01 P8: a faint full-length line only at the
// labelled block starts, and a 6 px tick on the axis edge at every other block boundary.
function blockLines(cat, d, which, every) {
  const [a, b] = cat.byId.get(d).parts.map(k => dimOf(cat, k)), out = [];
  for (let o = 1; o < a.n; o++) {
    const v = o * b.n - 0.5, full = o % every === 0;
    const line = { color: full ? 'rgba(24,24,23,.09)' : 'rgba(24,24,23,.18)', width: 1 };
    const across = full ? { y0: 0, y1: 1 } : { ysizemode: 'pixel', yanchor: 0, y0: 0, y1: 6 };
    out.push(which === 'x' ? { type: 'line', xref: 'x', yref: 'paper', x0: v, x1: v, ...across, line, layer: 'above' }
      : { type: 'line', xref: 'paper', yref: 'y', y0: v, y1: v, ...(full ? { x0: 0, x1: 1 } : { xsizemode: 'pixel', xanchor: 0, x0: 0, x1: 6 }), line, layer: 'above' });
  }
  return out;
}

// Ticks and separators of a plot's stacked axes (y only on a heatmap; null otherwise).
function stackParts(cat, xd, yd, w, xr, h, yr) {
  const ex = isStacked(cat, xd) ? stackEvery(cat, xd, 'x', w, xr) : 0, ey = yd && isStacked(cat, yd) ? stackEvery(cat, yd, 'y', h, yr) : 0;
  return { x: ex ? stackTicks(cat, xd, ex) : {}, y: ey ? stackTicks(cat, yd, ey) : {}, key: `${ex}|${ey}`,
    shapes: [...(ex ? blockLines(cat, xd, 'x', ex) : []), ...(ey ? blockLines(cat, yd, 'y', ey) : [])] };
}

// An axis title: `Vgt (V)`; a stacked axis's carries its outer part's unit, `Vsd (mV) ▸ Vgt`.
function titleOf(cat, d, name, unit) {
  if (!isStacked(cat, d)) return axisTitle(name, unit);
  const [a, b] = cat.byId.get(d).parts.map(k => dimOf(cat, k));
  return esc(`${a.name}${a.unit ? ` (${a.unit})` : ''} ▸ ${b.name}`);
}

// A line with a gap (NaN) after every block of n points.
function withGaps(a, n) {
  if (!a) return a;
  const blocks = Math.ceil(a.length / n), out = new Float64Array(a.length + blocks - 1).fill(NaN);
  for (let b = 0; b < blocks; b++) out.set(a.subarray(b * n, (b + 1) * n), b * (n + 1));
  return out;
}

// A waterfall's automatic spacing: drawn neighbours half a typical line's height apart (the median peak-to-peak).
function autoSpacing(P, rows, nx, stride) {
  const spans = [];
  for (const r of rows) {
    let lo = Infinity, hi = -Infinity;
    for (let i = r * nx; i < (r + 1) * nx; i++) { const v = P[i]; if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
    if (hi > lo) spans.push(hi - lo);
  }
  if (!spans.length) return 1;
  spans.sort((u, v) => u - v);
  return 0.5 * spans[Math.floor(spans.length / 2)] / stride;
}

const ordinal = n => `${n}${n % 100 >= 11 && n % 100 <= 13 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th'}`;

function finiteRange(a) {
  let lo = Infinity, hi = -Infinity;
  for (const v of a) if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
  return lo < hi ? [lo, hi] : null;
}

const axisTitle = (name, unit) => esc(unit ? `${name} (${unit})` : name);

function download(blob, name) {
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

function loadImage(src) {
  return new Promise((ok, fail) => { const i = new Image(); i.onload = () => ok(i); i.onerror = fail; i.src = src; });
}
