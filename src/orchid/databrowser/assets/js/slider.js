// The slider of components.md (Forge style): a sunken track with the setting's name inside on the left and the value
// on the right. A solid fill grows from the left edge; at the minimum it just covers the name, at the maximum it
// stops just before the value text (sized for the longest value, so the range never moves), with an orange tick
// 9 px inside its end. Ten dots sit at fixed places across the track; the fill covers the ones it passes. Drag
// anywhere on the track (a fixed number of pixels per step), or use the arrows (Shift: 10 steps), Home and End.
// A real <button role="slider">.

import { esc } from './format.js';

const MONO_PX = 7.9;                     // Geist Mono 13 px, per character
const NAME_PX = 7.2;                     // Geist 13 px, a first guess per character; wireSliders measures the real width
const DOTS = 10;

// `texts`: every text the slider can show (or a sample with the longest), for the value box's width.
export function sliderHtml({ fid, label, min, max, step, value, text, texts = [text] }) {
  const t = max > min ? (value - min) / (max - min) : 0;
  const vw = Math.ceil(Math.max(...texts.map(x => x.length)) * MONO_PX);
  const nw = Math.ceil(label.length * NAME_PX);
  return `<button type="button" class="slider" role="slider" data-fid="${esc(fid)}" aria-label="${esc(label)}" aria-valuemin="${min}"` +
    ` aria-valuemax="${max}" aria-valuenow="${value}" aria-valuetext="${esc(text)}" data-min="${min}" data-max="${max}" data-step="${step}"` +
    ` style="--t:${t};--vw:${vw}px;--nw:${nw}px"><span class="sl-dots" aria-hidden="true">${'<i></i>'.repeat(DOTS)}</span>` +
    `<span class="sl-fill" aria-hidden="true"></span><i class="sl-tick" aria-hidden="true"></i>` +
    `<span class="sl-name">${esc(label)}</span><span class="sl-value mono">${esc(text)}</span></button>`;
}

// Wire every slider in `root`. onInput(fid, value) gets each new value while dragging; onStart(fid) once per drag
// or key press burst; format(fid, value) gives the shown text.
export function wireSliders(root, { onStart, onInput, format, px = 14 }) {
  root.querySelectorAll('.slider').forEach(el => {
    const name = el.querySelector('.sl-name');
    if (name.offsetWidth) el.style.setProperty('--nw', `${name.offsetWidth}px`);
    const min = +el.dataset.min, max = +el.dataset.max, step = +el.dataset.step;
    const steps = Math.round((max - min) / step);
    const pxPer = Math.max(4, Math.min(px, 220 / Math.max(steps, 1)));
    const set = v => {
      v = Math.min(max, Math.max(min, Math.round((v - min) / step) * step + min));
      v = +v.toPrecision(12);
      if (v === +el.getAttribute('aria-valuenow')) return;
      const t = max > min ? (v - min) / (max - min) : 0;
      const text = format(el.dataset.fid, v);
      el.style.setProperty('--t', t);
      el.setAttribute('aria-valuenow', v);
      el.setAttribute('aria-valuetext', text);
      el.querySelector('.sl-value').textContent = text;
      onInput(el.dataset.fid, v);
    };
    el.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      e.preventDefault();
      el.focus();
      try { el.setPointerCapture(e.pointerId); } catch { /* a synthetic pointer */ }
      el.classList.add('dragging');
      const x0 = e.clientX, v0 = +el.getAttribute('aria-valuenow');
      onStart?.(el.dataset.fid);
      const move = ev => set(v0 + Math.round((ev.clientX - x0) / pxPer) * step);
      const up = () => { el.classList.remove('dragging'); el.removeEventListener('pointermove', move); el.removeEventListener('pointerup', up); el.removeEventListener('pointercancel', up); };
      el.addEventListener('pointermove', move);
      el.addEventListener('pointerup', up);
      el.addEventListener('pointercancel', up);
    });
    el.addEventListener('keydown', e => {
      const v = +el.getAttribute('aria-valuenow');
      const k = e.shiftKey ? 10 : 1;
      let to = null;
      if (e.key === 'ArrowRight' || e.key === 'ArrowUp') to = v + k * step;
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') to = v - k * step;
      else if (e.key === 'Home') to = min;
      else if (e.key === 'End') to = max;
      if (to === null) return;
      e.preventDefault();
      e.stopPropagation();
      if (!el._burst) onStart?.(el.dataset.fid);
      clearTimeout(el._burst);
      el._burst = setTimeout(() => { el._burst = null; }, 600);
      set(to);
    });
  });
}
