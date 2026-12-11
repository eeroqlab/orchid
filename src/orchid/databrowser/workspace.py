"""The Plot page's workspace, saved with the run (brief plot-1d §7, polish-03 R6).

``<run>/.orchid/workspace.json`` holds what the page needs to come back as it was left: the plots (each with its
own steps), layout, View toggles, Measurements open/closed and each plot's Auto / Peak / Dip, and the selected
plot (not the cursor or zoom). Version 2 (plot-2d) adds maps (``type: "heat"`` with pins and colour range) and each
line's ``at`` (slider indices) in place of 1D's ``b``/``fix``. Version 3 gives each plot its ``steps`` and drops
the shared per-readout ``stacks`` (and a plot's ``own``); the page still reads versions 1 and 2, copying a readout's
shared steps into each plot that used them. The page decides what goes in; here it is only read, checked for shape and written
atomically (a temp file, then a rename), next to ``preview.json`` and never touching the data files.
"""

from __future__ import annotations

import json
import os
import tempfile

FOLDER = ".orchid"
FILE = "workspace.json"
VERSION = 3                               # written by the page now
VERSIONS = (1, 2, 3)                      # read: older workspaces still open (the page migrates them)
MAX_BYTES = 256 * 1024                    # a workspace is a few kB; anything this large isn't one


def path(run_dir: str) -> str:
    return os.path.join(run_dir, FOLDER, FILE)


def valid(ws) -> bool:
    """A workspace this version of the page can read: a dict with ``version`` 1, 2 or 3 and a list of plots."""
    return isinstance(ws, dict) and ws.get("version") in VERSIONS and isinstance(ws.get("plots"), list)


def read(run_dir: str) -> dict | None:
    """The saved workspace, or None if there's none or it can't be read or isn't one."""
    try:
        if os.path.getsize(path(run_dir)) > MAX_BYTES:
            return None
        with open(path(run_dir), encoding="utf-8") as f:
            ws = json.load(f)
    except (OSError, ValueError):
        return None
    return ws if valid(ws) else None


def write(run_dir: str, ws: dict) -> str | None:
    """Save the workspace; None when saved, else why not (a read-only folder, a full disk, not a workspace)."""
    if not valid(ws):
        return "not a workspace (version 1, 2 or 3 with a list of plots)"
    text = json.dumps(ws, separators=(",", ":"))
    if len(text.encode("utf-8")) > MAX_BYTES:
        return "too large"
    folder = os.path.join(run_dir, FOLDER)
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".workspace-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)              # mkstemp makes it owner-only; others opening the run must read it
        os.replace(tmp, path(run_dir))
        return None
    except OSError as exc:
        if tmp and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        return exc.strerror or str(exc)
