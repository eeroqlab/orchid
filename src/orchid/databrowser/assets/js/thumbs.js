// Thumbnails: drawing them (maps on a canvas through one colour table, lines as SVG paths) and asking the
// server for the ones on screen.

import { postJSON } from './api.js';
import { CMAPS, UNWRITTEN } from './plot/model.js';

// The light -> orange -> dark scale for 0..99 (magnitude), the blue -> grey -> orange one for signed maps
// (colour.md, "Maps and thumbnails"), and the colour of unwritten cells (-1): the Plot page's stops, so both agree.
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
function table(list) {
  const stops = list.map(rgb), out = new Uint32Array(101);
  for (let v = 0; v < 100; v++) {
    const t = v / 99 * (stops.length - 1), i = Math.min(stops.length - 2, Math.floor(t)), f = t - i;
    const [r, g, b] = stops[i].map((c, k) => Math.round(c + (stops[i + 1][k] - c) * f));
    out[v] = 0xff000000 | (b << 16) | (g << 8) | r;                    // little-endian RGBA in one word
  }
  const [r, g, b] = rgb(UNWRITTEN);
  out[100] = 0xff000000 | (b << 16) | (g << 8) | r;
  return out;
}
export const TABLE = table(CMAPS.mag);
const TABLES = { mag: TABLE, signed: table(CMAPS.signed) };
export const GRADIENT = `linear-gradient(90deg, ${CMAPS.mag.join(', ')})`;

// A map as a canvas at its own size (rows x cols); the outer axis increases upward, so row 0 is drawn at the bottom.
export function mapCanvas(v, cmap = 'mag') {
  const tab = TABLES[cmap] || TABLE;
  const rows = v.length, cols = rows ? v[0].length : 0;
  const cv = document.createElement('canvas');
  cv.width = Math.max(1, cols); cv.height = Math.max(1, rows);
  cv.className = 'thumb-map';
  if (!rows || !cols) return cv;
  const g = cv.getContext('2d'), img = g.createImageData(cols, rows), px = new Uint32Array(img.data.buffer);
  for (let y = 0; y < rows; y++) {
    const row = v[rows - 1 - y], o = y * cols;
    for (let x = 0; x < cols; x++) { const c = row[x]; px[o + x] = tab[c < 0 ? 100 : c]; }
  }
  g.putImageData(img, 0, 0);
  return cv;
}

// A line as an SVG path, broken at unwritten points.
export function lineSvg(v) {
  const n = v.length, x = i => (n > 1 ? i / (n - 1) * 1000 : 500).toFixed(1), y = c => (92 - c * 0.84).toFixed(1);
  let d = '', pen = false, lone = [];
  for (let i = 0; i < n; i++) {
    if (v[i] < 0) { pen = false; continue; }
    const next = i + 1 < n && v[i + 1] >= 0;
    if (!pen && !next) lone.push(i);
    d += `${pen ? 'L' : 'M'}${x(i)} ${y(v[i])}`;
    pen = true;
  }
  const dots = lone.map(i => `<circle cx="${x(i)}" cy="${y(v[i])}" r="1.2" vector-effect="non-scaling-stroke"/>`).join('');
  return `<svg class="thumb-line" viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true">` +
    `<path d="${d}" vector-effect="non-scaling-stroke"/>${dots}</svg>`;
}

// Fill a well element with a thumbnail; `written` (0..1) hatches the unwritten part of a line.
export function drawInto(well, thumb, written) {
  well.querySelectorAll('.thumb-map, .thumb-line, .thumb-hatch').forEach(n => n.remove());
  if (!thumb || !thumb.v) return;
  if (thumb.type === 'map') well.prepend(mapCanvas(thumb.v, thumb.cmap));       // cmap: plot-2d specs (signed / mag)
  else {
    well.insertAdjacentHTML('afterbegin', lineSvg(thumb.v));
    if (written !== null && written !== undefined && written < 1) {
      const hatch = document.createElement('div');
      hatch.className = 'thumb-hatch';
      hatch.style.left = `${(written * 100).toFixed(2)}%`;
      well.querySelector('.thumb-line').after(hatch);
    }
  }
}

// ── asking for them ──────────────────────────────────────────────────

// Holds the records that came back and asks for the missing ones on screen, in view order.
export class ThumbStore {
  constructor(onArrive) {
    this.records = new Map();                    // run path -> {source, thumb, written, size, status, at}
    this.onArrive = onArrive;
    this.root = 0;
    this._timer = null;
    this._want = [];
    this.stale = new Set();                      // held, but asked for again (back from the Plot page)
    this.requests = 0;
  }
  reset(root) { this.root = root; this.records.clear(); this._want = []; this.stale.clear(); }
  // Ask again for the runs on screen (and `extra`): the Plot page may have changed their previews. The thumbnails
  // shown stay until the new ones arrive.
  refresh(extra = []) {
    const paths = [...new Set([...extra, ...this._want])].filter(p => this.records.has(p));
    if (!paths.length) return;
    for (const p of paths) this.stale.add(p);
    this._want = [...new Set([...this._want, ...paths])];
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this._ask(), 0);
  }
  get(path) { return this.records.get(path); }
  // Forget records of runs still going, so the next look asks again (the server keeps its own 10 s rule).
  expireRunning(runsByPath) {
    const now = Date.now();
    for (const [path, rec] of this.records) {
      const run = runsByPath.get(path);
      if (run && run.status === 'running' && now - rec.at > 10000) this.records.delete(path);
    }
  }
  want(paths) {
    this._want = paths;
    const missing = paths.filter(p => !this.records.has(p) || this.stale.has(p));
    if (!missing.length) return;
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this._ask(), 80);
  }
  async _ask() {
    const missing = this._want.filter(p => !this.records.has(p) || this.stale.has(p));
    if (!missing.length) return;
    this.requests++;
    let res;
    try { res = await postJSON('/api/thumbs', { root: this.root, paths: missing }); }
    catch { this._timer = setTimeout(() => this._ask(), 2000); return; }
    const arrived = [];
    for (const [path, rec] of Object.entries(res.ready || {})) {
      this.records.set(path, { ...rec, at: Date.now() });
      this.stale.delete(path);
      arrived.push(path);
    }
    if (arrived.length) this.onArrive(arrived);
    if ((res.pending || []).length) { clearTimeout(this._timer); this._timer = setTimeout(() => this._ask(), 500); }
  }
}
