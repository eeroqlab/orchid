// Left pane: the plots and the edit form (brief §4, polish-01 P1–P6), like the live plotter's sidebar in our look.
// The form edits the plot itself: every pick shows at once; Done keeps it, Cancel puts the plot back (or removes a
// plot that Add plot made).

import { esc } from '../format.js';
import { icons } from '../icons.js';
import { openMenu } from '../menu.js';
import { CMAPS, CMAP_MENU, DRAWS, PALETTE, TYPES, catalogue, cmapStops, colorOf, dimOf, dimsOf, drawMode, gradient, hiddenOf, lineDim, mapOf, subtitle } from './model.js';

const swatch = c => `<i class="sw" style="background:${c}"></i>`;
const AXIS_SWATCH = '#C8C8C3';

// A closed select shows the swatch and the name only; the unit is in the open list (P4).
function choice(cat, id, color) {
  const q = cat.byId.get(id);
  if (!q) return `<span class="muted">choose</span>`;
  return `${swatch(color)}<span class="mono sel-name">${esc(q.name)}</span>`;
}

function formHtml(app) {
  const { cat, ui, s } = app;
  const i = ui.form.target, p = s.plots[i];
  const title = `${ui.form.isNew ? 'New:' : 'Edit'} Plot ${i + 1}`;
  const chosen = colorOf(cat, p);
  const xq = cat.byId.get(p.x);
  const xSw = xq?.kind === 'readout' ? xq.color : AXIS_SWATCH;
  const xSelect = p.index
    ? `<button type="button" class="key select flat-select" data-fid="f-x" aria-disabled="true" aria-label="X axis: index">${swatch(AXIS_SWATCH)}<span class="mono sel-name">index</span></button>`
    : `<button type="button" class="key select" data-act="f-x" data-fid="f-x" aria-haspopup="listbox" aria-expanded="false" aria-label="X axis: ${esc(xq?.name ?? '')}">${choice(cat, p.x, xSw)}<span class="chev-r">${icons.chevDown}</span></button>`;
  return `<div class="pl-form" role="group" aria-label="${title}">
    <div class="pf-title">${title}</div>
    <div class="pf-field"><span class="pf-label" id="pf-type">Plot type</span>
      <div class="seg" role="radiogroup" aria-labelledby="pf-type">${TYPES.map(([k, t]) => k === 'line'
        ? `<button type="button" class="seg-opt on" role="radio" aria-checked="true" data-fid="f-type-${k}">${t}</button>`
        : `<button type="button" class="seg-opt" role="radio" aria-checked="false" aria-disabled="true" title="Needs two dimensions" data-fid="f-type-${k}">${t}</button>`).join('')}</div></div>
    <div class="pf-field"><span class="pf-label">Y axis</span>
      <div class="pf-xrow"><button type="button" class="key select" data-act="f-y" data-fid="f-y" aria-haspopup="listbox" aria-expanded="false" aria-label="Y axis: ${esc(cat.byId.get(p.y)?.name ?? '')}">${choice(cat, p.y, chosen)}<span class="chev-r">${icons.chevDown}</span></button>
      <button type="button" class="key icon swap" data-act="f-swap" data-fid="f-swap" title="Swap x and y" aria-label="Swap x and y">${icons.swap}</button></div></div>
    <div class="pf-field"><span class="pf-label">X axis</span>
      <div class="pf-xrow">${xSelect}
      <button type="button" class="key index${p.index ? ' pressed' : ''}" data-act="f-index" data-fid="f-index" aria-pressed="${p.index}" title="Plot against the point number"><span class="idx-box">${p.index ? icons.check : ''}</span>index</button></div></div>
    <div class="pf-field"><span class="pf-label" id="pf-col">Colour</span>
      <div class="swatches" role="radiogroup" aria-labelledby="pf-col">${PALETTE.map(([c, n]) => `<button type="button" class="swatch${c === chosen ? ' on' : ''}" role="radio" aria-checked="${c === chosen}" aria-label="${n}" title="${n}" data-act="f-color" data-color="${c}" data-fid="f-color-${n}" style="--c:${c}"></button>`).join('')}</div></div>
    <div class="pf-field"><span class="pf-label" id="pf-draw">Draw as</span>
      <div class="seg" role="radiogroup" aria-labelledby="pf-draw">${DRAWS.map(([k, t]) => `<button type="button" class="seg-opt${p.draw === k ? ' on' : ''}" role="radio" aria-checked="${p.draw === k}" data-act="f-draw" data-draw="${k}" data-fid="f-draw-${k}">${t}</button>`).join('')}</div></div>
    <div class="pf-actions"><button type="button" class="key go" data-act="f-done" data-fid="f-done">Done</button><button type="button" class="key" data-act="f-cancel" data-fid="f-cancel">Cancel</button></div>
  </div>`;
}

// ── 2D (brief plot-2d §4) ────────────────────────────────────────────

const KIND_HINT = {
  cut: hidden => `Follows the cursor on the map and shows its pinned cuts.${hidden.length ? ` ${hidden.join(', ')} ${hidden.length === 1 ? 'has a slider' : 'have sliders'} under the plot.` : ''}`,
  line: () => 'On its own: a slider under the plot for each other axis. The map cursor and pins don’t touch it.',
};

function form2dHtml(app) {
  const { cat, ui, s } = app;
  const i = ui.form.target, p = s.plots[i];
  const title = `${ui.form.isNew ? 'New:' : 'Edit'} Plot ${i + 1}`;
  const m = mapOf(cat, s.plots.filter(q => q !== p));
  const types = [['line', 'Line', ''], ['multiline', 'Multi-line', 'Next round'], ['heat', 'Heatmap', '']].map(([k, t, why]) => {
    const on = (p.type === 'heat' ? 'heat' : 'line') === k;
    return `<button type="button" class="seg-opt${on ? ' on' : ''}" role="radio" aria-checked="${on}"${why ? ` aria-disabled="true" title="${why}"` : ` data-act="f-type" data-type="${k}"`} data-fid="f-type-${k}">${t}</button>`;
  }).join('');
  const sel = (act, id, color, label) => `<button type="button" class="key select" data-act="${act}" data-fid="${act}" aria-haspopup="listbox" aria-expanded="false" aria-label="${label}: ${esc(cat.byId.get(id)?.name ?? '')}">${choice(cat, id, color)}<span class="chev-r">${icons.chevDown}</span></button>`;
  const swap = `<button type="button" class="key icon swap" data-act="f-swap" data-fid="f-swap" title="Swap x and y" aria-label="Swap x and y">${icons.swap}</button>`;
  let fields;
  if (p.type === 'heat') {
    const k = p.cmap || 'auto', name = CMAP_MENU.find(([c]) => c === k)?.[1] || 'Auto';
    const cmapSel = `<button type="button" class="key select cmap-sel" data-act="f-cmap" data-fid="f-cmap" aria-haspopup="listbox" aria-expanded="false" aria-label="Colours: ${name}"><span class="sel-name">${name}</span><i class="cmap-snip" style="background:${gradient(cmapStops(k, p.rev))}"></i><span class="chev-r">${icons.chevDown}</span></button>`;
    fields = `<div class="pf-field"><span class="pf-label">Value</span>${sel('f-z', p.z, cat.byId.get(p.z)?.color, 'Value')}</div>
      <div class="pf-field"><span class="pf-label">Y axis</span><div class="pf-xrow">${sel('f-y', p.y, AXIS_SWATCH, 'Y axis')}${swap}</div></div>
      <div class="pf-field"><span class="pf-label">X axis</span>${sel('f-x', p.x, AXIS_SWATCH, 'X axis')}</div>
      <div class="pf-field"><span class="pf-label">Colours</span>${cmapSel}
        <button type="button" class="key index${p.rev ? ' pressed' : ''}" data-act="f-rev" data-fid="f-rev" aria-pressed="${!!p.rev}"><span class="idx-box">${p.rev ? icons.check : ''}</span>Reverse</button></div>`;
  } else {
    const chosen = colorOf(cat, p), xq = cat.byId.get(p.x);
    const canCut = !!m && dimsOf(cat, p.y).includes(m.x) && dimsOf(cat, p.y).includes(m.y);
    const kinds = [['cut', 'Line cut of the map'], ['line', 'Independent']].map(([k, t]) => {
      const on = (p.cut ? 'cut' : 'line') === k, dis = k === 'cut' && !canCut;
      return `<button type="button" class="seg-opt${on ? ' on' : ''}" role="radio" aria-checked="${on}"${dis ? ` aria-disabled="true" title="${m ? 'This readout isn’t on the map’s axes' : 'Add a heatmap first'}"` : ` data-act="f-kind" data-kind="${k}"`} data-fid="f-kind-${k}">${t}</button>`;
    }).join('');
    const hidden = hiddenOf(cat, p, s.plots);
    fields = `<div class="pf-field"><span class="pf-label" id="pf-kind">Kind</span><div class="seg" role="radiogroup" aria-labelledby="pf-kind">${kinds}</div>
        <p class="note pf-hint">${esc(KIND_HINT[p.cut ? 'cut' : 'line'](hidden))}</p></div>
      <div class="pf-field"><span class="pf-label">Y axis</span><div class="pf-xrow">${sel('f-y', p.y, chosen, 'Y axis')}${!p.cut && !dimOf(cat, p.x) ? swap : ''}</div></div>
      <div class="pf-field"><span class="pf-label">X axis</span>${sel('f-x', p.x, xq?.kind === 'readout' ? xq.color : AXIS_SWATCH, 'X axis')}</div>
      <div class="pf-field"><span class="pf-label" id="pf-col">Colour</span>
        <div class="swatches" role="radiogroup" aria-labelledby="pf-col">${PALETTE.map(([c, n]) => `<button type="button" class="swatch${c === chosen ? ' on' : ''}" role="radio" aria-checked="${c === chosen}" aria-label="${n}" title="${n}" data-act="f-color" data-color="${c}" data-fid="f-color-${n}" style="--c:${c}"></button>`).join('')}</div></div>
      <div class="pf-field"><span class="pf-label" id="pf-draw">Draw as</span>
        <div class="seg" role="radiogroup" aria-labelledby="pf-draw">${DRAWS.map(([k, t]) => `<button type="button" class="seg-opt${p.draw === k ? ' on' : ''}" role="radio" aria-checked="${p.draw === k}" data-act="f-draw" data-draw="${k}" data-fid="f-draw-${k}">${t}</button>`).join('')}</div></div>`;
  }
  return `<div class="pl-form" role="group" aria-label="${title}">
    <div class="pf-title">${title}</div>
    <div class="pf-field"><span class="pf-label" id="pf-type">Plot type</span><div class="seg" role="radiogroup" aria-labelledby="pf-type">${types}</div></div>
    ${fields}
    <div class="pf-actions"><button type="button" class="key go" data-act="f-done" data-fid="f-done">Done</button><button type="button" class="key" data-act="f-cancel" data-fid="f-cancel">Cancel</button></div>
  </div>`;
}

// The Y / X / Value lists of the 2D form: a heatmap's axes are its readout's dimensions; a cut's x the map's two
// axes; an independent plot's x any dimension of its readout (hidden ones too) or a readout on the same axes.
function axisMenu2d(app, anchor, which) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], m = mapOf(cat, s.plots.filter(q => q !== p));
  const opt = (q, i, group, disabled = false, why = '') => ({
    value: q.id, current: (which === 'z' ? p.z : p[which]) === q.id, disabled, group: i === 0 ? group : undefined, title: disabled ? why : '',
    html: `${swatch(disabled ? AXIS_SWATCH : q.kind === 'axis' ? AXIS_SWATCH : q.color)}<span class="mono">${esc(q.name)}</span>${disabled ? `<span class="opt-hint">${esc(why)}</span>` : q.unit ? `<span class="muted mono">${esc(q.unit)}</span>` : ''}`,
  });
  let items;
  if (which === 'z') items = cat.readouts.map((q, i) => opt(q, i, 'Readouts', !q.map, q.why || 'one dimension: no map'));
  else if (p.type === 'heat') items = dimsOf(cat, p.z).map((d, i) => opt(dimOf(cat, d), i, 'Axes'));
  else if (which === 'y') items = cat.readouts.map((q, i) => opt(q, i, 'Readouts', !q.plot || (p.cut && m && !(q.dims.includes(m.x) && q.dims.includes(m.y))), q.why || 'not on the map’s axes'));
  else if (p.cut) items = (m ? [m.x, m.y] : []).map((d, i) => opt(dimOf(cat, d), i, 'Map axes'));
  else {
    const ds = dimsOf(cat, p.y);
    const reads = cat.readouts.filter(q => q.plot && q.id !== p.y && q.dims.join() === ds.join());
    items = [...ds.map((d, i) => opt(dimOf(cat, d), i, 'Axes')), ...reads.map((q, i) => opt(q, i, 'Readouts'))];
  }
  openMenu(anchor, items, { label: { z: 'Value', y: 'Y axis', x: 'X axis' }[which], cls: 'menu-select', onPick: v => app.formChange(which, v) });
}

// The Colours list: name on the left, the map on the right, grouped as in the live plotter.
function cmapMenu(app, anchor) {
  const p = app.s.plots[app.ui.form.target], cur = p.cmap || 'auto';
  const items = CMAP_MENU.map(([k, t, group, tip]) => ({ value: k, current: k === cur, group: group || undefined, title: tip || '',
    html: `<span class="menu-text">${t}</span><i class="cmap-snip" style="background:${gradient(cmapStops(k, p.rev))}"></i>` }));
  openMenu(anchor, items, { label: 'Colours', cls: 'menu-cmap', onPick: v => app.formChange('cmap', v) });
}

// "+ Add plot" (§4b): three kinds, each with a hint; the cut greyed until a heatmap exists.
export function addMenu(app, anchor) {
  const m = mapOf(app.cat, app.s.plots);
  openMenu(anchor, [
    { value: 'cut', disabled: !m, html: `<span class="add-name">Line cut of the map</span><span class="add-hint">${m ? 'Follows the map cursor and its pins' : 'Add a heatmap first'}</span>` },
    { value: 'line', html: `<span class="add-name">Independent plot</span><span class="add-hint">Any readout against any axis, own sliders</span>` },
    { value: 'heat', html: `<span class="add-name">Heatmap</span><span class="add-hint">Another map</span>` },
  ], { label: 'Add plot', cls: 'menu-add', onPick: v => app.addPlot(v) });
}

export function renderLeft(el, app) {
  const { s, cat, run, ui } = app;
  const head = `<header class="plot-head"><h2 class="plot-title">Plots</h2></header>`;
  if (!run.one_d && !run.two_d) {
    el.innerHTML = `<div class="pane-body pl">${head}<p class="note">${esc(run.note || 'Nothing here can be plotted yet.')}</p></div>`;
    return;
  }
  const rows = s.plots.map((p, i) => {
    const col = p.type === 'heat' ? '#181817' : colorOf(cat, p);
    const glyph = p.type === 'heat' ? '' : drawMode(cat, p) === 'points' ? icons.dots : icons.squiggle;
    const tile = p.type === 'heat' ? `<span class="pl-tile well map-tile"><i style="background:${gradient(CMAPS.signed, '135deg')}"></i></span>` : `<span class="pl-tile well" style="color:${col}">${glyph}</span>`;
    return `<div class="pl-row${i === s.sel ? ' sel' : ''}" role="listitem">
      <button type="button" class="pl-main" data-act="select" data-i="${i}" data-fid="row:${p.id}" aria-pressed="${i === s.sel}">
        ${tile}
        <span class="pl-text"><span class="pl-name">Plot ${i + 1}</span><span class="pl-sub">${esc(subtitle(cat, p))}</span></span>
      </button>
      <button type="button" class="key icon pl-more" data-act="more" data-i="${i}" data-fid="more:${p.id}" aria-label="Plot ${i + 1} actions" aria-haspopup="listbox" aria-expanded="false">${icons.more}</button>
    </div>`;
  }).join('');
  const notIn = cat.readouts.filter(q => !q.plot);
  el.innerHTML = `<div class="pane-body pl${s.outline === false ? ' no-outline' : ''}">
    ${head}
    <div class="pl-list" role="list">${rows}</div>
    <button type="button" class="rt-add pl-add" data-act="add" data-fid="add"${run.two_d ? ' aria-haspopup="listbox" aria-expanded="false"' : ''}>${icons.plus}<span>Add plot</span></button>
    ${ui.form && s.plots[ui.form.target] ? (run.two_d ? form2dHtml(app) : formHtml(app)) : ''}
    ${notIn.length && !run.two_d ? `<div class="pl-not well"><span class="pl-not-title">Not in 1D</span><span>${notIn.map(q => `<span class="mono">${esc(q.name)}</span> is a ${esc(q.why.split(' · ')[0])}`).join('; ')}. ${notIn.length === 1 ? 'It opens' : 'They open'} in the 2D workspace.</span></div>` : ''}
    ${notIn.length && run.two_d ? `<div class="pl-not well"><span class="pl-not-title">Not yet</span><span>${notIn.map(q => `<span class="mono">${esc(q.name)}</span> is ${q.why.startsWith('image') ? 'an image per point' : `a trace per point (× ${esc(q.dims.at(-1))})`}`).join('; ')}. ${notIn.length === 1 ? 'It comes' : 'They come'} in the next round.</span></div>` : ''}
  </div>`;
}

// The Y and X lists: Sweep axis (controllers, or time) and Readouts (single-value quantities and components, each
// once); traces and images greyed in the Y list only (P3).
function axisMenu(app, anchor, which) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target];
  const on = id => (which === 'y' ? p.y === id : !p.index && p.x === id);
  const opt = (q, i, group, disabled = false) => ({
    value: q.id, current: on(q.id), disabled, group: i === 0 ? group : undefined, title: disabled ? q.why : '',
    html: `${swatch(disabled ? AXIS_SWATCH : q.color)}<span class="mono">${esc(q.name)}</span>${disabled ? `<span class="opt-hint">${esc(q.why)}</span>` : q.unit ? `<span class="muted mono">${esc(q.unit)}</span>` : ''}`,
  });
  const reads = cat.readouts.filter(q => q.plot || which === 'y');
  openMenu(anchor, [...cat.axis.map((q, i) => opt(q, i, 'Sweep axis')), ...reads.map((q, i) => opt(q, i, 'Readouts', !q.plot))],
    { label: which === 'y' ? 'Y axis' : 'X axis', cls: 'menu-select', onPick: v => app.formChange(which, v) });
}

function moreMenu(app, anchor, i) {
  const n = app.s.plots.length, p = app.s.plots[i], cat = app.cat;
  const m = mapOf(cat, app.s.plots);
  // 2D: only the Detach / Follow item that applies; Swap for maps only (§4a).
  const kindItems = !app.run.two_d ? [{ value: 'swap', html: 'Swap x and y', disabled: p.index, title: p.index ? 'x is the index' : '' }]
    : p.type === 'heat' ? [{ value: 'swap', html: 'Swap x and y' }]
    : p.cut ? [{ value: 'detach', html: 'Detach from map', title: 'An independent plot, fixed at the current map cursor' }]
    : m && (p.x === m.x || p.x === m.y) && dimsOf(cat, p.y).includes(m.x) && dimsOf(cat, p.y).includes(m.y) ? [{ value: 'follow', html: 'Follow the map cursor' }] : [];
  openMenu(anchor, [
    { value: 'edit', html: 'Edit…' },
    ...kindItems,
    { value: 'dup', html: 'Duplicate' },
    { value: 'up', html: 'Move up', disabled: i === 0 }, { value: 'down', html: 'Move down', disabled: i === n - 1 },
    { value: 'remove', html: 'Remove', danger: true, disabled: n === 1 },
  ], { label: `Plot ${i + 1}`, align: 'right', cls: 'menu-more', onPick: v => {
    if (v === 'edit') app.openForm(i);
    else if (v === 'swap') app.swapAxes(i);
    else if (v === 'detach') app.setKind(i, 'line');
    else if (v === 'follow') app.setKind(i, 'cut');
    else if (v === 'dup') app.duplicate(i);
    else if (v === 'up') app.move(i, -1);
    else if (v === 'down') app.move(i, 1);
    else if (v === 'remove') app.remove(i);
  } });
}

export function wireLeft(el, app) {
  el.addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (!b || b.getAttribute('aria-disabled') === 'true') return;
    const act = b.dataset.act, i = +b.dataset.i;
    const p = app.ui.form && app.s.plots[app.ui.form.target];
    if (act === 'select') app.select(i);
    else if (act === 'more') moreMenu(app, b, i);
    else if (act === 'add') { if (app.run.two_d) addMenu(app, b); else app.addPlot(); }
    else if (act === 'f-y') (app.run.two_d ? axisMenu2d : axisMenu)(app, b, 'y');
    else if (act === 'f-x') (app.run.two_d ? axisMenu2d : axisMenu)(app, b, 'x');
    else if (act === 'f-z') axisMenu2d(app, b, 'z');
    else if (act === 'f-type') app.formChange('type', b.dataset.type);
    else if (act === 'f-kind') app.formChange('kind', b.dataset.kind);
    else if (act === 'f-cmap') cmapMenu(app, b);
    else if (act === 'f-rev') app.formChange('rev');
    else if (act === 'f-swap') app.formChange('swap');
    else if (act === 'f-index') app.formChange('index', !p.index);
    else if (act === 'f-color') app.formChange('color', b.dataset.color === catalogue(app.run).byId.get(p.y)?.color ? null : b.dataset.color);
    else if (act === 'f-draw') app.formChange('draw', b.dataset.draw);
    else if (act === 'f-done') app.doneForm();
    else if (act === 'f-cancel') app.cancelForm();
  });
  // Arrow keys inside the radio groups (colour, draw as).
  el.addEventListener('keydown', e => {
    const group = e.target.closest('[role="radiogroup"]');
    if (!group || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
    const opts = [...group.querySelectorAll('[role="radio"]:not([aria-disabled="true"])')];
    const i = opts.indexOf(e.target);
    if (i < 0) return;
    e.preventDefault();
    e.stopPropagation();
    const next = opts[(i + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1) + opts.length) % opts.length];
    next.click();
    requestAnimationFrame(() => el.querySelector(`[data-fid="${next.dataset.fid}"]`)?.focus());
  });
}
