// A listbox menu that opens under a key: select keys, the ⋯ menu, "Add transform", Export, the layout grid.
// Items: {value, html, disabled, title, group (a heading before it), danger, current}. Arrows move, Enter picks,
// Esc and a click outside close; focus goes back to the key.
// With `checks`, a menu of checkboxes (the View menu): items have `checked` and `kbd`; a pick flips the box and the
// menu stays open.

const CHECK = '<svg class="ic" width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 8.4l3 3 6-6.4"/></svg>';
const box = on => `<span class="cbox${on ? ' on' : ''}">${on ? CHECK : ''}</span>`;

let open = null;

export function closeMenu(refocus = true) {
  if (!open) return;
  const { panel, anchor, onClose } = open;
  open = null;
  panel.remove();
  anchor.classList.remove('pressed');
  anchor.setAttribute('aria-expanded', 'false');
  document.removeEventListener('pointerdown', outside, true);
  if (refocus && document.contains(anchor)) anchor.focus({ preventScroll: true });
  onClose?.();
}

export const menuOpen = () => !!open;

function outside(e) {
  if (open && !open.panel.contains(e.target) && !open.anchor.contains(e.target)) closeMenu(false);
}

// With `field`, a form field's list (polish-01 X1): as wide as the field, the chosen item pressed in with a ✓.
export function openMenu(anchor, items, { onPick, onClose, cls = '', align = 'left', label = '', grid = 0, checks = false, field = false } = {}) {
  if (open && open.anchor === anchor) { closeMenu(); return; }
  closeMenu(false);
  const panel = document.createElement('div');
  panel.className = `menu ${cls}${field ? ' menu-field' : ''}`;
  panel.setAttribute('role', checks ? 'menu' : 'listbox');
  if (label) panel.setAttribute('aria-label', label);
  let html = '';
  items.forEach((it, i) => {
    // In a checks menu: {sep} draws a hairline, {note} a line of text, {action} a plain item that closes the menu.
    if (it.sep) { html += '<div class="menu-sep" role="separator"></div>'; return; }
    if (it.note) { html += `<p class="menu-note" role="presentation">${it.note}</p>`; return; }
    if (it.group) html += `<div class="menu-group" role="presentation">${it.group}</div>`;
    const state = it.action ? 'role="menuitem"' : checks ? `role="menuitemcheckbox" aria-checked="${!!it.checked}"` : `role="option" aria-selected="${!!it.current}"`;
    const body = it.action ? `${it.icon || ''}<span class="menu-text">${it.html}</span>`
      : checks ? `${box(it.checked)}<span class="menu-text">${it.html}</span>${it.kbd ? `<kbd class="mono">${it.kbd}</kbd>` : ''}`
      : field ? `${it.html}<span class="menu-tick">${it.current ? CHECK : ''}</span>` : it.html;
    html += `<div class="menu-opt${it.danger ? ' danger' : ''}${it.current ? ' current' : ''}" ${state} tabindex="-1" data-i="${i}"` +
      `${it.disabled ? ' aria-disabled="true"' : ''}${it.title ? ` title="${it.title}"` : ''}>${body}</div>`;
  });
  panel.innerHTML = grid ? `<div class="menu-grid" style="grid-template-columns:repeat(${grid},1fr)">${html}</div>` : html;
  document.body.append(panel);
  const r = anchor.getBoundingClientRect();
  if (field) panel.style.width = `${r.width}px`;
  const w = panel.offsetWidth;
  let left = align === 'right' ? r.right - w : r.left;
  left = Math.max(8, Math.min(left, innerWidth - w - 8));
  let top = r.bottom + 6;
  if (top + panel.offsetHeight > innerHeight - 8) top = Math.max(8, r.top - 6 - panel.offsetHeight);
  panel.style.left = `${left + scrollX}px`;
  panel.style.top = `${top + scrollY}px`;
  anchor.classList.add('pressed');
  anchor.setAttribute('aria-expanded', 'true');
  open = { panel, anchor, onClose };
  const opts = [...panel.querySelectorAll('.menu-opt')];
  const enabled = opts.filter(o => !o.hasAttribute('aria-disabled'));
  (enabled.find(o => o.classList.contains('current')) || enabled[0])?.focus();
  const pick = o => {
    if (!o || o.hasAttribute('aria-disabled')) return;
    const it = items[+o.dataset.i];
    if (checks && !it.action) {
      it.checked = !it.checked;
      o.setAttribute('aria-checked', String(it.checked));
      o.querySelector('.cbox').outerHTML = box(it.checked);
      onPick?.(it.value, it);
      return;
    }
    closeMenu();
    onPick?.(it.value, it);
  };
  panel.addEventListener('click', e => pick(e.target.closest('.menu-opt')));
  panel.addEventListener('keydown', e => {
    const i = enabled.indexOf(document.activeElement);
    const step = grid && (e.key === 'ArrowUp' || e.key === 'ArrowDown') ? grid : 1;
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight' && grid) { e.preventDefault(); move(i, step); }
    else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft' && grid) { e.preventDefault(); move(i, -step); }
    else if (e.key === 'Home') { e.preventDefault(); enabled[0]?.focus(); }
    else if (e.key === 'End') { e.preventDefault(); enabled.at(-1)?.focus(); }
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(document.activeElement); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
    else if (e.key === 'Tab') closeMenu(false);
  });
  function move(i, d) {
    const all = opts;                                   // move over disabled ones in a grid, skip them in a list
    if (grid) {
      let j = Math.max(0, Math.min(all.length - 1, all.indexOf(document.activeElement) + d));
      while (all[j] && all[j].hasAttribute('aria-disabled')) j += Math.sign(d);
      all[j]?.focus();
      return;
    }
    enabled[(i + d + enabled.length) % enabled.length]?.focus();
  }
  setTimeout(() => document.addEventListener('pointerdown', outside, true));
}
