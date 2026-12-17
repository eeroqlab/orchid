// What to show, as plain data: scope, filters, counts, sections and items. No DOM.

export const STATUSES = ['completed', 'stopped', 'error', 'running', 'interrupted'];

// ── days and hours (polish-07) ───────────────────────────────────────

// A count with a thin space between thousands: 6214 -> "6 214" (L2).
export const thin = n => String(n ?? 0).replace(/\B(?=(\d{3})+(?!\d))/g, '\u2009');

const isDay = d => /^\d{4}-\d{2}-\d{2}$/.test(d || '');
const utc = d => Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10));
const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

// Today as the browser's local date, YYYY-MM-DD.
export function localToday(now = new Date()) {
  const p = n => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function addDays(day, n) {
  return new Date(utc(day) + n * 864e5).toISOString().slice(0, 10);
}

// L3: how a day row reads. Today and Yesterday by name with `Wed 12-16`; the rest of the last 7 days by weekday
// with `12-14`; older (or future, or not a date) by the date itself as the name.
export function dayLabel(day, today = localToday()) {
  if (!isDay(day) || !isDay(today)) return { name: day, date: '' };
  const ago = Math.round((utc(today) - utc(day)) / 864e5), wd = WEEKDAYS[new Date(utc(day)).getUTCDay()];
  if (ago === 0 || ago === 1) return { name: ago ? 'Yesterday' : 'Today', date: `${wd.slice(0, 3)} ${day.slice(5)}` };
  if (ago > 1 && ago < 7) return { name: wd, date: day.slice(5) };
  return { name: day, date: '' };
}

// The hour a run started, in its own recorded time (as its start time shows), or null.
export function hourOf(run) {
  const m = /^\d{4}-\d\d-\d\d[T ](\d\d):/.exec(run?.started || '');
  return m && +m[1] < 24 ? +m[1] : null;
}

// Runs per start hour, 24 entries (the activity strip's data; the server sends the same as `day.hours`).
export function perHour(runs) {
  const out = new Array(24).fill(0);
  for (const r of runs) { const h = hourOf(r); if (h !== null) out[h]++; }
  return out;
}

// The strip's bars: height as a fraction of the day's busiest hour, and the tooltip.
export function stripBars(hours) {
  const max = Math.max(0, ...hours);
  const p = n => String(n).padStart(2, '0');
  return hours.map((n, h) => ({ h, n, f: max ? n / max : 0, tip: `${p(h)}:00–${p((h + 1) % 24)}:00 · ${n} run${n === 1 ? '' : 's'}` }));
}

// The "Earlier" row: `2026-12-02 … 11-02` (the later end in full, the other without the year when it's the same).
export function earlierText(first, last) {
  return `${first} … ${first.slice(0, 4) === last.slice(0, 4) ? last.slice(5) : last}`;
}

// L4: a month grid, Monday first: 42 cells of {day, inMonth}. `month` is YYYY-MM.
export function monthGrid(month) {
  const first = `${month}-01`, wd = (new Date(utc(first)).getUTCDay() + 6) % 7;
  const start = addDays(first, -wd);
  return Array.from({ length: 42 }, (_, i) => { const day = addDays(start, i); return { day, inMonth: day.startsWith(month) }; });
}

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

// In an hour group the fridges share one list and run IDs are per fridge, so runs go by start time: newest first,
// or oldest first with the Oldest first sort (within one fridge that is the ID order anyway).
function sortKey(sort, hourly = false) {
  if (hourly) {
    const t = r => String(r.started || '');
    return sort === 'oldest' ? (a, b) => t(a).localeCompare(t(b)) || (a.number ?? 0) - (b.number ?? 0)
      : (a, b) => t(b).localeCompare(t(a)) || (b.number ?? 0) - (a.number ?? 0);
  }
  if (sort === 'oldest') return (a, b) => (a.number ?? 0) - (b.number ?? 0) || a.id.localeCompare(b.id);
  if (sort === 'started') return (a, b) => String(b.started || '').localeCompare(String(a.started || '')) || (b.number ?? 0) - (a.number ?? 0);
  return (a, b) => (b.number ?? 0) - (a.number ?? 0) || b.id.localeCompare(a.id);     // run ID, newest first
}

// L5: is the scope one day (all its fridges, or one fridge)? Then its runs are grouped by start hour.
export const byHour = s => !!s.day && s.day !== 'all' && s.day !== 'starred';

// Sections: one per start hour for one day (newest hour first; oldest first with the Oldest first sort; runs
// without a start time last), else one per <date>/<fridge>, newest day first.
export function sections(runs, s) {
  if (byHour(s)) {
    const groups = new Map();
    for (const r of runs) {
      const h = hourOf(r);
      if (!groups.has(h)) groups.set(h, { key: `h:${h ?? 'none'}`, hour: h, day: r.day, fridge: null, runs: [] });
      groups.get(h).runs.push(r);
    }
    const up = s.sort === 'oldest';
    return [...groups.values()].sort((a, b) => (a.hour === null) - (b.hour === null) || (up ? a.hour - b.hour : b.hour - a.hour))
      .map(g => ({ ...g, multiDay: false, samples: [] }));
  }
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

// A run's fold: its series, and in an hour section also the hour (polish-07 L5: a fold never spans two hours).
export function foldId(run, section) {
  if (!run.series) return null;
  return section && 'hour' in section && section.hour !== undefined ? `${run.series}@${section.hour ?? 'none'}` : run.series;
}

// Items of one section: runs, and series of back-to-back repeats (2+ visible runs of one series fold into
// one item, placed where its latest run would be). An expanded series is followed by its runs, newest first.
// In an hour section a series folds per hour, so its runs in each hour make their own item.
export function items(section, s, expanded) {
  const sorted = [...section.runs].sort(sortKey(s.sort, 'hour' in section));
  const byFold = new Map();
  for (const r of sorted) {
    const id = foldId(r, section);
    if (!id) continue;
    if (!byFold.has(id)) byFold.set(id, []);
    byFold.get(id).push(r);
  }
  const out = [], placed = new Set();
  for (const r of sorted) {
    const id = foldId(r, section), members = id ? byFold.get(id) : null;
    if (!members || members.length < 2) { out.push({ kind: 'run', key: r.path, run: r }); continue; }
    if (placed.has(id)) continue;
    placed.add(id);
    const runs = [...members].sort((a, b) => (b.number ?? 0) - (a.number ?? 0));
    const open = expanded.has(id);
    out.push({ kind: 'series', key: `series:${id}`, id, runs, latest: runs[0], open });
    if (open) for (const m of runs) out.push({ kind: 'run', key: m.path, run: m, child: true, series: id });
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
