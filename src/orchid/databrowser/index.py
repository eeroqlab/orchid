"""Find the saved runs under a data root and describe each one from its small files.

A run folder is any folder holding ``vault.zarr/zarr.json``. The lab layout is
``<root>/<date>/<fridge>/<run_id>/``; runs one or two levels up are found too (their
day or fridge shows as ``—``). Listing reads only ``procedure.yaml``, ``metadata.yaml``
and ``vault.zarr/zarr.json`` of each run and never looks further into ``vault.zarr``.
An entry is kept until one of those files changes, so a rescan costs a few stats per run.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

import yaml

try:                                           # the C loader is several times faster
    from yaml import CSafeLoader as _Loader
except ImportError:                            # pragma: no cover
    from yaml import SafeLoader as _Loader

NONE = "—"                                     # a day or fridge the layout doesn't give
_ID = re.compile(r"^(\d+)")
_HOUR = re.compile(r"^\d{4}-\d\d-\d\d[T ](\d\d):")


def _read_yaml(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.load(f, Loader=_Loader)
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _mtime(path: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def is_run(path: str) -> bool:
    return os.path.isfile(os.path.join(path, "vault.zarr", "zarr.json"))


def _dirs(path: str):
    try:
        with os.scandir(path) as it:
            entries = [e for e in it if e.is_dir(follow_symlinks=True) and not e.name.startswith(".")
                       and e.name != "vault.zarr"]
    except OSError:
        return []
    return sorted(entries, key=lambda e: e.name)


def iter_runs(root: str | Path):
    """``(relative path, day, fridge)`` of each run under *root*, at depth 1 to 3, as they are found."""
    root = str(root)
    for a in _dirs(root):
        if is_run(a.path):
            yield a.name, NONE, NONE
            continue
        for b in _dirs(a.path):
            if is_run(b.path):
                yield f"{a.name}/{b.name}", a.name, NONE
                continue
            for c in _dirs(b.path):
                if is_run(c.path):
                    yield f"{a.name}/{b.name}/{c.name}", a.name, b.name


def find_runs(root: str | Path) -> list[tuple[str, str, str]]:
    """``(relative path, day, fridge)`` of every run under *root*, at depth 1 to 3."""
    return list(iter_runs(root))


def normalize(path: str | Path) -> str:
    """An absolute form of a root's path. Symlinks are followed except on Windows, where resolving would turn
    a mapped drive (``Z:\\data``) into its network path."""
    path = os.path.expanduser(str(path))
    return os.path.abspath(path) if os.name == "nt" else os.path.realpath(path)


def start_hour(started) -> int | None:
    """The hour a run started, in its own recorded local time (``2026-12-16T14:05:00-06:00`` → 14), as the page
    shows its start time; None without a start time."""
    m = _HOUR.match(started) if isinstance(started, str) else None
    return int(m.group(1)) if m and int(m.group(1)) < 24 else None


def run_number(run_id: str) -> int | None:
    """The leading number of a run folder's name (``0012`` → 12, ``0007_x`` → 7), None without one."""
    m = _ID.match(run_id)
    return int(m.group(1)) if m else None


# ── one run ──────────────────────────────────────────────────────────

def _fmt_seconds(s) -> str:
    if not isinstance(s, (int, float)) or s <= 0:
        return ""
    if s < 1:
        return f"{s * 1000:.3g} ms"
    return f"{s:.3g} s"


def _axes(procedure: dict) -> list[dict]:
    axes = []
    for sweep in procedure.get("sweeps") or []:
        if not isinstance(sweep, dict):
            continue
        ctrls = sweep.get("controllers") or [{"name": sweep.get("controller"), "unit": sweep.get("unit"),
                                              "min": sweep.get("min"), "max": sweep.get("max")}]
        axes.append({"n": sweep.get("n"),
                     "ctrls": [{"name": c.get("name"), "unit": c.get("unit"), "min": c.get("min"), "max": c.get("max")}
                               for c in ctrls if isinstance(c, dict)]})
    return axes


def axis_label(axis: dict) -> str:
    names = [c["name"] for c in axis.get("ctrls", []) if c.get("name")]
    if axis.get("name"):
        return axis["name"]
    return names[0] if len(names) == 1 else f"({', '.join(names)})"


def grid_text(entry: dict) -> str:
    """``Vsd 41 × Vgt 101 · snake``, ``B 15 × (Vgt, Vbg) 31``, ``4539 samples · every 10 ms``."""
    if entry["kind"] == "monitor":
        every = _fmt_seconds((entry.get("settings") or {}).get("interval"))
        count = entry.get("count")
        text = f"{count} samples" if isinstance(count, int) else "monitor"
        return f"{text} · every {every}" if every else text
    text = " × ".join(f"{axis_label(a)} {a.get('n')}" for a in entry["axes"])
    return text + (" · snake" if (entry.get("settings") or {}).get("snake") else "")


def _readouts(procedure: dict, manifest: dict) -> list[dict]:
    listed = {r.get("name"): r for r in manifest.get("readouts") or [] if isinstance(r, dict)}
    out = []
    source = procedure.get("readouts") or [
        {"name": r.get("name"), "kind": r.get("kind"), "unit": r.get("unit"), "shape": r.get("shape") or None}
        for r in listed.values()]
    for r in source:
        if not isinstance(r, dict):
            continue
        dims = r.get("trailing_dims")
        if not dims:                           # monitors: procedure.yaml has no trailing dims, the manifest does
            dims = []
            for td in (listed.get(r.get("name")) or {}).get("trailing_dims") or []:
                if not isinstance(td, dict):
                    continue
                d = {"name": td.get("name")}
                if isinstance(td.get("values"), list):
                    d.update(n=len(td["values"]), labels=td["values"])
                if td.get("data_units") is not None:
                    d["data_units"] = td["data_units"]
                if td.get("unit") is not None:
                    d["unit"] = td["unit"]
                dims.append(d)
        out.append({"name": r.get("name"), "kind": r.get("kind"), "unit": r.get("unit"),
                    "shape": r.get("shape"), "dims": [d for d in dims if isinstance(d, dict)]})
    return out


def describe(run_dir: str, rel: str, day: str, fridge: str) -> dict:
    """The card fields of one run, from its three small files."""
    procedure = _read_yaml(os.path.join(run_dir, "procedure.yaml"))
    metadata = _read_yaml(os.path.join(run_dir, "metadata.yaml"))
    zattrs = _read_json(os.path.join(run_dir, "vault.zarr", "zarr.json")).get("attributes") or {}
    manifest = zattrs.get("zarro") or {}
    meta = {**{k: v for k, v in zattrs.items() if k != "zarro"}, **metadata}

    def pick(key):
        value = meta.get(key)
        return procedure.get(key) if value is None else value

    kind = procedure.get("kind") or manifest.get("kind") or "sweep"
    settings = procedure.get("settings") or {}
    started = pick("started")
    duration = meta.get("duration_s")
    run_id = rel.rsplit("/", 1)[-1]
    entry = {
        "path": rel,
        "id": run_id,
        "number": run_number(run_id),
        "day": day,
        "fridge": fridge if fridge != NONE else (pick("fridge") or NONE),
        "name": procedure.get("name") or run_id,
        "kind": kind,
        "status": meta.get("status") or "running",
        "started": started.isoformat() if hasattr(started, "isoformat") else started,
        "dur": float(duration) if isinstance(duration, (int, float)) else None,
        "sample": meta.get("sample"),
        "operator": meta.get("operator"),
        "tags": list(meta.get("tags") or []),
        "readouts": _readouts(procedure, manifest),
        "settings": {"snake": settings.get("snake") if kind != "monitor" else None,
                     "write_mode": settings.get("write_mode") if kind != "monitor" else None,
                     "interval": settings.get("interval") if kind == "monitor" else None},
        "events": os.path.isfile(os.path.join(run_dir, "events.yaml")) if kind == "monitor" else None,
    }
    if kind == "monitor":
        count = meta.get("count")
        entry["count"] = count if isinstance(count, int) else None
        entry["axes"] = [{"name": "time", "n": entry["count"], "unit": "s"}]
    else:
        entry["axes"] = _axes(procedure)
    entry["ndim"] = 0 if kind == "monitor" else len(entry["axes"])
    # The written fraction: 1 for completed runs and monitors; from points_written (recorded by the runner
    # when a run ends, since CHANGES 56) otherwise; None until the background job reads the data.
    total, done = procedure.get("total_points"), meta.get("points_written")
    if entry["status"] == "completed" or kind == "monitor":
        entry["written"] = 1.0
    elif isinstance(done, int) and isinstance(total, int) and total > 0:
        entry["written"] = round(done / total, 4)
    else:
        entry["written"] = None
    entry["grid"] = grid_text(entry)
    return entry


def _signature(run_dir: str) -> tuple:
    return (_mtime(os.path.join(run_dir, "procedure.yaml")), _mtime(os.path.join(run_dir, "metadata.yaml")),
            _mtime(os.path.join(run_dir, "vault.zarr", "zarr.json")), os.path.isfile(os.path.join(run_dir, "events.yaml")))


# ── series ───────────────────────────────────────────────────────────

def fold_series(runs: list[dict]) -> list[dict]:
    """Mark back-to-back repeats: within one day and fridge, runs with consecutive IDs, the same procedure
    name and the same grid. Sets ``series`` on each run (None for a lone run) and returns the series,
    each ``{"id", "runs": [paths, oldest first]}``."""
    groups: dict[tuple, list[dict]] = {}
    for r in runs:
        r["series"] = None
        groups.setdefault((r["day"], r["fridge"]), []).append(r)
    series = []
    for (day, fridge), members in groups.items():
        members = sorted(members, key=lambda r: (r["number"] is None, r["number"] or 0, r["id"]))
        chain: list[dict] = []

        def close():
            if len(chain) >= 2:
                sid = f"{day}/{fridge}/{chain[0]['id']}-{chain[-1]['id']}"
                for r in chain:
                    r["series"] = sid
                series.append({"id": sid, "runs": [r["path"] for r in chain]})

        for r in members:
            prev = chain[-1] if chain else None
            if (prev is not None and r["number"] is not None and prev["number"] is not None
                    and r["number"] == prev["number"] + 1 and r["name"] == prev["name"] and r["grid"] == prev["grid"]):
                chain.append(r)
            else:
                close()
                chain = [r]
        close()
    return series


# ── a root ───────────────────────────────────────────────────────────

class RootIndex:
    """The runs of one data root, rescanned on demand; an entry is reread only when its files change.

    With ``background=True`` the first scan runs in a thread: until it ends, :meth:`snapshot` returns the runs
    found so far with ``scanning: True``, so a large root on a NAS lists as it is read."""

    def __init__(self, root: str | Path, *, background: bool = False):
        self.root = normalize(root)
        self._entries: dict[str, tuple[tuple, dict]] = {}
        self._lock = threading.Lock()
        self.version = ""
        self._background = background
        self._first = None                     # the first scan's thread, while it runs
        self.ready = not background            # the first full scan has ended

    def _first_scan(self) -> None:
        try:
            for rel, day, fridge in iter_runs(self.root):
                run_dir = os.path.join(self.root, *rel.split("/"))
                entry = (_signature(run_dir), describe(run_dir, rel, day, fridge))
                with self._lock:
                    self._entries[rel] = entry
        finally:
            with self._lock:
                self._set_version()
            self.ready = True
            self._first = None

    def _set_version(self) -> None:
        self.version = f"{len(self._entries)}:{hash(tuple(sorted((k, v[0]) for k, v in self._entries.items()))) & 0xFFFFFFFF:x}"

    def run_dir(self, rel: str) -> str | None:
        """The absolute folder of a run path, or None if it is not a run under this root."""
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            return None
        path = os.path.join(self.root, *rel.split("/"))
        return path if is_run(path) else None

    def entries(self) -> list[dict]:
        """The runs listed so far, without a new scan (a full scan when nothing is listed yet)."""
        with self._lock:
            runs = [e for _, e in self._entries.values()]
        return runs or self.scan()

    def scan(self) -> list[dict]:
        with self._lock:
            entries = {}
            for rel, day, fridge in find_runs(self.root):
                run_dir = os.path.join(self.root, *rel.split("/"))
                sig = _signature(run_dir)
                cached = self._entries.get(rel)
                entry = cached[1] if cached and cached[0] == sig else describe(run_dir, rel, day, fridge)
                entries[rel] = (sig, entry)
            self._entries = entries
            self._set_version()
            return [e for _, e in entries.values()]

    def snapshot(self) -> dict:
        """Everything the page needs to list this root: runs, series, and the day → fridge tree, each day with
        ``hours``: its runs per start hour, 0–23 (the left pane's activity strip)."""
        if not self.ready:
            if self._first is None:
                self._first = threading.Thread(target=self._first_scan, name="scan", daemon=True)
                self._first.start()
            with self._lock:
                runs = [e for _, e in self._entries.values()]
            snap = self._build(runs)
            snap.update(version=f"scan:{len(runs)}", scanning=True)
            return snap
        snap = self._build(self.scan())
        snap["scanning"] = False
        return snap

    def _build(self, runs: list[dict]) -> dict:
        series = fold_series(runs)
        days: dict[str, dict] = {}
        for r in runs:
            d = days.setdefault(r["day"], {"day": r["day"], "count": 0, "fridges": {}, "hours": [0] * 24})
            d["count"] += 1
            d["fridges"][r["fridge"]] = d["fridges"].get(r["fridge"], 0) + 1
            h = start_hour(r.get("started"))
            if h is not None:                                                  # polish-07 L3: the activity strip
                d["hours"][h] += 1
        tree = sorted(days.values(), key=lambda d: d["day"], reverse=True)    # newest first
        tree.sort(key=lambda d: d["day"] == NONE)                              # runs outside a day folder last
        for d in tree:
            d["fridges"] = [{"fridge": f, "count": n} for f, n in sorted(d["fridges"].items())]
        return {"root": self.root, "version": self.version, "runs": runs, "series": series, "days": tree}
