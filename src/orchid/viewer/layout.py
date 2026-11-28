"""Saved layouts: the panels and column count a user set up for a procedure, one small JSON file per
procedure name under ``~/.orchid/viewer/``. Reading is forgiving (a damaged file or a bad entry is
skipped, never an error) and writing never raises: a layout that cannot be saved is reported as text.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..endpoint.server import orchid_home
from .model import PanelSpec

__all__ = ["Layout", "LayoutStore"]

FORMAT_VERSION = 1
COLUMN_CHOICES = (1, 2)


@dataclass
class Layout:
    panels: list[PanelSpec] = field(default_factory=list)
    columns: int = 2
    hidden: list[str] = field(default_factory=list)       # readouts left out of the rail


def _panel_to_dict(panel: PanelSpec) -> dict:
    return {"id": panel.id, "kind": panel.kind, "readout": panel.readout, "axes": list(panel.axes),
            "slices": dict(panel.slices), "window": panel.window}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _panel_from_dict(entry) -> PanelSpec | None:
    """A panel from one saved entry, or None if the entry is not usable."""
    if not isinstance(entry, dict):
        return None
    ident, kind, readout, axes = entry.get("id"), entry.get("kind"), entry.get("readout"), entry.get("axes", [])
    slices, window = entry.get("slices", {}), entry.get("window")
    if not all(isinstance(v, str) and v for v in (ident, kind, readout)):
        return None
    if not isinstance(axes, list) or not all(isinstance(a, str) for a in axes):
        return None
    if not isinstance(slices, dict) or not all(isinstance(k, str) and _is_int(v) for k, v in slices.items()):
        return None
    if window is not None and (isinstance(window, bool) or not isinstance(window, (int, float))):
        return None
    return PanelSpec(ident, kind, "", readout, tuple(axes), dict(slices), None if window is None else float(window))


class LayoutStore:
    """Where layouts live. ``directory=None`` means ``<orchid home>/viewer``, looked up on every use."""

    def __init__(self, directory: Path | str | None = None):
        self._directory = None if directory is None else Path(directory)

    @property
    def directory(self) -> Path:
        return self._directory if self._directory is not None else orchid_home() / "viewer"

    def path_for(self, name: str) -> Path:
        """A file name that is safe for any procedure name and different for different names."""
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:40] or "unnamed"
        digest = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
        return self.directory / f"{stem}-{digest}.json"

    def load(self, name: str) -> Layout | None:
        try:
            data = json.loads(self.path_for(name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION or not isinstance(data.get("panels"), list):
            return None
        columns = data.get("columns")
        panels = [p for p in map(_panel_from_dict, data["panels"]) if p is not None]
        hidden = data.get("rail_hidden")
        if not isinstance(hidden, list) or not all(isinstance(n, str) for n in hidden):
            hidden = []
        return Layout(panels, columns if columns in COLUMN_CHOICES else 2, hidden)

    def save(self, name: str, layout: Layout) -> str | None:
        """Write the layout; None on success, else a message saying why it was not saved."""
        path = self.path_for(name)
        body = json.dumps({"version": FORMAT_VERSION, "procedure": name, "columns": layout.columns,
                           "rail_hidden": list(layout.hidden), "panels": [_panel_to_dict(p) for p in layout.panels]}, indent=1)
        temp = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".layout-", suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(body)
            os.replace(temp, path)
            temp = None
        except OSError as exc:
            return f"could not save the layout for {name!r}: {exc}"
        finally:
            if temp is not None:
                try:
                    os.unlink(temp)
                except OSError:
                    pass
        return None
