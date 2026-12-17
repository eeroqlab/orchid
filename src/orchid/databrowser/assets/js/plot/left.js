// Left pane: the plots and the edit form (brief §4, polish-01 P1–P6), like the live plotter's sidebar in our look.
// The form edits the plot itself: every pick shows at once; Done keeps it, Cancel puts the plot back (or removes a
// plot that Add plot made).

import { esc } from '../format.js';
import { icons } from '../icons.js';
import { openMenu } from '../menu.js';
import { CMAP_MENU, DRAWS, PALETTE, axesOf, catalogue, cmapStops, colorOf, dimOf, dimsOf, gradient, groupOf, hiddenOf, isMap, kindOf,
  lineStops, mapFor, mapsOf, qName, readoutGroups, subtitle } from './model.js';



// ── the form (brief plot-2d §4): the live plotter's (Plot type, Readout, Component, then the type's fields), one
// for 1D and 2D runs. A 1D run has Line only; its X axis also has the index toggle and ⇅ (the sweep axis on y). ──

const KIND_HINT = {
  cut: hidden => `A row of the map: follows its cursor and shows its pinned cuts and steps.${hidden.length ? ` ${hidden.join(', ')} ${hidden.length === 1 ? 'has a slider' : 'have sliders'} under the plot.` : ''}`,
  line: () => 'On its own: a slider under the plot for each other axis. The map cursor and pins don’t touch it.',
  multi: hidden => `One line per value, coloured along the map; above 60 lines every k-th is drawn.${hidden.length ? ` ${hidden.join(', ')} ${hidden.length === 1 ? 'has a slider' : 'have sliders'} under the plot.` : ''}`,
};

const TYPES_ALL = [['line', 'Line'], ['cut', 'Line cut'], ['multi', 'Multi-line'], ['heat', 'Heatmap']];
const GLYPH = { line: icons.glyphLine, cut: icons.glyphCut, multi: icons.glyphMulti, heat: icons.glyphHeat };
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
  // Plot type (X2): a sunken track of four glyphs; the chosen type's name on the label line.
  const types = TYPES_ALL.map(([k, t]) => {
    const on = kind === k, off = !on && why[k];
    return `<button type="button" class="pf-seg${on ? ' on' : ''}" role="radio" aria-checked="${on}" aria-label="${t}"${off ? ` aria-disabled="true" title="${t}: ${off}"` : ` title="${t}" data-act="f-type" data-type="${k}"`} data-fid="f-type-${k}" tabindex="${on ? 0 : -1}">${GLYPH[k]}</button>`;
  }).join('');
  const typeName = TYPES_ALL.find(([k]) => k === kind)?.[1] || '';
  // A field (X1): one sunken row, the name inside on the left, then the value (mono), the unit (muted, right), the
  // chevron. Read only: the same row without a chevron.
  const row = (act, name, val, { unit = '', note = '', aria = `${name}: ${val}`, ro = false } = {}) =>
    `<button type="button" class="pf-row${ro ? ' ro' : ''}" data-fid="${act}"${ro ? ' aria-disabled="true"' : ` data-act="${act}" aria-haspopup="listbox" aria-expanded="false"`} aria-label="${esc(aria)}">` +
    `<span class="pf-name">${name}</span><span class="pf-val mono">${esc(val)}</span>${note ? `<span class="pf-note">${esc(note)}</span>` : ''}` +
    `${unit ? `<span class="pf-unit mono">${esc(unit)}</span>` : ''}${ro ? '' : `<span class="chev-r">${icons.chevDown}</span>`}</button>`;
  const axisRow = (act, name, id) => { const a = cat.byId.get(id); return row(act, name, a?.name ?? '', { unit: a?.unit || '' }); };
  const swap = (tip = 'Swap x and y') => `<button type="button" class="key icon swap" data-act="f-swap" data-fid="f-swap" title="${tip}" aria-label="${tip}">${icons.swap}</button>`;
  const check = (act, label, on, tip = '') => `<button type="button" class="pf-check" role="checkbox" aria-checked="${on}" data-act="${act}" data-fid="${act}"${tip ? ` title="${tip}"` : ''}><span class="idx-box">${on ? icons.check : ''}</span>${label}</button>`;
  const seg = (label, id, opts) => `<div class="pf-field"><span class="pf-label" id="${id}">${label}</span><div class="seg" role="radiogroup" aria-labelledby="${id}">${opts}</div></div>`;
  const colour = () => {
    const chosen = colorOf(cat, p);
    return `<div class="pf-field"><span class="pf-label" id="pf-col">Colour</span>
        <div class="swatches" role="radiogroup" aria-labelledby="pf-col">${PALETTE.map(([c, n]) => `<button type="button" class="swatch${c === chosen ? ' on' : ''}" role="radio" aria-checked="${c === chosen}" aria-label="${n}" title="${n}" data-act="f-color" data-color="${c}" data-fid="f-color-${n}" style="--c:${c}"></button>`).join('')}</div></div>
      ${seg('Draw as', 'pf-draw', DRAWS.map(([k, t]) => `<button type="button" class="seg-opt${p.draw === k ? ' on' : ''}" role="radio" aria-checked="${p.draw === k}" data-act="f-draw" data-draw="${k}" data-fid="f-draw-${k}">${t}</button>`).join(''))}`;
  };
  const q = cat.byId.get(kind === 'heat' ? p.z : p.y);
  const cmapField = stops => {
    const k = p.cmap || 'auto', name = CMAP_MENU.find(([c]) => c === k)?.[1] || 'Auto';
    return `<button type="button" class="pf-row" data-act="f-cmap" data-fid="f-cmap" aria-haspopup="listbox" aria-expanded="false" aria-label="Colours: ${name}"><span class="pf-name">Colours</span><span class="pf-val">${name}</span><i class="cmap-snip" style="background:${gradient(stops)}"></i><span class="chev-r">${icons.chevDown}</span></button>
      ${check('f-rev', 'Reverse colours', !!p.rev)}`;
  };
  // Readout, and Component when the readout has components; a cut shows its map's, read only.
  const group = readoutGroups(cat).find(g => g.name === groupOf(cat, q?.id));
  const comps = group && group.items.some(r => r.component !== null && r.component !== undefined);
  // 1D after ⇅: the sweep axis is on y, and the Readout field shows it (pick a readout to put one back).
  const readout = (ro = false, note = '') => (q?.kind === 'axis'
    ? row('f-readout', 'Readout', q.name, { unit: q.unit || '', ro, note })
    : row('f-readout', 'Readout', group?.name ?? '', { unit: comps ? '' : q?.unit || '', ro, note, aria: `Readout: ${group?.name ?? ''}${note ? `, ${note}` : ''}` }));
  const component = (ro = false) => (comps ? row('f-component', 'Component', String(q?.component ?? ''), { unit: q?.unit || '', ro }) : '');
  let fields;
  if (kind === 'cut') {
    const m = mapFor(cat, s.plots, p), mi = s.plots.indexOf(m);
    const along = [m.x, m.y].map(d => `<button type="button" class="seg-opt mono${p.x === d ? ' on' : ''}" role="radio" aria-checked="${p.x === d}" data-act="f-along" data-along="${esc(d)}" data-fid="f-along-${esc(d)}">${esc(qName(cat, d))}</button>`).join('');
    fields = `${maps.length > 1 ? row('f-map', 'Map', `Plot ${mi + 1}`, { unit: qName(cat, m.z) }) : ''}
      ${readout(true, `from Plot ${mi + 1}`)}
      ${component(true)}
      ${seg('Along', 'pf-along', along)}
      <p class="note pf-hint">${esc(KIND_HINT.cut(hiddenOf(cat, p, s.plots)))}</p>
      ${colour()}`;
  } else {
    const head = `${readout()}${component()}`;
    if (kind === 'heat') {
      fields = `${head}
        <div class="pf-xrow">${axisRow('f-x', 'X axis', p.x)}${swap()}</div>
        ${axisRow('f-y', 'Y axis', p.y)}
        ${cmapField(cmapStops(p.cmap || 'auto', p.rev))}`;
    } else if (kind === 'multi') {
      // the live plotter's Multi-line: X axis, One line per, Colours, Lines (waterfall and its spacing)
      const wf = !!p.waterfall;
      const unit = q?.unit ? ` <span class="muted mono">${esc(q.unit)}</span>` : '';
      fields = `${head}
        <div class="pf-xrow">${axisRow('f-x', 'X axis', p.x)}${swap('Swap x and one line per')}</div>
        ${axisRow('f-per', 'One line per', p.per)}
        ${cmapField(lineStops(cat, p))}
        <div class="pf-field"><span class="pf-label">Lines</span><div class="pf-xrow">
          <button type="button" class="key index${wf ? ' pressed' : ''}" data-act="f-waterfall" data-fid="f-waterfall" aria-pressed="${wf}" title="Lift each line by its place along ${esc(qName(cat, p.per))}"><span class="idx-box">${wf ? icons.check : ''}</span>waterfall</button>
          ${wf ? `<label class="pf-spacing"><span class="note">spacing</span><input class="num mono" type="text" inputmode="decimal" data-act="f-spacing" data-fid="f-spacing" value="${p.spacing ?? ''}" placeholder="auto" aria-label="Waterfall spacing per ${esc(qName(cat, p.per))} step (empty: auto)" spellcheck="false" autocomplete="off">${unit}</label>` : ''}
        </div></div>
        <p class="note pf-hint">${esc(KIND_HINT.multi(hiddenOf(cat, p, s.plots)))}</p>`;
    } else {
      const xq = cat.byId.get(p.x);
      const xRow = p.index ? row('f-x', 'X axis', 'index', { ro: true, aria: 'X axis: index' }) : row('f-x', 'X axis', xq?.name ?? '', { unit: xq?.unit || '' });
      // P6: 1D "Plot against index" is a checkbox row under X axis, so the X axis row has the full width
      fields = `${head}
        <div class="pf-xrow">${xRow}${one || !dimOf(cat, p.x) ? swap() : ''}</div>
        ${one ? check('f-index', 'Plot against index', !!p.index, 'Plot against the point number') : `<p class="note pf-hint">${esc(KIND_HINT.line())}</p>`}
        ${colour()}`;
    }
  }
  return `<div class="pl-form" role="group" aria-label="${title}">
    <div class="pf-title">${title}</div>
    <div class="pf-field"><span class="pf-label-row"><span class="pf-label" id="pf-type">Plot type</span><span class="pf-type-name">${typeName}</span></span>
      <div class="pf-track" role="radiogroup" aria-labelledby="pf-type">${types}</div></div>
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
      html: `<span class="mono">${esc(g.name)}</span>${!can ? `<span class="opt-hint">${esc(why)}</span>` : one && g.items[0].unit ? `<span class="muted mono">${esc(g.items[0].unit)}</span>` : !one ? `<span class="muted">${g.items.length} components</span>` : ''}` };
  });
  openMenu(anchor, items, { label: 'Readout', field: true, cls: 'menu-select', onPick: v => app.formChange('readout', v) });
}

function componentMenu(app, anchor) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], heat = p.type === 'heat' || p.type === 'multi', q = cat.byId.get(p.type === 'heat' ? p.z : p.y);
  const items = cat.readouts.filter(r => (r.readout ?? r.id) === groupOf(cat, q?.id)).map(r => {
    const can = heat ? r.map : r.plot;
    return { value: r.component, current: r.id === q?.id, disabled: !can, title: can ? '' : r.why || '',
      html: `<span class="mono">${esc(String(r.component))}</span>${r.unit ? `<span class="muted mono">${esc(r.unit)}</span>` : ''}` };
  });
  openMenu(anchor, items, { label: 'Component', field: true, cls: 'menu-select', onPick: v => app.formChange('component', v) });
}

// The map a cut belongs to (shown when the page has two or more maps).
function mapMenu(app, anchor) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], cur = mapFor(cat, s.plots, p);
  const items = s.plots.map((q, i) => [q, i]).filter(([q]) => isMap(cat, q)).map(([q, i]) => ({ value: q.id, current: q === cur,
    html: `<span>Plot ${i + 1}</span><span class="muted mono">${esc(qName(cat, q.z))} · ${esc(q.x)} × ${esc(q.y)}</span>` }));
  openMenu(anchor, items, { label: 'Map', field: true, cls: 'menu-select', onPick: v => app.formChange('map', v) });
}

// The Y / X / Value lists of the 2D form: a heatmap's axes are its readout's dimensions; a cut's x the map's two
// axes; an independent plot's x any dimension of its readout (hidden ones too) or a readout on the same axes.
function axisMenu2d(app, anchor, which) {
  const { cat, s, ui } = app;
  const p = s.plots[ui.form.target], m = mapFor(cat, s.plots, p);
  const opt = (q, i, group, disabled = false, why = '') => ({
    value: q.id, current: (which === 'z' ? p.z : p[which]) === q.id, disabled, group: i === 0 ? group : undefined, title: disabled ? why : '',
    html: `<span class="mono">${esc(q.name)}</span>${disabled ? `<span class="opt-hint">${esc(why)}</span>` : q.unit ? `<span class="muted mono">${esc(q.unit)}</span>` : ''}`,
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
  openMenu(anchor, items, { label: { z: 'Value', y: 'Y axis', x: 'X axis', per: 'One line per' }[which], field: true, cls: 'menu-select', onPick: v => app.formChange(which, v) });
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
  openMenu(anchor, items, { label: 'Colours', field: true, cls: 'menu-cmap', onPick: v => app.formChange('cmap', v) });
}

export function renderLeft(el, app) {
  const { s, cat, run, ui } = app;
  const head = `<header class="plot-head"><h2 class="plot-title">Plots</h2></header>`;
  if (!run.one_d && !run.two_d) {
    el.innerHTML = `<div class="pane-body pl">${head}<p class="note">${esc(run.note || 'Nothing here can be plotted yet.')}</p></div>`;
    return;
  }
  const rows = s.plots.map((p, i) => {
    // the Plot type's glyph (X2), in the line's colour; a heatmap's in ink
    const col = p.type === 'heat' ? '#181817' : colorOf(cat, p);
    const tile = `<span class="pl-tile well" style="color:${col}">${GLYPH[kindOf(p)]}</span>`;
    // S1 (Browse polish-07): the selected row's tint and short bar, no ring
    return `<div class="pl-row${i === s.sel ? ' sel' : ''}" role="listitem">${i === s.sel ? '<span class="selbar" aria-hidden="true"></span>' : ''}
      <button type="button" class="pl-main" data-act="select" data-i="${i}" data-fid="row:${p.id}" aria-pressed="${i === s.sel}">
        ${tile}
        <span class="pl-text"><span class="pl-name">Plot ${i + 1}</span><span class="pl-sub">${esc(subtitle(cat, p))}</span></span>
      </button>
      <button type="button" class="key icon pl-more" data-act="more" data-i="${i}" data-fid="more:${p.id}" aria-label="Plot ${i + 1} actions" aria-haspopup="listbox" aria-expanded="false">${icons.more}</button>
    </div>`;
  }).join('');
  // Readouts not plotted here: on a 1D run, those that open in 2D ("trace · in 2D"); on either, those the page can't
  // take yet, said as why ("too large · 55 M values" → "is too large to plot yet (55 M values)").
  const notIn = cat.readouts.filter(q => !q.plot && q.why?.endsWith('in 2D'));
  const later = cat.readouts.filter(q => !q.plot && !q.why?.endsWith('in 2D'));
  const laterWhy = q => q.why?.startsWith('too large') ? `is too large to plot yet (${q.why.split(' · ')[1]})`
    : q.why?.startsWith('two label') ? 'has two label axes' : 'has no axes to plot against';
  const big = later.some(q => q.why?.startsWith('too large'));
  el.innerHTML = `<div class="pane-body pl${s.outline === false ? ' no-outline' : ''}">
    ${head}
    <div class="pl-list" role="list">${rows}</div>
    <button type="button" class="rt-add pl-add" data-act="add" data-fid="add">${icons.plus}<span>Add plot</span></button>
    ${ui.form && s.plots[ui.form.target] ? formHtml(app) : ''}
    ${notIn.length && !run.two_d ? `<div class="pl-not well"><span class="pl-not-title">Not in 1D</span><span>${notIn.map(q => `<span class="mono">${esc(q.name)}</span> is a ${esc(q.why.split(' · ')[0])}`).join('; ')}. ${notIn.length === 1 ? 'It opens' : 'They open'} in the 2D workspace.</span></div>` : ''}
    ${later.length ? `<div class="pl-not well"><span class="pl-not-title">Not yet</span><span>${later.map(q => `<span class="mono">${esc(q.name)}</span> ${esc(laterWhy(q))}`).join('; ')}.${big ? ' The page reads a readout whole, up to 25 M values; reading only the part shown comes later.' : ''}</span></div>` : ''}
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
    html: `<span class="mono">${esc(q.name)}</span>${disabled ? `<span class="opt-hint">${esc(q.why)}</span>` : q.unit ? `<span class="muted mono">${esc(q.unit)}</span>` : ''}`,
  });
  const reads = cat.readouts.filter(q => q.plot || which === 'y');
  openMenu(anchor, [...cat.axis.map((q, i) => opt(q, i, 'Sweep axis')), ...reads.map((q, i) => opt(q, i, 'Readouts', !q.plot))],
    { label: which === 'y' ? 'Y axis' : 'X axis', field: true, cls: 'menu-select', onPick: v => app.formChange(which, v) });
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
