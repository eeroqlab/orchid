"""Saved layouts: the panels and the plot layout a user set up for a procedure, one small JSON file per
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

from ..server import orchid_home
from .arrangements import DEFAULT, LAYOUTS
from .model import COLORMAPS, DIRECTED, DIRECTIONS, SCALES, PanelSpec, legacy_panel

__all__ = ["Layout", "LayoutStore"]

FORMAT_VERSION = 2


@dataclass
class Layout:
    panels: list[PanelSpec] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)       # readouts left out of the Now strip
    arrangement: str = DEFAULT                            # the plot layout (arrangements.LAYOUTS)
    spark: str | None = None                              # the readout the Now strip's sparkline follows (None: the first)


def _panel_to_dict(panel: PanelSpec) -> dict:
    return {"id": panel.id, "kind": panel.kind, "readout": panel.readout, "component": panel.component, "x": panel.x,
            "y": panel.y, "index_axes": list(panel.index_axes), "slices": dict(panel.slices), "window": panel.window,
            "colormap": panel.colormap, "reverse": panel.reverse, "centre": panel.centre, "waterfall": panel.waterfall,
            "spacing": panel.spacing, "scales": dict(panel.scales), "directions": dict(panel.directions)}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_text(value) -> bool:
    return value is None or (isinstance(value, str) and bool(value))


def _panel_from_dict(entry) -> PanelSpec | None:
    """A panel from one saved entry, or None if the entry is not usable. Entries of the earlier plot types
    (``axes``, ``layer``, kinds like ``trace_map``) are translated."""
    if not isinstance(entry, dict):
        return None
    ident, kind, readout = entry.get("id"), entry.get("kind"), entry.get("readout")
    slices, window, index_axes = entry.get("slices", {}), entry.get("window"), entry.get("index_axes", [])
    if not all(isinstance(v, str) and v for v in (ident, kind, readout)):
        return None
    if not isinstance(slices, dict) or not all(isinstance(k, str) and _is_int(v) for k, v in slices.items()):
        return None
    if window is not None and (isinstance(window, bool) or not isinstance(window, (int, float))):
        return None
    if not isinstance(index_axes, list) or not all(isinstance(a, str) for a in index_axes):
        return None
    if "axes" in entry:                                       # saved by the earlier plot types
        axes, layer = entry.get("axes"), entry.get("layer")
        if not isinstance(axes, list) or not all(isinstance(a, str) for a in axes) or not _optional_text(layer):
            return None
        return legacy_panel(entry)
    x, y, component = entry.get("x"), entry.get("y"), entry.get("component")
    colormap, reverse, centre = entry.get("colormap"), entry.get("reverse", False), entry.get("centre", False)
    if not all(_optional_text(v) for v in (x, y, component, colormap)):
        return None
    if not isinstance(reverse, bool) or not isinstance(centre, bool):
        return None
    waterfall, spacing = entry.get("waterfall", False), entry.get("spacing")
    if not isinstance(waterfall, bool) or (spacing is not None and (isinstance(spacing, bool) or not isinstance(spacing, (int, float)))):
        return None
    scales = entry.get("scales")                              # not in files from before the log scales: automatic
    scales = {k: v for k, v in scales.items() if k in ("x", "y", "z") and v in SCALES} if isinstance(scales, dict) else {}
    directions = entry.get("directions")                      # not in files from before: both
    directions = ({k: v for k, v in directions.items() if k in DIRECTED.get(kind, ()) and v in DIRECTIONS}
                  if isinstance(directions, dict) else {})
    return PanelSpec(ident, kind, "", readout, x, y, component, tuple(index_axes), dict(slices),
                     None if window is None else float(window), colormap if colormap in COLORMAPS else None,
                     reverse, centre, waterfall, None if spacing is None else float(spacing), scales, directions)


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
        if not isinstance(data, dict) or data.get("version") not in (1, FORMAT_VERSION) or not isinstance(data.get("panels"), list):
            return None
        panels = [p for p in map(_panel_from_dict, data["panels"]) if p is not None]
        hidden = data.get("rail_hidden")
        if not isinstance(hidden, list) or not all(isinstance(n, str) for n in hidden):
            hidden = []
        arrangement = data.get("layout")                      # files from before the layout picker have "columns"
        spark = data.get("spark")
        return Layout(panels, hidden, arrangement if arrangement in LAYOUTS else DEFAULT, spark if isinstance(spark, str) else None)

    def save(self, name: str, layout: Layout) -> str | None:
        """Write the layout; None on success, else a message saying why it was not saved."""
        path = self.path_for(name)
        body = json.dumps({"version": FORMAT_VERSION, "procedure": name, "layout": layout.arrangement,
                           "rail_hidden": list(layout.hidden), "spark": layout.spark,
                           "panels": [_panel_to_dict(p) for p in layout.panels]}, indent=1)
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
