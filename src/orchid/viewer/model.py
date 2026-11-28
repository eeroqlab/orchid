"""What the viewer shows, decided without any web code: the connection summary, header texts and
the default panels for a run. Everything here is a plain function of a client / a :class:`LiveRun`.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

from ..endpoint.state import LiveRun

__all__ = ["MAX_DEFAULT_PANELS", "PanelSpec", "Summary", "data_dir_parts", "default_panels", "elapsed_text", "shown_elapsed", "summarize"]

MAX_DEFAULT_PANELS = 6

_FINISHED = {                        # status -> (label, dot)
    "completed": ("Done", "ok"),
    "stopped": ("Stopped", "idle"),
    "error": ("Failed", "err"),
    "interrupted": ("Interrupted", "err"),
}


@dataclass(frozen=True)
class Summary:
    """The connection and run state in words: ``state`` for logic, ``label``/``dot``/``detail`` for display."""

    state: str                 # disconnected | connecting | refused | waiting | running | finished
    label: str
    dot: str                   # ok | err | idle | mute | pulse
    detail: str | None = None
    run_label: str | None = None    # how the shown run ended or is going, even while disconnected


def _run_label(run: LiveRun | None) -> str | None:
    if run is None:
        return None
    return "Running" if run.status is None else _FINISHED[run.status][0]


def summarize(client) -> Summary:
    """The viewer's state from its client (``connection``, ``run``, ``error``)."""
    run, run_label = client.run, _run_label(client.run)
    if client.connection == "connected":
        if run is None:
            return Summary("waiting", "Waiting for a run", "idle", "Start an experiment in the notebook.")
        if run.status is None:
            return Summary("running", "Running", "pulse", run_label=run_label)
        label, dot = _FINISHED[run.status]
        return Summary("finished", label, dot, run_label=run_label)
    if client.connection == "connecting" and run is None:
        return Summary("connecting", "Connecting…", "mute")
    if client.error and client.error.startswith("the server refused"):
        return Summary("refused", "Refused", "err", client.error, run_label)
    detail = "No endpoint found. In your notebook, call bench.serve() on this machine; the viewer connects by itself."
    if run is not None:
        detail = ("Connection lost while the run was still going; showing what arrived. " if run.status is None
                  else "Showing the last run. ") + detail
    return Summary("disconnected", "Not connected", "mute", detail, run_label)


def elapsed_text(run: LiveRun | None, now: float | None = None) -> str:
    """``MM:SS`` (or ``H:MM:SS``) since the run started; frozen at the end of a finished run."""
    if run is None or run.started is None:
        return "--:--"
    end = run.finished if run.status is not None and run.finished is not None else (time.time() if now is None else now)
    seconds = max(int(end - run.started), 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def shown_elapsed(client, now: float | None = None) -> str:
    """The header's elapsed time: live while connected, frozen at the last update once the connection is lost."""
    now = time.time() if now is None else now
    if client.connection != "connected" and getattr(client, "last_update", None):
        now = client.last_update
    return elapsed_text(client.run, now)


def data_dir_parts(data_dir: str | None, home: str | None = None):
    """``(parent, leaf)`` of the run's folder with the home folder as ``~``; ``"not saving"`` for an empty
    path (nothing is written); None when unknown."""
    if data_dir is None:
        return None
    if data_dir == "":
        return "not saving"
    home = os.path.expanduser("~") if home is None else home
    parent, leaf = os.path.dirname(data_dir), os.path.basename(data_dir)
    if parent == home or parent.startswith(home.rstrip(os.sep) + os.sep):
        parent = "~" + parent[len(home):]
    return parent.rstrip("/") + "/", leaf


@dataclass(frozen=True)
class PanelSpec:
    """One plot: ``kind`` is line | heatmap | trace | monitor; ``axes`` the axis names to show (x, then y)."""

    id: str
    kind: str
    title: str
    readout: str
    axes: tuple[str, ...] = ()


def _unit_suffix(unit) -> str:
    return f" ({unit})" if isinstance(unit, str) and unit else ""


def default_panels(run: LiveRun | None) -> list[PanelSpec]:
    """The panels a run starts with: a line or a heatmap per scalar readout (by the number of sweep
    dimensions), the current trace of a trace readout, a time series per scalar for a monitor."""
    if run is None:
        return []
    panels: list[PanelSpec] = []
    if run.kind == "monitor":
        for info in run.readouts.values():
            if info.kind == "scalar":
                panels.append(PanelSpec(f"monitor:{info.name}", "monitor", info.name + _unit_suffix(info.unit), info.name))
    else:
        by_dim: dict[int, str] = {}
        for axis in run.axes.values():
            by_dim.setdefault(axis.dim, axis.name)
        ndim = len(by_dim)
        for info in run.readouts.values():
            title = info.name + _unit_suffix(info.unit)
            if info.kind == "scalar":
                if ndim == 1:
                    panels.append(PanelSpec(f"line:{info.name}", "line", title, info.name, (by_dim[0],)))
                else:
                    panels.append(PanelSpec(f"heatmap:{info.name}", "heatmap", title, info.name,
                                            (by_dim[ndim - 1], by_dim[ndim - 2])))
            elif info.kind == "trace":
                panels.append(PanelSpec(f"trace:{info.name}", "trace", title, info.name))
    return panels[:MAX_DEFAULT_PANELS]
