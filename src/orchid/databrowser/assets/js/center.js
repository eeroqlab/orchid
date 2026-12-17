// Center pane: the scope header, then the runs as list rows. One day (or one fridge of it) is grouped by start
// hour (polish-07 L5); Starred and All days by <date> · <fridge>. The list is the only view (polish-04 L1). It is
// virtualised: the layout is computed as blocks with fixed heights, and only the blocks in view (plus about a
// screen ahead) are in the DOM. Blocks keep their element while their content is unchanged. The list is one card;
// each group's heading is a row inside it (polish-07 follow-up), and the heading of the group at the top stays
// pinned while its rows scroll (a copy drawn over the list, the same size, pushed up by the next one).

import { axisLabel, clock, duration, esc, fridgeColour, pct, size } from './format.js';
import { icons } from './icons.js';
import { byHour, fridgeCounts, items, scopeRuns, filterRuns, sections, seriesRange, seriesTimes, thin } from './model.js';
import { drawInto } from './thumbs.js';

// A group heading is a 34 px row inside the list card, with no gap around it; rows are 60 px for the 120 × 40
// preview strip (L2). The card has no inner padding, so rows reach its edges (B5).
const SEC_H = 34, ROW_H = 60, CARD_Y = 4;
// The pinned heading is the heading row itself, drawn at the top: it takes over as soon as the heading reaches
// the top edge, and the next heading pushes it out 1:1.
const PIN_H = SEC_H;

function secHead(b) {
  return `<h2 class="sec-head${b.hourly ? ' hour' : ''}"><span class="sec-name${b.hourly ? ' mono' : ''}">${esc(b.name)}</span><span class="sec-meta">${esc(b.meta)}</span></h2>`;
}

// B8: the sort choices, in menu order. `value` is what the URL keeps.
const SORTS = [
  { value: '', label: 'Newest first', hint: 'run ID' },
  { value: 'oldest', label: 'Oldest first', hint: 'run ID' },
  { value: 'started', label: 'Start time', hint: 'newest first' },
];

function written(app, run) {
  if (run.written !== null && run.written !== undefined) return run.written;
  const rec = app.thumbs.get(run.path);
  return rec ? rec.written : null;
}

function statusBadge(app, run, cls = 'badge') {
  if (run.status === 'completed') return '';
  const w = written(app, run);
  const text = run.status + (w !== null && w !== undefined && run.kind !== 'monitor' ? ` · ${pct(w)}` : '');
  return `<span class="${cls} status s-${run.status}">${esc(text)}</span>`;
}

function readoutNames(run) { return run.readouts.map(r => r.name).join(' · '); }

function star(app, run, extra = '') {
  const on = app.starred.has(run.path);
  return `<button type="button" class="star ${on ? 'on' : ''} ${extra}" data-act="star" data-path="${esc(run.path)}" data-fid="star:${esc(run.path)}" ` +
    `aria-pressed="${on}" aria-label="${on ? 'Unstar' : 'Star'} run ${esc(run.id)}" title="${on ? 'Unstar' : 'Star'} (S)">${on ? icons.starFilled : icons.star}</button>`;
}

// One line of squares, oldest to newest. A long series (polish-07: ×40 in an hour) shows its newest 5 and `+N`,
// whose tooltip counts the rest by status.
const SQ_MAX = 6;
function squares(app, runs) {
  const shown = runs.length > SQ_MAX ? runs.slice(0, SQ_MAX - 1) : runs, rest = runs.slice(shown.length);
  const by = {};
  for (const r of rest) by[r.status] = (by[r.status] || 0) + 1;
  const more = rest.length ? `<span class="sq-more mono" title="${rest.length} earlier: ${esc(Object.entries(by).map(([k, v]) => `${v} ${k}`).join(', '))}">+${rest.length}</span>` : '';
  return `<span class="squares">${more}${[...shown].reverse().map(r =>
    `<i class="sq s-${r.status} ${app.s.sel === r.path ? 'sel' : ''}" title="${esc(r.id)} · ${esc(r.status)}"></i>`).join('')}</span>`;
}

function timeRange(runs) {
  const [a, b] = seriesTimes(runs);
  return a ? (clock(a) === clock(b) ? clock(a) : `${clock(a)}–${clock(b)}`) : '—';
}

function seriesSize(app, runs) {
  let total = 0;
  for (const r of runs) { const rec = app.thumbs.get(r.path); if (!rec || rec.size == null) return '—'; total += rec.size; }
  return size(total);
}

// ── list rows ────────────────────────────────────────────────────────

// L5: with all fridges of a day in one list, each row says its fridge under its ID (icon in the fridge colour).
const fridgeTag = f => `<span class="rfr"><span class="fr-ic" style="color:${fridgeColour(f)}">${icons.fridgeSmall}</span>${esc(f)}</span>`;
const ridCell = (id, fridge, cls = '') => fridge === undefined ? `<span class="rid mono ${cls}">${esc(id)}</span>`
  : `<span class="rid-cell"><span class="rid mono ${cls}">${esc(id)}</span>${fridgeTag(fridge)}</span>`;
const selbar = '<span class="selbar" aria-hidden="true"></span>';

function runRow(app, it, fr) {
  const r = it.run, rec = app.thumbs.get(r.path), sel = app.s.sel === r.path;
  return `<div class="row-wrap ${it.child ? 'child' : ''} ${sel ? 'selected' : ''}" data-path="${esc(r.path)}">${sel ? selbar : ''}
    <button type="button" class="lrow" data-act="select" data-path="${esc(r.path)}" data-fid="row:${esc(r.path)}" aria-pressed="${sel}" aria-label="Run ${esc(r.id)} ${esc(r.name)}${fr ? `, ${esc(r.fridge)}` : ''}">
      <span class="sdot s-${r.status}"></span>${ridCell(r.id, fr ? r.fridge : undefined)}
      <span class="well mini thumb" data-thumb="${esc(r.path)}"></span>
      <span class="rmain"><span class="rname">${esc(r.name)}${statusBadge(app, r, 'ibadge')}</span><span class="rgrid mono">${esc(r.grid)}</span></span>
      <span class="rreads">${esc(readoutNames(r))}</span>
      <span class="rtime mono">${clock(r.started)} · ${duration(r.dur)}</span>
      <span class="rsize mono">${size(rec?.size)}</span>
    </button>${star(app, r)}</div>`;
}

function seriesRow(app, it, fr) {
  const r = it.latest, sel = it.runs.some(m => m.path === app.s.sel);
  return `<div class="row-wrap series ${sel ? 'has-sel' : ''}">
    <button type="button" class="lrow" data-act="series" data-series="${esc(it.id)}" data-fid="${esc(it.key)}" aria-expanded="${it.open}">
      <span class="chev ${it.open ? 'open' : ''}">${icons.chevron}</span>${ridCell(seriesRange(it.runs), fr ? r.fridge : undefined, 'range')}
      <span class="well mini thumb" data-thumb="${esc(r.path)}"></span>
      <span class="rmain"><span class="rname">${esc(r.name)}<span class="ibadge count">× ${it.runs.length}</span></span><span class="rgrid mono">${esc(r.grid)}</span></span>
      <span class="rreads">${squares(app, it.runs)}</span>
      <span class="rtime mono">${timeRange(it.runs)}</span>
      <span class="rsize mono">${seriesSize(app, it.runs)}</span>
    </button></div>`;
}

function missingRow(path) {
  return `<div class="row-wrap missing"><div class="lrow"><span class="sdot"></span><span class="rid mono">${esc(path.split('/').pop())}</span>
    <span class="rmain"><span class="rname">missing</span><span class="rgrid mono">${esc(path)}</span></span></div>
    <button type="button" class="key small" data-act="unstar" data-path="${esc(path)}" data-fid="unstar:${esc(path)}">Unstar</button></div>`;
}

// ── root states (polish-02 R6) ───────────────────────────────────────

const STATE_H = 320, SCAN_H = 132;
const WHOLE = new Set(['missing', 'empty', 'noroots']);       // states that replace the list

function stateHtml(app, state) {
  const r = app.rootInfo(), name = esc(r?.name || ''), path = `<p class="st-path mono">${esc(r?.path || '')}</p>`;
  if (state === 'noroots') return `<div class="state">
      <h1 class="st-title">Add a data root</h1>
      <p class="st-hint">Paste the folder that holds your <span class="mono">&lt;date&gt;</span> folders, local or on the NAS.</p>
      <button type="button" class="key go" data-act="add-root" data-fid="center-add">${icons.plus}Add root…</button></div>`;
  if (state === 'missing' && r?.kind === 'nas') return `<div class="state">
      <h1 class="st-title"><span class="dot off" aria-hidden="true"></span><span><span class="mono">${name}</span> isn't mounted</span></h1>
      <p class="st-hint">Connect to the share (Finder: Go › Connect to Server; Windows: open the drive in Explorer). Runs appear here by themselves once it's back.</p>
      ${path}</div>`;
  if (state === 'missing') return `<div class="state">
      <h1 class="st-title"><span><span class="mono">${name}</span> isn't there any more</span></h1>
      ${path}
      <button type="button" class="key" data-act="forget" data-root="${esc(r?.id || '')}" data-fid="center-forget">Forget this root</button></div>`;
  return `<div class="state">
      <h1 class="st-title">No runs in this folder yet</h1>
      <p class="st-hint">Runs are saved as <span class="mono">&lt;date&gt;/&lt;fridge&gt;/&lt;run&gt;/vault.zarr</span>. They'll appear here as they start.</p>
      ${path}</div>`;
}

function scanHtml(app) {
  const n = app.runs.length;
  return `<div class="scan" role="status">
      <div class="scan-top"><p class="scan-title">Scanning <span class="mono">${esc(app.rootInfo()?.name || '')}</span>…</p>
        <p class="scan-count mono">${n} run${n === 1 ? '' : 's'}</p></div>
      <div class="scan-bar" aria-hidden="true"><i></i></div>
      <p class="st-hint">Days fill in as they're found. You can browse what's listed already.</p></div>`;
}

// ── the pane ─────────────────────────────────────────────────────────

export class Center {
  constructor(el, app) {
    this.el = el; this.app = app;
    // The tools are built once and updated in place, so the sort menu stays open (and focused) through a re-render.
    el.innerHTML = `<div class="center-head">
        <div class="ch-title"><h1></h1><p class="meta"></p></div>
        <div class="ch-tools">
          <div class="sortbox">
            <button type="button" class="key sort-key" data-fid="sort" aria-haspopup="listbox" aria-expanded="false" aria-controls="sort-menu"
              aria-label="Sort">${icons.sort}<span class="sort-label"></span><span class="sort-chev">${icons.chevDown}</span></button>
            <div class="sort-menu" id="sort-menu" role="listbox" aria-label="Sort" hidden>${SORTS.map((o, i) =>
              `<div class="sort-opt" role="option" tabindex="-1" id="sort-opt-${i}" data-value="${o.value}"><span class="sort-check">${icons.check}</span>` +
              `<span class="sort-name">${o.label}</span><span class="sort-hint">${o.hint}</span></div>`).join('')}</div>
          </div>
        </div>
      </div><div class="center-scroll" tabindex="-1"><div class="pin" aria-hidden="true"><div class="pin-in"></div></div><div class="vspace"></div></div>`;
    this.head = el.querySelector('.center-head');
    this.titleEl = el.querySelector('.ch-title h1'); this.metaEl = el.querySelector('.ch-title .meta');
    this.sortKey = el.querySelector('.sort-key'); this.sortMenu = el.querySelector('.sort-menu');
    this.sortOpts = [...el.querySelectorAll('.sort-opt')];
    this.wireSort();
    this.scroller = el.querySelector('.center-scroll');
    this.space = el.querySelector('.vspace');
    this.pin = el.querySelector('.pin'); this.pinIn = el.querySelector('.pin-in');
    this.nodes = new Map();                      // block key -> {el, sig}
    this.blocks = [];
    this.sections = []; this.missing = [];       // the resize observer can fire before the first index arrives
    this.scroller.addEventListener('scroll', () => this.paint(), { passive: true });
    new ResizeObserver(() => this.layout()).observe(this.scroller);
  }

  // Recompute what is shown, then the layout.
  render() {
    const app = this.app, s = app.s;
    this.state = app.roots.length ? app.index.state : 'noroots';
    if (WHOLE.has(this.state)) {
      this.head.hidden = true; this.closeSort(false); this.sections = []; this.missing = [];
      this.layout();
      return;
    }
    const scoped = scopeRuns(app.runs, s, app.starred);
    const shown = filterRuns(scoped, s);
    this.sections = sections(shown, s);
    const missing = s.day === 'starred' ? app.starredList.filter(p => !app.byPath.has(p)) : [];
    this.missing = missing;
    this.showFridge = byHour(s) && !s.fridge;       // L5: all fridges of one day in one list
    const title = s.day === 'starred' ? 'Starred' : !s.day || s.day === 'all' ? 'All days' : `${s.day}${s.fridge ? ` / ${s.fridge}` : ''}`;
    const fr = fridgeCounts(scoped).map(([f, n]) => `${esc(f)} ${n}`).join(' · ');
    const hidden = scoped.length !== shown.length ? ` · ${shown.length} shown` : '';
    this.head.hidden = false;
    this.titleEl.textContent = title;
    this.metaEl.textContent = `${scoped.length} run${scoped.length === 1 ? '' : 's'}${fr ? ' · ' + fr : ''}${hidden}`;
    // Grouped by hour (a day or a fridge), runs go by start time whatever the sort: the menu offers Newest first and
    // Oldest first, both "by start time", and Start time (the same as Newest first there) is left out.
    const hourly = byHour(s);
    let cur = SORTS.find(o => o.value === (s.sort || '')) || SORTS[0];
    if (hourly && cur.value === 'started') cur = SORTS[0];
    this.sortKey.querySelector('.sort-label').textContent = cur.label;
    this.sortKey.setAttribute('aria-label', `Sort: ${cur.label}${hourly ? ', by start time' : ''}`);
    this.sortOpts.forEach((o, i) => {
      const on = o.dataset.value === cur.value;
      o.classList.toggle('on', on);
      o.setAttribute('aria-selected', String(on));
      o.hidden = hourly && SORTS[i].value === 'started';
      o.querySelector('.sort-hint').textContent = hourly ? 'by start time' : SORTS[i].hint;
    });
    this.layout();
  }

  layout() {
    const app = this.app, blocks = [];
    let y = 4;
    if (WHOLE.has(this.state)) {
      const r = app.rootInfo();
      blocks.push({ key: `state:${this.state}`, kind: 'state', y, h: STATE_H, label: `${this.state}|${r?.id}|${r?.name}|${r?.kind}` });
      y += STATE_H;
    } else if (this.state === 'scanning') {
      blocks.push({ key: 'scanning', kind: 'scanning', y, h: SCAN_H, label: `scan|${app.rootInfo()?.name}|${app.runs.length}` });
      y += SCAN_H + 8;
    } else if (this.state && !this.sections.length && !this.missing.length) {
      blocks.push({ key: 'empty', kind: 'empty', y, h: 120 });
      y += 120;
    }
    // One card for every group: headings and rows inside it, the card behind them (drawn first).
    const cardAt = blocks.length, cardY = y = Math.max(y, CARD_Y);
    let lastRow = null;
    for (const sec of this.sections) {
      const n = sec.runs.length, hourly = 'hour' in sec;
      const name = hourly ? (sec.hour === null ? 'no start time' : `${String(sec.hour).padStart(2, '0')}:00`)
        : `${sec.multiDay ? `${sec.day} · ` : ''}${sec.fridge}`;
      const meta = `${thin(n)} run${n === 1 ? '' : 's'}` +
        (sec.samples.length ? ` · sample${sec.samples.length > 1 ? 's' : ''} ${sec.samples.join(', ')}` : '');
      blocks.push({ key: `sec:${sec.key}`, kind: 'section', y, h: SEC_H, name, meta, hourly, hour: sec.hour,
        top: y === cardY, label: `${name}|${meta}|${hourly}|${y === cardY}` });
      y += SEC_H;
      const its = items(sec, app.s, app.s.open);
      its.forEach((it, i) => {
        // `last`: the group's last row, no hairline under it (the next heading has its own); `end`: the card's last.
        lastRow = { key: `row:${it.key}`, kind: 'row', y, h: ROW_H, item: it, first: false, last: i === its.length - 1 };
        blocks.push(lastRow);
        y += ROW_H;
      });
    }
    if (this.missing.length) {
      const meta = `${this.missing.length} starred run${this.missing.length === 1 ? '' : 's'} not found`;
      blocks.push({ key: 'sec:missing', kind: 'section', y, h: SEC_H, name: 'missing', meta, top: y === cardY, label: `missing|${meta}|${y === cardY}` });
      y += SEC_H;
      this.missing.forEach((p, i) => {
        lastRow = { key: `miss:${p}`, kind: 'missing', y, h: ROW_H, path: p, last: i === this.missing.length - 1 };
        blocks.push(lastRow);
        y += ROW_H;
      });
    }
    if (y > cardY) {
      if (lastRow) lastRow.end = true;
      blocks.splice(cardAt, 0, { key: 'card', kind: 'panel', y: cardY, h: y - cardY });
      y += 14;
    }
    this.blocks = blocks;
    this.space.style.height = `${y}px`;
    this.paint();
  }

  sig(b) {
    const app = this.app, rec = p => app.thumbs.get(p)?.at || 0;
    const runSig = r => [r.path, r.status, r.written, app.s.sel === r.path, app.starred.has(r.path), rec(r.path)].join('|');
    if (b.kind === 'row') {
      const it = b.item;
      return `${b.first}${b.last}${b.end}${this.showFridge}` + (it.kind === 'series' ? `S${it.open}${it.runs.map(runSig).join(',')}` : `R${it.child}${runSig(it.run)}`);
    }
    return b.kind === 'missing' ? `${b.path}|${b.last}|${b.end}` : b.label || b.kind;
  }

  html(b) {
    const app = this.app;
    if (b.kind === 'section') return secHead(b);
    if (b.kind === 'empty') return `<div class="well empty">No runs match these filters.</div>`;
    if (b.kind === 'state') return stateHtml(app, this.state);
    if (b.kind === 'scanning') return scanHtml(app);
    if (b.kind === 'panel') return '';
    if (b.kind === 'row') return b.item.kind === 'series' ? seriesRow(app, b.item, this.showFridge) : runRow(app, b.item, this.showFridge);
    if (b.kind === 'missing') return missingRow(b.path);
    return '';
  }

  // Put the blocks in view (and about a screen ahead) into the DOM.
  paint() {
    const top = this.scroller.scrollTop, vh = this.scroller.clientHeight || 800;
    const lo = top - vh * 0.25, hi = top + vh * 2;
    const focusId = document.activeElement?.dataset?.fid;
    const keep = new Set();
    for (const b of this.blocks) {
      if (b.y + b.h < lo || b.y > hi) continue;
      keep.add(b.key);
      const sig = this.sig(b);
      let node = this.nodes.get(b.key);
      if (!node || node.sig !== sig) {
        const el = document.createElement('div');
        el.className = `blk blk-${b.kind}${b.first ? ' first' : ''}${b.last ? ' last' : ''}${b.end ? ' end' : ''}`;
        el.innerHTML = this.html(b);
        if (node) node.el.replaceWith(el); else this.space.appendChild(el);
        node = { el, sig };
        this.nodes.set(b.key, node);
        this.drawThumbs(el);
      }
      node.el.style.transform = `translateY(${b.y}px)`;
      node.el.style.height = `${b.h}px`;
    }
    for (const [key, node] of this.nodes) if (!keep.has(key)) { node.el.remove(); this.nodes.delete(key); }
    this.paintPin(top);
    // Keep DOM order = visual order, so Tab and screen readers go top to bottom.
    const order = this.blocks.filter(b => keep.has(b.key)).map(b => this.nodes.get(b.key).el);
    if (order.some((el, i) => this.space.children[i] !== el)) for (const el of order) this.space.appendChild(el);
    if (focusId && document.activeElement === document.body) {
      const again = this.space.querySelector(`[data-fid="${CSS.escape(focusId)}"]`);
      if (again) again.focus({ preventScroll: true });
    }
    this.app.thumbs.want(this.visiblePaths(lo, hi));
  }

  drawThumbs(el) {
    for (const well of el.querySelectorAll('[data-thumb]')) {
      const run = this.app.byPath.get(well.dataset.thumb), rec = this.app.thumbs.get(well.dataset.thumb);
      drawInto(well, rec?.thumb, run ? written(this.app, run) : null);
    }
  }

  // Run paths whose thumbnails the blocks between lo and hi show, top to bottom.
  visiblePaths(lo, hi) {
    const out = [];
    for (const b of this.blocks) {
      if (b.y + b.h < lo || b.y > hi) continue;
      const its = b.kind === 'row' ? [b.item] : [];
      // A series shows its latest run's thumbnail but its total size, so it needs every run's record; latest first.
      for (const it of its) out.push(...(it.kind === 'series'
        ? [it.latest.path, ...it.runs.map(r => r.path).filter(p => p !== it.latest.path)] : [it.run.path]));
    }
    return out;
  }

  // The heading of the group under the top edge, pinned there until the next heading pushes it up.
  paintPin(top) {
    const secs = this.blocks.filter(b => b.kind === 'section');
    let cur = null, next = null;
    for (const b of secs) { if (b.y <= top) cur = b; else { next = b; break; } }
    if (!cur || top < cur.y) { this.pin.hidden = true; return; }
    this.pin.hidden = false;
    const html = secHead(cur);
    if (this.pinIn._html !== html) { this.pinIn.innerHTML = html; this.pinIn._html = html; }
    const push = next ? Math.min(0, next.y - top - PIN_H) : 0;
    this.pinIn.style.transform = `translateY(${push}px)`;
  }

  // L3: a strip bar was clicked: the group of that hour at the top (or the nearest hour that has runs).
  scrollToHour(h) {
    const secs = this.blocks.filter(b => b.kind === 'section' && b.hourly && b.hour !== null);
    if (!secs.length) return;
    const b = secs.find(x => x.hour === h) || secs.reduce((a, x) => (Math.abs(x.hour - h) < Math.abs(a.hour - h) ? x : a));
    this.scroller.scrollTop = b === secs[0] ? 0 : b.y;
    this.paint();
  }

  scrollToTop() { this.scroller.scrollTop = 0; }

  // ── the sort menu (B8) ─────────────────────────────────────────────

  get sortIsOpen() { return !this.sortMenu.hidden; }

  openSort() {
    this.sortMenu.hidden = false;
    this.sortKey.setAttribute('aria-expanded', 'true');
    this.sortKey.classList.add('pressed');
    (this.visibleSorts().find(o => o.classList.contains('on')) || this.visibleSorts()[0]).focus();
  }

  visibleSorts() { return this.sortOpts.filter(o => !o.hidden); }

  closeSort(refocus = true) {
    if (!this.sortIsOpen) return;
    this.sortMenu.hidden = true;
    this.sortKey.setAttribute('aria-expanded', 'false');
    this.sortKey.classList.remove('pressed');
    if (refocus) this.sortKey.focus();
  }

  pickSort(opt) {
    this.closeSort();
    this.app.set({ sort: opt.dataset.value || null });
  }

  wireSort() {
    this.sortKey.addEventListener('click', () => (this.sortIsOpen ? this.closeSort() : this.openSort()));
    this.sortKey.addEventListener('keydown', e => {
      if (['Enter', ' ', 'ArrowDown'].includes(e.key)) { e.preventDefault(); e.stopPropagation(); this.openSort(); }
    });
    this.sortMenu.addEventListener('click', e => { const o = e.target.closest('.sort-opt'); if (o) this.pickSort(o); });
    this.sortMenu.addEventListener('keydown', e => {
      const opts = this.visibleSorts(), i = opts.indexOf(document.activeElement);
      e.stopPropagation();                              // S, Enter: not the page's shortcuts while the menu is open
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const n = opts.length, next = (i < 0 ? 0 : i + (e.key === 'ArrowDown' ? 1 : -1) + n) % n;
        opts[next].focus();
      } else if (e.key === 'Home' || e.key === 'End') {
        e.preventDefault(); opts[e.key === 'Home' ? 0 : opts.length - 1].focus();
      } else if ((e.key === 'Enter' || e.key === ' ') && i >= 0) {
        e.preventDefault(); this.pickSort(opts[i]);
      } else if (e.key === 'Escape') {
        e.preventDefault(); this.closeSort();
      } else if (e.key === 'Tab') {
        this.closeSort(false);
      }
    });
    document.addEventListener('pointerdown', e => {
      if (this.sortIsOpen && !e.target.closest('.sortbox')) this.closeSort(false);
    });
  }

  // Scroll the selected run's row into view, if it is not already (a reload, a shared link, Back).
  revealSelected() {
    const sel = this.app.s.sel;
    if (!sel) return;
    const has = it => it.kind === 'series' ? it.runs.some(r => r.path === sel) : it.run.path === sel;
    const rows = this.blocks.filter(b => b.kind === 'row' && has(b.item));
    const b = rows.find(r => r.item.kind !== 'series') || rows[0];
    if (!b) return;
    const top = this.scroller.scrollTop, vh = this.scroller.clientHeight;
    if (b.y >= top && b.y + b.h <= top + vh) return;
    // From its section heading when both fit on screen, else with a third of a screen above it.
    const head = this.blocks.filter(x => x.kind === 'section' && x.y <= b.y).pop();
    this.scroller.scrollTop = Math.max(0, head && b.y + b.h - head.y <= vh * 0.9 ? head.y : b.y - vh / 3);
    this.paint();
  }
}
