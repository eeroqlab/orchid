// Right pane: the selected run. Card fields come from the index at once; the rest (files, coordinate ranges of
// trailing dims, the preview record) from /api/run when a run is selected.

import { getJSON, postJSON } from './api.js';
import { duration, esc, pct, range, size, stamp } from './format.js';
import { copyText } from './clip.js';
import { icons } from './icons.js';
import { drawInto } from './thumbs.js';

function statusPill(run, w) {
  if (run.status === 'completed') return `<span class="pill">completed</span>`;
  const extra = w !== null && w !== undefined && run.kind !== 'monitor' ? ` · ${pct(w)} written` : '';
  return `<span class="pill s-${run.status}">${esc(run.status)}${extra}</span>`;
}

function dimChip(d) {
  if (d.name === 'component' && d.labels) {
    const units = d.data_units || [];
    return `<span class="kchip">component: ${d.labels.map((l, i) => esc(l) + (units[i] ? ` ${esc(units[i])}` : '')).join(', ')}</span>`;
  }
  const n = d.n ?? '';
  return `<span class="kchip">${esc(d.name)}${n !== '' ? ` ${n}` : ''}${d.min !== undefined && d.min !== null ? ` · ${range(d.min, d.max, d.unit)}` : (d.unit ? ` · ${esc(d.unit)}` : '')}</span>`;
}

function axisRows(run, detail) {
  if (run.kind === 'monitor') {
    const n = detail?.count ?? run.count;
    // the events (count and parameters) are the Run section's events row, not here (follow-up 6)
    return `<div class="kv"><span class="k mono">time</span><span class="v mono">${n ?? '—'} samples · ${duration(run.dur)}</span></div>`;
  }
  return run.axes.map((a, i) => `<div class="kv axis"><span class="k mono">axis ${i}</span><span class="v">` +
    a.ctrls.map(c => `<span class="mono">${esc(c.name)} ${range(c.min, c.max, c.unit)}</span>`).join('') +
    `</span><span class="n mono">${a.n}</span></div>`).join('');
}

// E7: a monitor run with events: `events  262 · Vgt, RF, Vsd, B` (the count and parameters, from events.yaml).
function eventsRow(run, detail) {
  if (run.kind !== 'monitor' || !run.events) return '';
  const n = detail?.event_count, names = detail?.event_params || [];
  if (n === undefined) return '';
  return `<div class="kv kv-events"><span class="k">events</span><span class="v"><span><span class="mono">${n ?? '—'}</span>${names.length ? ` · ${names.map(esc).join(', ')}` : ''}</span></span></div>`;
}

// I3: what the preview shows, as a badge inside it ("current · nA"; a derived preview gives its rule's text) and
// its data range for the tooltip ("current: -1.29 … 2.96 nA").
function previewText(rec, thumb) {
  const src = rec?.source;
  if (!src || !thumb) return null;
  const name = String(src.readout || '').split(/ · |, | \(/)[0];
  const badge = src.rule === 'scalar' ? name + (thumb.unit ? ` · ${thumb.unit}` : '') : src.readout;
  const span = thumb.min !== null && thumb.min !== undefined ? `${esc(name)}: ${range(thumb.min, thumb.max, thumb.unit)}` : '';
  return { badge, span };
}

// I1: "design/data › 2026-12-04/iceox/0001", breakable only after a "/" or the "›": each piece is an inline block
// (so "2026-12-04" doesn't break at its hyphens), which wraps inside only if it's wider than the pane.
const seg = text => `<span class="seg">${esc(text)}</span>`;
const breakable = text => String(text).split('/').map((p, i, all) => seg(i < all.length - 1 ? p + '/' : p)).join('<wbr>');

// I5: Python that opens this run, naming its readouts and axes: with zarro's open_vault when zarro reads it the
// same way (detail.plain), else with the Data Browser's own reader (old runs: grid order of old snake runs, the
// structure from procedure.yaml).
const ident = name => { const v = String(name).replace(/\W+/g, '_').replace(/^(\d)/, '_$1'); return v || 'data'; };
const pyStr = text => /["\n]|\\$/.test(text) ? JSON.stringify(text) : `r"${text}"`;
export function pythonSnippet(absPath, run, readouts, preview, plain = false) {
  const ro = r => {
    const comp = r.dims.find(d => d.name === 'component' && d.labels);
    const bits = [r.unit, comp && comp.labels.join('|'), ...r.dims.filter(d => d !== comp).map(d => d.name)].filter(Boolean);
    return r.name + (bits.length ? ` (${bits.join(', ')})` : '');
  };
  const axes = run.kind === 'monitor' ? 'time'
    : run.axes.map(a => a.ctrls.map(c => `${c.name} (${[c.unit, a.n].filter(v => v !== null && v !== undefined && v !== '').join(', ')})`).join(' = ')).join(', ');
  const pick = readouts.find(r => r.name === preview) || readouts[0];
  const comp = pick?.dims.find(d => d.name === 'component' && d.labels);
  const call = pick ? `run.to_xarray(${JSON.stringify(pick.name)}${comp ? `, component=${JSON.stringify(comp.labels[0])}` : ''})` : '';
  return [
    plain ? 'from zarro import open_vault' : 'from orchid.databrowser.runs import open_run',
    `run = ${plain ? 'open_vault' : 'open_run'}(${pyStr(absPath)})`,
    `# readouts: ${readouts.map(ro).join(', ') || '—'}`,
    `# axes: ${axes || '—'}`,
    ...(pick ? [`${ident(pick.name)} = ${call}  # xarray.DataArray; ${call.replace('to_xarray', 'read')} gives numpy`] : []),
    '',
  ].join('\n');
}

const MAC = /Mac/.test(navigator.platform || navigator.userAgent);
const REVEAL = MAC ? 'Reveal in Finder' : /Win/.test(navigator.platform || navigator.userAgent) ? 'Show in Explorer' : 'Show in file manager';
const COPIED_MS = 1500;


export class Inspector {
  constructor(el, app) {
    this.el = el; this.app = app; this.detail = null; this.detailFor = null; this.loading = null;
    this.copied = null;                          // the copy key showing its check: "copy" or "python"
    this.lastPath = null;
  }

  async load(path) {
    if (!path || this.detailFor === path || this.loading === path) return;
    this.loading = path;
    try {
      const d = await getJSON(`/api/run?root=${this.app.root}&path=${encodeURIComponent(path)}`);
      if (this.app.s.sel === path) { this.detail = d; this.detailFor = path; this.render(); }
    } catch { /* the run went away: the index poll will drop it */ }
    finally { if (this.loading === path) this.loading = null; }
  }

  render() {
    const app = this.app, path = app.s.sel, run = path ? app.byPath.get(path) : null;
    if (!run) {
      this.lastPath = null;
      this.el.innerHTML = `<div class="pane-body"><div class="well empty">Select a run to see it here.</div></div>`;
      return;
    }
    // A re-render (poll, preview arriving, copy check) keeps the pane's scroll and the focused key; a new run starts at the top.
    const same = path === this.lastPath;
    const top = same ? this.el.querySelector('.pane-body')?.scrollTop || 0 : 0;
    const fid = this.el.contains(document.activeElement) ? document.activeElement.dataset?.fid : null;
    if (!same) { this.copied = null; this.lastPath = path; }
    const detail = this.detailFor === path ? this.detail : null;
    if (!detail) this.load(path);
    const rec = app.thumbs.get(path) || detail?.preview || null;
    const w = run.written ?? rec?.written ?? null;
    const thumb = rec?.thumb ? { ...rec.thumb, source: rec.source?.readout } : null;
    const starOn = app.starred.has(path);
    const slice = thumb?.slices?.length ? `<span class="badge dark">${thumb.slices.map(s => `${esc(s.label)} = middle of ${s.n}`).join(', ')}</span>` : '';
    const pv = previewText(rec, thumb);
    const readouts = (detail?.readouts || run.readouts).map(r => `<div class="ro">
        <div class="ro-head"><span class="mono">${esc(r.name)}</span><span class="muted mono">${esc(r.unit || '')}</span><span class="muted">${esc(r.kind)}</span></div>
        ${r.dims.length ? `<div class="kchips">${r.dims.map(dimChip).join('')}</div>` : ''}</div>`).join('');
    const files = detail ? detail.files.join(', ') : '…';
    const abs = detail?.abs_path || '';
    const rootName = app.rootInfo()?.name || '';
    const done = act => this.copied === act ? icons.check : '';
    const starTip = starOn ? 'Unstar run' : 'Star run';
    this.el.innerHTML = `<div class="pane-body insp">
      <div class="insp-head">
        <div class="crumbs mono">${esc(run.day)} / ${esc(run.fridge)} / ${esc(run.id)} ${statusPill(run, w)}</div>
        <div class="insp-title"><span class="big mono">${esc(run.id)}</span><span class="pname">${esc(run.name)}</span><span class="muted">${esc(run.kind)}</span></div>
      </div>
      <div class="well preview thumb" data-thumb="${esc(path)}" role="img" aria-label="Preview${pv ? `: ${esc(pv.badge)}` : ''}"${pv?.span ? ` title="${pv.span}"` : ''}>${slice}${pv ? `<span class="badge dark ro-badge">${esc(pv.badge)}</span>` : ''}${thumb ? '' : '<span class="muted wait">preview…</span>'}</div>
      <div class="actions">
        <button type="button" class="key go" data-act="open" data-fid="insp:open" title="Open in Plot (Enter)">${icons.plot}<span>Open in Plot</span></button>
        <button type="button" class="key icon" data-act="star" data-path="${esc(path)}" data-fid="insp:star" aria-pressed="${starOn}" title="${starTip}" aria-label="${starTip}">${starOn ? icons.starFilled : icons.star}</button>
        <button type="button" class="key icon" data-act="copy" data-fid="insp:copy" title="Copy path" aria-label="Copy path">${done('copy') || icons.copy}</button>
        <button type="button" class="key icon" data-act="python" data-fid="insp:python" title="Copy Python to open this run" aria-label="Copy Python to open this run"${detail ? '' : ' disabled'}>${done('python') || icons.code}</button>
        ${detail && detail.can_reveal ? `<button type="button" class="key icon" data-act="reveal" data-fid="insp:reveal" title="${REVEAL}" aria-label="${REVEAL}">${icons.reveal}</button>` : ''}
      </div>
      <h2 class="label">Grid</h2><div class="kvs">${axisRows(run, detail)}</div>
      <h2 class="label">Readouts</h2><div class="ros">${readouts}</div>
      <h2 class="label">Run</h2><div class="kvs">
        <div class="kv"><span class="k">path</span><span class="v mono path"${abs ? ` title="${esc(abs)}"` : ''}><span>${rootName ? `${breakable(rootName)} ${seg('›')}<wbr> ` : ''}${breakable(run.path)}</span></span></div>
        <div class="kv"><span class="k">fridge</span><span class="v">${esc(run.fridge)}</span></div>
        <div class="kv"><span class="k">sample · operator</span><span class="v">${esc(run.sample || '—')} · ${esc(run.operator || '—')}</span></div>
        <div class="kv"><span class="k">started</span><span class="v mono">${stamp(run.started)}</span></div>
        <div class="kv"><span class="k">duration</span><span class="v mono">${duration(run.dur)}</span></div>
        <div class="kv"><span class="k">size</span><span class="v mono">${size(rec?.size)}</span></div>${eventsRow(run, detail)}
        <div class="kv"><span class="k">write mode</span><span class="v mono">${esc(run.settings?.write_mode || (run.kind === 'monitor' ? 'streaming' : '—'))}</span></div>
        <div class="kv"><span class="k">files</span><span class="v mono wrap">${esc(files)}</span></div>
      </div></div>`;
    if (top) this.el.querySelector('.pane-body').scrollTop = top;
    if (fid) this.el.querySelector(`[data-fid="${CSS.escape(fid)}"]`)?.focus({ preventScroll: true });
    const well = this.el.querySelector('.preview');
    drawInto(well, thumb, w);
    if (!rec) app.thumbs.want([path, ...app.thumbs._want]);
  }

  async action(act, app) {
    const path = app.s.sel;
    if (!path) return;
    if (act === 'open') app.open(path);
    else if (act === 'copy' || act === 'python') {
      const d = this.detailFor === path ? this.detail : null;
      if (!d) return;
      const preview = String(app.thumbs.get(path)?.source?.readout || '').split(/ · |, | \(/)[0];
      const text = act === 'copy' ? d.abs_path : pythonSnippet(d.abs_path, app.byPath.get(path) || d, d.readouts, preview, d.plain === true);
      if (!await copyText(text)) { app.toast("Couldn't copy: the browser blocked the clipboard"); return; }
      app.toast('Copied');
      this.copied = act; this.render();
      clearTimeout(this._copiedTimer);
      this._copiedTimer = setTimeout(() => { this.copied = null; this.render(); }, COPIED_MS);
    } else if (act === 'reveal') {
      try { await postJSON('/api/reveal', { root: app.root, path }); } catch { app.toast('Could not reveal the folder'); }
    }
  }
}
