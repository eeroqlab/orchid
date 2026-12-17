// "Add root…": the last row of the root list, and the panel it opens in place (polish-02 R3, R4). The server
// checks the pasted path (POST /api/roots/check) about 300 ms after typing stops, and at once on paste; Add is
// open only while the check says the folder can be added.

import { postJSON } from './api.js';
import { esc } from './format.js';
import { icons } from './icons.js';

const WAIT_MS = 300;

// What was pasted, tidied the way the server will read it (it also expands ~ and checks the disk).
export function tidy(text) {
  let p = (text || '').trim();
  if (p.length >= 2 && p[0] === p[p.length - 1] && `"'`.includes(p[0])) p = p.slice(1, -1).trim();
  if (/^file:/i.test(p)) {
    try {
      const u = new URL(p);
      p = decodeURIComponent(u.pathname);
      if (u.host && u.host !== 'localhost') p = `\\\\${u.host}${p.replace(/\//g, '\\')}`;
      else if (/^\/[A-Za-z]:/.test(p)) p = p.slice(1).replace(/\//g, '\\');
    } catch { /* leave it as typed */ }
  }
  const win = /^[A-Za-z]:|^\\\\/.test(p);
  if (win && !/^[A-Za-z]:\\$|^\\\\[^\\]+\\[^\\]+\\?$/.test(p)) p = p.replace(/[\\/]+$/, '');
  else if (!win && p.length > 1) p = p.replace(/\/+$/, '');
  return p;
}

// R4: the line under the field. `ok` says whether Add may be pressed.
export function message(r) {
  const err = text => ({ ok: false, err: true, html: `${icons.alert}<span>${esc(text)}</span>` });
  switch (r.code) {
    case 'ok': {
      const runs = `${r.runs}${r.capped ? '+' : ''} run${r.runs === 1 ? '' : 's'}`;
      const days = r.days ? `${r.days} day${r.days === 1 ? '' : 's'}, ` : '';
      return { ok: true, html: `<span class="dot ok" aria-hidden="true"></span><span>${r.kind === 'nas' ? 'NAS' : 'local'} · ${days}${runs} found</span>` };
    }
    case 'empty': return { ok: true, html: '<span>No runs here yet. You can still add it.</span>' };
    case 'missing': case 'not_folder': return err("There's no folder at this path.");
    case 'unreadable': return err("Can't read this folder (permissions).");
    case 'already': return err(`Already a root: ${r.root}`);
    case 'inside': return err(`Inside a root you already have: ${r.root}`);
    case 'contains': return err(`Contains a root you already have: ${r.root}`);
    case 'timeout': return err("This folder didn't answer (network share?).");
    case 'invalid': return { ok: false, html: '' };
    default: return err("Couldn't check this path.");
  }
}

// `onToggle(open, refocus)` (polish-07): the root menu hides its "Add root…" item while the panel is open, and
// takes the focus back when it closes.
export class AddRoot {
  constructor(host, onAdded, { onToggle } = {}) {
    this.onAdded = onAdded; this.onToggle = onToggle;
    host.innerHTML = `
      <button type="button" class="tree-row add-row" data-fid="add-root">${icons.plus}<span class="tr-name">Add root…</span></button>
      <div class="add-panel" hidden>
        <label class="add-label" for="add-field">Paste a folder path</label>
        <input id="add-field" class="add-field mono" type="text" spellcheck="false" autocomplete="off" autocapitalize="off"
          placeholder="/Volumes/lab/data" aria-describedby="add-msg">
        <p class="add-msg" id="add-msg" aria-live="polite"></p>
        <div class="add-btns">
          <button type="button" class="key flat small" data-do="cancel">Cancel</button>
          <button type="button" class="key go small" data-do="add" disabled>Add</button>
        </div>
      </div>`;
    this.row = host.querySelector('.add-row');
    this.panel = host.querySelector('.add-panel');
    this.field = host.querySelector('.add-field');
    this.msg = host.querySelector('.add-msg');
    this.addBtn = host.querySelector('[data-do="add"]');
    this.seq = 0; this.timer = null; this.result = null; this.busy = false;

    this.row.addEventListener('click', () => this.open());
    host.querySelector('[data-do="cancel"]').addEventListener('click', () => this.close());
    this.addBtn.addEventListener('click', () => this.add());
    this.field.addEventListener('input', () => { this.pending(); clearTimeout(this.timer); this.timer = setTimeout(() => this.check(), WAIT_MS); });
    this.field.addEventListener('paste', e => {
      const text = e.clipboardData?.getData('text');
      if (text == null) return;
      e.preventDefault();
      this.field.value = tidy(text);
      clearTimeout(this.timer);
      this.check();
    });
    this.field.addEventListener('keydown', e => {
      if (e.key === 'Enter') { e.preventDefault(); this.add(); }
      else if (e.key === 'Escape') { e.preventDefault(); this.close(); }
    });
    this.panel.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); this.close(); } });
  }

  get isOpen() { return !this.panel.hidden; }

  open() {
    this.row.hidden = true; this.panel.hidden = false;
    this.onToggle?.(true);
    this.field.focus();
    this.field.select();
  }

  close(refocus = true) {
    clearTimeout(this.timer); this.seq++;
    const had = this.panel.contains(document.activeElement);
    this.panel.hidden = true; this.row.hidden = false;
    this.field.value = ''; this.result = null; this.show(null);
    if (this.onToggle) this.onToggle(false, refocus && had);
    else if (refocus && had) this.row.focus({ preventScroll: true });
  }

  pending() { this.result = null; this.addBtn.disabled = true; }

  show(r, checking = false) {
    const m = checking ? { ok: false, html: '<span>Checking…</span>' } : r ? message(r) : { ok: false, html: '' };
    this.msg.innerHTML = m.html;
    this.msg.className = `add-msg ${checking ? 'checking' : ''} ${m.err ? 'err' : ''}`;
    this.field.setAttribute('aria-invalid', m.err ? 'true' : 'false');
    this.addBtn.disabled = !m.ok || checking || this.busy;
  }

  async check() {
    const text = this.field.value, me = ++this.seq;
    if (!text.trim()) { this.result = null; this.show(null); return null; }
    this.show(null, true);
    let r;
    try { r = await postJSON('/api/roots/check', { path: text }); }
    catch { r = { code: 'error' }; }
    if (me !== this.seq) return null;                 // typed again meanwhile
    this.result = { text, r };
    this.show(r);
    return r;
  }

  async add() {
    if (this.busy) return;
    let r = this.result?.text === this.field.value ? this.result.r : null;
    if (!r) { clearTimeout(this.timer); r = await this.check(); }
    if (!r || !message(r).ok) return;
    this.busy = true; this.addBtn.disabled = true;
    try {
      const res = await fetch('/api/roots/add', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path: this.field.value }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) { this.result = null; this.show(body.check || { code: 'error' }); return; }
      this.busy = false;
      this.close(false);
      this.onAdded(body);
    } finally {
      this.busy = false;
      if (this.isOpen && this.result) this.show(this.result.r);
    }
  }
}
