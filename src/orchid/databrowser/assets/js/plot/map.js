// A heatmap card (brief plot-2d §5a, Q004 Q3): Plotly draws the axes, ticks, titles and zoom box over a transparent
// plot area; the image is our own <canvas> under it, one cell per point, no smoothing, the first row of y at the
// bottom, redrawn when the ranges or the plane change. Everything that moves while hovering (crosshair, ring,
// chips, pin lines) is an HTML/SVG layer placed from Plotly's axes, so hovering never touches Plotly. The colour
// bar sits in the 64 px right gutter with two draggable handles.

import { esc } from '../format.js';
import { colourIndex, colourScale, dimOf, dimText, fmtNum, lut, nearestIndex } from './model.js';

const CROSS = 'rgba(24,24,23,.55)';
const HOT_PX = 6;
const GUTTER = 64;
export const MAP_MARGIN = { l: 64, r: 12 + GUTTER, t: 8, b: 42 };

// The outer cell edges of a coordinate array (cells end halfway between points): [low, high], and whether the
// points are evenly spaced.
export function edges(v) {
  const n = v.length;
  if (!n) return { lo: 0, hi: 1, even: true, asc: true };
  if (n === 1) return { lo: v[0] - 0.5, hi: v[0] + 0.5, even: true, asc: true };
  const asc = v[n - 1] >= v[0];
  const a = asc ? v[0] : v[n - 1], b = asc ? v[n - 1] : v[0];
  const d0 = Math.abs(v[1] - v[0]), d1 = Math.abs(v[n - 1] - v[n - 2]);
  const step = Math.abs(v[n - 1] - v[0]) / (n - 1);
  let even = true;
  for (let i = 1; i < n && even; i++) if (Math.abs(Math.abs(v[i] - v[i - 1]) - step) > step * 1e-3) even = false;
  return { lo: a - (asc ? d0 : d1) / 2, hi: b + (asc ? d1 : d0) / 2, even, asc };
}

// The image of a plane at its own size, columns by increasing x, the top row the largest y.
function image(c, scale) {
  const { Z, nx, ny, XS, YS } = c;
  const cv = document.createElement('canvas');
  cv.width = nx; cv.height = ny;
  const g = cv.getContext('2d'), img = g.createImageData(nx, ny), px = new Uint32Array(img.data.buffer);
  const table = lut(scale.stops);
  const xAsc = XS[nx - 1] >= XS[0], yAsc = YS[ny - 1] >= YS[0];
  for (let r = 0; r < ny; r++) {
    const j = yAsc ? ny - 1 - r : r, row = j * nx, o = r * nx;
    for (let q = 0; q < nx; q++) px[o + q] = table[colourIndex(scale, Z[row + (xAsc ? q : nx - 1 - q)])];
  }
  g.putImageData(img, 0, 0);
  return cv;
}

// Paint the plane into the canvas over the plot area for the current axis ranges.
export function paintMap(c, p) {
  const fl = c.gd._fullLayout;
  if (!fl?.xaxis || !c.Z) return;
  const xa = fl.xaxis, ya = fl.yaxis, W = xa._length, H = ya._length, dpr = window.devicePixelRatio || 1;
  const cv = c.canvas;
  cv.hidden = false;
  cv.style.cssText = `left:${xa._offset}px;top:${ya._offset}px;width:${W}px;height:${H}px`;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  const scale = colourScale(p, c.entry.stats);
  // Redrawn for new data (each response brings new arrays; a swap or a slider keeps entry.z and the run's version)
  // or new colours.
  const key = `${scale.stops.join()}|${scale.lo}|${scale.hi}|${scale.log}`;
  if (c.imgKey !== key || c.imgZ !== c.Z) { c.img = image(c, scale); c.imgKey = key; c.imgZ = c.Z; }
  c.scale = scale;
  const g = cv.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.imageSmoothingEnabled = false;
  const ex = edges(c.XS), ey = edges(c.YS);
  if (ex.even && ey.even) {
    const x0 = xa.l2p(ex.lo), x1 = xa.l2p(ex.hi), y0 = ya.l2p(ey.hi), y1 = ya.l2p(ey.lo);
    g.drawImage(c.img, x0, y0, x1 - x0, y1 - y0);
  } else {
    // Uneven spacing: each cell from its own edges.
    const cx = cellEdges(c.XS), cy = cellEdges(c.YS), src = c.img.getContext('2d').getImageData(0, 0, c.nx, c.ny).data;
    const xAsc = c.XS[c.nx - 1] >= c.XS[0], yAsc = c.YS[c.ny - 1] >= c.YS[0];
    for (let j = 0; j < c.ny; j++) {
      const r = yAsc ? c.ny - 1 - j : j, ya0 = ya.l2p(cy[j]), ya1 = ya.l2p(cy[j + 1]);
      for (let i = 0; i < c.nx; i++) {
        const q = xAsc ? i : c.nx - 1 - i, o = (r * c.nx + q) * 4;
        g.fillStyle = `rgb(${src[o]},${src[o + 1]},${src[o + 2]})`;
        const xa0 = xa.l2p(cx[i]), xa1 = xa.l2p(cx[i + 1]);
        g.fillRect(Math.min(xa0, xa1), Math.min(ya0, ya1), Math.abs(xa1 - xa0) + 0.5, Math.abs(ya1 - ya0) + 0.5);
      }
    }
  }
  paintBar(c);
}

function cellEdges(v) {
  const n = v.length, out = new Float64Array(n + 1);
  for (let i = 1; i < n; i++) out[i] = (v[i - 1] + v[i]) / 2;
  out[0] = n > 1 ? v[0] - (v[1] - v[0]) / 2 : v[0] - 0.5;
  out[n] = n > 1 ? v[n - 1] + (v[n - 1] - v[n - 2]) / 2 : v[0] + 0.5;
  return out;
}

// ── colour bar ───────────────────────────────────────────────────────

// The bar spans the data range (max at the top); the colour range shows as two handles.
function paintBar(c) {
  const fl = c.gd._fullLayout, st = c.entry.stats, scale = c.scale;
  const bar = c.cbar;
  if (!st || !Number.isFinite(st.min)) { bar.hidden = true; return; }
  const xa = fl.xaxis, ya = fl.yaxis, H = ya._length;
  bar.hidden = false;
  bar.style.cssText = `left:${xa._offset + xa._length + 10}px;top:${ya._offset}px;height:${H}px`;
  const lo = Math.min(st.min, scale.lo), hi = Math.max(st.max, scale.hi);
  c.barRange = [lo, hi];
  const cv = bar.querySelector('canvas'), dpr = window.devicePixelRatio || 1;
  cv.width = 12 * dpr; cv.height = Math.max(1, Math.round(H * dpr));
  const g = cv.getContext('2d'), img = g.createImageData(cv.width, cv.height), px = new Uint32Array(img.data.buffer), table = lut(scale.stops);
  for (let y = 0; y < cv.height; y++) {
    const v = hi - (hi - lo) * (y + 0.5) / cv.height, col = table[colourIndex(scale, v)];
    for (let x = 0; x < cv.width; x++) px[y * cv.width + x] = col;
  }
  g.putImageData(img, 0, 0);
  const pos = v => `${((hi - v) / (hi - lo || 1)) * 100}%`;
  bar.querySelector('[data-h="hi"]').style.top = pos(Math.min(hi, scale.hi));
  bar.querySelector('[data-h="lo"]').style.top = pos(Math.max(lo, scale.lo));
  bar.querySelector('[data-h="hi"]').setAttribute('aria-valuetext', fmtNum(scale.hi));
  bar.querySelector('[data-h="lo"]').setAttribute('aria-valuetext', fmtNum(scale.lo));
  const midV = lo < 0 && hi > 0 ? 0 : (lo + hi) / 2;
  // the middle label (0 on a signed map) is left out when it would sit within 14 px of an end label (B5)
  const midPx = ((hi - midV) / (hi - lo || 1)) * H, midOk = midPx >= 14 && H - midPx >= 14;
  bar.querySelector('.cb-ticks').innerHTML = [[hi, 0], ...(midOk ? [[midV, 50]] : []), [lo, 100]].map(([v, t]) =>
    `<span class="mono" style="top:${t === 50 ? pos(midV) : `${t}%`}">${fmtNum(v, 3)}</span>`).join('');
}

export const barHtml = () => `<div class="cb-col"><canvas></canvas>
  <span class="cb-h" data-h="hi" role="slider" tabindex="0" aria-label="Colour range top" title="Drag to set the top of the colour range"></span>
  <span class="cb-h" data-h="lo" role="slider" tabindex="0" aria-label="Colour range bottom" title="Drag to set the bottom of the colour range"></span></div>
  <div class="cb-ticks"></div>`;

// ── the layer: crosshair, chips, pin lines ───────────────────────────
// The steps chip never covers the value chips (polish-01 B3): top right, else bottom right; if neither is free, it
// shortens to its step count (`2 steps`) with the full text on hover, at the first spot that is free (else top right).
export function placeStepsChip(clip, n) {
  const st = clip?.querySelector('.chip-steps');
  if (!st) return;
  const box = clip.getBoundingClientRect();
  const others = [...clip.querySelectorAll('.chip-v, .chip-map, .chip-x')].map(el => el.getBoundingClientRect());
  const free = () => {
    const r = st.getBoundingClientRect();
    return r.left >= box.left - 1 && others.every(b => r.right <= b.left - 4 || r.left >= b.right + 4 || r.bottom <= b.top - 2 || r.top >= b.bottom + 2);
  };
  const full = st.textContent;
  for (const short of [false, true]) {
    if (short) { st.textContent = `${n} step${n === 1 ? '' : 's'}`; st.title = full; st.classList.add('short'); }
    for (const low of [false, true]) { st.classList.toggle('low', low); if (free()) return; }
  }
  st.classList.remove('low');
}


export function mapOverlay(center, c) {
  const { app } = center, { s, cat } = app;
  const fl = c.gd._fullLayout, e = c.entry;
  if (!fl?.xaxis || !e) return;
  const p = s.plots[c.i];
  const xa = fl.xaxis, ya = fl.yaxis, L = xa._offset, T = ya._offset, W = xa._length, H = ya._length;
  const box = `left:${L}px;top:${T}px;width:${W}px;height:${H}px`;
  c.bg.style.cssText = box; c.frame.style.cssText = box;
  c.bg.hidden = c.frame.hidden = false;
  let html = '';
  // Pin lines: dashed 2 px; hot (near the pointer, or the row hovered in Pinned cuts) solid 3 px.
  (p.pins || []).forEach((q, k) => {
    const hot = (c.hot && c.hot.k === k) || app.ui.pinHover === k;
    if (q.h && Number.isFinite(q[p.y])) {
      const y = ya.l2p(c.YS[nearestIndex(c.YS, q[p.y])]);
      html += `<i class="pin-line h${hot && (!c.hot || c.hot.dir === 'h' || app.ui.pinHover === k) ? ' hot' : ''}" style="top:${y}px;--c:${q.c}"></i>`;
    }
    if (q.v && Number.isFinite(q[p.x])) {
      const x = xa.l2p(c.XS[nearestIndex(c.XS, q[p.x])]);
      html += `<i class="pin-line v${hot && (!c.hot || c.hot.dir === 'v' || app.ui.pinHover === k) ? ' hot' : ''}" style="left:${x}px;--c:${q.c}"></i>`;
    }
  });
  const mc = app.mc;
  const i = mc.pos[p.x], j = mc.pos[p.y];
  if (s.hover && mc.on && Number.isInteger(i) && Number.isInteger(j) && i < c.nx && j < c.ny) {
    const x = xa.l2p(c.XS[i]), y = ya.l2p(c.YS[j]);
    if (x >= 0 && x <= W) html += `<i class="mx-v" style="left:${x}px;background:${CROSS}"></i>`;
    if (y >= 0 && y <= H) html += `<i class="mx-h" style="top:${y}px;background:${CROSS}"></i>`;
    if (x >= -4 && x <= W + 4 && y >= -4 && y <= H + 4) html += `<i class="mx-dot" style="left:${x}px;top:${y}px"></i>`;
    const v = c.Z[j * c.nx + i];
    const text = `${dimText(cat, p.x, i)} · ${dimText(cat, p.y, j)} · ${Number.isFinite(v) ? `${fmtNum(v)}${e.z_unit ? ` ${e.z_unit}` : ''}` : '—'}`;
    html += `<div class="chip-map mono">${esc(text)}</div>`;
  }
  if (e.chip.length) html += `<div class="chip-steps mono">${esc(e.chip.join(' → '))}</div>`;
  c.layer.innerHTML = `<div class="pc-clip" style="${box}">${html}</div>`;
  placeStepsChip(c.layer.firstChild, e.chip.length);
  c.area.style.cursor = c.drag ? (c.drag.dir === 'h' ? 'ns-resize' : 'ew-resize') : c.hot ? 'pointer' : 'crosshair';
  c.area.title = c.hot ? 'Click to unpin; drag to move' : '';
}

// ── pointer and keys ─────────────────────────────────────────────────

// Where the pointer is on the map: data indices, or null outside the plot area.
function at(c, e) {
  const fl = c.gd._fullLayout;
  if (!fl?.xaxis) return null;
  const r = c.area.getBoundingClientRect(), xa = fl.xaxis, ya = fl.yaxis;
  const lx = e.clientX - r.left - xa._offset, ly = e.clientY - r.top - ya._offset;
  if (lx < 0 || lx > xa._length || ly < 0 || ly > ya._length) return null;
  return { lx, ly, i: nearestIndex(c.XS, xa.p2l(lx)), j: nearestIndex(c.YS, ya.p2l(ly)) };
}

// The pin line within 6 px of the pointer, nearest first.
function hotLine(c, p, pt) {
  const fl = c.gd._fullLayout, xa = fl.xaxis, ya = fl.yaxis;
  let best = null, bd = HOT_PX + 0.5;
  (p.pins || []).forEach((q, k) => {
    if (q.h && Number.isFinite(q[p.y])) { const d = Math.abs(ya.l2p(c.YS[nearestIndex(c.YS, q[p.y])]) - pt.ly); if (d < bd) { bd = d; best = { k, dir: 'h' }; } }
    if (q.v && Number.isFinite(q[p.x])) { const d = Math.abs(xa.l2p(c.XS[nearestIndex(c.XS, q[p.x])]) - pt.lx); if (d < bd) { bd = d; best = { k, dir: 'v' }; } }
  });
  return best;
}

export function wireMap(center, c) {
  const app = center.app;
  const plot = () => app.s.plots[c.i];
  let frame = 0;
  c.area.setAttribute('tabindex', '0');
  c.area.setAttribute('role', 'application');
  c.area.addEventListener('pointermove', e => {
    if (!c.drawn || c.kind !== 'heat') return;
    if (c.drag) { dragMove(e); return; }
    if (e.buttons) return;
    const pt = at(c, e);
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const p = plot();
      if (!p) return;
      if (!pt) { setHot(null); app.mapLeave(); return; }
      setHot(hotLine(c, p, pt));
      if (app.s.hover) app.setMapCursor({ [p.x]: pt.i, [p.y]: pt.j });
    });
  });
  c.area.addEventListener('pointerleave', () => {
    if (c.kind !== 'heat' || c.drag) return;
    cancelAnimationFrame(frame);
    setHot(null);
    app.mapLeave();
  });
  const setHot = h => {
    const was = c.hot ? `${c.hot.k}${c.hot.dir}` : '', now = h ? `${h.k}${h.dir}` : '';
    c.hot = h;
    if (was !== now) mapOverlay(center, c);
  };
  // A press on a hot line takes the pointer (no zoom box): a release without moving unpins it, a drag moves it.
  // Any other press is Plotly's zoom box; a release without moving pins (Shift: X cut only, Alt: Y cut only).
  c.area.addEventListener('pointerdown', e => {
    if (c.kind !== 'heat' || e.button !== 0 || !c.drawn) return;
    const pt = at(c, e);
    if (!pt) return;
    if (c.hot) {
      e.preventDefault(); e.stopPropagation();
      try { c.area.setPointerCapture(e.pointerId); } catch { /* gone */ }
      app.checkpoint();
      c.drag = { ...c.hot, x0: e.clientX, y0: e.clientY, moved: false };
      app.select(c.i);
      mapOverlay(center, c);
      const up = () => {
        c.area.removeEventListener('pointerup', up); c.area.removeEventListener('pointercancel', up);
        const d = c.drag;
        c.drag = null;
        if (!d.moved) app.unpin(c.i, d.k, d.dir); else app.pinsChanged(true);
        mapOverlay(center, c);
      };
      c.area.addEventListener('pointerup', up);
      c.area.addEventListener('pointercancel', up);
      return;
    }
    const x0 = e.clientX, y0 = e.clientY;
    window.addEventListener('pointerup', u => {
      if (Math.hypot(u.clientX - x0, u.clientY - y0) >= 4) return;
      const q = at(c, u);
      if (!q) return;
      const p = plot();
      app.addPin(c.i, { [p.x]: q.i, [p.y]: q.j }, { h: !u.altKey, v: !u.shiftKey });
    }, { once: true, capture: true });
  }, true);

  function dragMove(e) {
    const d = c.drag, p = plot();
    if (Math.hypot(e.clientX - d.x0, e.clientY - d.y0) >= 3) d.moved = true;
    if (!d.moved) return;
    const fl = c.gd._fullLayout, r = c.area.getBoundingClientRect();
    const q = p.pins[d.k];
    if (!q) return;
    if (d.dir === 'h') {
      const ly = Math.max(0, Math.min(fl.yaxis._length, e.clientY - r.top - fl.yaxis._offset));
      q[p.y] = dimOf(app.cat, p.y).values[nearestIndex(c.YS, fl.yaxis.p2l(ly))];   // catalogue values: float64, as saved
    } else {
      const lx = Math.max(0, Math.min(fl.xaxis._length, e.clientX - r.left - fl.xaxis._offset));
      q[p.x] = dimOf(app.cat, p.x).values[nearestIndex(c.XS, fl.xaxis.p2l(lx))];
    }
    app.pinsChanged(false);
  }

  c.area.addEventListener('keydown', e => {
    if (c.kind !== 'heat' || !c.drawn) return;
    const p = plot(), mc = app.mc;
    const i = mc.pos[p.x] ?? Math.floor(c.nx / 2), j = mc.pos[p.y] ?? Math.floor(c.ny / 2), s = e.shiftKey ? 10 : 1;
    const xAsc = c.XS[c.nx - 1] >= c.XS[0], yAsc = c.YS[c.ny - 1] >= c.YS[0];
    let ni = i, nj = j;
    if (e.key === 'ArrowLeft') ni = i - (xAsc ? s : -s);
    else if (e.key === 'ArrowRight') ni = i + (xAsc ? s : -s);
    else if (e.key === 'ArrowUp') nj = j + (yAsc ? s : -s);
    else if (e.key === 'ArrowDown') nj = j - (yAsc ? s : -s);
    else if (e.key === 'Enter') { e.preventDefault(); app.addPin(c.i, { [p.x]: i, [p.y]: j }, { h: true, v: true }); return; }
    else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); app.unpinNearest(c.i, { [p.x]: i, [p.y]: j }); return; }
    else return;
    e.preventDefault(); e.stopPropagation();
    app.setMapCursor({ [p.x]: Math.max(0, Math.min(c.nx - 1, ni)), [p.y]: Math.max(0, Math.min(c.ny - 1, nj)) });
  });

  // Colour bar handles: drag (or arrow keys) to a custom range.
  c.cbar.addEventListener('pointerdown', e => {
    const h = e.target.closest('.cb-h');
    if (!h || e.button !== 0) return;
    e.preventDefault(); e.stopPropagation();
    try { h.setPointerCapture(e.pointerId); } catch { /* gone */ }
    app.checkpoint();
    const col = c.cbar.querySelector('.cb-col');
    const move = ev => {
      const r = col.getBoundingClientRect(), [lo, hi] = c.barRange;
      const v = hi - (hi - lo) * Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height));
      setRange(h.dataset.h, v);
    };
    const up = () => { h.removeEventListener('pointermove', move); h.removeEventListener('pointerup', up); app.rangeChanged(c.i, true); };
    h.addEventListener('pointermove', move);
    h.addEventListener('pointerup', up);
  });
  c.cbar.addEventListener('keydown', e => {
    const h = e.target.closest('.cb-h');
    if (!h || !['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    const [lo, hi] = c.barRange, step = (hi - lo) / 100 * (e.shiftKey ? 10 : 1);
    const cur = h.dataset.h === 'hi' ? c.scale.hi : c.scale.lo;
    app.checkpoint();
    setRange(h.dataset.h, cur + (e.key === 'ArrowUp' ? step : -step));
    app.rangeChanged(c.i, true);
  });
  const setRange = (which, v) => {
    const p = plot(), sc = c.scale, eps = (c.barRange[1] - c.barRange[0]) / 1000 || 1e-12;
    const lo = which === 'lo' ? Math.min(v, sc.hi - eps) : sc.lo, hi = which === 'hi' ? Math.max(v, sc.lo + eps) : sc.hi;
    p.crange = [lo, hi];
    app.rangeChanged(c.i, false);
  };
}
