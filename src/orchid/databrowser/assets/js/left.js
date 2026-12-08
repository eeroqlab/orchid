// Left pane: data roots (with "Add root…" and remove), quick access (Starred), the day -> fridge tree, type and
// status chips, the watching note. The pane is built once from stable parts: the root rows are redrawn only when
// they change (so hover and the add panel survive the 3 s poll), the rest on every render.

import { esc, STATUS_LABEL } from './format.js';
import { icons } from './icons.js';
import { counts, scopeRuns, STATUSES } from './model.js';

const row = (fid, cls, inner, attrs = '') =>
  `<button type="button" class="tree-row ${cls}" data-fid="${esc(fid)}" ${attrs}>${inner}</button>`;

// The pane's fixed parts; `renderLeft` fills them.
export function buildLeft(el) {
  el.innerHTML = `
    <div class="pane-body">
      <h2 class="label" id="roots-label">Data root</h2>
      <div class="tree roots" role="group" aria-labelledby="roots-label"></div>
      <div class="add-host"></div>
      <div class="left-rest"></div>
    </div>
    <div class="lp-toast" role="status" aria-live="polite" hidden></div>`;
  return {
    roots: el.querySelector('.roots'), add: el.querySelector('.add-host'),
    rest: el.querySelector('.left-rest'), toast: el.querySelector('.lp-toast'),
  };
}

// R2: icon, parent/folder name, then the status dot (NAS only) and the kind; × to forget the root.
// An unmounted share says "offline" here (B1: "not mounted" cut the name at 236 px); the tooltip says why.
function rootRow(r, open) {
  const nas = r.kind === 'nas', off = nas && !r.reachable;
  const kind = nas ? (r.reachable ? 'NAS' : 'offline') : 'local';
  const tip = esc(r.path) + (off ? '&#10;Not mounted' : '');
  const dot = nas ? `<span class="dot ${r.reachable ? 'ok' : 'off'}" aria-hidden="true"></span>` : '';
  return `<div class="root-row ${open ? 'open' : ''} ${off ? 'off' : ''}">` +
    row(`root:${r.id}`, open ? 'sunken' : '',
      `${nas ? icons.server : icons.drive}<span class="tr-name mono">${esc(r.name)}</span>` +
      `<span class="tr-kind">${dot}<span class="tr-sub">${kind}</span></span>`,
      `data-act="root" data-root="${esc(r.id)}" aria-pressed="${open}" title="${tip}" ` +
      `aria-label="${esc(r.name)}, ${kind}" aria-keyshortcuts="Delete"`) +
    `<button type="button" class="root-x" data-act="forget" data-root="${esc(r.id)}" data-fid="forget:${esc(r.id)}" ` +
    `title="Forget this root. The folder is not touched." aria-label="Forget ${esc(r.name)}">${icons.x}</button></div>`;
}

export function renderLeft(parts, app) {
  const { s } = app, runs = app.runs;
  const scoped = scopeRuns(runs, s, app.starred);
  const c = counts(scoped, s);

  const roots = app.roots.map(r => rootRow(r, r.id === app.root)).join('');
  if (parts.roots._html !== roots) { parts.roots.innerHTML = roots; parts.roots._html = roots; }

  if (!app.roots.length) { parts.rest.innerHTML = ''; return; }

  const starredCount = app.starredList.length;
  const quick = row('starred', s.day === 'starred' ? 'selected' : '',
    `<span class="ic-star">${icons.starFilled}</span><span class="tr-name">Starred</span><span class="count mono">${starredCount}</span>`,
    `data-act="day" data-day="starred" aria-pressed="${s.day === 'starred'}"`);

  let days = row('day:all', s.day === 'all' ? 'selected' : '',
    `<span class="tr-name">All days</span><span class="count mono">${runs.length}</span>`,
    `data-act="day" data-day="all" aria-pressed="${s.day === 'all'}"`);
  for (const d of app.index.days) {
    // One sunken row at a time: the day while no fridge is picked, else the fridge (its day stays open, flat).
    const sel = s.day === d.day, here = sel && !s.fridge;
    days += row(`day:${d.day}`, here ? 'selected' : '',
      `<span class="chev ${sel ? 'open' : ''}">${icons.chevron}</span><span class="tr-name mono">${esc(d.day)}</span><span class="count mono">${d.count}</span>`,
      `data-act="day" data-day="${esc(d.day)}" aria-expanded="${sel}" aria-pressed="${here}"`);
    if (sel) for (const f of d.fridges) {
      const on = s.fridge === f.fridge;
      days += row(`fridge:${d.day}/${f.fridge}`, `child ${on ? 'selected' : ''}`,
        `<span class="tr-name">${esc(f.fridge)}</span><span class="count mono">${f.count}</span>`,
        `data-act="fridge" data-fridge="${esc(f.fridge)}" aria-pressed="${on}"`);
    }
  }

  const chip = (group, value, label, n, dot = '') =>
    `<button type="button" class="chip ${(s[group] || 'all') === value ? 'on' : ''}" data-fid="${group}:${value}" data-act="${group}" data-value="${value}" ` +
    `aria-pressed="${(s[group] || 'all') === value}">${dot}${label}<span class="count mono">${n ?? 0}</span></button>`;
  const types = chip('type', 'all', 'All', c.type.all) + chip('type', 'sweep', 'Sweep', c.type.sweep) + chip('type', 'monitor', 'Monitor', c.type.monitor);
  const present = new Set(runs.map(r => r.status));
  const statuses = chip('status', 'all', 'All', c.status.all) + STATUSES
    .filter(st => ['completed', 'stopped', 'error'].includes(st) || present.has(st))
    .map(st => chip('status', st, STATUS_LABEL[st], c.status[st], `<span class="sdot s-${st}"></span>`)).join('');

  const note = app.index.note ? `<p class="note warn">${esc(app.index.note)}</p>` : '';
  const state = app.index.state, name = esc(app.rootInfo()?.name || '');
  const watch = state === 'missing'
    ? `<span class="dot off"></span><p><span class="mono">${name}</span> doesn't answer. Checking again every few seconds.</p>`
    : `<span class="dot ok pulse"></span><p>Watching <span class="mono">${name}</span>. New runs appear as they start; a run with no <span class="mono">status</span> yet shows as <b>running</b>.</p>`;
  // B2: Days, Type and Status only while the open root lists runs (not offline, missing, empty or still at 0).
  const filters = runs.length ? `
      <h2 class="label">Days</h2><div class="tree">${days}</div>
      <h2 class="label">Type</h2><div class="chips">${types}</div>
      <h2 class="label">Status</h2><div class="chips">${statuses}</div>` : '';
  parts.rest.innerHTML = `
      <h2 class="label">Quick access</h2><div class="tree">${quick}</div>${filters}
      <div class="watch well">${watch}${note}</div>`;
}

// Clicks in the left pane, turned into state changes.
export function leftClick(e, app) {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act, s = app.s;
  if (act === 'root') app.switchRoot(b.dataset.root);
  else if (act === 'forget') app.removeRoot(b.dataset.root);
  else if (act === 'day') app.set({ day: b.dataset.day, fridge: null });
  else if (act === 'fridge') app.set({ fridge: s.fridge === b.dataset.fridge ? null : b.dataset.fridge });
  else if (act === 'type' || act === 'status') app.set({ [act]: b.dataset.value === 'all' ? null : b.dataset.value });
}

// Delete (or Backspace, the Mac's delete key) on a focused root row forgets that root.
export function leftKey(e, app) {
  const b = e.target.closest?.('[data-act="root"], [data-act="forget"]');
  if (!b || (e.key !== 'Delete' && e.key !== 'Backspace') || e.metaKey || e.ctrlKey || e.altKey) return;
  e.preventDefault();
  app.removeRoot(b.dataset.root);
}
