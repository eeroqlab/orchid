// Left pane (polish-07): the root card and its menu (switch, Add root…, Remove with Undo), Starred and All days,
// the days list (Today, Yesterday, weekdays, then dates; a 24-hour activity strip under each; a day opens to its
// fridges), the Go to date popover, and the Show tracks (Type, Status) at the bottom.
//
// The pane is built once. Each part is redrawn only when its markup changes, so hover, the open menu, the add
// panel and the days list's scroll survive the 3 s poll. Which days are open is kept per root for the session.

import { AddRoot } from './addroot.js';
import { esc, fridgeColour, STATUS_LABEL } from './format.js';
import { icons } from './icons.js';
import { addDays, counts, dayLabel, earlierText, localToday, monthGrid, scopeRuns, STATUSES, stripBars, thin } from './model.js';

const PAGE = 14;                                 // days drawn at first, and added each time the list reaches its end
const STRIP_H = 12;                              // the activity strip's tallest bar, px
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const isDay = d => /^\d{4}-\d{2}-\d{2}$/.test(d || '');
const selbar = '<span class="selbar" aria-hidden="true"></span>';
const plural = (n, w) => `${thin(n)} ${w}${n === 1 ? '' : 's'}`;

// Set innerHTML only when it changed (keeps hover, focus and scroll through the poll); a focused control inside
// gets the focus back on its new self (by data-fid), so arrows and Enter in the tree keep their place.
function put(el, html) {
  if (el._html === html) return false;
  const a = document.activeElement, fid = a && el.contains(a) ? a.dataset?.fid : null;
  el.innerHTML = html; el._html = html;
  if (fid) el.querySelector(`[data-fid="${CSS.escape(fid)}"]`)?.focus({ preventScroll: true });
  return true;
}

export class Left {
  constructor(el, app) {
    this.el = el; this.app = app;
    el.innerHTML = `
      <div class="lp">
        <div class="lp-top">
          <div class="rootbox">
            <button type="button" class="root-card" data-fid="root-card" aria-haspopup="menu" aria-expanded="false" aria-controls="root-menu">
              <span class="rc-tile"></span><span class="rc-text"><span class="rc-name mono"></span><span class="rc-sub"></span></span>
              <span class="rc-chev">${icons.upDown}</span>
            </button>
            <div class="root-pop" hidden>
              <div class="rm-list" id="root-menu" role="menu" aria-label="Data roots"></div>
              <div class="add-host"></div>
            </div>
          </div>
          <div class="places" role="group" aria-label="Places"></div>
          <div class="days-head" hidden>
            <h2 class="label" id="days-label">Days</h2>
            <button type="button" class="key goto" data-act="goto" data-fid="goto" aria-haspopup="dialog" aria-expanded="false">${icons.calendarSmall}Go to date</button>
          </div>
        </div>
        <div class="lp-days"><div class="days-tree" role="tree" aria-labelledby="days-label"></div><div class="days-more"></div></div>
        <div class="lp-show"></div>
      </div>
      <div class="lp-toast" role="status" aria-live="polite" hidden></div>`;
    const q = sel => el.querySelector(sel);
    this.card = q('.root-card'); this.pop = q('.root-pop'); this.list = q('.rm-list');
    this.places = q('.places'); this.daysHead = q('.days-head'); this.gotoKey = q('.goto');
    this.scroll = q('.lp-days'); this.tree = q('.days-tree'); this.more = q('.days-more');
    this.show = q('.lp-show'); this.toast = q('.lp-toast');
    this.adder = new AddRoot(q('.add-host'), res => app.rootAdded(res), { onToggle: (open, refocus) => this.addToggled(open, refocus) });
    this.forRoot = undefined; this.openDays = null; this.limit = PAGE; this.gp = null;

    el.addEventListener('click', e => this.click(e));
    el.addEventListener('keydown', e => this.key(e));
    this.scroll.addEventListener('scroll', () => {
      const sc = this.scroll;
      if (this.hasMore() && sc.scrollTop + sc.clientHeight >= sc.scrollHeight - 48) this.loadMore();
    }, { passive: true });
    document.addEventListener('pointerdown', e => {
      if (!this.pop.hidden && !e.target.closest('.rootbox')) this.closeMenu(false);
      if (this.gp && !this.gp.contains(e.target) && !this.gotoKey.contains(e.target)) this.closeGoto(false);
    });
    window.addEventListener('resize', () => this.closeGoto(false));
  }

  // ── state kept per root for the session ────────────────────────────

  syncRoot() {
    const root = this.app.root;
    if (this.forRoot === root) return;
    this.forRoot = root; this.limit = PAGE;
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(`orchid.days.${root}`)); } catch { /* none */ }
    this.openDays = Array.isArray(saved) ? new Set(saved) : null;
    this.closeGoto(false);
  }

  saveOpen() {
    if (this.openDays) sessionStorage.setItem(`orchid.days.${this.forRoot}`, JSON.stringify([...this.openDays]));
  }

  setOpen(day, open) {
    if (!this.openDays) this.openDays = new Set();
    if (open) this.openDays.add(day); else this.openDays.delete(day);
    this.saveOpen();
  }

  hasMore() { return this.app.index.days.length > this.limit; }
  loadMore() { this.limit += PAGE; this.render(); }

  // ── drawing ─────────────────────────────────────────────────────────

  render() {
    const app = this.app, s = app.s, days = app.index.days;
    this.syncRoot();
    if (days.length && !this.openDays) {             // first look at this root in this tab: Today open
      const today = localToday();
      this.openDays = new Set([days.some(d => d.day === today) ? today : isDay(s.day) ? s.day : days[0].day]);
      this.saveOpen();
    }
    // A fridge chosen elsewhere (a link, Back) shows inside its open day; a day closed by hand stays closed.
    const chosen = `${s.day}|${s.fridge}`;
    if (chosen !== this.chosen && isDay(s.day) && s.fridge && !this.openDays?.has(s.day)) this.setOpen(s.day, true);
    this.chosen = chosen;
    const at = days.findIndex(d => d.day === s.day);
    if (at >= this.limit) this.limit = Math.ceil((at + 1) / PAGE) * PAGE;

    this.renderCard();
    put(this.list, app.roots.map(r => this.rootItem(r)).join('') +
      `<div class="rm-item rm-add" role="menuitem" tabindex="-1" data-act="add" data-fid="add-root"${this.adder.isOpen ? ' hidden' : ''}>` +
      `${icons.plus}<span class="rm-name">Add root…</span></div>`);

    if (!app.root) { put(this.places, ''); this.daysHead.hidden = true; put(this.tree, ''); put(this.more, ''); put(this.show, ''); return; }
    const place = (day, icon, label, n) => {
      const on = s.day === day;
      return `<button type="button" class="tree-row place${on ? ' selected' : ''}" data-act="day" data-day="${day}" data-fid="day:${day}" ` +
        `aria-pressed="${on}">${selbar}${icon}<span class="tr-name">${label}</span><span class="count mono">${thin(n)}</span></button>`;
    };
    put(this.places, place('starred', icons.star, 'Starred', app.starredList.length) + place('all', icons.calendar, 'All days', app.runs.length));

    // B2: Days and Show only while the open root lists runs (not offline, missing, empty or still at 0).
    const any = app.runs.length > 0;
    this.daysHead.hidden = !any;
    put(this.tree, any ? this.daysHtml() : '');
    const later = days.slice(this.limit).map(d => d.day).filter(isDay);
    put(this.more, any && this.hasMore()
      ? `<button type="button" class="earlier" data-act="more" data-fid="more-days">Earlier: ${later.length ? earlierText(later[0], later[later.length - 1]) : '…'} ↓</button>` : '');
    put(this.show, any ? this.showHtml() : '');
    if (this.gp) this.drawGoto();
  }

  renderCard() {
    const app = this.app, r = app.rootInfo(), n = app.roots.length;
    let tile, name, sub, tip, label;
    if (!r) {
      tile = icons.folder; name = 'No data root'; sub = 'Add one to start'; tip = ''; label = 'Data roots: none. Add root';
    } else {
      const nas = r.kind === 'nas', off = nas && !r.reachable, kind = nas ? (r.reachable ? 'NAS' : 'offline') : 'local';
      tile = nas ? icons.server : icons.drive; name = esc(r.name);
      sub = `${nas ? `<span class="dot ${off ? 'off' : 'ok'}" aria-hidden="true"></span>` : ''}<span>${kind} · ${n} root${n === 1 ? '' : 's'}</span>`;
      tip = r.path + (off ? '\nNot mounted' : '');
      label = `Data root: ${r.name}, ${kind}. ${n} root${n === 1 ? '' : 's'}`;
      this.card.classList.toggle('off', off);
    }
    const html = `${tile}|${name}|${sub}`;
    if (this.card._html !== html) {
      this.card._html = html;
      this.card.querySelector('.rc-tile').innerHTML = tile;
      this.card.querySelector('.rc-name').innerHTML = name;
      this.card.querySelector('.rc-sub').innerHTML = sub;
    }
    this.card.title = tip;
    this.card.setAttribute('aria-label', label);
  }

  // R2 in the menu: icon, name, kind (with the status dot for a NAS), ✓ for the open one, Remove on hover.
  rootItem(r) {
    const cur = r.id === this.app.root, nas = r.kind === 'nas', off = nas && !r.reachable;
    const kind = nas ? (r.reachable ? 'NAS' : 'offline') : 'local';
    const dot = nas ? `<span class="dot ${r.reachable ? 'ok' : 'off'}" aria-hidden="true"></span>` : '';
    return `<div class="rm-item${off ? ' off' : ''}" role="menuitemradio" aria-checked="${cur}" tabindex="-1" data-act="root" ` +
      `data-root="${esc(r.id)}" data-fid="root:${esc(r.id)}" title="${esc(r.path)}${off ? '&#10;Not mounted' : ''}" ` +
      `aria-label="${esc(r.name)}, ${kind}" aria-keyshortcuts="Delete">` +
      `<span class="rm-ic">${nas ? icons.server : icons.drive}</span><span class="rm-name mono">${esc(r.name)}</span>` +
      `<span class="rm-kind">${dot}${kind}</span><span class="rm-tick">${cur ? icons.check : ''}</span>` +
      `<button type="button" class="rm-x" tabindex="-1" data-act="forget" data-root="${esc(r.id)}" ` +
      `title="Remove from this list. The folder is not touched." aria-label="Remove ${esc(r.name)}">Remove</button></div>`;
  }

  daysHtml() {
    const app = this.app, s = app.s, today = localToday();
    const days = app.index.days.slice(0, this.limit);
    // The one item Tab lands on: the selected day or fridge, else the first day.
    const tabDay = days.some(d => d.day === s.day) ? s.day : days[0]?.day;
    let html = '';
    for (const d of days) {
      const { name, date } = dayLabel(d.day, today);
      const open = !!this.openDays?.has(d.day), sel = s.day === d.day && !s.fridge;
      const bars = stripBars(d.hours || new Array(24).fill(0)).map(b =>
        `<span class="hb" data-hour="${b.h}" title="${b.tip}"><i${b.n ? '' : ' class="z"'} style="height:${b.n ? Math.max(2, Math.round(b.f * STRIP_H)) : 1}px"></i></span>`).join('');
      const fridges = open ? `<div class="fridges" role="group">${d.fridges.map(f => {
        const on = s.day === d.day && s.fridge === f.fridge;
        return `<div class="tree-row fr${on ? ' selected' : ''}" role="treeitem" aria-level="2" aria-selected="${on}" ` +
          `tabindex="${on ? 0 : -1}" data-act="fridge" data-day="${esc(d.day)}" data-fridge="${esc(f.fridge)}" data-fid="fridge:${esc(d.day)}/${esc(f.fridge)}" ` +
          `aria-label="${esc(f.fridge)}, ${plural(f.count, 'run')}">${selbar}<span class="fr-ic" style="color:${fridgeColour(f.fridge)}">${icons.fridge}</span>` +
          `<span class="tr-name">${esc(f.fridge)}</span><span class="count mono">${thin(f.count)}</span></div>`;
      }).join('')}</div>` : '';
      const tab = d.day === tabDay && !(s.day === d.day && s.fridge && open);
      html += `<div class="day${open ? ' open' : ''}" role="treeitem" aria-level="1" aria-expanded="${open}" aria-selected="${sel}" ` +
        `tabindex="${tab ? 0 : -1}" data-day="${esc(d.day)}" data-fid="day:${esc(d.day)}" aria-label="${esc(name)}${date ? ' ' + date : ''}, ${plural(d.count, 'run')}">` +
        `<div class="day-row${sel ? ' selected' : ''}" data-act="day" data-day="${esc(d.day)}">${selbar}` +
        `<span class="day-line"><span class="chev${open ? ' open' : ''}" data-act="toggle" data-day="${esc(d.day)}">${icons.treeChev}</span>` +
        `<span class="day-name">${esc(name)}</span><span class="day-date mono">${esc(date)}</span><span class="count mono">${thin(d.count)}</span></span>` +
        `<span class="strip" data-day="${esc(d.day)}">${bars}</span></div>${fridges}</div>`;
    }
    return html;
  }

  showHtml() {
    const app = this.app, s = app.s;
    const c = counts(scopeRuns(app.runs, s, app.starred), s);
    const seg = (group, value, inner, label, title = '') => {
      const on = (s[group] || 'all') === value;
      return `<button type="button" class="tseg${on ? ' on' : ''}" role="radio" aria-checked="${on}" tabindex="${on ? 0 : -1}" ` +
        `data-act="${group}" data-value="${value}" data-fid="${group}:${value}" aria-label="${label}"${title ? ` title="${title}"` : ''}>${inner}</button>`;
    };
    const n = v => `<span class="count mono">${thin(v ?? 0)}</span>`;
    const types = seg('type', 'all', `All${n(c.type.all)}`, `All types, ${plural(c.type.all, 'run')}`) +
      seg('type', 'sweep', `Sweep${n(c.type.sweep)}`, `Sweep, ${plural(c.type.sweep ?? 0, 'run')}`) +
      seg('type', 'monitor', `Monitor${n(c.type.monitor)}`, `Monitor, ${plural(c.type.monitor ?? 0, 'run')}`);
    const present = new Set(app.runs.map(r => r.status));
    const statuses = seg('status', 'all', 'All', `All statuses, ${plural(c.status.all, 'run')}`) + STATUSES
      .filter(st => ['completed', 'stopped', 'error'].includes(st) || present.has(st))
      .map(st => seg('status', st, `<span class="sdot s-${st}"></span>${n(c.status[st])}`,
        `${STATUS_LABEL[st]}, ${plural(c.status[st] ?? 0, 'run')}`, STATUS_LABEL[st])).join('');
    const note = app.index.note ? `<p class="note warn">${esc(app.index.note)}</p>` : '';
    return `<h2 class="label" id="show-label">Show</h2>
      <div class="track" role="radiogroup" aria-label="Type">${types}</div>
      <div class="track" role="radiogroup" aria-label="Status">${statuses}</div>${note}`;
  }

  // ── the root menu (L1) ──────────────────────────────────────────────

  get menuOpen() { return !this.pop.hidden; }

  openMenu(focus = true) {
    this.pop.hidden = false;
    this.card.setAttribute('aria-expanded', 'true');
    this.card.classList.add('pressed');
    if (focus) (this.list.querySelector('[aria-checked="true"]') || this.items()[0])?.focus();
  }

  closeMenu(refocus = true) {
    if (!this.menuOpen) return;
    if (this.adder.isOpen) this.adder.close(false);
    this.pop.hidden = true;
    this.card.setAttribute('aria-expanded', 'false');
    this.card.classList.remove('pressed');
    if (refocus) this.card.focus();
  }

  items() { return [...this.list.querySelectorAll('.rm-item:not([hidden])')]; }

  openAdd() { this.openMenu(false); this.adder.open(); }

  addToggled(open, refocus) {
    const add = this.list.querySelector('.rm-add');
    if (add) add.hidden = open;
    this.list._html = null;                       // the next render redraws the item as it now is
    if (!open && refocus) this.list.querySelector('.rm-add')?.focus();
  }

  focusCard() { this.card.focus({ preventScroll: true }); }

  // ── the days tree (L3) ──────────────────────────────────────────────

  treeItems() { return [...this.tree.querySelectorAll('[role="treeitem"]')]; }

  focusItem(el) {
    if (!el) return;
    for (const t of this.treeItems()) t.tabIndex = t === el ? 0 : -1;
    el.focus();
  }

  // A click (or Enter) on a day chooses it and opens it, or closes it when it is open.
  chooseDay(day) {
    this.setOpen(day, !this.openDays?.has(day));
    this.app.set({ day, fridge: null });
  }

  toggleDay(day, open = !this.openDays?.has(day)) {
    this.setOpen(day, open);
    this.render();
  }

  // Go to a day: draw down to it, open it, select it, and bring it into view.
  goToDay(day, hour = null) {
    const i = this.app.index.days.findIndex(d => d.day === day);
    if (i < 0) return;
    if (i >= this.limit) this.limit = Math.ceil((i + 1) / PAGE) * PAGE;
    this.setOpen(day, true);
    this.app.set({ day, fridge: null });
    if (hour !== null) this.app.scrollToHour(hour);
    const item = this.tree.querySelector(`.day[data-day="${CSS.escape(day)}"]`);
    item?.scrollIntoView({ block: 'nearest' });
    return item;
  }

  // ── Go to date (L4) ─────────────────────────────────────────────────

  openGoto() {
    const days = this.app.index.days.map(d => d.day).filter(isDay);
    if (!days.length) return;
    const s = this.app.s;
    this.gpMonth = (isDay(s.day) ? s.day : days[0]).slice(0, 7);
    this.gp = document.createElement('div');
    this.gp.className = 'goto-pop';
    this.gp.setAttribute('role', 'dialog');
    this.gp.setAttribute('aria-label', 'Go to date');
    document.body.append(this.gp);
    this.gp.addEventListener('click', e => this.gotoClick(e));
    this.gp.addEventListener('keydown', e => this.gotoKeyDown(e));
    this.gotoKey.setAttribute('aria-expanded', 'true');
    this.gotoKey.classList.add('pressed');
    this.drawGoto();
    this.placeGoto();
    (this.gp.querySelector('.gp-day.chosen:not(:disabled)') || this.gp.querySelector('.gp-day:not(:disabled)'))?.focus();
  }

  // The popover fits inside the left pane, as the root menu does: the pane's content width (its padding left free,
  // so it never covers the pane's edge), from the pane's left, under the Go to date key. The cells shrink with it.
  placeGoto() {
    if (!this.gp) return;
    const pane = this.el.closest('.pane') || this.el, pr = pane.getBoundingClientRect(), r = this.gotoKey.getBoundingClientRect();
    const lp = this.el.querySelector('.lp'), inset = lp ? parseFloat(getComputedStyle(lp).paddingLeft) || 14 : 14;
    const w = Math.max(0, pr.width - 2 * inset);
    this.gp.style.width = `${w}px`;
    this.gp.style.left = `${pr.left + inset + scrollX}px`;
    this.gp.style.top = `${r.bottom + 6 + scrollY}px`;
  }

  closeGoto(refocus = true) {
    if (!this.gp) return;
    this.gp.remove(); this.gp = null;
    this.gotoKey.setAttribute('aria-expanded', 'false');
    this.gotoKey.classList.remove('pressed');
    if (refocus) this.gotoKey.focus();
  }

  drawGoto() {
    const app = this.app, month = this.gpMonth, today = localToday();
    const runs = new Map(app.index.days.filter(d => isDay(d.day)).map(d => [d.day, d.count]));
    const all = [...runs.keys()].sort();
    const first = all[0].slice(0, 7), last = all[all.length - 1].slice(0, 7);
    const cells = monthGrid(month);
    const max = Math.max(0, ...cells.filter(c => c.inMonth).map(c => runs.get(c.day) || 0));
    const [y, m] = month.split('-').map(Number);
    let grid = '';
    for (const c of cells) {
      if (!c.inMonth) { grid += '<span class="gp-blank"></span>'; continue; }
      const n = runs.get(c.day) || 0, a = n && max ? 0.12 + 0.88 * n / max : 0;
      const cls = `gp-day${c.day === app.s.day ? ' chosen' : ''}${c.day === today ? ' today' : ''}`;
      const tip = `${c.day} · ${n ? plural(n, 'run') : 'no runs'}`;
      grid += `<button type="button" class="${cls}" data-day="${c.day}" title="${tip}" aria-label="${tip}"${n ? '' : ' disabled'}` +
        `${a ? ` style="background:rgba(201,201,195,${a.toFixed(3)})"` : ''}>${+c.day.slice(8)}</button>`;
    }
    const focused = document.activeElement?.closest?.('.goto-pop') ? document.activeElement.dataset.day || document.activeElement.dataset.m : null;
    this.gp.innerHTML = `<div class="gp-head">
        <button type="button" class="gp-nav" data-m="-1" aria-label="Previous month"${month <= first ? ' disabled' : ''}>${icons.monthPrev}</button>
        <span class="gp-month" aria-live="polite">${MONTHS[m - 1]} ${y}</span>
        <button type="button" class="gp-nav" data-m="1" aria-label="Next month"${month >= last ? ' disabled' : ''}>${icons.monthNext}</button></div>
      <div class="gp-week" aria-hidden="true">${['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'].map(w => `<span>${w}</span>`).join('')}</div>
      <div class="gp-grid">${grid}</div>`;
    if (focused) this.gp.querySelector(`[data-day="${focused}"], [data-m="${focused}"]`)?.focus();
  }

  shiftMonth(step) {
    const [y, m] = this.gpMonth.split('-').map(Number), d = new Date(Date.UTC(y, m - 1 + step, 1));
    this.gpMonth = d.toISOString().slice(0, 7);
    this.drawGoto();
  }

  gotoClick(e) {
    const nav = e.target.closest('.gp-nav'), day = e.target.closest('.gp-day');
    if (nav && !nav.disabled) this.shiftMonth(+nav.dataset.m);
    else if (day && !day.disabled) this.pickDate(day.dataset.day);
  }

  pickDate(day) {
    this.closeGoto(false);
    const item = this.goToDay(day);
    if (item) { this.focusItem(item); item.scrollIntoView({ block: 'nearest' }); }
  }

  gotoKeyDown(e) {
    e.stopPropagation();
    if (e.key === 'Escape') { e.preventDefault(); this.closeGoto(); return; }
    if (e.key === 'Tab') {                         // keep Tab inside the popover
      const f = [...this.gp.querySelectorAll('button:not(:disabled)')];
      const i = f.indexOf(document.activeElement);
      e.preventDefault();
      f[(i + (e.shiftKey ? -1 : 1) + f.length) % f.length]?.focus();
      return;
    }
    const cur = document.activeElement?.dataset?.day;
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key];
    if (!cur || !step) {
      if (e.key === 'PageUp' || e.key === 'PageDown') { e.preventDefault(); this.shiftMonth(e.key === 'PageUp' ? -1 : 1); }
      return;
    }
    e.preventDefault();
    // The next day with runs that way, up to a year off; across a month edge the grid turns with it.
    const has = new Set(this.app.index.days.map(x => x.day));
    let d = cur, k = 0;
    do { d = addDays(d, step); } while (!has.has(d) && ++k < 366);
    if (!has.has(d)) return;
    if (d.slice(0, 7) !== this.gpMonth) { this.gpMonth = d.slice(0, 7); this.drawGoto(); }
    this.gp.querySelector(`.gp-day[data-day="${d}"]`)?.focus();
  }

  // ── clicks and keys ─────────────────────────────────────────────────

  click(e) {
    const app = this.app;
    if (e.target.closest('.root-card')) { this.menuOpen ? this.closeMenu() : this.openMenu(); return; }
    const bar = e.target.closest('.hb');
    if (bar) { this.goToDay(bar.closest('.strip').dataset.day, +bar.dataset.hour); return; }
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'forget') { e.stopPropagation(); app.removeRoot(b.dataset.root); }
    else if (act === 'root') { this.closeMenu(); app.switchRoot(b.dataset.root); }
    else if (act === 'add') this.adder.open();
    else if (act === 'goto') { this.gp ? this.closeGoto() : this.openGoto(); }
    else if (act === 'toggle') this.toggleDay(b.dataset.day);
    else if (act === 'day') {
      if (b.closest('.day')) this.chooseDay(b.dataset.day);
      else app.set({ day: b.dataset.day, fridge: null });
    } else if (act === 'fridge') app.set({ day: b.dataset.day, fridge: b.dataset.fridge });
    else if (act === 'more') this.loadMore();
    else if (act === 'type' || act === 'status') app.set({ [act]: b.dataset.value === 'all' ? null : b.dataset.value });
  }

  key(e) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const t = e.target;
    if (t === this.card && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); this.openMenu(); return; }
    if (t.closest?.('.root-pop')) { this.menuKey(e); return; }
    if (t.getAttribute?.('role') === 'treeitem') { this.treeKey(e, t); return; }
    if (t.classList?.contains('tseg')) this.trackKey(e, t);
  }

  menuKey(e) {
    const t = e.target;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); this.closeMenu(); return; }
    if (t.closest('.add-panel')) return;          // the field and its keys belong to AddRoot
    const its = this.items(), i = its.indexOf(t.closest('.rm-item'));
    if (e.key === 'Tab') { this.closeMenu(false); return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      its[(i + (e.key === 'ArrowDown' ? 1 : -1) + its.length) % its.length]?.focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault(); its[e.key === 'Home' ? 0 : its.length - 1]?.focus();
    } else if ((e.key === 'Enter' || e.key === ' ') && i >= 0) {
      e.preventDefault(); e.stopPropagation();
      const it = its[i];
      if (it.dataset.act === 'add') this.adder.open();
      else { this.closeMenu(); this.app.switchRoot(it.dataset.root); }
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && its[i]?.dataset.root) {
      e.preventDefault();
      this.app.removeRoot(its[i].dataset.root);
    }
  }

  // role="tree": ↑/↓ move, → opens (then goes to the first fridge), ← closes (or goes to the day), Enter selects.
  treeKey(e, t) {
    const its = this.treeItems(), i = its.indexOf(t), isDayItem = t.classList.contains('day');
    const day = t.dataset.day;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (e.key === 'ArrowDown' && i === its.length - 1 && this.hasMore()) {
        this.loadMore();
        this.focusItem(this.treeItems()[i + 1]);
      } else this.focusItem(its[Math.max(0, Math.min(its.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]);
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault(); this.focusItem(its[e.key === 'Home' ? 0 : its.length - 1]);
    } else if (e.key === 'ArrowRight' && isDayItem) {
      e.preventDefault();
      if (!this.openDays?.has(day)) { this.toggleDay(day, true); this.focusItem(this.tree.querySelector(`.day[data-day="${CSS.escape(day)}"]`)); }
      else this.focusItem(t.querySelector('.fr'));
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      if (!isDayItem) this.focusItem(t.closest('.day'));
      else if (this.openDays?.has(day)) { this.toggleDay(day, false); this.focusItem(this.tree.querySelector(`.day[data-day="${CSS.escape(day)}"]`)); }
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault(); e.stopPropagation();
      if (isDayItem) this.chooseDay(day);
      else this.app.set({ day, fridge: t.dataset.fridge });
    }
  }

  // role="radiogroup": arrows move and choose, as radio buttons do.
  trackKey(e, t) {
    const segs = [...t.parentElement.querySelectorAll('.tseg')], i = segs.indexOf(t);
    const step = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
    let next = null;
    if (step) next = segs[(i + step + segs.length) % segs.length];
    else if (e.key === 'Home' || e.key === 'End') next = segs[e.key === 'Home' ? 0 : segs.length - 1];
    if (!next) return;
    e.preventDefault();
    this.app.set({ [next.dataset.act]: next.dataset.value === 'all' ? null : next.dataset.value });
    this.show.querySelector(`[data-fid="${CSS.escape(next.dataset.fid)}"]`)?.focus();
  }
}
