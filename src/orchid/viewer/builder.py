"""The plot builder's form, without web code. A *draft* is a plain dict: ``target`` (``"new"`` or the id of the
panel being edited), ``kind`` (line | heatmap), ``readout``, ``component``, ``x``, ``y`` (dimension ids), ``index``
(the plot axes drawn against the index), ``window``, a heatmap's ``colormap`` (``"theme"`` for the theme's own scale),
``reverse`` and ``centre``, and an optional ``error``. These functions keep it valid as
fields change and say what each field offers.
"""

from __future__ import annotations

from .model import (
    COLORMAPS, KIND_LABELS, TIME, PanelSpec, component_dim, default_xy, dims_for, index_axes_for, kinds_for, readouts_for,
)

__all__ = ["THEME", "WINDOWS", "change_field", "draft_args", "draft_for", "form_fields", "new_draft", "options"]

THEME = "theme"                  # the colour map choice that keeps the theme's own scale
WINDOWS = [(0, "All samples"), (30, "Last 30 s"), (60, "Last minute"), (300, "Last 5 min"), (1800, "Last 30 min")]


def _info(run, draft: dict):
    return run.readouts.get(draft.get("readout")) if draft.get("readout") is not None else None


def form_fields(run, draft: dict) -> list[str]:
    """The fields the form shows: plot type, readout, component (if the readout has one), x, y (heatmap), and the
    window when time is on an axis. The index toggles sit next to x and y."""
    info = _info(run, draft)
    fields = ["kind", "readout"]
    if info is not None and component_dim(info) is not None:
        fields.append("component")
    fields.append("x")
    if draft["kind"] == "heatmap":
        fields.append("y")
    if TIME in (draft.get("x"), draft.get("y")):
        fields.append("window")
    if draft["kind"] == "heatmap":
        fields.append("colormap")
    return fields


def _fill(run, draft: dict) -> dict:
    """Make a draft consistent: a readout, component and axes that fit its kind (keeping the current ones if they do)."""
    kind = draft["kind"]
    readouts = [r.name for r in readouts_for(run, kind)]
    draft["readout"] = draft.get("readout") if draft.get("readout") in readouts else (readouts[0] if readouts else None)
    info = _info(run, draft)
    comp = component_dim(info) if info is not None else None
    draft["component"] = (draft.get("component") if draft.get("component") in comp[1] else comp[1][0]) if comp else None
    dims = {d.id: d for d in dims_for(run, info)} if info is not None else {}
    x_default, y_default = default_xy(run, info, kind) if info is not None else (None, None)
    x = draft.get("x") if draft.get("x") in dims else x_default
    y = None
    if kind == "heatmap" and x is not None:
        y = draft.get("y")
        if y not in dims or dims[y].groups & dims[x].groups:
            choices = [y_default] + [d for d in dims if d != y_default]
            y = next((d for d in choices if d is not None and not dims[d].groups & dims[x].groups), None)
    draft["x"], draft["y"] = x, y
    on_axis = {"x": x, "y": y}
    draft["index"] = [a for a in index_axes_for(kind)
                      if a in (draft.get("index") or []) and on_axis[a] in dims and dims[on_axis[a]].can_index]
    draft["window"] = (draft.get("window") or 0) if TIME in (x, y) else 0
    draft["colormap"] = draft.get("colormap") if draft.get("colormap") in COLORMAPS else THEME   # kept for a line too,
    draft["reverse"], draft["centre"] = bool(draft.get("reverse")), bool(draft.get("centre"))       # used by heatmaps only
    return draft


def new_draft(run, kind: str | None = None, target: str = "new") -> dict | None:
    """A fresh draft for ``run`` (None without a run or with nothing to plot)."""
    if run is None:
        return None
    kinds = kinds_for(run)
    kind = kind if kind in kinds else (kinds[0] if kinds else None)
    if kind is None:
        return None
    return _fill(run, {"target": target, "kind": kind, "readout": None, "component": None, "x": None, "y": None,
                       "index": [], "window": 0, "colormap": THEME, "reverse": False, "centre": False})


def draft_for(run, panel: PanelSpec) -> dict:
    """The draft that edits an existing panel."""
    draft = {"target": panel.id, "kind": panel.kind, "readout": panel.readout, "component": panel.component,
             "x": panel.x, "y": panel.y, "index": list(panel.index_axes), "window": int(panel.window or 0),
             "colormap": panel.colormap or THEME, "reverse": panel.reverse, "centre": panel.centre}
    return _fill(run, draft)


def change_field(run, draft: dict, name: str, value) -> dict:
    """A copy of the draft with one field changed (ignored if the run cannot offer that value) and the others kept
    consistent. A new readout starts from its own default axes. Choosing for x what y shows (or the other way
    round) swaps the two. ``index_x`` / ``index_y`` take
    the value of a checkbox list: ticked when it is not empty."""
    new = {k: v for k, v in draft.items() if k not in ("error", "applied")}      # a change is not applied yet
    info = _info(run, new)
    if name == "kind":
        if value in kinds_for(run):
            new["kind"] = value
    elif name == "readout":
        if value in [r.name for r in readouts_for(run, new["kind"])] and value != new.get("readout"):
            new["readout"], new["x"], new["y"], new["index"] = value, None, None, []   # start from its own axes
    elif name == "component":
        comp = component_dim(info) if info is not None else None
        if comp is not None and value in comp[1]:
            new["component"] = value
    elif name in ("x", "y"):
        dims = {d.id: d for d in dims_for(run, info)} if info is not None else {}
        if value in dims:
            other = "y" if name == "x" else "x"
            if new.get(other) in dims and dims[new[other]].groups & dims[value].groups:
                new[other] = new.get(name)
            new[name] = value
    elif name in ("index_x", "index_y"):
        axis = name[-1]
        chosen = [a for a in new.get("index") or [] if a != axis]
        new["index"] = chosen + [axis] if value else chosen
    elif name == "window":
        if value in [v for v, _ in WINDOWS]:
            new["window"] = value
    elif name == "colormap":
        if value == THEME or value in COLORMAPS:
            new["colormap"] = value
    elif name in ("reverse", "centre"):
        new[name] = bool(value)
    return _fill(run, new)


def draft_args(draft: dict) -> dict:
    """The keyword arguments the viewer state's ``add`` / ``update`` take."""
    heatmap = draft["kind"] == "heatmap"
    colormap = draft.get("colormap")
    return {"kind": draft["kind"], "readout": draft["readout"], "x": draft.get("x"), "y": draft.get("y"),
            "component": draft.get("component"), "index_axes": tuple(draft.get("index") or ()),
            "window": float(draft["window"]) if draft.get("window") else None,
            "colormap": colormap if heatmap and colormap in COLORMAPS else None,
            "reverse": heatmap and bool(draft.get("reverse")), "centre": heatmap and bool(draft.get("centre"))}


def options(run, draft: dict) -> dict[str, list[dict]]:
    """What each field offers for this draft: ``{"kind": [...], "readout": [...], "component": [...], "x": [...], ...}``."""
    info = _info(run, draft)
    comp = component_dim(info) if info is not None else None
    components = []
    if comp is not None:
        _, labels, units = comp
        components = [{"label": label + (f" ({units[i]})" if units and units[i] else ""), "value": label}
                      for i, label in enumerate(labels)]
    dims = [{"label": d.label, "value": d.id} for d in dims_for(run, info)] if info is not None else []
    return {
        "kind": [{"label": KIND_LABELS[k], "value": k} for k in kinds_for(run)],
        "readout": [{"label": r.name + (f" ({r.unit})" if isinstance(r.unit, str) and r.unit else ""), "value": r.name}
                    for r in readouts_for(run, draft["kind"])],
        "component": components,
        "x": dims, "y": dims,
        "window": [{"label": label, "value": value} for value, label in WINDOWS],
        "colormap": [{"label": "Theme", "value": THEME}] + [{"label": f"{name} ({kind})", "value": name}
                                                            for name, kind in COLORMAPS.items()],
    }
