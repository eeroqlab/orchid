// The Browse screen: state, the URL hash, polling, clicks and keys. The panes draw themselves from `app`.

import { getJSON, postJSON } from './api.js';
import { Center } from './center.js';
import { esc } from './format.js';
import { Inspector } from './inspector.js';
import { Left } from './left.js';
import { hourOf } from './model.js';
import { ThumbStore } from './thumbs.js';

const POLL_MS = 3000;
const UNDO_MS = 8000;
const EMPTY = { days: [], runs: [], series: [], version: '', state: null };
const SCOPE_KEYS = ['root', 'day', 'fridge', 'type', 'status', 'sort'];

// ── state <-> URL hash ───────────────────────────────────────────────

function readHash() {
  const p = new URLSearchParams(location.hash.slice(1));
  return {
    root: p.get('root'), day: p.get('day'), fridge: p.get('fridge'), type: p.get('type'), status: p.get('status'),
    sel: p.get('sel'), sort: p.get('sort'), open: new Set((p.get('open') || '').split(',').filter(Boolean)),
  };
}

function writeHash(s, root) {
  const p = new URLSearchParams();
  if (root) p.set('root', root);
  for (const k of ['day', 'fridge', 'type', 'status', 'sel', 'sort']) if (s[k]) p.set(k, s[k]);
  if (s.open.size) p.set('open', [...s.open].join(','));
  const h = '#' + p.toString().replace(/%2F/g, '/').replace(/%2C/g, ',');
  if (h !== location.hash) history.replaceState(null, '', h);
}

// Browse ↔ Plot (polish-03 R6), this browser tab only: the Plot tab goes back to the run last opened in Plot, and
// Plot's Browse tab comes back here with the hash (selection, filters) and the scroll as they were.
const LAST_PLOT = 'orchid.plot', LAST_BROWSE = 'orchid.browse';
const lastPlot = () => sessionStorage.getItem(LAST_PLOT);
function keepBrowse() {
  sessionStorage.setItem(LAST_BROWSE, JSON.stringify({ url: location.href, top: center?.scroller.scrollTop || 0 }));
}
function savedTop() {
  try { const b = JSON.parse(sessionStorage.getItem(LAST_BROWSE)); return b && b.url === location.href ? b.top : null; } catch { return null; }
}

// ── the app ──────────────────────────────────────────────────────────

const $ = sel => document.querySelector(sel);
const fromHash = readHash();

const app = {
  roots: [], root: null, index: { ...EMPTY }, runs: [], byPath: new Map(),
  starredList: [], starred: new Set(),
  s: { day: fromHash.day, fridge: fromHash.fridge, type: fromHash.type, status: fromHash.status, sel: fromHash.sel, sort: fromHash.sort, open: fromHash.open },
  thumbs: null,
  rootInfo() { return this.roots.find(r => r.id === this.root); },
  // A root named in a link: its id, or (links made before ids) its position; else the first root.
  resolveRoot(wanted) {
    if (wanted && this.roots.some(r => r.id === wanted)) return wanted;
    if (/^\d+$/.test(wanted || '') && this.roots[+wanted]) return this.roots[+wanted].id;
    return this.roots[0]?.id ?? null;
  },

  set(changes) {
    if ('day' in changes) this.autoDay = false;
    const scope = SCOPE_KEYS.some(k => k in changes && changes[k] !== this.s[k]);
    Object.assign(this.s, changes);
    render();
    if (scope) center.scrollToTop();
  },
  select(path) {
    if (this.s.sel === path) return;
    this.s.sel = path;
    render();
  },
  // `id` is a series, or in an hour group a series within one hour (`<series>@14`, polish-07 L5).
  toggleSeries(id) {
    const open = new Set(this.s.open);
    if (open.has(id)) open.delete(id);
    else {
      open.add(id);
      const m = /^(.*)@(\d+|none)$/.exec(id), base = m ? m[1] : id, hour = m ? m[2] : null;
      const inFold = r => r.series === base && (hour === null || String(hourOf(r) ?? 'none') === hour);
      const latest = this.runs.filter(inFold).sort((a, b) => (b.number ?? 0) - (a.number ?? 0))[0];
      if (latest) this.s.sel = latest.path;
    }
    this.s.open = open;
    render();
  },
  async toggleStar(path, on = !this.starred.has(path)) {
    const list = await postJSON('/api/stars', { root: this.root, path, on });
    this.starredList = list; this.starred = new Set(list);
    render();
  },

  open(path) {
    writeHash(this.s, this.root);
    location.href = `/plot?root=${this.root}&run=${encodeURIComponent(path)}`;
  },
  async switchRoot(id, force = false) {
    if (id === this.root && !force) return;
    this.root = id; this.s = { day: null, fridge: null, type: null, status: null, sel: null, sort: this.s.sort, open: new Set() };
    this.thumbs.reset(id);
    this.index = { ...EMPTY }; this.runs = []; this.byPath = new Map(); this.starredList = []; this.starred = new Set();
    center.scrollToTop();
    await refresh(true);
  },
  openAdd() { left.openAdd(); },
  scrollToHour(h) { center.scrollToHour(h); },
  // R3: the new root goes at the end and opens; its first scan shows.
  async rootAdded(res) {
    this.roots = res.roots;
    const t = left.toast;                          // an Undo still showing is out of date now
    clearTimeout(t._h); t.classList.remove('show'); t.hidden = true;
    left.closeMenu(false);
    await this.switchRoot(res.added.id, true);
    left.focusCard();
  },
  // R5: forget a root (prefs.json only; its stars and thumbnails stay), with Undo for 8 s.
  async removeRoot(id) {
    const wasOpen = id === this.root;
    let res;
    try { res = await postJSON('/api/roots/remove', { id }); }
    catch { this.toast("Couldn't remove this root"); return; }
    const name = this.roots.find(r => r.id === id)?.name || res.removed.path;
    this.roots = res.roots;
    undoToast(name, res, wasOpen);
    if (wasOpen) {
      const next = res.roots[res.at] || res.roots[res.at - 1];
      await this.switchRoot(next ? next.id : null, true);
    } else render();
    // In the open menu, the focus goes to the root now at the removed one's place (or the card, menu closed).
    if (left.menuOpen) (left.items()[Math.min(res.at, left.items().length - 1)] || left.card).focus({ preventScroll: true });
  },
  async undoRemove(res, wasOpen) {
    let back;
    try { back = await postJSON('/api/roots/add', { path: res.removed.path, at: res.at, restore: res.removed }); }
    catch { this.toast("Couldn't put the root back"); return; }
    this.roots = back.roots;
    if (wasOpen) await this.switchRoot(res.removed.id, true);
    else render();
  },
  toast(msg) {
    const t = $('#toast');
    t.textContent = msg; t.classList.add('show');
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove('show'), 1600);
  },
};

app.thumbs = new ThumbStore(paths => {
  center.paint();
  if (paths.includes(app.s.sel)) inspector.render();
});

const leftEl = $('#left'), left = new Left(leftEl, app), center = new Center($('#center'), app), inspector = new Inspector($('#right'), app);

// The dark toast at the bottom of the left pane: "Removed lab/data · Undo", for 8 s or until the next remove.
function undoToast(name, res, wasOpen) {
  const t = left.toast;
  clearTimeout(t._h);
  t.innerHTML = `<span>Removed <span class="mono">${esc(name)}</span></span><button type="button" class="undo" data-fid="undo">Undo</button>`;
  t.hidden = false;
  requestAnimationFrame(() => t.classList.add('show'));
  const hide = () => { t.classList.remove('show'); t._h = setTimeout(() => { t.hidden = true; }, 160); };
  t.querySelector('.undo').addEventListener('click', () => { clearTimeout(t._h); hide(); app.undoRemove(res, wasOpen); });
  t._h = setTimeout(hide, UNDO_MS);
}

function render() {
  // A day the person didn't pick follows the newest day (it can change while the first scan fills in).
  if ((!app.s.day || app.autoDay) && app.index.days.length) { app.s.day = app.index.days[0].day; app.autoDay = true; }
  // A selected run that isn't there is dropped, but only once the root is fully listed: during the first scan
  // (or before the first index) it may simply not be found yet.
  const listed = app.index.state && app.index.state !== 'scanning';
  if (app.s.sel && listed && !app.byPath.has(app.s.sel)) app.s.sel = null;
  writeHash(app.s, app.root);
  left.render();
  restoreFocus(leftEl);
  center.render();
  inspector.render();
  restoreFocus(inspector.el);
  const s = app.s;
  const where = s.day === 'starred' ? 'Starred' : s.day === 'all' ? 'All days' : esc(s.day || '');
  $('#crumbs').innerHTML = !app.root || !s.day ? '<span>Data</span>' : `<span>Data</span><span class="sep">/</span><span class="mono">${where}</span>` +
    (s.day && s.day !== 'all' && s.day !== 'starred' ? `<span class="sep">/</span><span>${s.fridge ? esc(s.fridge) : 'all fridges'}</span>` : '');
  $('#tab-plot').href = lastPlot() || (s.sel ? `/plot?root=${app.root}&run=${encodeURIComponent(s.sel)}` : '/plot');
}

// Re-rendering a pane replaces its buttons; put keyboard focus back on the same control.
let lastFocus = null;
document.addEventListener('focusin', e => { lastFocus = e.target?.dataset?.fid || lastFocus; });
function restoreFocus(container) {
  if (!lastFocus || document.activeElement !== document.body) return;
  const el = container.querySelector(`[data-fid="${CSS.escape(lastFocus)}"]`);
  if (el) el.focus({ preventScroll: true });
}

// The roots (mounted or not, added in another tab) and the open root's index, every 3 s.
async function refresh(full = false) {
  const asked = app.root;
  let roots;
  try { roots = await getJSON('/api/roots'); }
  catch { $('#offline').hidden = false; return; }
  $('#offline').hidden = true;
  if (asked !== app.root) return;                  // switched meanwhile: that switch refreshes
  const changed = JSON.stringify(roots) !== JSON.stringify(app.roots);
  app.roots = roots;
  if (app.root && !roots.some(r => r.id === app.root)) { await app.switchRoot(app.resolveRoot(null), true); return; }
  if (!app.root && roots.length && !left.adder.isOpen) { await app.switchRoot(roots[0].id, true); return; }
  if (!app.root) { app.index = { ...EMPTY }; render(); return; }
  const v = full ? '' : app.index.version;
  let data;
  try { data = await getJSON(`/api/index?root=${encodeURIComponent(app.root)}&v=${encodeURIComponent(v)}`); }
  catch { $('#offline').hidden = false; return; }
  if (asked !== app.root) return;
  if (data.unchanged) { if (changed) render(); return; }
  app.index = data;
  app.runs = data.runs;
  app.byPath = new Map(data.runs.map(r => [r.path, r]));
  app.thumbs.expireRunning(app.byPath);
  app.starredList = await getJSON(`/api/stars?root=${encodeURIComponent(app.root)}`);
  app.starred = new Set(app.starredList);
  render();
}

// ── events ───────────────────────────────────────────────────────────

$('#center').addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  const act = b.dataset.act;
  if (act === 'select') app.select(b.dataset.path);
  else if (act === 'series') app.toggleSeries(b.dataset.series);
  else if (act === 'star') app.toggleStar(b.dataset.path);
  else if (act === 'unstar') app.toggleStar(b.dataset.path, false);
  else if (act === 'add-root') app.openAdd();
  else if (act === 'forget') app.removeRoot(b.dataset.root);
});
$('#center').addEventListener('dblclick', e => {
  const b = e.target.closest('[data-act="select"]');
  if (b) app.open(b.dataset.path);
});
$('#right').addEventListener('click', e => {
  const b = e.target.closest('[data-act]');
  if (!b) return;
  if (b.dataset.act === 'star') app.toggleStar(b.dataset.path);
  else inspector.action(b.dataset.act, app);
});

document.addEventListener('keydown', e => {
  const t = e.target;
  if (/^(INPUT|SELECT|TEXTAREA)$/.test(t.tagName) || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === 'Enter' && t.dataset?.act === 'select') { e.preventDefault(); app.open(t.dataset.path); }
  else if (e.key === 'Enter' && t === document.body && app.s.sel) { e.preventDefault(); app.open(app.s.sel); }
  else if ((e.key === 's' || e.key === 'S') && app.s.sel) { e.preventDefault(); app.toggleStar(app.s.sel); }
});

window.addEventListener('hashchange', () => {
  const h = readHash();
  const id = app.resolveRoot(h.root);
  if (id !== app.root) { app.switchRoot(id); return; }
  app.autoDay = !h.day;
  Object.assign(app.s, { day: h.day, fridge: h.fridge, type: h.type, status: h.status, sel: h.sel, sort: h.sort, open: h.open });
  render();
  center.revealSelected();
});

// ── start ────────────────────────────────────────────────────────────

(async () => {
  app.roots = await getJSON('/api/roots');
  app.root = app.resolveRoot(fromHash.root);
  app.thumbs.root = app.root;
  const top = savedTop();
  await refresh(true);
  if (top) { center.scroller.scrollTop = top; center.paint(); }   // back from Plot: as it was left
  else center.revealSelected();                  // a reload or a shared link shows the selected run
  window.addEventListener('pagehide', keepBrowse);
  setInterval(() => refresh(false), POLL_MS);
  // Back from the Plot page (the browser keeps this page as it was) or back to this tab: previews may have changed,
  // so the thumbnails on screen are asked for again, once now and once after the Plot page's last write has landed.
  const fresher = () => { app.thumbs.refresh(app.s.sel ? [app.s.sel] : []); };
  window.addEventListener('pageshow', e => { if (e.persisted) { fresher(); setTimeout(fresher, 1500); } });
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') fresher(); });
  window.__browse = app;                         // for inspection while debugging
})();
