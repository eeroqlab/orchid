"""What is on the viewer's screen: the panels, the column count, and what happens to them as runs come
and go. One ``ViewerState`` per viewer process, shared by every open browser tab.

When a new run appears, its procedure name picks a saved layout (panels that do not fit are left out,
with a note); with none saved, the default panels are used. Every edit is saved at once. Two version
counters let a page tell what changed: ``structure_version`` for anything that needs the panels
rebuilt (run, add, edit, remove, columns), ``version`` for those plus slice changes (figures only).
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace

from .layout import COLUMN_CHOICES, Layout, LayoutStore
from .model import PanelSpec, default_panels, make_spec, panel_title, resolve_own, slider_dims, validate

__all__ = ["ViewerState"]


class ViewerState:
    def __init__(self, client, store: LayoutStore | None = None):
        self.client = client
        self.store = store if store is not None else LayoutStore()
        self.lock = threading.RLock()
        self.version = 0
        self.structure_version = 0
        self.notes: list[str] = []
        self.error: str | None = None
        self._panels: list[PanelSpec] = []
        self._columns = 2
        self._hidden: list[str] = []
        self._run_id: str | None = None
        self.stop_requested: str | None = None        # id of the run Stop was last clicked for
        self._removed: tuple | None = None             # (run id, position, panel, when) of the last plot removed

    # ── reading ───────────────────────────────────────────────────────

    @property
    def panels(self) -> list[PanelSpec]:
        with self.lock:
            return list(self._panels)

    @property
    def columns(self) -> int:
        return self._columns

    @property
    def hidden_readouts(self) -> list[str]:
        """Readouts the user left out of the rail."""
        with self.lock:
            return list(self._hidden)

    def panel(self, panel_id: str) -> PanelSpec:
        with self.lock:
            return self._find(panel_id)[1]

    def _find(self, panel_id: str) -> tuple[int, PanelSpec]:
        for i, panel in enumerate(self._panels):
            if panel.id == panel_id:
                return i, panel
        raise KeyError(panel_id)

    # ── following the runs ────────────────────────────────────────────

    def sync(self) -> bool:
        """Adopt the layout for a run that has just appeared; True if the panels changed."""
        run = self.client.run
        with self.lock:
            if run is None or run.run_id == self._run_id:
                return False
            self._run_id = run.run_id
            self._removed = None
            self.notes = []
            saved = self.store.load(run.name)
            if saved is None:
                self._panels, self._columns, self._hidden = default_panels(run), 2, []
            else:
                self._columns, self._hidden = saved.columns, list(saved.hidden)
                self._panels = self._adopt(run, saved)
            self._bump(structure=True)
            return True

    def _adopt(self, run, saved: Layout) -> list[PanelSpec]:
        kept = []
        for panel in saved.panels:
            panel = resolve_own(run, panel)
            problem = validate(run, panel)
            if problem:
                self.notes.append(f"A saved plot was left out: {problem}.")
                continue
            dims = {d.id: d for d in slider_dims(run, panel)}
            pins = {k: v for k, v in panel.slices.items() if k in dims and 0 <= v < dims[k].size}
            kept.append(replace(panel, title=panel_title(run, panel), slices=pins))
        if saved.panels and not kept:
            self.notes.append("None of the saved plots fit this run; showing the default plots.")
            return default_panels(run)
        return kept

    # ── editing ───────────────────────────────────────────────────────

    def _run(self):
        run = self.client.run
        if run is None:
            raise ValueError("there is no run to build plots for yet")
        return run

    def _bump(self, structure: bool) -> None:
        self.version += 1
        if structure:
            self.structure_version += 1

    def _save(self) -> None:
        run = self.client.run
        if run is not None:
            self.error = self.store.save(run.name, Layout(list(self._panels), self._columns, list(self._hidden)))

    def add(self, kind: str, readout: str, x=None, y=None, *, component=None, index_axes=(), window=None,
            colormap=None, reverse=False, centre=False) -> PanelSpec:
        with self.lock:
            run = self._run()
            panel = make_spec(run, kind, readout, x, y, component=component, index_axes=index_axes, window=window,
                              colormap=colormap, reverse=reverse, centre=centre, existing_ids=[p.id for p in self._panels])
            self._panels.append(panel)
            self._bump(structure=True)
            self._save()
            return panel

    def update(self, panel_id: str, kind: str, readout: str, x=None, y=None, *, component=None, index_axes=(),
               window=None, colormap=None, reverse=False, centre=False) -> PanelSpec:
        """Change a panel in place (same id and position); pins on axes that are still free are kept."""
        with self.lock:
            run = self._run()
            index, old = self._find(panel_id)
            panel = make_spec(run, kind, readout, x, y, component=component, index_axes=index_axes, window=window,
                              colormap=colormap, reverse=reverse, centre=centre, slices=old.slices, id=panel_id)
            self._panels[index] = panel
            self._bump(structure=True)
            self._save()
            return panel

    def remove(self, panel_id: str) -> None:
        with self.lock:
            try:
                index, _ = self._find(panel_id)
            except KeyError:
                return
            self._removed = (self._run_id, index, self._panels[index], time.time())
            del self._panels[index]
            self._bump(structure=True)
            self._save()

    UNDO_SECONDS = 8.0

    def recently_removed(self, now: float | None = None) -> PanelSpec | None:
        """The plot removed in the last UNDO_SECONDS, which Undo can bring back (None otherwise)."""
        with self.lock:
            if self._removed is None or self._removed[0] != self._run_id:
                return None
            now = time.time() if now is None else now
            return self._removed[2] if now - self._removed[3] < self.UNDO_SECONDS else None

    def undo_remove(self) -> PanelSpec | None:
        """Put the last removed plot back where it was (a new id if its id has been taken since)."""
        with self.lock:
            if self._removed is None or self._removed[0] != self._run_id:
                return None
            _, index, panel, _ = self._removed
            self._removed = None
            taken = [p.id for p in self._panels]
            if panel.id in taken:
                numbers = [int(i[1:]) for i in taken if i[:1] == "p" and i[1:].isdigit()]
                panel = replace(panel, id=f"p{max(numbers, default=0) + 1}")
            self._panels.insert(min(index, len(self._panels)), panel)
            self._bump(structure=True)
            self._save()
            return panel

    def set_columns(self, columns: int) -> None:
        if columns not in COLUMN_CHOICES:
            raise ValueError("columns must be 1 or 2")
        with self.lock:
            if columns == self._columns:
                return
            self._columns = columns
            self._bump(structure=True)
            self._save()

    def reset(self) -> None:
        """Back to the default panels for the run on screen (saved over the old layout)."""
        with self.lock:
            run = self._run()
            self._panels, self._columns = default_panels(run), 2
            self.notes = []
            self._removed = None
            self._bump(structure=True)
            self._save()

    def set_rail_hidden(self, names) -> bool:
        """Choose the readouts to leave out of the rail (kept per procedure name). True if that changed anything."""
        with self.lock:
            self._run()
            hidden = list(dict.fromkeys(n for n in names if isinstance(n, str) and n))
            if hidden == self._hidden:
                return False
            self._hidden = hidden
            self._bump(structure=False)
            self._save()
            return True

    def request_stop(self) -> bool:
        """Ask the experiment to stop the run on screen. True if the request was sent."""
        with self.lock:
            run = self.client.run
            if run is None or run.status is not None:
                return False
            if not self.client.send_stop():
                return False
            self.stop_requested = run.run_id
            return True

    def set_slice(self, panel_id: str, axis: str, index: int | None) -> bool:
        """Pin the slider ``axis`` (a dimension id) of a panel at ``index`` (clamped), or None to follow the latest
        point. True if that changed anything."""
        with self.lock:
            run = self._run()
            _, panel = self._find(panel_id)
            free = {d.id: d for d in slider_dims(run, panel)}
            if axis not in free:
                raise ValueError(f"axis {axis!r} has no slider on this plot")
            slices = dict(panel.slices)
            if index is None:
                if axis not in slices:
                    return False
                del slices[axis]
            else:
                pin = min(max(int(index), 0), max(free[axis].size - 1, 0))
                if slices.get(axis) == pin:
                    return False
                slices[axis] = pin
            self._panels[self._find(panel_id)[0]] = replace(panel, slices=slices)
            self._bump(structure=False)
            self._save()
            return True
