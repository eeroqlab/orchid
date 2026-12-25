"""What is on the viewer's screen: the panels, the column count, and what happens to them as runs come
and go. One ``ViewerState`` per viewer process, shared by every open browser tab.

Panels belong to a procedure name (a *view*), as layouts are saved: when a new run appears, its name picks the
saved layout (panels that do not fit are left out, with a note); with none saved, the default panels are used. An
earlier run the client still holds (see :meth:`~orchid.live.client.LiveClient.keep`) shows the view of its
name: the same panels as the live run when the names match. Every edit is saved at once. Methods that read or edit
panels take ``run`` (default: the live run). Two version counters let a page tell what changed:
``structure_version`` for anything that needs the panels rebuilt (run, add, edit, remove), ``version`` for
those plus slice changes (figures only).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace

from .arrangements import DEFAULT, LAYOUTS
from .layout import Layout, LayoutStore
from .model import PanelSpec, default_panels, make_spec, panel_title, resolve_own, slider_dims, validate

__all__ = ["ViewerState"]


@dataclass
class _View:
    panels: list = field(default_factory=list)
    arrangement: str = DEFAULT
    hidden: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    spark: str | None = None


class ViewerState:
    UNDO_SECONDS = 8.0

    def __init__(self, client, store: LayoutStore | None = None):
        self.client = client
        self.store = store if store is not None else LayoutStore()
        self.lock = threading.RLock()
        self.version = 0
        self.structure_version = 0
        self.error: str | None = None
        self._views: dict[str, _View] = {}
        self._run_id: str | None = None
        self.stop_requested: str | None = None        # id of the run Stop was last clicked for
        self._removed: tuple | None = None             # (procedure name, position, panel, when) of the last plot removed
        self._released: tuple | None = None            # (runs, when) of the last kept runs let go
        self._overlays: dict[str, int] = {}            # kept run id -> colour slot, for runs drawn as references

    # ── reading ───────────────────────────────────────────────────────

    def _target(self, run=None):
        return run if run is not None else self.client.run

    def _view(self, run=None, create: bool = True) -> _View:
        """The view a run shows (loaded from the saved layout the first time); an empty one without a run."""
        run = self._target(run)
        if run is None:
            return _View()
        view = self._views.get(run.name)
        if view is None:
            view = self._load(run)
            if create:
                self._views[run.name] = view
        return view

    def panels_for(self, run=None) -> list[PanelSpec]:
        with self.lock:
            return list(self._view(run).panels)

    def layout_for(self, run=None) -> str:
        """The plot layout (an arrangements.LAYOUTS id) of the run's procedure name."""
        with self.lock:
            return self._view(run).arrangement

    def hidden_for(self, run=None) -> list[str]:
        """Readouts the user left out of the rail."""
        with self.lock:
            return list(self._view(run).hidden)

    def spark_for(self, run=None) -> str | None:
        """The readout the Now strip's sparkline follows (None: the first one shown)."""
        with self.lock:
            return self._view(run).spark

    def notes_for(self, run=None) -> list[str]:
        with self.lock:
            return list(self._view(run).notes)

    @property
    def panels(self) -> list[PanelSpec]:
        return self.panels_for()

    @property
    def arrangement(self) -> str:
        return self.layout_for()

    @property
    def hidden_readouts(self) -> list[str]:
        return self.hidden_for()

    @property
    def notes(self) -> list[str]:
        return self.notes_for()

    def panel(self, panel_id: str, run=None) -> PanelSpec:
        with self.lock:
            return self._find(self._view(run), panel_id)[1]

    @staticmethod
    def _find(view: _View, panel_id: str) -> tuple[int, PanelSpec]:
        for i, panel in enumerate(view.panels):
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
            self._views[run.name] = self._load(run)
            held = getattr(self.client, "held_runs", lambda: [run])()
            names = {r.name for r in held}
            self._views = {name: view for name, view in self._views.items() if name in names}
            self._bump(structure=True)
            return True

    def _load(self, run) -> _View:
        saved = self.store.load(run.name)
        if saved is None:
            return _View(default_panels(run))
        view = _View([], saved.arrangement, list(saved.hidden), spark=saved.spark)
        view.panels = self._adopt(run, saved, view.notes)
        return view

    @staticmethod
    def _adopt(run, saved: Layout, notes: list) -> list[PanelSpec]:
        kept = []
        for panel in saved.panels:
            panel = resolve_own(run, panel)
            problem = validate(run, panel)
            if problem:
                notes.append(f"A saved plot was left out: {problem}.")
                continue
            dims = {d.id: d for d in slider_dims(run, panel)}
            pins = {k: v for k, v in panel.slices.items() if k in dims and 0 <= v < dims[k].size}
            kept.append(replace(panel, title=panel_title(run, panel), slices=pins))
        if saved.panels and not kept:
            notes.append("None of the saved plots fit this run; showing the default plots.")
            return default_panels(run)
        return kept

    # ── editing ───────────────────────────────────────────────────────

    def _run(self, run=None):
        run = self._target(run)
        if run is None:
            raise ValueError("there is no run to build plots for yet")
        return run

    def _bump(self, structure: bool) -> None:
        self.version += 1
        if structure:
            self.structure_version += 1

    def _save(self, name: str) -> None:
        view = self._views.get(name)
        if view is not None:
            self.error = self.store.save(name, Layout(list(view.panels), list(view.hidden), view.arrangement, view.spark))

    def add(self, kind: str, readout: str, x=None, y=None, *, component=None, index_axes=(), window=None,
            colormap=None, reverse=False, centre=False, waterfall=False, spacing=None, scales=None, directions=None, run=None) -> PanelSpec:
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            panel = make_spec(run, kind, readout, x, y, component=component, index_axes=index_axes, window=window,
                              colormap=colormap, reverse=reverse, centre=centre, waterfall=waterfall, spacing=spacing, scales=scales, directions=directions,
                              existing_ids=[p.id for p in view.panels])
            view.panels.append(panel)
            self._bump(structure=True)
            self._save(run.name)
            return panel

    def update(self, panel_id: str, kind: str, readout: str, x=None, y=None, *, component=None, index_axes=(),
               window=None, colormap=None, reverse=False, centre=False, waterfall=False, spacing=None, scales=None, directions=None, run=None) -> PanelSpec:
        """Change a panel in place (same id and position); pins on axes that are still free are kept."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            index, old = self._find(view, panel_id)
            panel = make_spec(run, kind, readout, x, y, component=component, index_axes=index_axes, window=window,
                              colormap=colormap, reverse=reverse, centre=centre, waterfall=waterfall, spacing=spacing, scales=scales, directions=directions,
                              slices=old.slices, id=panel_id)
            view.panels[index] = panel
            self._bump(structure=True)
            self._save(run.name)
            return panel

    def remove(self, panel_id: str, run=None) -> None:
        with self.lock:
            run = self._target(run)
            if run is None:
                return
            view = self._view(run)
            try:
                index, _ = self._find(view, panel_id)
            except KeyError:
                return
            self._removed = (run.name, index, view.panels[index], time.time())
            self._released = None
            del view.panels[index]
            self._bump(structure=True)
            self._save(run.name)

    def recently_removed(self, now: float | None = None) -> PanelSpec | None:
        """The plot removed in the last UNDO_SECONDS, which Undo can bring back (None otherwise)."""
        with self.lock:
            if self._removed is None or self._removed[0] not in self._views:
                return None
            now = time.time() if now is None else now
            return self._removed[2] if now - self._removed[3] < self.UNDO_SECONDS else None

    def undo_remove(self) -> PanelSpec | None:
        """Put the last removed plot back where it was (a new id if its id has been taken since)."""
        with self.lock:
            if self._removed is None or self._removed[0] not in self._views:
                return None
            name, index, panel, _ = self._removed
            self._removed = None
            view = self._views[name]
            taken = [p.id for p in view.panels]
            if panel.id in taken:
                numbers = [int(i[1:]) for i in taken if i[:1] == "p" and i[1:].isdigit()]
                panel = replace(panel, id=f"p{max(numbers, default=0) + 1}")
            view.panels.insert(min(index, len(view.panels)), panel)
            self._bump(structure=True)
            self._save(name)
            return panel

    def set_layout(self, arrangement: str, run=None) -> bool:
        """Choose the plot layout (saved per procedure name). It only moves the cards, so no version changes: the
        figures are not redrawn. True if it changed."""
        if arrangement not in LAYOUTS:
            raise ValueError(f"unknown layout {arrangement!r}")
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            if arrangement == view.arrangement:
                return False
            view.arrangement = arrangement
            self._save(run.name)
            return True

    def duplicate(self, panel_id: str, run=None) -> PanelSpec:
        """A copy of a plot (a new id), right after it in the list."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            index, panel = self._find(view, panel_id)
            numbers = [int(p.id[1:]) for p in view.panels if p.id[:1] == "p" and p.id[1:].isdigit()]
            copy = replace(panel, id=f"p{max(numbers, default=0) + 1}", slices=dict(panel.slices))
            view.panels.insert(index + 1, copy)
            self._bump(structure=True)
            self._save(run.name)
            return copy

    def reset(self, run=None) -> None:
        """Back to the default panels for the run on screen (saved over the old layout)."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            view.panels, view.arrangement, view.notes = default_panels(run), DEFAULT, []
            self._removed = None
            self._bump(structure=True)
            self._save(run.name)

    def set_rail_hidden(self, names, run=None) -> bool:
        """Choose the readouts to leave out of the rail (kept per procedure name). True if that changed anything."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            hidden = list(dict.fromkeys(n for n in names if isinstance(n, str) and n))
            if hidden == view.hidden:
                return False
            view.hidden = hidden
            self._bump(structure=False)
            self._save(run.name)
            return True

    def set_spark(self, name: str, run=None) -> bool:
        """Make the Now strip's sparkline follow this readout (kept per procedure name). True if that changed anything."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            if not isinstance(name, str) or name == view.spark:
                return False
            view.spark = name
            self._bump(structure=False)
            self._save(run.name)
            return True

    def request_stop(self) -> bool:
        """Ask the experiment to stop the live run. True if the request was sent."""
        with self.lock:
            run = self.client.run
            if run is None or run.status is not None:
                return False
            if not self.client.send_stop():
                return False
            self.stop_requested = run.run_id
            return True

    def set_slice(self, panel_id: str, axis: str, index: int | None, run=None) -> bool:
        """Pin the slider ``axis`` (a dimension id) of a panel at ``index`` (clamped), or None to follow the latest
        point. True if that changed anything."""
        with self.lock:
            run = self._run(run)
            view = self._view(run)
            position, panel = self._find(view, panel_id)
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
            view.panels[position] = replace(panel, slices=slices)
            self._bump(structure=False)
            self._save(run.name)
            return True

    # ── earlier runs ──────────────────────────────────────────────────

    def keep_run(self, run_id: str) -> None:
        """Keep a run in memory (see :meth:`LiveClient.keep`); ValueError says why not."""
        self.client.keep(run_id)
        with self.lock:
            self._bump(structure=False)

    def release_runs(self, run_ids=None) -> list:
        """Let kept runs go (all of them by default); Undo can keep them again for UNDO_SECONDS."""
        if run_ids is None:
            runs = self.client.clear()
        else:
            runs = [r for r in (self.client.release(i) for i in run_ids) if r is not None]
        with self.lock:
            if runs:
                self._released, self._removed = (runs, time.time()), None
            self._bump(structure=False)
        return runs

    def _overlaid(self) -> dict[str, int]:
        """The overlays still valid: kept runs that are not the current one (a run let go keeps its entry, so Undo
        brings its overlay back, but it is not drawn)."""
        current = getattr(self.client.run, "run_id", None)
        return {i: slot for i, slot in self._overlays.items() if i != current and self.client.is_kept(i)}

    def toggle_overlay(self, run_id: str) -> bool:
        """Draw a kept run as a reference on the line plots, or stop; True if it is drawn now. Each one keeps its colour
        slot while it is drawn. ValueError when the run is not kept, or is the current run."""
        with self.lock:
            if run_id in self._overlays:
                del self._overlays[run_id]
                self._bump(structure=False)
                return False
            if not self.client.is_kept(run_id):
                raise ValueError("only kept runs can be drawn as references")
            if run_id == getattr(self.client.run, "run_id", None):
                raise ValueError("the current run is drawn already")
            self._overlays = self._overlaid()           # forget runs let go for good
            taken = set(self._overlays.values())
            self._overlays[run_id] = next(slot for slot in range(len(taken) + 1) if slot not in taken)
            self._bump(structure=False)
            return True

    def overlay_slot(self, run_id: str | None) -> int | None:
        """The colour slot of a run drawn as a reference, or None."""
        with self.lock:
            return self._overlaid().get(run_id)

    def overlays(self, shown=None) -> list:
        """The runs drawn as references on ``shown`` (default: the live run), as (run, slot) by slot; never itself."""
        shown = self._target(shown)
        with self.lock:
            pairs = [(self.client.find(i), slot) for i, slot in self._overlaid().items()
                     if shown is None or i != shown.run_id]
        return sorted(((run, slot) for run, slot in pairs if run is not None), key=lambda pair: pair[1])

    def recently_released(self, now: float | None = None) -> list:
        """The kept runs let go in the last UNDO_SECONDS (empty otherwise). Afterwards they are forgotten here too,
        so their memory can be freed."""
        with self.lock:
            if self._released is None:
                return []
            now = time.time() if now is None else now
            if now - self._released[1] >= self.UNDO_SECONDS:
                self._released = None
                return []
            return list(self._released[0])

    def undo_release(self) -> list:
        """Keep the runs let go last again (as far as there is room)."""
        with self.lock:
            runs = self.recently_released()
            self._released = None
        restored = self.client.restore(runs) if runs else []
        with self.lock:
            self._bump(structure=False)
        return restored
