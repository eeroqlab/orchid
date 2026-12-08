// Right pane: the selected run. Card fields come from the index at once; the rest (files, coordinate ranges of
// trailing dims, the preview record) from /api/run when a run is selected.

import { getJSON, postJSON } from './api.js';
import { axisLabel, clock, duration, esc, num, pct, range, size, stamp } from './format.js';
import { icons } from './icons.js';
import { drawInto, GRADIENT } from './thumbs.js';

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
    const ev = run.events ? `<span class="muted">with events${detail?.event_count != null ? ` (${detail.event_count})` : ''}</span>` : '';
    return `<div class="kv"><span class="k mono">time</span><span class="v mono">${n ?? '—'} samples · ${duration(run.dur)} ${ev}</span></div>`;
  }
  return run.axes.map((a, i) => `<div class="kv axis"><span class="k mono">axis ${i}</span><span class="v">` +
    a.ctrls.map(c => `<span class="mono">${esc(c.name)} ${range(c.min, c.max, c.unit)}</span>`).join('') +
    `</span><span class="n mono">${a.n}</span></div>`).join('');
}

function previewNotes(thumb, run) {
  if (!thumb) return '';
  const x = thumb.x, y = thumb.y;
  let out = '';
  if (x) out += `<div class="pv-x mono"><span>${num(x.min)}</span><span>${esc(x.label)}${x.unit ? ` · ${esc(x.unit)}` : ''}</span><span>${num(x.max)}</span></div>`;
  out += `<div class="pv-line"><span class="muted">Preview</span> <span class="mono">${esc(thumb.source || '')}${thumb.unit ? ` (${esc(thumb.unit)})` : ''}</span></div>`;
  if (y) out += `<div class="pv-line mono">↑ ${esc(y.label)} ${num(y.min)} … ${num(y.max)}${y.unit ? ` ${esc(y.unit)}` : ''}</div>`;
  if (thumb.type === 'map') out += `<div class="cbar"><span class="mono">${num(thumb.min)}</span><span class="bar" style="background:${GRADIENT}"></span><span class="mono">${num(thumb.max)}${thumb.unit ? ` ${esc(thumb.unit)}` : ''}</span></div>`;
  return out;
}

export class Inspector {
  constructor(el, app) {
    this.el = el; this.app = app; this.detail = null; this.detailFor = null; this.loading = null;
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
      this.el.innerHTML = `<div class="pane-body"><div class="well empty">Select a run to see it here.</div></div>`;
      return;
    }
    const detail = this.detailFor === path ? this.detail : null;
    if (!detail) this.load(path);
    const rec = app.thumbs.get(path) || detail?.preview || null;
    const w = run.written ?? rec?.written ?? null;
    const thumb = rec?.thumb ? { ...rec.thumb, source: rec.source?.readout } : null;
    const starOn = app.starred.has(path);
    const slice = thumb?.slices?.length ? `<span class="badge dark">${thumb.slices.map(s => `${esc(s.label)} = middle of ${s.n}`).join(', ')}</span>` : '';
    const readouts = (detail?.readouts || run.readouts).map(r => `<div class="ro">
        <div class="ro-head"><span class="mono">${esc(r.name)}</span><span class="muted mono">${esc(r.unit || '')}</span><span class="muted">${esc(r.kind)}</span></div>
        ${r.dims.length ? `<div class="kchips">${r.dims.map(dimChip).join('')}</div>` : ''}</div>`).join('');
    const files = detail ? detail.files.join(', ') : '…';
    this.el.innerHTML = `<div class="pane-body insp">
      <div class="crumbs mono">${esc(run.day)} / ${esc(run.fridge)} / ${esc(run.id)} ${statusPill(run, w)}</div>
      <div class="insp-title"><span class="big mono">${esc(run.id)}</span><span class="pname">${esc(run.name)}</span><span class="muted">${esc(run.kind)}</span></div>
      <div class="well preview thumb" data-thumb="${esc(path)}">${slice}${thumb ? '' : '<span class="muted wait">preview…</span>'}</div>
      <div class="pv-notes">${previewNotes(thumb, run)}</div>
      <div class="actions">
        <button type="button" class="key go" data-act="open" data-fid="insp:open">Open in Plot <span class="hint">${icons.enter}</span></button>
        <button type="button" class="key" data-act="star" data-path="${esc(path)}" data-fid="insp:star" aria-pressed="${starOn}">${starOn ? icons.starFilled : icons.star}${starOn ? 'Starred' : 'Star'}</button>
        <button type="button" class="key" data-act="copy" data-fid="insp:copy">${icons.copy}Copy path</button>
        ${detail && detail.can_reveal ? `<button type="button" class="key" data-act="reveal" data-fid="insp:reveal">${icons.reveal}Reveal folder</button>` : ''}
      </div>
      <h2 class="label">Grid</h2><div class="kvs">${axisRows(run, detail)}</div>
      <h2 class="label">Readouts · recorded together</h2><div class="ros">${readouts}</div>
      <h2 class="label">Run</h2><div class="kvs">
        <div class="kv"><span class="k">path</span><span class="v mono wrap">${esc(detail?.abs_path || run.path)}</span></div>
        <div class="kv"><span class="k">fridge</span><span class="v">${esc(run.fridge)}</span></div>
        <div class="kv"><span class="k">sample · operator</span><span class="v">${esc(run.sample || '—')} · ${esc(run.operator || '—')}</span></div>
        <div class="kv"><span class="k">started</span><span class="v mono">${stamp(run.started)}</span></div>
        <div class="kv"><span class="k">duration</span><span class="v mono">${duration(run.dur)}</span></div>
        <div class="kv"><span class="k">size</span><span class="v mono">${size(rec?.size)}</span></div>
        <div class="kv"><span class="k">write mode</span><span class="v mono">${esc(run.settings?.write_mode || (run.kind === 'monitor' ? 'streaming' : '—'))}</span></div>
        <div class="kv"><span class="k">files</span><span class="v mono wrap">${esc(files)}</span></div>
      </div></div>`;
    const well = this.el.querySelector('.preview');
    drawInto(well, thumb, w);
    if (!rec) app.thumbs.want([path, ...app.thumbs._want]);
  }

  async action(act, app) {
    const path = app.s.sel;
    if (!path) return;
    if (act === 'open') app.open(path);
    else if (act === 'copy') {
      const text = this.detail?.abs_path || path;
      try { await navigator.clipboard.writeText(text); app.toast('Path copied'); }
      catch { app.toast(text); }
    } else if (act === 'reveal') {
      try { await postJSON('/api/reveal', { root: app.root, path }); } catch { app.toast('Could not reveal the folder'); }
    }
  }
}
