"""Per-person files of the Data Viewer, in ``$ORCHID_HOME/databrowser/`` (default ``~/.orchid/databrowser/``).

- ``starred.json``: starred runs, each ``{"root": absolute data root, "path": run path relative to it}``,
  so the same relative path under two roots stays two runs. Nothing is written into run folders, so
  starring works on a read-only NAS.
- ``prefs.json``: the view choice (``auto``, ``grid`` or ``list``) and the data roots, in order, each
  ``{"id", "path", "label", "kind"}`` (``roots.py``). Older files list roots as plain paths; they are read as
  entries, their kind decided when first read.

Reading is forgiving: a missing or damaged file reads as empty.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from ..endpoint.server import orchid_home

VIEWS = ("auto", "grid", "list")
KINDS = ("local", "nas")


def folder() -> Path:
    return orchid_home() / "databrowser"


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


class Store:
    def __init__(self, where: str | Path | None = None):
        self.folder = Path(where) if where else folder()
        self._lock = threading.Lock()

    # ── stars ────────────────────────────────────────────────────────

    @property
    def _stars_path(self) -> Path:
        return self.folder / "starred.json"

    def starred(self, root: str | None = None) -> list[dict]:
        entries = [e for e in _load(self._stars_path).get("starred") or []
                   if isinstance(e, dict) and isinstance(e.get("root"), str) and isinstance(e.get("path"), str)]
        return [e for e in entries if root is None or e["root"] == root]

    def set_star(self, root: str, path: str, on: bool) -> list[dict]:
        with self._lock:
            entries = [e for e in self.starred() if not (e["root"] == root and e["path"] == path)]
            if on:
                entries.append({"root": root, "path": path})
            _save(self._stars_path, {"version": 1, "starred": entries})
            return [e for e in entries if e["root"] == root]

    # ── prefs ────────────────────────────────────────────────────────

    @property
    def _prefs_path(self) -> Path:
        return self.folder / "prefs.json"

    def prefs(self) -> dict:
        data = _load(self._prefs_path)
        view = data.get("view") if data.get("view") in VIEWS else "auto"
        return {"view": view, "roots": self._entries(data.get("roots"))}

    @staticmethod
    def _entries(raw) -> list[dict]:
        from .roots import make_entry, root_id

        out, seen = [], set()
        for r in raw or []:
            if isinstance(r, str) and r:
                e = make_entry(r)
            elif isinstance(r, dict) and isinstance(r.get("path"), str) and r["path"]:
                kind = r.get("kind") if r.get("kind") in KINDS else None
                label = r.get("label") if isinstance(r.get("label"), str) and r["label"].strip() else None
                e = make_entry(r["path"], kind=kind, label=label) if kind is None else \
                    {"id": root_id(r["path"]), "path": r["path"], "label": label, "kind": kind}
                if isinstance(r.get("id"), str) and r["id"]:
                    e["id"] = r["id"]
            else:
                continue
            if e["id"] not in seen:
                seen.add(e["id"])
                out.append(e)
        return out

    def roots(self) -> list[dict]:
        return self.prefs()["roots"]

    def set_prefs(self, **changes) -> dict:
        with self._lock:
            prefs = self.prefs()
            if changes.get("view") in VIEWS:
                prefs["view"] = changes["view"]
            if isinstance(changes.get("roots"), list):
                prefs["roots"] = self._entries(changes["roots"])
            _save(self._prefs_path, prefs)
            return prefs

    def add_root(self, entry: dict, at: int | None = None) -> list[dict]:
        """Add a root (no duplicates: the same id or path is left where it is), at the end or at position *at*."""
        with self._lock:
            prefs = self.prefs()
            roots = prefs["roots"]
            if not any(r["id"] == entry["id"] or r["path"] == entry["path"] for r in roots):
                at = len(roots) if at is None else max(0, min(int(at), len(roots)))
                roots.insert(at, entry)
                _save(self._prefs_path, prefs)
            return roots

    def remove_root(self, root_id: str) -> tuple[dict | None, int, list[dict]]:
        """Forget a root: ``(the entry, its position, the roots left)``. Only ``prefs.json`` changes."""
        with self._lock:
            prefs = self.prefs()
            roots = prefs["roots"]
            at = next((i for i, r in enumerate(roots) if r["id"] == root_id), -1)
            if at < 0:
                return None, -1, roots
            entry = roots.pop(at)
            _save(self._prefs_path, prefs)
            return entry, at, roots
