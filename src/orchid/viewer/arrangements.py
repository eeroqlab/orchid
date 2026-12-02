"""The nine plot layouts of the viewer's layout picker, defined once as data, and where each plot goes in them.

A layout is a grid of named slots (``a``, ``b``, …) written as CSS ``grid-template-areas`` rows with column
fractions. The page lays every layout out on one 6-column grid (2fr 1fr is 4 + 2 columns, 1fr 1fr is 3 + 3, three
equal columns are 2 + 2 + 2), so switching layouts only moves the cards: nothing is rebuilt. Plots fill the slots in
list order; in a layout with a main slot the first heatmap goes there first. Plots beyond the slots flow two to a row
below the layout; empty slots offer "+ Add plot". The icons in the picker are drawn from the same definition.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["DEFAULT", "LAYOUTS", "ORDER", "UNITS", "Arrangement", "Placement", "arrange"]

UNITS = 6                      # columns of the page's grid: every layout's fractions divide it


@dataclass(frozen=True)
class Arrangement:
    id: str
    name: str
    cols: tuple[int, ...]      # column fractions, e.g. (2, 1)
    areas: tuple[str, ...]     # grid-template-areas rows, e.g. ("a b", "a c")
    main: bool = False         # slot ``a`` is the main one (the first heatmap goes there)

    @property
    def rows(self) -> int:
        return len(self.areas)

    @property
    def slots(self) -> list[str]:
        """The slot names in order (a, b, c, …)."""
        return sorted({name for row in self.areas for name in row.split()})

    def cells(self, slot: str) -> tuple[int, int, int, int]:
        """``(first row, last row + 1, first column, last column + 1)`` of a slot, in the layout's own cells."""
        where = [(r, c) for r, row in enumerate(self.areas) for c, name in enumerate(row.split()) if name == slot]
        rows, cols = [r for r, _ in where], [c for _, c in where]
        return min(rows), max(rows) + 1, min(cols), max(cols) + 1

    def grid_area(self, slot: str) -> tuple[str, str]:
        """``(grid-row, grid-column)`` of a slot on the page's 6-column grid (1-based CSS lines)."""
        r0, r1, c0, c1 = self.cells(slot)
        width = [UNITS * f // sum(self.cols) for f in self.cols]
        start = sum(width[:c0]) + 1
        return f"{r0 + 1} / {r1 + 1}", f"{start} / {start + sum(width[c0:c1])}"


_ALL = [
    Arrangement("single", "Single", (1,), ("a",)),
    Arrangement("main2r", "Main + 2 right", (2, 1), ("a b", "a c"), main=True),
    Arrangement("g2x2", "2 × 2", (1, 1), ("a b", "c d")),
    Arrangement("cols2", "2 columns", (1, 1), ("a b",)),
    Arrangement("main2b", "Main + 2 below", (1, 1), ("a a", "b c"), main=True),
    Arrangement("main3r", "Main + 3 right", (2, 1), ("a b", "a c", "a d"), main=True),
    Arrangement("rows2", "2 rows", (1,), ("a", "b")),
    Arrangement("cols3", "3 columns", (1, 1, 1), ("a b c",)),
    Arrangement("g3x2", "3 × 2", (1, 1, 1), ("a b c", "d e f")),
]
LAYOUTS: dict[str, Arrangement] = {a.id: a for a in _ALL}
ORDER: list[str] = [a.id for a in _ALL]          # the picker's 3 × 3 grid, left to right, top to bottom; Alt+1…9
DEFAULT = "main2r"


@dataclass(frozen=True)
class Placement:
    """Where the plots go: ``slots`` maps each slot to a panel id (None: empty), in slot order; ``extras`` are the
    panels that did not fit, in list order."""

    arrangement: Arrangement
    slots: list[tuple[str, str | None]]
    extras: list[str]


def arrange(arrangement_id: str, panels) -> Placement:
    """Assign ``panels`` (objects with ``id`` and ``kind``, in list order) to the slots of a layout."""
    arrangement = LAYOUTS.get(arrangement_id, LAYOUTS[DEFAULT])
    order = list(panels)
    if arrangement.main:
        first_map = next((p for p in order if p.kind == "heatmap"), None)
        if first_map is not None:
            order.remove(first_map)
            order.insert(0, first_map)
    names = arrangement.slots
    ids = [p.id for p in order]
    slots = [(name, ids[i] if i < len(ids) else None) for i, name in enumerate(names)]
    return Placement(arrangement, slots, ids[len(names):])
