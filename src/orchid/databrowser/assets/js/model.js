// What to show, as plain data: scope, filters, counts, sections, items and the card/list choice. No DOM.

export const AUTO_LIMIT = 10;                    // cards up to this many runs, a list above
export const STATUSES = ['completed', 'stopped', 'error', 'running', 'interrupted'];

export function scopeRuns(runs, s, starred) {
  if (s.day === 'starred') return runs.filter(r => starred.has(r.path));
  if (s.day === 'all') return runs;
  return runs.filter(r => r.day === s.day && (!s.fridge || r.fridge === s.fridge));
}

const byType = (r, t) => !t || t === 'all' || r.kind === t;
const byStatus = (r, st) => !st || st === 'all' || r.status === st;

export function filterRuns(runs, s) {
  return runs.filter(r => byType(r, s.type) && byStatus(r, s.status));
}

// Chip counts: each filter counts within the scope with the other filter applied.
export function counts(scoped, s) {
  const type = { all: 0, sweep: 0, monitor: 0 }, status = { all: 0 };
  for (const r of scoped) {
    if (byStatus(r, s.status)) { type.all++; type[r.kind] = (type[r.kind] || 0) + 1; }
    if (byType(r, s.type)) { status.all++; status[r.status] = (status[r.status] || 0) + 1; }
  }
  return { type, status };
}

export function fridgeCounts(runs) {
  const out = new Map();
  for (const r of runs) out.set(r.fridge, (out.get(r.fridge) || 0) + 1);
  return [...out.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

export function viewMode(pref, nRuns) {
  if (pref === 'grid' || pref === 'list') return pref;
  return nRuns <= AUTO_LIMIT ? 'grid' : 'list';
}

function sortKey(sort) {
  if (sort === 'oldest') return (a, b) => (a.number ?? 0) - (b.number ?? 0) || a.id.localeCompare(b.id);
  if (sort === 'started') return (a, b) => String(b.started || '').localeCompare(String(a.started || '')) || (b.number ?? 0) - (a.number ?? 0);
  return (a, b) => (b.number ?? 0) - (a.number ?? 0) || b.id.localeCompare(a.id);     // run ID, newest first
}

// Sections: one per <date>/<fridge>. With one day, sections are per fridge; otherwise newest day first.
export function sections(runs, s) {
  const groups = new Map();
  for (const r of runs) {
    const key = `${r.day}/${r.fridge}`;
    if (!groups.has(key)) groups.set(key, { key, day: r.day, fridge: r.fridge, runs: [] });
    groups.get(key).runs.push(r);
  }
  const multiDay = s.day === 'all' || s.day === 'starred';
  return [...groups.values()].sort((a, b) => (multiDay ? b.day.localeCompare(a.day) : 0) || a.fridge.localeCompare(b.fridge))
    .map(g => ({ ...g, multiDay, samples: [...new Set(g.runs.map(r => r.sample).filter(Boolean))] }));
}

// Items of one section: runs, and series of back-to-back repeats (2+ visible runs of one series fold into
// one item, placed where its latest run would be). An expanded series is followed by its runs, newest first.
export function items(section, s, expanded) {
  const sorted = [...section.runs].sort(sortKey(s.sort));
  const bySeries = new Map();
  for (const r of sorted) if (r.series) {
    if (!bySeries.has(r.series)) bySeries.set(r.series, []);
    bySeries.get(r.series).push(r);
  }
  const out = [], placed = new Set();
  for (const r of sorted) {
    const members = r.series ? bySeries.get(r.series) : null;
    if (!members || members.length < 2) { out.push({ kind: 'run', key: r.path, run: r }); continue; }
    if (placed.has(r.series)) continue;
    placed.add(r.series);
    const runs = [...members].sort((a, b) => (b.number ?? 0) - (a.number ?? 0));
    const open = expanded.has(r.series);
    out.push({ kind: 'series', key: `series:${r.series}`, id: r.series, runs, latest: runs[0], open });
    if (open) for (const m of runs) out.push({ kind: 'run', key: m.path, run: m, child: true, series: r.series });
  }
  return out;
}

export function seriesRange(runs) {
  const ids = runs.map(r => r.id).sort();
  return `${ids[0]}–${ids[ids.length - 1]}`;
}

export function seriesTimes(runs) {
  const starts = runs.map(r => r.started).filter(Boolean).sort();
  return starts.length ? [starts[0], starts[starts.length - 1]] : [null, null];
}
