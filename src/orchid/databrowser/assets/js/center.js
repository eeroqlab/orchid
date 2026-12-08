// Center pane: the scope header, then the runs as cards or list rows, grouped by fridge (or <date> · <fridge>).
// Both views are virtualised: the layout is computed as blocks with fixed heights, and only the blocks in view
// (plus about a screen ahead) are in the DOM. Blocks keep their element while their content is unchanged.

import { axisLabel, clock, duration, esc, pct, size } from './format.js';
import { icons } from './icons.js';
import { fridgeCounts, items, scopeRuns, filterRuns, sections, seriesRange, seriesTimes, viewMode, AUTO_LIMIT } from './model.js';
import { drawInto } from './thumbs.js';

const SEC_H = 44, CARD_W = 236, CARD_H = 236, GAP = 16, ROW_H = 52, PAD = 6, SEC_GAP = 14;

function dimBadge(run) { return run.kind === 'monitor' ? 'monitor' : `${run.ndim}D`; }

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

function squares(app, runs) {
  return `<span class="squares">${[...runs].reverse().map(r =>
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

// ── cards ────────────────────────────────────────────────────────────

function runCard(app, it) {
  const r = it.run, rec = app.thumbs.get(r.path), sel = app.s.sel === r.path;
  return `<div class="card-wrap ${it.child ? 'child' : ''} ${sel ? 'selected' : ''}" data-path="${esc(r.path)}">
    <button type="button" class="card" data-act="select" data-path="${esc(r.path)}" data-fid="card:${esc(r.path)}" aria-pressed="${sel}"
      aria-label="Run ${esc(r.id)} ${esc(r.name)}">
      <span class="well thumb" data-thumb="${esc(r.path)}"><span class="badge dim">${dimBadge(r)}</span>${statusBadge(app, r)}</span>
      <span class="l1"><span class="rid mono">${esc(r.id)}</span><span class="rname">${esc(r.name)}</span><span class="rsize mono">${size(rec?.size)}</span></span>
      <span class="l2 mono">${esc(r.grid)}</span>
      <span class="l3"><span class="rreads">${esc(readoutNames(r))}</span><span class="rtime mono">${clock(r.started)} · ${duration(r.dur)}</span></span>
    </button>${star(app, r)}</div>`;
}

function seriesCard(app, it) {
  const r = it.latest, sel = it.runs.some(m => m.path === app.s.sel);
  return `<div class="card-wrap series ${it.open ? 'open' : ''} ${sel ? 'has-sel' : ''}">
    <button type="button" class="card" data-act="series" data-series="${esc(it.id)}" data-fid="${esc(it.key)}" aria-expanded="${it.open}"
      aria-label="${esc(r.name)} × ${it.runs.length}, runs ${esc(seriesRange(it.runs))}">
      <span class="well thumb" data-thumb="${esc(r.path)}"><span class="badge dim">${dimBadge(r)}</span><span class="badge count">× ${it.runs.length}</span>${squares(app, it.runs)}</span>
      <span class="l1"><span class="rid mono">${esc(seriesRange(it.runs))}</span><span class="rname">${esc(r.name)}</span></span>
      <span class="l2 mono">${esc(r.grid)}</span>
      <span class="l3"><span class="rreads">${it.runs.length} runs back to back</span><span class="rtime mono">${timeRange(it.runs)}</span></span>
    </button></div>`;
}

// ── list rows ────────────────────────────────────────────────────────

function runRow(app, it) {
  const r = it.run, rec = app.thumbs.get(r.path), sel = app.s.sel === r.path;
  return `<div class="row-wrap ${it.child ? 'child' : ''} ${sel ? 'selected' : ''}" data-path="${esc(r.path)}">
    <button type="button" class="lrow" data-act="select" data-path="${esc(r.path)}" data-fid="row:${esc(r.path)}" aria-pressed="${sel}" aria-label="Run ${esc(r.id)} ${esc(r.name)}">
      <span class="sdot s-${r.status}"></span><span class="rid mono">${esc(r.id)}</span>
      <span class="well mini thumb" data-thumb="${esc(r.path)}"></span>
      <span class="rmain"><span class="rname">${esc(r.name)}${statusBadge(app, r, 'ibadge')}</span><span class="rgrid mono">${esc(r.grid)}</span></span>
      <span class="rreads">${esc(readoutNames(r))}</span>
      <span class="rtime mono">${clock(r.started)} · ${duration(r.dur)}</span>
      <span class="rsize mono">${size(rec?.size)}</span>
    </button>${star(app, r)}</div>`;
}

function seriesRow(app, it) {
  const r = it.latest, sel = it.runs.some(m => m.path === app.s.sel);
  return `<div class="row-wrap series ${sel ? 'has-sel' : ''}">
    <button type="button" class="lrow" data-act="series" data-series="${esc(it.id)}" data-fid="${esc(it.key)}" aria-expanded="${it.open}">
      <span class="chev ${it.open ? 'open' : ''}">${icons.chevron}</span><span class="rid mono range">${esc(seriesRange(it.runs))}</span>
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
  return `<div class="scan card-flat" role="status">
      <div class="scan-top"><p class="scan-title">Scanning <span class="mono">${esc(app.rootInfo()?.name || '')}</span>…</p>
        <p class="scan-count mono">${n} run${n === 1 ? '' : 's'}</p></div>
      <div class="scan-bar" aria-hidden="true"><i></i></div>
      <p class="st-hint">Days fill in as they're found. You can browse what's listed already.</p></div>`;
}

// ── the pane ─────────────────────────────────────────────────────────

export class Center {
  constructor(el, app) {
    this.el = el; this.app = app;
    el.innerHTML = `<div class="center-head"></div><div class="center-scroll" tabindex="-1"><div class="vspace"></div></div>`;
    this.head = el.querySelector('.center-head');
    this.scroller = el.querySelector('.center-scroll');
    this.space = el.querySelector('.vspace');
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
      this.head.innerHTML = ''; this.sections = []; this.missing = [];
      this.layout();
      return;
    }
    const scoped = scopeRuns(app.runs, s, app.starred);
    const shown = filterRuns(scoped, s);
    this.mode = viewMode(app.prefs.view, shown.length);
    this.sections = sections(shown, s);
    const missing = s.day === 'starred' ? app.starredList.filter(p => !app.byPath.has(p)) : [];
    this.missing = missing;
    const title = s.day === 'starred' ? 'Starred' : !s.day || s.day === 'all' ? 'All days' : `${s.day}${s.fridge ? ` / ${s.fridge}` : ''}`;
    const fr = fridgeCounts(scoped).map(([f, n]) => `${esc(f)} ${n}`).join(' · ');
    const hidden = scoped.length !== shown.length ? ` · ${shown.length} shown` : '';
    const pref = app.prefs.view;
    const note = pref === 'auto' ? `Auto · list above ${AUTO_LIMIT} runs` : `${pref === 'grid' ? 'Cards' : 'List'} · click again for auto`;
    this.head.innerHTML = `
      <div class="ch-title"><h1>${esc(title)}</h1><p class="meta mono">${scoped.length} run${scoped.length === 1 ? '' : 's'}${fr ? ' · ' + fr : ''}${hidden}</p></div>
      <div class="ch-tools">
        <span class="view-note">${note}</span>
        <div class="seg well" role="group" aria-label="View">
          <button type="button" class="seg-b ${this.mode === 'grid' ? 'on' : ''} ${pref === 'grid' ? 'forced' : ''}" data-act="view" data-view="grid" data-fid="view:grid" aria-pressed="${this.mode === 'grid'}" title="Cards">${icons.grid}</button>
          <button type="button" class="seg-b ${this.mode === 'list' ? 'on' : ''} ${pref === 'list' ? 'forced' : ''}" data-act="view" data-view="list" data-fid="view:list" aria-pressed="${this.mode === 'list'}" title="List">${icons.list}</button>
        </div>
        <label class="sort key">${icons.sort}<select data-act="sort" data-fid="sort" aria-label="Sort">
          <option value="" ${!s.sort ? 'selected' : ''}>Run ID, newest first</option>
          <option value="oldest" ${s.sort === 'oldest' ? 'selected' : ''}>Run ID, oldest first</option>
          <option value="started" ${s.sort === 'started' ? 'selected' : ''}>Start time</option>
        </select></label>
      </div>`;
    this.layout();
  }

  layout() {
    const app = this.app, blocks = [];
    const width = Math.max(200, this.scroller.clientWidth - 8);
    const cols = Math.max(1, Math.floor((width + GAP) / (CARD_W + GAP)));
    this.cols = cols;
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
    for (const sec of this.sections) {
      const n = sec.runs.length;
      const label = `${sec.multiDay ? `${sec.day} · ` : ''}${sec.fridge} · ${n} run${n === 1 ? '' : 's'}` +
        (sec.samples.length ? ` · sample${sec.samples.length > 1 ? 's' : ''} ${sec.samples.join(', ')}` : '');
      blocks.push({ key: `sec:${sec.key}`, kind: 'section', y, h: SEC_H, label });
      y += SEC_H;
      const its = items(sec, app.s, app.s.open);
      if (this.mode === 'grid') {
        for (let i = 0; i < its.length; i += cols) {
          const row = its.slice(i, i + cols);
          blocks.push({ key: `cards:${sec.key}:${row[0].key}:${cols}`, kind: 'cards', y, h: CARD_H, items: row });
          y += CARD_H + GAP;
        }
      } else {
        blocks.push({ key: `panel:${sec.key}`, kind: 'panel', y, h: its.length * ROW_H + 2 * PAD });
        y += PAD;
        its.forEach((it, i) => {
          blocks.push({ key: `row:${it.key}`, kind: 'row', y, h: ROW_H, item: it, first: i === 0, last: i === its.length - 1 });
          y += ROW_H;
        });
        y += PAD;
      }
      y += SEC_GAP;
    }
    if (this.missing.length) {
      blocks.push({ key: 'sec:missing', kind: 'section', y, h: SEC_H, label: `missing · ${this.missing.length} starred run${this.missing.length === 1 ? '' : 's'} not found` });
      y += SEC_H;
      blocks.push({ key: 'panel:missing', kind: 'panel', y, h: this.missing.length * ROW_H + 2 * PAD });
      y += PAD;
      for (const p of this.missing) { blocks.push({ key: `miss:${p}`, kind: 'missing', y, h: ROW_H, path: p }); y += ROW_H; }
      y += PAD + SEC_GAP;
    }
    this.blocks = blocks;
    this.space.style.height = `${y}px`;
    this.paint();
  }

  sig(b) {
    const app = this.app, rec = p => app.thumbs.get(p)?.at || 0;
    const runSig = r => [r.path, r.status, r.written, app.s.sel === r.path, app.starred.has(r.path), rec(r.path)].join('|');
    if (b.kind === 'cards') return b.items.map(it => it.kind === 'series'
      ? `S${it.open}${it.runs.map(runSig).join(',')}` : `R${it.child}${runSig(it.run)}`).join(';');
    if (b.kind === 'row') {
      const it = b.item;
      return `${b.first}${b.last}` + (it.kind === 'series' ? `S${it.open}${it.runs.map(runSig).join(',')}` : `R${it.child}${runSig(it.run)}`);
    }
    return b.label || b.kind;
  }

  html(b) {
    const app = this.app;
    if (b.kind === 'section') return `<h2 class="sec-head">${esc(b.label)}</h2>`;
    if (b.kind === 'empty') return `<div class="well empty">No runs match these filters.</div>`;
    if (b.kind === 'state') return stateHtml(app, this.state);
    if (b.kind === 'scanning') return scanHtml(app);
    if (b.kind === 'panel') return '';
    if (b.kind === 'cards') return b.items.map(it => it.kind === 'series' ? seriesCard(app, it) : runCard(app, it)).join('');
    if (b.kind === 'row') return b.item.kind === 'series' ? seriesRow(app, b.item) : runRow(app, b.item);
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
        el.className = `blk blk-${b.kind}${b.first ? ' first' : ''}${b.last ? ' last' : ''}`;
        if (b.kind === 'cards') el.style.gridTemplateColumns = `repeat(${this.cols}, minmax(0, 1fr))`;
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
      const its = b.kind === 'cards' ? b.items : b.kind === 'row' ? [b.item] : [];
      // A series shows its latest run's thumbnail but its total size, so it needs every run's record; latest first.
      for (const it of its) out.push(...(it.kind === 'series'
        ? [it.latest.path, ...it.runs.map(r => r.path).filter(p => p !== it.latest.path)] : [it.run.path]));
    }
    return out;
  }

  scrollToTop() { this.scroller.scrollTop = 0; }

  // Scroll the selected run's card or row into view, if it is not already (a reload, a shared link, Back).
  revealSelected() {
    const sel = this.app.s.sel;
    if (!sel) return;
    const has = it => it.kind === 'series' ? it.runs.some(r => r.path === sel) : it.run.path === sel;
    const rows = this.blocks.filter(b => (b.kind === 'cards' ? b.items : b.kind === 'row' ? [b.item] : []).some(has));
    const b = rows.find(r => (r.kind === 'row' ? r.item : r.items.find(has)).kind !== 'series') || rows[0];
    if (!b) return;
    const top = this.scroller.scrollTop, vh = this.scroller.clientHeight;
    if (b.y >= top && b.y + b.h <= top + vh) return;
    // From its section heading when both fit on screen, else with a third of a screen above it.
    const head = this.blocks.filter(x => x.kind === 'section' && x.y <= b.y).pop();
    this.scroller.scrollTop = Math.max(0, head && b.y + b.h - head.y <= vh * 0.9 ? head.y - 4 : b.y - vh / 3);
    this.paint();
  }
}
