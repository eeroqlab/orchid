// Right pane (brief §6, polish-01 P11–P16, right-panel-sections R1–R3): a section menu at the top and one section
// below it: Processing (the selected plot's own steps), Measurements, Pinned cuts (a page with a map), Events (a run
// with events.yaml).
// The processing list is redrawn on structural changes only; while a slider is dragged only its card's summary
// changes, so the drag keeps its pointer.

import { esc } from '../format.js';
import { icons } from '../icons.js';
import { openMenu } from '../menu.js';
import { sliderHtml, wireSliders } from '../slider.js';
import { revealRow, sectionHtml, wireSection } from './events.js';
import { STEPS, activeCount, describe, dimOf, fmtNum, isAxis, mapFor, nearestIndex, partsOf, qName, shownSteps, summary, wrapAt } from './model.js';

const STEP_GAP = 6;                        // px between step cards (.steps gap)

const ORDER = ['smooth', 'background', 'derivative', 'normalize', 'offset_scale'];

// R1: the sections, in menu order, with the board's icons (24 viewBox, stroke 1.7, round caps and joins).
export const SECTIONS = [
  { id: 'proc', name: 'Processing', d: 'M4 6h8M16 6h4M4 12h3M11 12h9M4 18h11M19 18h1M14 4v4M9 10v4M17 16v4' },
  { id: 'meas', name: 'Measurements', d: 'M15 3.5l5.5 5.5L9 20.5 3.5 15zM6.5 12l2 2M9 9.5l1.5 1.5M11.5 7l2 2M14 4.5l1.5 1.5' },
  { id: 'pins', name: 'Pinned cuts', d: 'M9 3h6M10 3l-.8 6.2L6 12.5V14h12v-1.5l-3.2-3.3L14 3M12 14v7' },
  { id: 'events', name: 'Events', d: 'M6 21V4M6 4h10.5l-2.2 3.8 2.2 3.7H6M3 21h18' },
];

// The sections that apply: Pinned cuts only when the page has a map, Events only when the run has events.
export function sectionsFor(app) {
  return SECTIONS.map(x => x.id).filter(id => (id === 'pins' ? !!app.run?.two_d && app.s.plots.some(p => p.type === 'heat')
    : id === 'events' ? !!app.ev : true));
}

// R3: the open section; a saved one that doesn't apply (no map, no events) falls back to Processing.
export function panelOf(app) {
  return sectionsFor(app).includes(app.s.panel) ? app.s.panel : 'proc';
}

const tabIcon = d => `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;

export class Right {
  constructor(el, app) {
    this.el = el; this.app = app;
    const panel = (id, cls = '') => `<section class="rt-sec${cls}" role="tabpanel" id="rt-panel-${id}" aria-labelledby="rt-tab-${id}" data-sec="${id}" hidden>`;
    el.innerHTML = `<div class="pane-body rt">
      <div class="rt-tabs" role="tablist" aria-label="Right panel sections"></div>
      ${panel('proc')}<div class="rt-proc"></div></section>
      ${panel('meas')}<div class="rt-meas"></div></section>
      ${panel('pins', ' rt-pins-sec')}<div class="rt-pins"></div></section>
      ${panel('events', ' rt-ev-sec')}<div class="rt-ev"></div></section></div>`;
    this.tabs = el.querySelector('.rt-tabs');
    this.tabKey = '';
    this.wireTabs();
    this.proc = el.querySelector('.rt-proc');
    this.meas = el.querySelector('.rt-meas');
    this.pins = el.querySelector('.rt-pins');
    this.pinsSec = el.querySelector('.rt-pins-sec');
    this.ev = el.querySelector('.rt-ev');
    this.evSec = el.querySelector('.rt-ev-sec');
    wireSection(this.ev, app);
    this.wirePins();
    this.proc.addEventListener('click', e => this.click(e));
    this.proc.addEventListener('keydown', e => this.key(e));
    this.proc.addEventListener('pointerdown', e => this.grip(e));
    this.meas.addEventListener('click', e => {
      const b = e.target.closest('[data-act]');
      if (!b) return;
      if (b.dataset.act === 'copy-meas') this.app.copyMeasurements();
      else if (b.dataset.act === 'find') this.app.setFind(b.dataset.find);
    });
  }

  // ── what the list edits ────────────────────────────────────────────
  plot() { return this.app.s.plots[this.app.s.sel]; }

  // What the steps of the selected plot run against: a map's first axis (each step names its own), a line's x.
  against(p) {
    if (p.type === 'heat') return partsOf(this.app.cat, p.x).at(-1);
    if (p.type === 'multi') return qName(this.app.cat, p.x);
    return p.index ? 'index' : qName(this.app.cat, p.x);
  }

  // ── processing ─────────────────────────────────────────────────────
  render() {
    this.show();
    this.renderProc();
    this.renderPins();
    this.renderMeasure();
    this.renderEvents();
  }

  // ── the section menu (R1) and the one section shown (R3) ─────────────
  // The items are built when the set of sections changes; switching only moves the raised item, so its name grows in.
  show() {
    const app = this.app, ids = sectionsFor(app), open = panelOf(app);
    app.s.panel = open;
    const key = ids.join(',');
    if (key !== this.tabKey) {
      this.tabKey = key;
      this.tabs.innerHTML = SECTIONS.filter(x => ids.includes(x.id)).map(x =>
        `<button type="button" class="rt-tab" role="tab" id="rt-tab-${x.id}" aria-controls="rt-panel-${x.id}" data-sec="${x.id}" data-fid="tab:${x.id}" aria-label="${x.name}" title="${x.name}">` +
        `${tabIcon(x.d)}<span class="rt-tab-name" aria-hidden="true">${x.name}</span></button>`).join('');
    }
    for (const b of this.tabs.children) {
      const on = b.dataset.sec === open;
      b.classList.toggle('on', on);
      b.setAttribute('aria-selected', String(on));
      b.tabIndex = on ? 0 : -1;
    }
    for (const sec of this.el.querySelectorAll('.rt-sec')) sec.hidden = sec.dataset.sec !== open;
  }

  // ←/→ move between the items (the focus only), Home/End to the ends; Enter or Space opens one (a click).
  wireTabs() {
    this.tabs.addEventListener('click', e => {
      const b = e.target.closest('.rt-tab');
      if (b) this.app.openPanel(b.dataset.sec);
    });
    this.tabs.addEventListener('keydown', e => {
      const items = [...this.tabs.children], i = items.indexOf(document.activeElement);
      if (i < 0) return;
      const j = e.key === 'ArrowRight' ? (i + 1) % items.length : e.key === 'ArrowLeft' ? (i - 1 + items.length) % items.length
        : e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : null;
      if (j === null) return;
      e.preventDefault(); e.stopPropagation();
      items.forEach((b, k) => { b.tabIndex = k === j ? 0 : -1; });
      items[j].focus();
    });
    this.tabs.addEventListener('focusout', e => {
      if (this.tabs.contains(e.relatedTarget)) return;
      for (const b of this.tabs.children) b.tabIndex = b.classList.contains('on') ? 0 : -1;   // Tab comes back to the open one
    });
  }

  // ── events (E4): the list filling the rest of the panel ─────
  renderEvents() {
    const app = this.app;
    if (!app.ev) { this.ev.innerHTML = ''; return; }
    const was = this.ev.querySelector('.ev-list'), top = was?.scrollTop ?? 0, left = was?.scrollLeft ?? 0, focused = was && was.contains(document.activeElement);
    const view = app.s.ev.view;
    this.ev.innerHTML = sectionHtml(app);
    const list = this.ev.querySelector('.ev-list');
    if (list && this.evView === view) { list.scrollTop = top; list.scrollLeft = left; }
    this.evView = view;
    if (app.s.ev.sel !== null) revealRow(this.ev, app.s.ev.sel);
    if (focused) list?.focus({ preventScroll: true });
  }

  renderProc() {
    const { s, cat, run } = this.app;
    const p = this.plot();
    const ok = run.one_d || run.two_d;
    const title = secHead('rt-proc', 'Processing', p && ok ? `Plot ${s.sel + 1} · ${describe(cat, p)}` : '');
    if (!ok || !p) { this.proc.innerHTML = `${title}<p class="note">Nothing plotted.</p>`; return; }
    const along = this.against(p);
    // A cut is a row or column of its map: it shows the map's steps, edited on the map.
    if (p.cut) {
      const mi = s.plots.indexOf(mapFor(cat, s.plots, p));
      const m = s.plots[mi];
      const steps = (m?.steps || []).filter(st => STEPS[st.op]);
      const cards = steps.length ? `<ol class="steps ro" aria-label="The map's steps">${steps.map(st => `<li class="step${st.on === false ? ' off' : ''}"><div class="step-row">
        <span class="step-main"><span class="step-name">${STEPS[st.op].name}</span><span class="step-sum mono">${esc(summary(st, m.x, true))}</span></span></div></li>`).join('')}</ol>` : '';
      this.proc.innerHTML = `${title}<p class="note rt-note">This cut is a ${p.x === m?.x ? 'row' : 'column'} of Plot ${mi + 1}'s map, so it shows the map's steps${steps.length ? '' : ' (none yet)'}. To process it on its own, change its Plot type to Line.</p>${cards}
        <button type="button" class="rt-add" data-act="edit-map" data-i="${mi}" data-fid="edit-map">${icons.enter}<span>Edit on Plot ${mi + 1}</span></button>`;
      return;
    }
    const rid = this.app.editedReadout();
    if (!rid) {
      this.proc.innerHTML = `${title}<p class="note rt-note">y is the sweep axis here, so there is nothing to process.</p>`;
      return;
    }
    const cuts = p.type === 'heat' ? s.plots.map((q, i) => (q.cut && mapFor(cat, s.plots, q) === p ? `Plot ${i + 1}` : null)).filter(Boolean) : [];
    const note = p.type === 'heat'
      ? `Steps for ${esc(qName(cat, p.z))} on this map, each along ${esc([...partsOf(cat, p.x), ...partsOf(cat, p.y)].join(', ').replace(/, ([^,]*)$/, ' or $1'))}.${cuts.length ? ` Its cuts (${cuts.join(', ')}) show them too.` : ''}`
      : p.type === 'multi' ? `Steps for ${esc(qName(cat, p.y))} along ${esc(along)} on each line; Normalize over all of them.`
      : `Steps for ${esc(qName(cat, p.y))} against ${esc(along)}, in this plot only.`;
    const steps = this.app.stepsEdited() || [];
    const xReadout = p.type !== 'heat' && !p.index && !isAxis(cat, p.x);
    const cards = steps.length ? `<ol class="steps" aria-label="Steps">${steps.map((st, i) => this.cardHtml(st, i, along, xReadout)).join('')}</ol>`
      : '';                                         // R1: no "No steps" box; Add transform follows the header
    this.proc.innerHTML = `${title}<p class="note rt-note">${note}</p>${cards}
      <button type="button" class="rt-add" data-act="add-step" data-fid="add-step" aria-haspopup="listbox" aria-expanded="false">${icons.plus}<span>Add transform</span></button>`;
    wireSliders(this.proc, {
      format: (fid, v) => this.sliderText(fid, v),
      onStart: () => this.app.checkpoint(),
      onInput: (fid, v) => {
        const [, i, key] = fid.split(':');
        this.app.setSetting(+i, key, v);
        const card = this.proc.querySelector(`.step[data-i="${i}"] .step-sum`);
        const st = (this.app.stepsEdited() || [])[+i];
        if (card && st) card.textContent = summary(st, along, !!this.app.alongChoices());
      },
    });
  }

  cardHtml(st, i, along, xReadout) {
    const open = this.app.ui.open === i;             // every step opens: sliders, a choice or read-only lines (polish-02 Q5)
    const twoD = !!this.app.alongChoices();
    return `<li class="step${st.on === false ? ' off' : ''}${open ? ' open' : ''}" data-i="${i}">
      <div class="step-row">
        <span class="step-grip" data-grip="${i}" role="button" tabindex="0" data-fid="grip:${i}" title="Drag to reorder (Alt+↑/↓)" aria-label="Move ${STEPS[st.op].name}: drag, or Alt+arrow keys">${icons.grip}</span>
        <button type="button" class="step-box${st.on !== false ? ' on' : ''}" role="checkbox" aria-checked="${st.on !== false}" aria-label="${STEPS[st.op].name} on" data-act="toggle" data-i="${i}" data-fid="toggle:${i}">${st.on !== false ? icons.check : ''}</button>
        <button type="button" class="step-main" data-act="open" data-i="${i}" data-fid="step:${i}" aria-expanded="${open}" aria-label="${STEPS[st.op].name}, ${esc(summary(st, along, twoD))}">
          <span class="step-name">${STEPS[st.op].name}</span><span class="step-sum mono">${esc(summary(st, along, twoD))}</span><span class="chev${open ? ' open' : ''}">${icons.chevDown}</span>
        </button>
        <button type="button" class="step-x" data-act="del" data-i="${i}" data-fid="del:${i}" aria-label="Remove ${STEPS[st.op].name}">${icons.x}</button>
      </div>
      ${open ? `<div class="step-set">${this.settingsHtml(st, i, along, xReadout)}</div>` : ''}
    </li>`;
  }

  // Every setting sits in the same sunken well on one left edge, the step's checkbox (components.md, Slider):
  // sliders (name inside, value right), a choice (name left, chips right) and read-only lines (name left, text right).
  settingsHtml(st, i, along, xReadout) {
    const text = (name, t) => `<div class="set-well set-text"><span class="sl-name">${name}</span><span class="mono">${esc(t)}</span></div>`;
    // Every text a slider can show, for its value box's width (components.md: the range never moves).
    const sl = (key, label, min, max, step) => {
      const fid = `set:${i}:${key}`, n = Math.round((max - min) / step);
      const texts = Array.from({ length: Math.min(n, 400) + 1 }, (_, k) => this.sliderText(fid, +(min + k * step * (n > 400 ? n / 400 : 1)).toPrecision(12)));
      return sliderHtml({ fid, label, min, max, step, value: st[key], text: this.sliderText(fid, st[key]), texts: [...texts, this.sliderText(fid, max)] });
    };
    // 2D: Smooth, Subtract background and Derivative run along one of the map's axes (brief plot-2d §6a).
    const choices = this.app.alongChoices();
    const alongSeg = choices && ['smooth', 'background', 'derivative'].includes(st.op)
      ? `<div class="set-well set-choice"><span class="sl-name" id="al-${i}">Along</span><span class="set-chips" role="radiogroup" aria-labelledby="al-${i}">${choices.map(d =>
        `<button type="button" class="seg-opt mono${st.along === d ? ' on' : ''}" role="radio" aria-checked="${st.along === d}" data-act="along" data-i="${i}" data-along="${esc(d)}" data-fid="along:${i}:${esc(d)}">${esc(d)}</button>`).join('')}</span></div>` : '';
    if (st.op === 'smooth') return alongSeg + sl('window', 'Window', 3, 21, 2);
    if (st.op === 'background') {
      return alongSeg + `<div class="set-well set-choice"><span class="sl-name" id="bg-${i}">Model</span><span class="set-chips" role="radiogroup" aria-labelledby="bg-${i}">${[['constant', 'Constant'], ['linear', 'Linear']].map(([k, t]) =>
        `<button type="button" class="seg-opt${st.mode === k ? ' on' : ''}" role="radio" aria-checked="${st.mode === k}" data-act="mode" data-i="${i}" data-mode="${k}" data-fid="mode:${i}:${k}">${t}</button>`).join('')}</span></div>` +
        sl('region', 'Fit region', 5, 40, 1);
    }
    if (st.op === 'offset_scale') {
      const span = this.app.rawSpan();
      const step = +(span / 100).toPrecision(2);
      return sl('a', 'Scale a', -5, 5, 0.05) + sl('b', 'Offset b', -100 * step, 100 * step, step);
    }
    if (st.op === 'derivative') {
      if (choices) return alongSeg + text('Method', 'central differences, line by line');
      return text('Method', xReadout ? `dy/d${along} in measurement order; gap where ${along} barely moves` : 'central differences');
    }
    if (st.op === 'normalize') return text('Range', choices ? 'min → 0, max → 1 over the whole map' : 'min → 0, max → 1');
    return '';
  }

  sliderText(fid, v) {
    const key = fid.split(':')[2];
    if (key === 'window') return `${v} pts`;
    if (key === 'region') return `${v} %`;
    if (key === 'a') return fmtNum(v);
    if (key === 'b') { const u = this.app.editedUnit(); return `${fmtNum(v)}${u ? ` ${u}` : ''}`; }
    return String(v);
  }

  click(e) {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const app = this.app, act = b.dataset.act, i = +b.dataset.i;
    if (act === 'edit-map') { app.select(i); app.focusFid('add-step'); }
    else if (act === 'toggle') app.toggleStep(i);
    else if (act === 'open') { app.ui.open = app.ui.open === i ? null : i; this.renderProc(); app.focusFid(`step:${i}`); }
    else if (act === 'del') app.removeStep(i);
    else if (act === 'mode') app.setSetting(i, 'mode', b.dataset.mode, true);
    else if (act === 'along') app.setSetting(i, 'along', b.dataset.along, true);
    else if (act === 'add-step') this.addMenu(b);
  }

  addMenu(anchor) {
    const app = this.app, p = this.plot();
    const used = new Set((app.stepsEdited() || []).map(st => st.op));
    const along = this.against(p);
    const items = ORDER.map(op => ({
      value: op, disabled: used.has(op), title: used.has(op) ? 'Already in the list' : '',
      html: `<span>${STEPS[op].name}</span>${op === 'derivative' ? `<span class="opt-hint mono">d/d${esc(along)}</span>` : ''}`,
    }));
    // Another plot's steps, as a copy that replaces this plot's (a cut's are its map's).
    const from = app.s.plots.map((q, i) => [q, i]).filter(([q, i]) => i !== app.s.sel && shownSteps(app.cat, app.s.plots, q).length > 0)
      .map(([q, i], k) => {
        const n = shownSteps(app.cat, app.s.plots, q).length;
        return { value: `from:${i}`, group: k === 0 ? 'Copy steps from' : undefined,
          html: `<span>Plot ${i + 1}</span><span class="opt-hint">${n} step${n === 1 ? '' : 's'}${q.cut ? ' · its map’s' : ''}</span>`,
          title: `Replace this plot's steps with a copy of Plot ${i + 1}'s: ${esc(describe(app.cat, q))}` };
      });
    openMenu(anchor, [...items, ...from], { label: 'Add a transform',
      onPick: v => (String(v).startsWith('from:') ? app.copySteps(+String(v).slice(5)) : app.addStep(v)) });
  }

  key(e) {
    // Alt+↑/↓ on a step moves it; arrows inside the Fit radio group.
    const card = e.target.closest('.step');
    if (card && e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
      e.preventDefault(); e.stopPropagation();
      const i = +card.dataset.i, j = i + (e.key === 'ArrowUp' ? -1 : 1);
      const fid = e.target.dataset.fid?.replace(/:\d+$/, `:${j}`);
      if (this.app.moveStep(i, j) && fid) this.app.focusFid(fid);
      return;
    }
    const group = e.target.closest('[role="radiogroup"]');
    if (group && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {
      e.preventDefault(); e.stopPropagation();
      const opts = [...group.querySelectorAll('[role="radio"]')];
      const next = opts[(opts.indexOf(e.target) + 1) % opts.length];
      next.click();
      this.app.focusFid(next.dataset.fid);
    }
  }

  // Drag a step by its grip (P13): the card lifts and follows the pointer, the others slide to show where it will
  // land, an orange line marks the place; release commits the order (the plot and measurements update).
  grip(e) {
    const g = e.target.closest('[data-grip]');
    if (!g || e.button !== 0) return;
    e.preventDefault();
    const list = this.proc.querySelector('.steps'), card = g.closest('.step');
    const cards = [...list.children], from = cards.indexOf(card);
    const rects = cards.map(c => c.getBoundingClientRect()), top0 = list.getBoundingClientRect().top;
    const shift = rects[from].height + STEP_GAP, y0 = e.clientY;
    const line = document.createElement('i');
    line.className = 'drop-line';
    line.hidden = true;
    list.append(line);
    let to = from;
    card.classList.add('dragging');
    list.classList.add('sorting');
    try { g.setPointerCapture(e.pointerId); } catch { /* a pointer that is gone already */ }
    const move = ev => {
      const dy = ev.clientY - y0, mid = rects[from].top + rects[from].height / 2 + dy;
      to = 0;
      rects.forEach((r, k) => { if (k !== from && mid > r.top + r.height / 2) to++; });
      card.style.transform = `translateY(${dy}px) scale(1.015)`;
      cards.forEach((c, k) => {
        if (k === from) return;
        const d = from < to && k > from && k <= to ? -shift : from > to && k >= to && k < from ? shift : 0;
        c.style.transform = d ? `translateY(${d}px)` : '';
      });
      // The line sits in the gap at the edge of the slot where the card will land.
      const y = to > from ? rects[to].bottom - shift + STEP_GAP / 2 : rects[to].top - STEP_GAP / 2;
      line.hidden = to === from;
      line.style.top = `${y - top0 - 1}px`;
    };
    const up = () => {
      g.removeEventListener('pointermove', move); g.removeEventListener('pointerup', up); g.removeEventListener('pointercancel', up);
      line.remove();
      list.classList.remove('sorting');
      card.classList.remove('dragging');
      cards.forEach(c => { c.style.transform = ''; });
      if (to !== from && this.app.moveStep(from, to)) this.app.focusFid(`grip:${to}`);
    };
    g.addEventListener('pointermove', move);
    g.addEventListener('pointerup', up);
    g.addEventListener('pointercancel', up);
  }

  // ── measurements ───────────────────────────────────────────────────
  // Auto / Peak / Dip per plot (R4); on a derivative, zero crossing and max slope (R5). Δ vs raw only when steps are
  // on and the unit is unchanged. No fold since the section menu (right-panel-sections R2).
  renderMeasure() {
    const { data, run, s } = this.app;
    const p = this.plot();
    if (run.two_d && p) { this.renderMeasure2d(p); return; }
    const e = p && data?.byId.get(p.id);
    const title = 'Measurements';
    const sub = p && run.one_d ? `Plot ${s.sel + 1} · ${describe(this.app.cat, p)}` : '';
    const copy = `<button type="button" class="key icon small" data-act="copy-meas" data-fid="copy-meas" title="Copy as tab-separated text" aria-label="Copy measurements">${icons.copy}</button>`;
    const ready = run.one_d && p && e?.ok && (e.measure || e.slope);
    const head = secHead('rt-meas', title, sub, ready ? copy : '');
    if (!run.one_d || !p) { this.meas.innerHTML = head + `<p class="note">Nothing plotted.</p>`; return; }
    if (!ready) { this.meas.innerHTML = head + `<p class="note">${e && !e.ok ? esc(e.why) : 'Measuring…'}</p>`; return; }
    const find = p.find || 'auto';
    const modes = e.slope ? '' : `<div class="seg meas-find" role="radiogroup" aria-label="Find">${[['auto', 'Auto', 'Largest deviation, up or down'], ['peak', 'Peak', 'Highest point'], ['dip', 'Dip', 'Lowest point']]
      .map(([k, t, tip]) => `<button type="button" class="seg-opt${find === k ? ' on' : ''}" role="radio" aria-checked="${find === k}" data-act="find" data-find="${k}" data-fid="find:${k}" title="${tip}">${t}</button>`).join('')}</div>`;
    const rows = this.app.measureRows(), d = this.app.showDelta(e);
    this.meas.innerHTML = head + modes +
      `<table class="meas" id="meas-body"><thead><tr><th scope="col">Measure</th><th scope="col">Value</th>${d ? '<th scope="col">Δ vs raw</th>' : ''}</tr></thead><tbody>
      ${rows.map(r => `<tr><th scope="row">${r.name}</th><td class="mono">${wrapAt(r.value)}</td>${d ? `<td class="mono dim">${wrapAt(r.delta)}</td>` : ''}</tr>`).join('')}
      </tbody></table>
      <p class="note">${esc(this.app.measureNote(e, find))}${data.status === null ? ` Measured on the ${data.written} points so far.` : ''}</p>`;
  }


  // 2D (brief plot-2d §6c): Max / Min and where, and the value at the cursor, for a map; the 1D rows for a cut (at
  // the map cursor, dashes off the map) or an independent plot.
  renderMeasure2d(p) {
    const { data, s } = this.app;
    const e = data?.byId.get(p.id);
    const title = 'Measurements';
    const sub = `Plot ${s.sel + 1} · ${describe(this.app.cat, p)}`;
    const copy = `<button type="button" class="key icon small" data-act="copy-meas" data-fid="copy-meas" title="Copy as tab-separated text" aria-label="Copy measurements">${icons.copy}</button>`;
    const ready = e?.ok && (p.type === 'heat' ? e.map_measure : e.type === 'cut' ? (e.cut_measure || this.app.cat.byId.get(p.x)?.stack)
      : e.type === 'multi' ? e.row_measure : e.stacked ? e.block_measure : e.measure || e.slope);
    const head = secHead('rt-meas', title, sub, ready ? copy : '');
    if (!ready) { this.meas.innerHTML = head + `<p class="note">${e && !e.ok ? esc(e.why) : 'Measuring…'}</p>`; return; }
    if (p.type === 'heat') {
      this.meas.innerHTML = head + `<table class="meas" id="meas-body"><thead><tr><th scope="col">Measure</th><th scope="col">Value</th></tr></thead><tbody>
        ${this.app.mapRows().map(r => `<tr><th scope="row">${r.name}</th><td class="mono">${wrapAt(r.value)}</td></tr>`).join('')}</tbody></table>
        <p class="note">${esc(this.app.whereText())}</p>`;
      return;
    }
    const m = this.app.measureEntry();
    const find = p.find || 'auto';
    const modes = m.slope ? '' : `<div class="seg meas-find" role="radiogroup" aria-label="Find">${[['auto', 'Auto', 'Largest deviation, up or down'], ['peak', 'Peak', 'Highest point'], ['dip', 'Dip', 'Lowest point']]
      .map(([k, t, tip]) => `<button type="button" class="seg-opt${find === k ? ' on' : ''}" role="radio" aria-checked="${find === k}" data-act="find" data-find="${k}" data-fid="find:${k}" title="${tip}">${t}</button>`).join('')}</div>`;
    const rows = this.app.measureRows(), d = !m.off && this.app.showDelta(m);
    const note = m.off ? (e.type === 'cut' && !e.cut_measure ? this.app.whereText() : e.type === 'cut' ? 'Move the cursor over the map to measure its cut.' : this.app.whereText())
      : `${this.app.measureNote(m, find)} ${this.app.whereText()}`;
    this.meas.innerHTML = head + modes +
      `<table class="meas" id="meas-body"><thead><tr><th scope="col">Measure</th><th scope="col">Value</th>${d ? '<th scope="col">Δ vs raw</th>' : ''}</tr></thead><tbody>
      ${rows.map(r => `<tr><th scope="row">${r.name}</th><td class="mono">${wrapAt(r.value)}</td>${d ? `<td class="mono dim">${wrapAt(r.delta)}</td>` : ''}</tr>`).join('')}
      </tbody></table><p class="note">${esc(note)}</p>`;
  }

  // ── pinned cuts (brief plot-2d §6b) ────────────────────────────────
  renderPins() {
    const { s, cat } = this.app;
    const p = this.plot();
    if (!sectionsFor(this.app).includes('pins')) { this.pins.innerHTML = ''; return; }
    if (p?.type !== 'heat') {
      const maps = s.plots.map((q, i) => (q.type === 'heat' ? `Plot ${i + 1}` : null)).filter(Boolean);
      this.pins.innerHTML = `${secHead('rt-pins', 'Pinned cuts', p ? `Plot ${s.sel + 1} · ${describe(cat, p)}` : '')}<p class="note">Pins belong to a map: select ${maps.join(' or ')} to see and edit its pinned cuts.</p>`;
      return;
    }
    const sub = `Plot ${s.sel + 1} · ${describe(cat, p)}`;
    if (!(p.pins || []).length) {
      this.pins.innerHTML = `${secHead('rt-pins', 'Pinned cuts', sub)}<p class="note" id="pins-help" data-fid="pins-help" tabindex="-1">No pins yet. Click the map to pin both cuts; Shift+click pins only the ${esc(dimOf(cat, p.x).name)} cut, Alt+click only the ${esc(dimOf(cat, p.y).name)} cut; Enter pins at the map cursor.</p>`;
      return;
    }
    const X = dimOf(cat, p.x), Y = dimOf(cat, p.y), edit = this.app.ui.pinEdit;
    // One sunken bar per pin (Design reference: a labelled row of fields split by hairlines): the pin's colour and
    // number, its Y and X values (click to type one), and Delete on the right.
    const cell = (q, k, dir) => {
      const d = dir === 'h' ? Y : X, on = !!q[dir], v = d.values[nearestIndex(d.values, q[d.id])];
      const unit = d.unit ? `<span class="pin-unit">${esc(d.unit)}</span>` : '';
      if (edit && edit.k === k && edit.dir === dir) {
        return `<span class="pin-cell editing"><span class="pin-axis">${esc(d.name)}</span><input class="pin-input" data-k="${k}" data-dir="${dir}" data-fid="pin-in:${k}:${dir}" value="${esc(String(+(+v).toPrecision(6)))}" aria-label="${esc(d.name)} of pin ${k + 1}${d.unit ? ` in ${esc(d.unit)}` : ''}" inputmode="decimal">${unit}</span>`;
      }
      return `<button type="button" class="pin-cell${on ? '' : ' dim'}" data-act="pin-edit" data-k="${k}" data-dir="${dir}" data-fid="pin-cell:${k}:${dir}" aria-label="${esc(d.name)} ${esc(fmtNum(v))}${d.unit ? ` ${esc(d.unit)}` : ''} of pin ${k + 1}" title="${on ? 'Click to type a value' : `Not pinned in this direction; click to type a ${esc(d.name)}`}"><span class="pin-axis">${esc(d.name)}</span><span class="pin-val">${esc(fmtNum(v))}${unit}</span></button>`;
    };
    const rows = p.pins.map((q, k) => `<li class="pin-row" data-k="${k}"><span class="pin-name"><i class="pin-dot" style="background:${q.c}"></i>Pin ${k + 1}</span>` +
      `<i class="pin-sep"></i>${cell(q, k, 'h')}<i class="pin-sep"></i>${cell(q, k, 'v')}<i class="pin-sep"></i>` +
      `<button type="button" class="pin-del" data-act="pin-x" data-k="${k}" data-fid="pin-x:${k}" aria-label="Delete pin ${k + 1}" title="Delete pin">${icons.trash}</button></li>`).join('');
    const clear = `<button type="button" class="key small pins-clear" data-act="pins-clear" data-fid="pins-clear">Clear all</button>`;
    this.pins.innerHTML = `${secHead('rt-pins', 'Pinned cuts', sub, clear)}<ul class="pin-list">${rows}</ul>
      <p class="note" id="pins-help" data-fid="pins-help" tabindex="-1">Click the map to pin both cuts; Shift+click pins only the ${esc(X.name)} cut, Alt+click only the ${esc(Y.name)} cut. Near a pinned line: click to unpin, drag to move. Click a value to type it.</p>`;
    const input = this.pins.querySelector('.pin-input');
    if (input) requestAnimationFrame(() => { input.focus(); input.select(); });
  }

  wirePins() {
    const app = this.app;
    this.pins.addEventListener('click', e => {
      const b = e.target.closest('[data-act]');
      if (!b) return;
      const k = +b.dataset.k;
      if (b.dataset.act === 'pins-clear') app.clearPins(app.s.sel);
      else if (b.dataset.act === 'pin-x') app.removePin(app.s.sel, k);
      else if (b.dataset.act === 'pin-edit') { app.ui.pinEdit = { k, dir: b.dataset.dir }; this.renderPins(); }
    });
    const commit = (input, keep) => {
      const k = +input.dataset.k, dir = input.dataset.dir;
      app.ui.pinEdit = null;
      if (!keep || !app.setPinValue(app.s.sel, k, dir, input.value)) this.renderPins();
      app.focusFid(`pin-cell:${k}:${dir}`);
    };
    this.pins.addEventListener('keydown', e => {
      const input = e.target.closest('.pin-input');
      if (!input) return;
      if (e.key === 'Enter') { e.preventDefault(); commit(input, true); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); commit(input, false); }
    });
    this.pins.addEventListener('focusout', e => {
      const input = e.target.closest('.pin-input');
      if (input && app.ui.pinEdit) commit(input, true);
    });
    this.pins.addEventListener('pointerover', e => { const r = e.target.closest('.pin-row'); app.hoverPin(r ? +r.dataset.k : null); });
    this.pins.addEventListener('pointerleave', () => app.hoverPin(null));
  }
}

// A section heading (R2): the first line of the section, its name on the left and the selected plot on the right,
// muted; `extra` (the copy key, Clear all) at the right edge. The menu above names the section, so no centred landmark.
export function secHead(id, name, sub = '', extra = '') {
  return `<header class="rt-head"><h2 class="plot-title" id="${id}">${name}</h2><p class="plot-sub">${sub ? esc(sub) : ''}</p>${extra}</header>`;
}

