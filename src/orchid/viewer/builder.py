"""The plot builder's form, without web code. A *draft* is a plain dict (``target``: ``"new"`` or the id of
the panel being edited; ``kind``, ``readout``, ``x``, ``y``, ``window``, optional ``error``); these
functions keep it valid as fields change, and say what each dropdown offers.
"""

from __future__ import annotations

from .model import KIND_LABELS, PanelSpec, grid_axes, kinds_for, readouts_for

__all__ = ["WINDOWS", "change_field", "draft_args", "draft_for", "field_names", "new_draft", "options"]

WINDOWS = [(0, "All samples"), (30, "Last 30 s"), (60, "Last minute"), (300, "Last 5 min"), (1800, "Last 30 min")]
_FIELDS = {
    "line": ["kind", "readout", "x"], "heatmap": ["kind", "readout", "x", "y"], "trace": ["kind", "readout"],
    "trace_map": ["kind", "readout", "x"], "monitor": ["kind", "readout", "window"],
}


def field_names(kind: str) -> list[str]:
    """The form fields a plot type has, in order."""
    return list(_FIELDS.get(kind, ["kind"]))


def _fill(run, draft: dict) -> dict:
    """Make a draft consistent: a readout and axes that fit its kind (keeping the current ones if they do)."""
    kind = draft["kind"]
    readouts = [r.name for r in readouts_for(run, kind)]
    draft["readout"] = draft.get("readout") if draft.get("readout") in readouts else (readouts[0] if readouts else None)
    dims = {a.name: a.dim for a in grid_axes(run)} if run.kind != "monitor" else {}
    names = list(dims)
    x, y = draft.get("x"), draft.get("y")
    if "x" not in field_names(kind) or not names:
        draft["x"] = draft["y"] = None
    else:
        x = x if x in dims else (names[-1] if kind == "heatmap" else names[0])
        if "y" in field_names(kind):
            if y not in dims or dims[y] == dims[x]:
                others = [n for n in reversed(names) if dims[n] != dims[x]]
                y = others[0] if others else None
        else:
            y = None
        draft["x"], draft["y"] = x, y
    draft["window"] = draft.get("window", 0) if kind == "monitor" else None
    return draft


def new_draft(run, kind: str | None = None, target: str = "new") -> dict | None:
    """A fresh draft for ``run`` (None without a run)."""
    if run is None:
        return None
    kinds = kinds_for(run)
    kind = kind if kind in kinds else (kinds[0] if kinds else None)
    if kind is None:
        return None
    return _fill(run, {"target": target, "kind": kind, "readout": None, "x": None, "y": None, "window": 0})


def draft_for(run, panel: PanelSpec) -> dict:
    """The draft that edits an existing panel."""
    draft = {"target": panel.id, "kind": panel.kind, "readout": panel.readout, "window": int(panel.window or 0),
             "x": panel.axes[0] if panel.axes else None, "y": panel.axes[1] if len(panel.axes) > 1 else None}
    return _fill(run, draft)


def change_field(run, draft: dict, name: str, value) -> dict:
    """A copy of the draft with one field changed (ignored if the run cannot offer that value) and the
    others kept consistent. Choosing a heatmap axis the other axis uses swaps the two."""
    new = {k: v for k, v in draft.items() if k != "error"}
    if name == "kind":
        if value in kinds_for(run):
            new["kind"] = value
    elif name == "readout":
        if value in [r.name for r in readouts_for(run, new["kind"])]:
            new["readout"] = value
    elif name in ("x", "y"):
        if value in {a.name for a in grid_axes(run)}:
            dims = {a.name: a.dim for a in grid_axes(run)}
            other = "y" if name == "x" else "x"
            if new.get(other) is not None and dims[new[other]] == dims[value]:
                new[other] = new.get(name)
            new[name] = value
    elif name == "window":
        if value in [v for v, _ in WINDOWS]:
            new["window"] = value
    return _fill(run, new)


def draft_args(draft: dict) -> tuple[str, str | None, tuple[str, ...], float | None]:
    """``(kind, readout, axes, window)`` as the viewer state's ``add`` / ``update`` take them."""
    fields = field_names(draft["kind"])
    axes = tuple(draft[f] for f in ("x", "y") if f in fields and draft.get(f) is not None)
    window = float(draft["window"]) if draft["kind"] == "monitor" and draft.get("window") else None
    return draft["kind"], draft["readout"], axes, window


def _axis_label(axis) -> str:
    return f"{axis.name} ({axis.unit})" if axis.unit else axis.name


def options(run, draft: dict) -> dict[str, list[dict]]:
    """What each dropdown offers for this draft: ``{"kind": [...], "readout": [...], "x": [...], ...}``."""
    axes = [{"label": _axis_label(a), "value": a.name} for a in grid_axes(run)] if run.kind != "monitor" else []
    return {
        "kind": [{"label": KIND_LABELS[k], "value": k} for k in kinds_for(run)],
        "readout": [{"label": r.name + (f" ({r.unit})" if isinstance(r.unit, str) and r.unit else ""), "value": r.name}
                    for r in readouts_for(run, draft["kind"])],
        "x": axes, "y": axes,
        "window": [{"label": label, "value": value} for value, label in WINDOWS],
    }
