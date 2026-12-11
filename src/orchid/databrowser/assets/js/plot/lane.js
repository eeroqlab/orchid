// The plot slider (components.md, "Plot slider (timeline lane)"): a 32 px sunken row under a plot for one of its
// hidden axes. Name left, value right in columns of one width (the longest of the name and every value), a ruler
// inside the lane: value ticks at measured values (all when ≤ 21, else about nine) and minor ticks ~8 px apart that
// land on them, redone when the lane resizes. Only the orange playhead drags; it snaps to measured values. The row
// is a role="slider": arrows ±1, Shift ±10, Home / End.

import { esc } from '../format.js';
import { fmtNum } from './model.js';

const CHAR_PX = 7.3;                 // Geist Mono 12 px, per character
const INSET = 6;                     // positions run 6 px inside each end of the lane
const MINOR_PX = 8;

export const laneText = (dim, i) => `${fmtNum(dim.values[i])}${dim.unit ? ` ${dim.unit}` : ''}`;

function majors(n) {
  const step = n <= 21 ? 1 : Math.ceil((n - 1) / 8), out = [];
  for (let i = 0; i < n; i += step) out.push(i);
  if (out.at(-1) !== n - 1) out.push(n - 1);
  return out;
}

// One lane. `fid` identifies it for focus; `dim` = {id, name, unit, values, n}.
export function laneHtml(fid, dim, i) {
  const n = dim.n, t = n > 1 ? i / (n - 1) : 0;
  let longest = dim.name.length;
  for (let k = 0; k < n; k++) longest = Math.max(longest, laneText(dim, k).length);
  const side = Math.ceil(longest * CHAR_PX + 2);
  const text = laneText(dim, i);
  return `<div class="lane" role="slider" tabindex="0" data-fid="${esc(fid)}" data-dim="${esc(dim.id)}" aria-label="${esc(dim.name)}"` +
    ` aria-valuemin="0" aria-valuemax="${n - 1}" aria-valuenow="${i}" aria-valuetext="${esc(text)}" style="--side:${side}px;--t:${t}">` +
    `<span class="lane-name">${esc(dim.name)}</span><span class="lane-track" data-n="${n}"><span class="lane-ticks" aria-hidden="true"></span>` +
    `<span class="lane-head" title="Drag to change ${esc(dim.name)}"><i></i></span></span><span class="lane-value">${esc(text)}</span></div>`;
}

// Draw the ruler of every lane in `root` for its real width.
export function drawTicks(root) {
  root.querySelectorAll('.lane-track').forEach(track => {
    const n = +track.dataset.n, w = track.clientWidth - 2 * INSET;
    if (w <= 0) return;
    const maj = majors(n), out = [];
    const at = (u, cls) => `<i class="${cls}" style="left:${(INSET + u * w).toFixed(1)}px"></i>`;
    maj.forEach((m, k) => {
      const u0 = n > 1 ? m / (n - 1) : 0;
      out.push(at(u0, 'tk-v'));
      if (k < maj.length - 1) {
        const u1 = maj[k + 1] / (n - 1), sub = Math.max(1, Math.round(w * (u1 - u0) / MINOR_PX));
        for (let j = 1; j < sub; j++) out.push(at(u0 + (u1 - u0) * j / sub, 'tk-m'));
      }
    });
    const html = out.join('');
    const ticks = track.querySelector('.lane-ticks');
    if (ticks.dataset.w !== String(w)) { ticks.innerHTML = html; ticks.dataset.w = String(w); }
  });
}

// Wire the lanes in `root`: onStart() once per drag or key burst, onInput(dimId, index) for each new index.
// The lane's text and playhead move here; the caller fetches.
export function wireLanes(root, dims, { onStart, onInput }) {
  const set = (lane, i) => {
    const dim = dims[lane.dataset.dim];
    i = Math.max(0, Math.min(dim.n - 1, i));
    if (i === +lane.getAttribute('aria-valuenow')) return;
    const text = laneText(dim, i);
    lane.setAttribute('aria-valuenow', i);
    lane.setAttribute('aria-valuetext', text);
    lane.style.setProperty('--t', dim.n > 1 ? i / (dim.n - 1) : 0);
    lane.querySelector('.lane-value').textContent = text;
    onInput(dim.id, i);
  };
  root.querySelectorAll('.lane').forEach(lane => {
    const head = lane.querySelector('.lane-head'), track = lane.querySelector('.lane-track');
    const dim = dims[lane.dataset.dim];
    const fromX = e => {
      const r = track.getBoundingClientRect();
      return Math.round((e.clientX - r.left - INSET) / Math.max(1, r.width - 2 * INSET) * (dim.n - 1));
    };
    head.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      e.preventDefault(); e.stopPropagation();
      try { head.setPointerCapture(e.pointerId); } catch { /* gone */ }
      onStart();
      lane.classList.add('dragging');
      lane.focus({ preventScroll: true });
      const move = ev => set(lane, fromX(ev));
      const up = () => {
        lane.classList.remove('dragging');
        head.removeEventListener('pointermove', move); head.removeEventListener('pointerup', up); head.removeEventListener('pointercancel', up);
      };
      head.addEventListener('pointermove', move);
      head.addEventListener('pointerup', up);
      head.addEventListener('pointercancel', up);
    });
    let burst = 0;
    lane.addEventListener('keydown', e => {
      const i = +lane.getAttribute('aria-valuenow'), s = e.shiftKey ? 10 : 1;
      let j;
      if (e.key === 'ArrowRight' || e.key === 'ArrowUp') j = i + s;
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') j = i - s;
      else if (e.key === 'Home') j = 0;
      else if (e.key === 'End') j = dim.n - 1;
      else return;
      e.preventDefault(); e.stopPropagation();
      if (performance.now() - burst > 800) onStart();
      burst = performance.now();
      set(lane, j);
    });
  });
  drawTicks(root);
}
