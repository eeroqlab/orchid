"""The plot builder's form, without web code. A *draft* is a plain dict: ``target`` (``"new"`` or the id of the
panel being edited), ``kind`` (line | multiline | heatmap), ``readout``, ``component``, ``x``, ``y`` (dimension ids;
a multiline's y is what it draws one line per), ``index`` (the plot axes drawn against the index), ``window``, the
``colormap`` of a heatmap or a multiline (``"theme"`` for the theme's own scale), ``reverse``, a heatmap's
``centre``, a multiline's ``waterfall`` and its ``spacing`` (None: chosen from the data), the ``scales`` chosen for x, y
and a heatmap's colours (``{"x": "log"}``; an axis that is not in it has its default: automatic for coordinates, linear
for measured values), the ``directions`` chosen for a line's x or a heatmap's x and y (``{"x": "forward"}``; without one, both), and an
optional ``error``. These functions keep it valid as fields change and say what each field
offers.
"""

from __future__ import annotations

from .model import (
    COLORMAPS, DIRECTED, DIRECTIONS, KIND_LABELS, TIME, TWO_DIM_KINDS, PanelSpec, axis_dims, component_dim, default_xy, index_axes_for,
    kinds_for, log_spaced, readouts_for, scale_choices, there_and_back,
)

__all__ = ["THEME", "WINDOWS", "change_field", "draft_args", "draft_for", "form_fields", "new_draft", "options", "scale_field", "scale_options"]

THEME = "theme"                  # the colour map choice that keeps the theme's own scale
WINDOWS = [(0, "All samples"), (30, "Last 30 s"), (60, "Last minute"), (300, "Last 5 min"), (1800, "Last 30 min")]


def _info(run, draft: dict):
    return run.readouts.get(draft.get("readout")) if draft.get("readout") is not None else None


def form_fields(run, draft: dict) -> list[str]:
    """The fields the form shows: plot type, readout, component (if the readout has one), x, y (a heatmap's, or what a
    multiline draws one line per), under a line's or heatmap's axis that goes there and back its direction, the window when time is on an axis, the colours (heatmap, multiline) and the
    waterfall (multiline). The scales, the index toggles and a heatmap's colour options are in the menus of
    :func:`scale_field`."""
    info = _info(run, draft)
    fields = ["kind", "readout"]
    if info is not None and component_dim(info) is not None:
        fields.append("component")
    returning = _returning(run, draft)
    for axis in ("x", "y") if draft["kind"] in TWO_DIM_KINDS else ("x",):
        fields += [axis, f"direction_{axis}"] if axis in returning else [axis]
    if _over_time(draft):
        fields.append("window")
    if draft["kind"] in TWO_DIM_KINDS:
        fields.append("colormap")
    if draft["kind"] == "multiline":
        fields.append("waterfall")
    return fields


def _returning(run, draft: dict) -> list[str]:
    """The axes of a line (``x``) or a heatmap (``x``, ``y``) that show a sweep that goes there and back, not against its
    index."""
    info = _info(run, draft)
    if info is None:
        return []
    dims, index = _dims(run, info, draft), draft.get("index") or []
    return [a for a in DIRECTED.get(draft["kind"], ()) if a not in index and draft.get(a) in dims and dims[draft[a]].source == "axis"
            and there_and_back(dims[draft[a]].values) is not None]


def _is_difference(run, draft: dict) -> bool:
    return any((draft.get("directions") or {}).get(axis) == "difference" for axis in _returning(run, draft))


def _scale_axes(run, draft: dict) -> dict[str, tuple[str, ...]]:
    """The axes of this draft with a scale to choose (``x``, ``y``, ``z``) and the choices, the default first. A
    waterfall's values are always linear (its lines are drawn a fixed step apart), and so is a difference (it has both
    signs)."""
    info = _info(run, draft)
    if info is None or draft.get("x") is None:
        return {}
    dims, kind = _dims(run, info, draft), draft["kind"]
    index = draft.get("index") or []
    axes = {"x": scale_choices(kind, "x", dims.get(draft["x"]), "x" in index), "z": scale_choices(kind, "z", None)}
    if kind == "heatmap":
        axes["y"] = scale_choices(kind, "y", dims[draft["y"]], "y" in index) if draft.get("y") in dims else ()
    elif not (kind == "multiline" and draft.get("waterfall")):
        axes["y"] = scale_choices(kind, "y", None)
    if _is_difference(run, draft):
        axes.pop("y" if kind == "line" else "z", None)
    return {axis: choices for axis, choices in axes.items() if choices}


def scale_options(run, draft: dict, axis: str) -> tuple[list[dict], str] | None:
    """``(options, chosen)`` for the scale of ``axis`` (None when it has only one). Automatic's ``hint`` says what it
    comes to."""
    choices = _scale_axes(run, draft).get(axis)
    if choices is None:
        return None
    options = [{"label": c.capitalize(), "value": c} for c in choices]
    if choices[0] == "auto":
        dim = _dims(run, _info(run, draft), draft)[draft[axis]]
        options[0]["hint"] = "log" if log_spaced(dim.values) else "linear"
    return options, (draft.get("scales") or {}).get(axis, choices[0])


def scale_field(run, draft: dict, name: str) -> dict | None:
    """The scale button at the end of a form field and what its menu holds; None for a field without one. x and a
    heatmap's y have the axis's scale and *index*, a heatmap's colours theirs with *reverse* and *centre on 0*, and the
    readout of a line or a multiline the scale of the measured values.

    ``axis``: what a choice changes (``scale_<axis>``); ``scale``: the button's word (*Log*, *Linear*, *Index*);
    ``auto``: whether that was picked automatically; ``options`` / ``chosen``: as :func:`scale_options`; ``indexed``: the
    scales have no effect now; ``checks``: ``(field, label, ticked)``."""
    info, kind = _info(run, draft), draft["kind"]
    axis = {"x": "x", "y": "y", "colormap": "z"}.get(name) if kind == "heatmap" else {"x": "x", "readout": "y"}.get(name)
    if info is None or axis is None or draft.get("x") is None:
        return None
    checks, indexed = [], False
    if name == "colormap":
        checks = [("reverse", "reverse", draft["reverse"])]
        if not _is_difference(run, draft):                      # which is always centred
            checks.append(("centre", "centre on 0", draft["centre"]))
    elif name in ("x", "y"):
        dim = _dims(run, info, draft).get(draft.get(name))
        if dim is not None and dim.can_index:
            indexed = name in draft["index"]
            checks = [(f"index_{name}", "index", indexed)]
    # an indexed axis has no scale, but its menu still lists them (greyed out), as they are without the index
    options, chosen = scale_options(run, {**draft, "index": [a for a in draft["index"] if a != name]}, axis) or ([], "linear")
    if not options and not checks:
        return None
    auto = chosen == "auto" and not indexed
    scale = "index" if indexed else options[0]["hint"] if auto else chosen
    return {"axis": axis, "scale": scale.capitalize(), "auto": auto, "options": options, "chosen": chosen,
            "indexed": indexed, "checks": checks}


def _over_time(draft: dict) -> bool:
    """Whether the plot shows a monitor's samples (time on an axis, or one readout against another)."""
    return TIME in (draft.get("x"), draft.get("y")) or str(draft.get("x")).startswith("readout:")


def _dims(run, info, draft: dict) -> dict:
    """The dimensions this plot can use (:func:`~orchid.live.viewer.model.axis_dims`) by id."""
    return {d.id: d for d in axis_dims(run, info, draft["kind"], draft.get("component"))}


def _own_id(draft: dict) -> str:
    """What the plot shows, written as the x axis of another plot (``readout:lockin:X``)."""
    return f"readout:{draft.get('readout')}" + (f":{draft['component']}" if draft.get("component") is not None else "")


def _fill(run, draft: dict) -> dict:
    """Make a draft consistent: a readout, component and axes that fit its kind (keeping the current ones if they do)."""
    kind = draft["kind"]
    readouts = [r.name for r in readouts_for(run, kind)]
    draft["readout"] = draft.get("readout") if draft.get("readout") in readouts else (readouts[0] if readouts else None)
    info = _info(run, draft)
    comp = component_dim(info) if info is not None else None
    draft["component"] = (draft.get("component") if draft.get("component") in comp[1] else comp[1][0]) if comp else None
    dims = _dims(run, info, draft) if info is not None else {}
    x_default, y_default = default_xy(run, info, kind) if info is not None else (None, None)
    x = draft.get("x") if draft.get("x") in dims else x_default
    y = None
    if kind in TWO_DIM_KINDS and x is not None:
        y = draft.get("y")
        if y not in dims or dims[y].groups & dims[x].groups:
            choices = [y_default] + [d for d in dims if d != y_default]
            y = next((d for d in choices if d is not None and not dims[d].groups & dims[x].groups), None)
    draft["x"], draft["y"] = x, y
    on_axis = {"x": x, "y": y}
    draft["index"] = [a for a in index_axes_for(kind)
                      if a in (draft.get("index") or []) and on_axis[a] in dims and dims[on_axis[a]].can_index]
    draft["window"] = (draft.get("window") or 0) if _over_time(draft) else 0
    draft["colormap"] = draft.get("colormap") if draft.get("colormap") in COLORMAPS else THEME   # kept for a line too,
    draft["reverse"], draft["centre"] = bool(draft.get("reverse")), bool(draft.get("centre"))       # used by heatmaps only
    draft["waterfall"] = bool(draft.get("waterfall"))                                                # kept for any kind,
    spacing = draft.get("spacing")                                                                   # used by multilines
    draft["spacing"] = float(spacing) if isinstance(spacing, (int, float)) and not isinstance(spacing, bool) and spacing > 0 else None
    returning = _returning(run, draft)
    draft["directions"] = {axis: d for axis, d in (draft.get("directions") or {}).items() if axis in returning and d in DIRECTIONS}
    allowed = _scale_axes(run, draft)
    draft["scales"] = {axis: scale for axis, scale in (draft.get("scales") or {}).items()
                       if scale in allowed.get(axis, ())[1:]}                     # the default is not written down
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
                       "index": [], "window": 0, "colormap": THEME, "reverse": False, "centre": False,
                       "waterfall": False, "spacing": None, "scales": {}, "directions": {}})


def draft_for(run, panel: PanelSpec) -> dict:
    """The draft that edits an existing panel."""
    draft = {"target": panel.id, "kind": panel.kind, "readout": panel.readout, "component": panel.component,
             "x": panel.x, "y": panel.y, "index": list(panel.index_axes), "window": int(panel.window or 0),
             "colormap": panel.colormap or THEME, "reverse": panel.reverse, "centre": panel.centre,
             "waterfall": panel.waterfall, "spacing": panel.spacing, "scales": dict(panel.scales),
             "directions": dict(panel.directions)}
    return _fill(run, draft)


def change_field(run, draft: dict, name: str, value) -> dict:
    """A copy of the draft with one field changed (ignored if the run cannot offer that value) and the others kept
    consistent. A new readout starts from its own default axes. Choosing for x what y shows (or the other way
    round) swaps the two, also for one component against another. ``index_x`` / ``index_y``, ``reverse``, ``centre`` and ``waterfall`` take the value of a
    checkbox list: ticked when it is not empty. ``spacing`` takes its field's text: a positive number, or empty for
    automatic. ``scale_x`` / ``scale_y`` / ``scale_z`` take a scale; it belongs to what the axis shows, so another readout
    or axis starts from its default again. ``direction_x`` / ``direction_y`` take ``both``, ``forward``, ``backward`` or ``difference``
    and start again the same way. Log colours and centring them on 0 exclude each other: the last one
    chosen stays."""
    new = {k: v for k, v in draft.items() if k not in ("error", "applied")}      # a change is not applied yet
    before = {axis: new.get(axis) for axis in ("x", "y")}
    scales = new["scales"] = dict(new.get("scales") or {})
    new["directions"] = dict(new.get("directions") or {})
    info = _info(run, new)
    if name == "kind":
        if value in kinds_for(run):
            if "heatmap" in (value, new["kind"]) and value != new["kind"]:
                scales.pop("y", None)                        # a heatmap's y is an axis, the others' the values
            new["kind"] = value
    elif name == "readout":
        if value in [r.name for r in readouts_for(run, new["kind"])] and value != new.get("readout"):
            against = new["x"] if str(new.get("x")).startswith("readout:") else None    # another readout stays on x
            new["readout"], new["x"], new["y"], new["index"] = value, against, None, []   # start from its own axes
            scales.pop("y", None)
    elif name == "component":
        comp = component_dim(info) if info is not None else None
        if comp is not None and value in comp[1]:
            old = _own_id(new)
            new["component"] = value
            if new.get("x") == _own_id(new):                 # what was on x is now on y: they swap
                new["x"] = old
    elif name in ("x", "y"):
        dims = _dims(run, info, new) if info is not None else {}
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
    elif name in ("reverse", "centre", "waterfall"):
        new[name] = bool(value)
        if name == "centre" and value:
            scales.pop("z", None)
    elif name in ("scale_x", "scale_y", "scale_z"):
        if value in ("auto", "linear", "log"):
            scales[name[-1]] = value
            if name == "scale_z" and value == "log":
                new["centre"] = False
    elif name in ("direction_x", "direction_y"):
        if value in ("both", *DIRECTIONS):
            new["directions"][name[-1]] = value              # "both" is the default, which _fill does not write down
    elif name == "spacing":
        text = str(value).strip().replace(",", ".").replace("\u2212", "-")
        if not text:
            new["spacing"] = None
        else:
            try:
                number = float(text)
            except ValueError:
                number = None
            if number is not None and 0 < number < float("inf"):
                new["spacing"] = number
    new = _fill(run, new)
    for axis in ("x", "y") if new["kind"] == "heatmap" else ("x",):
        if new[axis] != before[axis]:
            new["scales"].pop(axis, None)
            new["directions"].pop(axis, None)
    return new


def draft_args(draft: dict) -> dict:
    """The keyword arguments the viewer state's ``add`` / ``update`` take."""
    heatmap, multiline = draft["kind"] == "heatmap", draft["kind"] == "multiline"
    coloured = heatmap or multiline
    colormap = draft.get("colormap")
    waterfall = multiline and bool(draft.get("waterfall"))
    return {"kind": draft["kind"], "readout": draft["readout"], "x": draft.get("x"), "y": draft.get("y"),
            "component": draft.get("component"), "index_axes": tuple(draft.get("index") or ()),
            "window": float(draft["window"]) if draft.get("window") else None,
            "colormap": colormap if coloured and colormap in COLORMAPS else None,
            "reverse": coloured and bool(draft.get("reverse")), "centre": heatmap and bool(draft.get("centre")),
            "waterfall": waterfall, "spacing": draft.get("spacing") if waterfall else None,
            "scales": dict(draft.get("scales") or {}), "directions": dict(draft.get("directions") or {})}


def options(run, draft: dict) -> dict[str, list[dict]]:
    """What each field offers for this draft: ``{"kind": [...], "readout": [...], "component": [...], "x": [...], ...}``."""
    info = _info(run, draft)
    comp = component_dim(info) if info is not None else None
    components = []
    if comp is not None:
        _, labels, units = comp
        components = [{"label": label + (f" ({units[i]})" if units and units[i] else ""), "value": label}
                      for i, label in enumerate(labels)]
    dims = [{"label": d.label, "value": d.id} for d in _dims(run, info, draft).values()] if info is not None else []
    return {
        "kind": [{"label": KIND_LABELS[k], "value": k} for k in kinds_for(run)],
        "readout": [{"label": r.name + (f" ({r.unit})" if isinstance(r.unit, str) and r.unit else ""), "value": r.name}
                    for r in readouts_for(run, draft["kind"])],
        "component": components,
        "x": dims, "y": dims,
        **{f"direction_{axis}": [{"label": label, "value": label.lower()} for label in ("Both", "Forward", "Backward", "Difference")]
           for axis in ("x", "y")},
        "window": [{"label": label, "value": value} for value, label in WINDOWS],
        "colormap": [{"label": "Theme", "value": THEME}] + [{"label": f"{name} ({kind})", "value": name}
                                                            for name, kind in COLORMAPS.items()],
    }
