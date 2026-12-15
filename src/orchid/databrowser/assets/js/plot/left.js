// Left pane: the plots and the edit form (brief §4, polish-01 P1–P6), like the live plotter's sidebar in our look.
// The form edits the plot itself: every pick shows at once; Done keeps it, Cancel puts the plot back (or removes a
// plot that Add plot made).

import { esc } from '../format.js';
import { icons } from '../icons.js';
import { openMenu } from '../menu.js';
import { CMAPS, CMAP_MENU, DRAWS, PALETTE, axesOf, catalogue, cmapStops, colorOf, dimOf, dimsOf, drawMode, gradient, groupOf, hiddenOf, isMap, kindOf,
  lineStops, mapFor, mapsOf, qName, readoutGroups, subtitle } from './model.js';

const swatch = c => `<i class="sw" style="background:${c}"></i>`;
const AXIS_SWATCH = '#C8C8C3';

// A closed select shows the swatch and the name only; the unit is in the open list (P4).
function choice(cat, id, color) {
  const q = cat.byId.get(id);
  if (!q) return `<span class="muted">choose</span>`;
  return `${swatch(color)}<span class="mono sel-name">${esc(q.name)}</span>`;
}

// ── the form (brief plot-2d §4): the live plotter's (Plot type, Readout, Component, then the type's fields), one
// for 1D and 2D runs. A 1D run has Line only; its X axis also has the index toggle and ⇅ (the sweep axis on y). ──

const KIND_HINT = {
  cut: hidden => `A row of the map: follows its cursor and shows its pinned cuts and steps.${hidden.length ? ` ${hidden.join(', ')} ${hidden.length === 1 ? 'has a slider' : 'have sliders'} under the plot.` : ''}`,
  line: () => 'On its own: a slider under the plot for each other axis. The map cursor and pins don’t touch it.',
  multi: hidden => `One line per value, coloured along the map; above 60 lines every k-th is drawn.${hidden.length ? ` ${hidden.join(', ')} ${hidden.length === 1 ? 'has a slider' : 'have sliders'} under the plot.` : ''}`,
};

const TYPES_ALL = [['line', 'Line'], ['cut', 'Line cut'], ['multi', 'Multi-line'], ['heat', 'Heatmap']];
// A list's axes (2D): the readout's dimensions, then its stacked axes (`Vsd ▸ Vgt`) in a group of their own.
const stackOpts = (cat, ids, opt) => {
  const plain = ids.filter(d => !cat.byId.get(d)?.stack), st = ids.filter(d => cat.byId.get(d)?.stack);
  return [...plain.map((d, i) => opt(dimOf(cat, d), i, 'Axes')), ...st.map((d, i) => opt(dimOf(cat, d), i, 'Stacked'))];
};

function formHtml(app) {
  const { cat, ui, s, run } = app;
  const one = !run.two_d;
  const i = ui.form.target, p = s.plots[i];
  const title = `${ui.form.isNew ? 'New:' : 'Edit'} Plot ${i + 1}`;
  const kind = kindOf(p), maps = mapsOf(cat, s.plots.filter(q => q.id !== p.id));
  const flat = 'Needs two swept dimensions';
  const noMap = cat.readouts.some(q => q.map) ? '' : 'No readout has two dimensions';
  const why = { multi: one ? flat : noMap, cut: one ? flat : maps.length ? '' : 'Add a heatmap first', heat: one ? flat : noMap };
  const types = TYPES_ALL.map(([k, t]) => {
    const on = kind === k, off = !on && why[k];
    return `<button type="button" class="seg-opt${on ? ' on' : ''}" role="radio" aria-checked="${on}"${off ? ` aria-disabled="true" title="${off}"` : ` data-act="f-type" data-type="${k}"`} data-fid="f-type-${k}">${t}</button>`;
  }).join('');
  const key = (act, label, html, aria, flat = false) => `<div class="pf-field"><span class="pf-label">${label}</span>${flat
    ? `<button type="button" class="key select flat-select" data-fid="${act}" aria-disabled="true" aria-label="${aria}">${html}</button>`
    : `<button type="button" class="key select" data-act="${act}" data-fid="${act}" aria-haspopup="listbox" aria-expanded="false" aria-label="${aria}">${html}<span class="chev-r">${icons.chevDown}</span></button>`}</div>`;
  const sel = (act, id, color, label) => `<button type="button" class="key select" data-act="${act}" data-fid="${act}" aria-haspopup="listbox" aria-expanded="false" aria-label="${label}: ${esc(cat.byId.get(id)?.name ?? '')}">${choice(cat, id, color)}<span class="chev-r">${icons.chevDown}</span></button>`;
  const swap = `<button type="button" class="key icon swap" data-act="f-swap" data-fid="f-swap" title="Swap x and y" aria-label="Swap x and y">${icons.swap}</button>`;
  const seg = (label, id, opts) => `<div class="pf-field"><span class="pf-label" id="${id}">${label}</span><div class="seg" role="radiogroup" aria-labelledby="${id}">${opts}</div></div>`;
  const colour = () => {
    const chosen = colorOf(cat, p);
    return `<div class="pf-field"><span class="pf-label" id="pf-col">Colour</span>
        <div class="swatches" role="radiogroup" aria-labelledby="pf-col">${PALETTE.map(([c, n]) => `<button type="button" class="swatch${c === chosen ? ' on' : ''}" role="radio" aria-checked="${c === chosen}" aria-label="${n}" title="${n}" data-act="f-color" data-color="${c}" data-fid="f-color-${n}" style="--c:${c}"></button>`).join('')}</div></div>
      ${seg('Draw as', 'pf-draw', DRAWS.map(([k, t]) => `<button type="button" class="seg-opt${p.draw === k ? ' on' : ''}" role="radio" aria-checked="${p.draw === k}" data-act="f-draw" data-draw="${k}" data-fid="f-draw-${k}">${t}</button>`).join(''))}`;
  };
  // Readout, and Component when the readout has components; a cut shows its map's, read only.
  const q = cat.byId.get(kind === 'heat' ? p.z : p.y);
  const cmapField = stops => {
    const k = p.cmap || 'auto', name = CMAP_MENU.find(([c]) => c === k)?.[1] || 'Auto';
    return `<div class="pf-field"><span class="pf-label">Colours</span><button type="button" class="key select cmap-sel" data-act="f-cmap" data-fid="f-cmap" aria-haspopup="listbox" aria-expanded="false" aria-label="Colours: ${name}"><span class="sel-name">${name}</span><i class="cmap-snip" style="background:${gradient(stops)}"></i><span class="chev-r">${icons.chevDown}</span></button>
      <button type="button" class="key index${p.rev ? ' pressed' : ''}" data-act="f-rev" data-fid="f-rev" aria-pressed="${!!p.rev}"><span class="idx-box">${p.rev ? icons.check : ''}</span>Reverse</button></div>`;
  };
  const group = readoutGroups(cat).find(g => g.name === groupOf(cat, q?.id));
  const comps = group && group.items.some(r => r.component !== null && r.component !== undefined);
  const unit = r => (r?.unit ? ` <span class="muted mono">${esc(r.unit)}</span>` : '');
  // 1D after ⇅: the sweep axis is on y, and the Readout field shows it (pick a readout to put one back).
  const readoutHtml = q?.kind === 'axis' ? choice(cat, q.id, AXIS_SWATCH)
    : `${swatch(group?.color || AXIS_SWATCH)}<span class="mono sel-name">${esc(group?.name ?? '')}</span>${comps ? '' : unit(q)}`;
  const compHtml = `<span class="mono sel-name">${esc(String(q?.component ?? ''))}</span>${unit(q)}`;
  let fields;
  if (kind === 'cut') {
    const m = mapFor(cat, s.plots, p), mi = s.plots.indexOf(m);
    const along = [m.x, m.y].map(d => `<button type="button" class="seg-opt mono${p.x === d ? ' on' : ''}" role="radio" aria-checked="${p.x === d}" data-act="f-along" data-along="${esc(d)}" data-fid="f-along-${esc(d)}">${esc(qName(cat, d))}</button>`).join('');
    fields = `${maps.length > 1 ? key('f-map', 'Map', `<span class="sel-name">Plot ${mi + 1}</span><span class="muted mono">${esc(qName(cat, m.z))}</span>`, `Map: Plot ${mi + 1}`) : ''}
      ${key('f-readout', 'Readout', `${readoutHtml}<span class="muted">from Plot ${mi + 1}</span>`, `Readout: ${esc(group?.name ?? '')}, the map's`, true)}
      ${comps ? key('f-component', 'Component', compHtml, `Component: ${esc(String(q?.component ?? ''))}`, true) : ''}
      ${seg('Along', 'pf-along', along)}
      <p class="note pf-hint">${esc(KIND_HINT.cut(hiddenOf(cat, p, s.plots)))}</p>
      ${colour()}`;
  } else {
    const head = `${key('f-readout', 'Readout', readoutHtml, `Readout: ${esc(group?.name ?? '')}`)}
      ${comps ? key('f-component', 'Component', compHtml, `Component: ${esc(String(q?.component ?? ''))}`) : ''}`;
    if (kind === 'heat') {
      fields = `${head}
        <div class="pf-field"><span class="pf-label">X axis</span><div class="pf-xrow">${sel('f-x', p.x, AXIS_SWATCH, 'X axis')}${swap}</div></div>
        <div class="pf-field"><span class="pf-label">Y axis</span>${sel('f-y', p.y, AXIS_SWATCH, 'Y axis')}</div>
        ${cmapField(cmapStops(p.cmap || 'auto', p.rev))}`;
    } else if (kind === 'multi') {
      // the live plotter's Multi-line: X axis, One line per, Colours, Lines (waterfall and its spacing)
      const swapPer = `<button type="button" class="key icon swap" data-act="f-swap" data-fid="f-swap" title="Swap x and one line per" aria-label="Swap x and one line per">${icons.swap}</button>`;
      const wf = !!p.waterfall;
      const unit = q?.unit ? ` <span class="muted mono">${esc(q.unit)}</span>` : '';
      fields = `${head}
        <div class="pf-field"><span class="pf-label">X axis</span><div class="pf-xrow">${sel('f-x', p.x, AXIS_SWATCH, 'X axis')}${swapPer}</div></div>
        <div class="pf-field"><span class="pf-label">One line per</span>${sel('f-per', p.per, AXIS_SWATCH, 'One line per')}</div>
        ${cmapField(lineStops(cat, p))}
        <div class="pf-field"><span class="pf-label">Lines</span><div class="pf-xrow">
          <button type="button" class="key index${wf ? ' pressed' : ''}" data-act="f-waterfall" data-fid="f-waterfall" aria-pressed="${wf}" title="Lift each line by its place along ${esc(qName(cat, p.per))}"><span class="idx-box">${wf ? icons.check : ''}</span>waterfall</button>
          ${wf ? `<label class="pf-spacing"><span class="note">spacing</span><input class="num mono" type="text" inputmode="decimal" data-act="f-spacing" data-fid="f-spacing" value="${p.spacing ?? ''}" placeholder="auto" aria-label="Waterfall spacing per ${esc(qName(cat, p.per))} step (empty: auto)" spellcheck="false" autocomplete="off">${unit}</label>` : ''}
        </div></div>
        <p class="note pf-hint">${esc(KIND_HINT.multi(hiddenOf(cat, p, s.plots)))}</p>`;
    } else {
      const xq = cat.byId.get(p.x);
      const xSel = p.index
        ? `<button type="button" class="key select flat-select" data-fid="f-x" aria-disabled="true" aria-label="X axis: index">${swatch(AXIS_SWATCH)}<span class="mono sel-name">index</span></button>`
        : sel('f-x', p.x, xq?.kind === 'readout' ? xq.color : AXIS_SWATCH, 'X axis');
      const index = `<button type="button" class="key index${p.index ? ' pressed' : ''}" data-act="f-index" data-fid="f-index" aria-pressed="${!!p.index}" title="Plot against the point number"><span class="idx-box">${p.index ? icons.check : ''}</span>index</button>`;
      fields = `${head}
        <div class="pf-field"><span class="pf-label">X axis</span><div class="pf-xrow">${xSel}${one ? `${swap}${index}` : !dimOf(cat, p.x) ? swap : ''}</div></div>
        ${one ? '' : `<p class="note pf-hint">${esc(KIND_HINT.line())}</p>`}
        ${colour()}`;
    }
  }
  return `<div class="pl-form" role="group" aria-label="${title}">
    <div class="pf-title">${title}</div>
    <div class="pf-field"><span class="pf-label" id="pf-type">Plot type</span><div class="seg seg-4" role="radiogroup" aria-labelledby="pf-type">${types}</div></div>
    ${fields}
    <div class="pf-actions"><button type="button" class="key go" data-act="f-done" data-fid="f-done">Done</button><button type="button" class="key" data-act="f-cancel" data-fid="f-cancel">Cancel</button></div>
  </div>`;
}

// Readout and Component lists of the 2D form: a heatmap takes readouts with two dimensions, a line any plottable one.
function readoutMenu(app, anchor) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], heat = p.type === 'heat' || p.type === 'multi', cur = groupOf(cat, p.type === 'heat' ? p.z : p.y);
  const ok = q => (heat ? q.map : q.plot);
  const items = readoutGroups(cat).map((g, i) => {
    const can = g.items.some(ok), one = g.items.length === 1 && (g.items[0].component === null || g.items[0].component === undefined);
    const why = g.items[0].why || (heat ? 'one dimension: no map' : 'not plottable');
    return { value: g.name, current: g.name === cur, disabled: !can, group: i === 0 ? 'Readouts' : undefined, title: can ? '' : why,
      html: `${swatch(can ? g.color : AXIS_SWATCH)}<span class="mono">${esc(g.name)}</span>${!can ? `<span class="opt-hint">${esc(why)}</span>` : one && g.items[0].unit ? `<span class="muted mono">${esc(g.items[0].unit)}</span>` : !one ? `<span class="muted">${g.items.length} components</span>` : ''}` };
  });
  openMenu(anchor, items, { label: 'Readout', cls: 'menu-select', onPick: v => app.formChange('readout', v) });
}

function componentMenu(app, anchor) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], heat = p.type === 'heat' || p.type === 'multi', q = cat.byId.get(p.type === 'heat' ? p.z : p.y);
  const items = cat.readouts.filter(r => (r.readout ?? r.id) === groupOf(cat, q?.id)).map(r => {
    const can = heat ? r.map : r.plot;
    return { value: r.component, current: r.id === q?.id, disabled: !can, title: can ? '' : r.why || '',
      html: `<span class="mono">${esc(String(r.component))}</span>${r.unit ? `<span class="muted mono">${esc(r.unit)}</span>` : ''}` };
  });
  openMenu(anchor, items, { label: 'Component', cls: 'menu-select', onPick: v => app.formChange('component', v) });
}

// The map a cut belongs to (shown when the page has two or more maps).
function mapMenu(app, anchor) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], cur = mapFor(cat, s.plots, p);
  const items = s.plots.map((q, i) => [q, i]).filter(([q]) => isMap(cat, q)).map(([q, i]) => ({ value: q.id, current: q === cur,
    html: `<span>Plot ${i + 1}</span><span class="muted mono">${esc(qName(cat, q.z))} · ${esc(q.x)} × ${esc(q.y)}</span>` }));
  openMenu(anchor, items, { label: 'Map', cls: 'menu-select', onPick: v => app.formChange('map', v) });
}

// The Y / X / Value lists of the 2D form: a heatmap's axes are its readout's dimensions; a cut's x the map's two
// axes; an independent plot's x any dimension of its readout (hidden ones too) or a readout on the same axes.
function axisMenu2d(app, anchor, which) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], m = mapFor(cat, s.plots, p);
  const opt = (q, i, group, disabled = false, why = '') => ({
    value: q.id, current: (which === 'z' ? p.z : p[which]) === q.id, disabled, group: i === 0 ? group : undefined, title: disabled ? why : '',
    html: `${swatch(disabled ? AXIS_SWATCH : q.kind === 'axis' ? AXIS_SWATCH : q.color)}<span class="mono">${esc(q.name)}</span>${disabled ? `<span class="opt-hint">${esc(why)}</span>` : q.unit ? `<span class="muted mono">${esc(q.unit)}</span>` : ''}`,
  });
  let items;
  if (which === 'z') items = cat.readouts.map((q, i) => opt(q, i, 'Readouts', !q.map, q.why || 'one dimension: no map'));
  else if (p.type === 'heat') items = stackOpts(cat, axesOf(cat, p.z), opt);
  else if (p.type === 'multi') items = dimsOf(cat, p.y).map((d, i) => opt(dimOf(cat, d), i, 'Axes'));
  else if (which === 'y') items = cat.readouts.map((q, i) => opt(q, i, 'Readouts', !q.plot || (p.cut && m && !(q.dims.includes(m.x) && q.dims.includes(m.y))), q.why || 'not on the map’s axes'));
  else if (p.cut) items = (m ? [m.x, m.y] : []).map((d, i) => opt(dimOf(cat, d), i, 'Map axes'));
  else {
    const ds = dimsOf(cat, p.y);
    const reads = cat.readouts.filter(q => q.plot && q.id !== p.y && q.dims.join() === ds.join());
    items = [...stackOpts(cat, axesOf(cat, p.y), opt), ...reads.map((q, i) => opt(q, i, 'Readouts'))];
  }
  openMenu(anchor, items, { label: { z: 'Value', y: 'Y axis', x: 'X axis', per: 'One line per' }[which], cls: 'menu-select', onPick: v => app.formChange(which, v) });
}

// The Colours list: name on the left, the map on the right, grouped as in the live plotter.
function cmapMenu(app, anchor) {
  const p = app.s.plots[app.ui.form.target], cur = p.cmap || 'auto';
  // a multi-line plot's Auto is its readout's colour from light to dark; Signed and Magnitude are for maps
  const multi = p.type === 'multi';
  const stops = k => (multi ? lineStops(app.cat, { ...p, cmap: k }) : cmapStops(k, p.rev));
  const items = CMAP_MENU.map(([k, t, group, tip]) => ({ value: k, current: k === cur, group: group || undefined,
    title: multi && k === 'auto' ? 'The readout’s colour, light to dark' : tip || '',
    html: `<span class="menu-text">${t}</span><i class="cmap-snip" style="background:${gradient(stops(k))}"></i>` }));
  openMenu(anchor, items, { label: 'Colours', cls: 'menu-cmap', onPick: v => app.formChange('cmap', v) });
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
    <button type="button" class="rt-add pl-add" data-act="add" data-fid="add">${icons.plus}<span>Add plot</span></button>
    ${ui.form && s.plots[ui.form.target] ? formHtml(app) : ''}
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
  void cat;
  // Swap for 1D plots and maps (§4a); a cut and a line change into each other with the form's Plot type.
  const kindItems = !app.run.two_d ? [{ value: 'swap', html: 'Swap x and y', disabled: p.index, title: p.index ? 'x is the index' : '' }]
    : p.type === 'heat' ? [{ value: 'swap', html: 'Swap x and y' }] : [];
  openMenu(anchor, [
    { value: 'edit', html: 'Edit…' },
    ...kindItems,
    { value: 'dup', html: 'Duplicate' },
    { value: 'up', html: 'Move up', disabled: i === 0 }, { value: 'down', html: 'Move down', disabled: i === n - 1 },
    { value: 'remove', html: 'Remove', danger: true, disabled: n === 1 },
  ], { label: `Plot ${i + 1}`, align: 'right', cls: 'menu-more', onPick: v => {
    if (v === 'edit') app.openForm(i);
    else if (v === 'swap') app.swapAxes(i);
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
    else if (act === 'add') app.addPlot();
    else if (act === 'f-y') (app.run.two_d ? axisMenu2d : axisMenu)(app, b, 'y');
    else if (act === 'f-x') (app.run.two_d ? axisMenu2d : axisMenu)(app, b, 'x');
    else if (act === 'f-z') axisMenu2d(app, b, 'z');
    else if (act === 'f-per') axisMenu2d(app, b, 'per');
    else if (act === 'f-waterfall') app.formChange('waterfall');
    else if (act === 'f-type') app.formChange('type', b.dataset.type);
    else if (act === 'f-readout') readoutMenu(app, b);
    else if (act === 'f-component') componentMenu(app, b);
    else if (act === 'f-map') mapMenu(app, b);
    else if (act === 'f-along') app.formChange('x', b.dataset.along);
    else if (act === 'f-cmap') cmapMenu(app, b);
    else if (act === 'f-rev') app.formChange('rev');
    else if (act === 'f-swap') app.formChange('swap');
    else if (act === 'f-index') app.formChange('index', !p.index);
    else if (act === 'f-color') app.formChange('color', b.dataset.color === catalogue(app.run).byId.get(p.y)?.color ? null : b.dataset.color);
    else if (act === 'f-draw') app.formChange('draw', b.dataset.draw);
    else if (act === 'f-done') app.doneForm();
    else if (act === 'f-cancel') app.cancelForm();
  });
  // The waterfall spacing: a number, or empty for auto (Enter or leaving the field applies it).
  el.addEventListener('change', e => {
    const t = e.target.closest('[data-act="f-spacing"]');
    if (!t) return;
    const v = parseFloat(t.value.replace('−', '-'));
    app.formChange('spacing', Number.isFinite(v) && v > 0 ? v : null);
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
