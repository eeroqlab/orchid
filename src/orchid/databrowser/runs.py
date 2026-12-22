"""Read a run folder for the Data Browser: zarro's :class:`zarro.Vault` plus what the run folder's YAML adds.

The Data Browser reads runs with this module and imports nothing else from orchid, so it can live in its own
package (``tests/test_databrowser_independent.py`` keeps it so). It reads what orchid's runner writes, as
``docs/data-format.md`` describes; :mod:`orchid.vault` is orchid's own copy, and both are tested on the same runs.

What zarro (0.2.6 or newer) doesn't know:

- ``procedure.yaml``: the procedure's name, the fridge, controller units, a start time for runs whose metadata
  has none, and the structure of runs whose vault doesn't record it;
- runs from orchid before ``vault_layout: 2``, which stored snake scans in visiting order (odd rows reversed):
  they are reordered here.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
from zarro.reader import Axis, Readout, Vault, VaultError, load_yaml

__all__ = ["Axis", "Readout", "Run", "VAULT_LAYOUT", "VaultError", "open_run", "open_lines"]

#: ``vault_layout`` in procedure.yaml. Layout 2 stores every point at its coordinate position. Runs without the key
#: (layout 1) stored snake scans in scan order, so odd rows were reversed.
VAULT_LAYOUT = 2


def _controls(sweep: dict) -> list[dict]:
    """The ``{"name", "unit"}`` entries of one sweep in procedure.yaml."""
    return sweep.get("controllers") or [{"name": sweep.get("controller"), "unit": sweep.get("unit")}]


def _moment(value) -> datetime | None:
    """A recorded time (ISO 8601 text; YAML may have parsed it already) as a datetime, None if absent or unreadable."""
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _has_manifest(path: Path) -> bool:
    """Whether the vault records its own structure (the ``zarro`` attribute of ``vault.zarr/zarr.json``)."""
    try:
        with open(path / "vault.zarr" / "zarr.json", encoding="utf-8") as f:
            return isinstance((json.load(f).get("attributes") or {}).get("zarro"), dict)
    except (OSError, ValueError):
        return False


class Run(Vault):
    """A run folder opened for reading (the format is in docs/data-format.md).

    Everything from :class:`zarro.Vault` (``axes``, ``coords``, ``readouts``,
    ``shape``, ``read``, ``values``, ``written_mask``, ``time``, ``status``,
    ``is_complete``, ``finished``, ``duration`` ...) plus:

    Attributes
    ----------
    procedure : the contents of procedure.yaml (``{}`` if missing).
    name : the procedure's name.
    status : "completed", "stopped", "error", "interrupted", or None (zarro's).
        None means the run is still going, or its process died before it
        could record how it ended.
    started : when the run started (a timezone-aware datetime), or None: zarro's, else procedure.yaml's
        (runs written before zarro recorded the start). Runs from before orchid recorded times have none.
    fridge : the fridge the run was measured on (``Bench(fridge=...)``), or None.
    control_units : ``{control name: unit}`` where known.
    snake : True if the run used snake scanning.
    layout : 2 for runs that store every point at its coordinate position, 1 for
        runs from older versions, which stored snake scans in scan order (odd
        rows reversed). Data returned here is always aligned with ``coords``;
        layout-1 snake runs are reordered on the fly.
    plain : True when ``zarro.open_vault`` reads the run the same way (its vault records its own structure, it
        isn't a layout-1 snake run, and a snake run's vault says so), so Copy Python can open it with zarro alone.
    """

    def __init__(self, path: str | Path):
        path = Path(path)
        self.procedure = load_yaml(path / "procedure.yaml")
        sweeps = self.procedure.get("sweeps") or []
        # Structure to fall back on if the vault does not record its own.
        control = {
            f"axis{s.get('axis', i)}": {c["name"]: {"unit": c.get("unit")} for c in _controls(s)}
            for i, s in enumerate(sweeps)
        }
        readouts = {r["name"]: r for r in self.procedure.get("readouts") or []}
        super().__init__(path, control=control or None, readouts=readouts or None)

        self.name = self.procedure.get("name") or self.path.name
        self.snake = bool((self.procedure.get("settings") or {}).get("snake"))
        self.layout = int(self.procedure.get("vault_layout") or 1)
        self.control_units = {name: axis.unit for name, axis in self.axes.items()}
        for sweep in sweeps:
            for c in _controls(sweep):
                if c["name"] in self.axes and self.control_units.get(c["name"]) is None:
                    self.control_units[c["name"]] = c.get("unit")
        self._legacy_snake = self.snake and self.layout < VAULT_LAYOUT and len(self.shape) > 1
        self.fridge = self.metadata.get("fridge") or self.procedure.get("fridge")
        # zarro reads it the same way: its own structure, every point at its position, and its visiting order
        self.plain = (_has_manifest(path) and not self._legacy_snake
                      and not (self.snake and getattr(self, "scan", None) != "snake"))

    @property
    def started(self) -> datetime | None:
        """zarro's start time, else procedure.yaml's (zarro's properties are read-only: never assign them here)."""
        return super().started or _moment(self.procedure.get("started"))

    # ── snake scans ───────────────────────────────────────────────────

    def _snake_positions(self) -> tuple[np.ndarray, ...]:
        """Position along each axis of the point visited at each loop-counter tuple.

        The same rule the runner uses: an axis runs backwards when the loop
        counter of the axis outside it is odd.
        """
        counters = np.indices(self.shape)
        return tuple(
            np.where(counters[k - 1] % 2 == 1, n - 1 - counters[k], counters[k]) if k else counters[0]
            for k, n in enumerate(self.shape)
        )

    def _scan_order(self) -> np.ndarray | None:
        """For every grid position, the step at which the runner visits it (None: plain C order)."""
        if not (self.snake and len(self.shape) > 1):
            return None
        order = np.arange(int(np.prod(self.shape))).reshape(self.shape)
        visited = np.empty_like(order)
        visited[self._snake_positions()] = order
        return visited

    def read(self, name: str, selection=Ellipsis, *, component: str | None = None) -> np.ndarray:
        """Read a readout, indexed like the sweep grid. Points not written yet hold the fill value: NaN for
        float readouts of runs written with zarro a1e18d1 or later, ``0.0`` for older runs (use
        :meth:`written_mask` to tell them apart there).

        For runs from older versions that stored snake scans in visiting order, the grid
        axes are reordered first. ``selection`` is then applied to the reordered array, so it
        should index grid axes only.
        """
        if self._legacy_snake:
            stored = super().read(name, component=component)
            data = np.empty_like(stored)
            data[self._snake_positions()] = stored  # only the leading grid axes are indexed
            return data[selection]
        return super().read(name, selection, component=component)

    def written_mask(self, name: str, order: np.ndarray | None = None) -> np.ndarray:
        """Boolean array over the sweep grid: True where the point has been written.

        A completed run, and any monitor run, is fully written. Otherwise this is
        zarro's estimate (see :meth:`zarro.Vault.written_mask`), using the
        runner's visiting order so that snake rows are followed correctly.
        """
        if self.kind == "monitor" or self.is_complete:
            return np.ones(self.shape, dtype=bool)
        if self._legacy_snake:
            # Old runs store in visiting order, so the stored array is read in plain C order: say so, or zarro
            # would follow the vault's own scan order (a manifest that records scan: snake).
            stored = super().written_mask(name, order=np.arange(int(np.prod(self.shape))).reshape(self.shape))
            mask = np.zeros_like(stored)
            mask[self._snake_positions()] = stored
            return mask
        return super().written_mask(name, order=self._scan_order() if order is None else order)

    def __repr__(self) -> str:
        shape = "x".join(map(str, self.shape))
        return f"Run({self.path.name!r}, {self.kind}, {self.name!r}, shape={shape}, status={self.status})"


def open_run(path: str | Path) -> Run:
    """Open the run directory at *path*."""
    return Run(path)


def open_lines(run: Run, path_text: str) -> tuple[str, str]:
    """Copy Python's import and open line for ``run`` (``path_text`` is the folder as a Python string): plain zarro
    when it reads the run the same way, else this module."""
    if run.plain:
        return "from zarro import open_vault", f"run = open_vault({path_text})"
    return "from orchid.databrowser.runs import open_run", f"run = open_run({path_text})"
