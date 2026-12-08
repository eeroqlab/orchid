"""Data roots: cleaning a pasted path, telling a NAS from a local folder, the names shown, and the check
before a root is added.

A root is remembered as ``{"id", "path", "label", "kind"}`` (``store.py``). ``kind`` is decided once, when the root
is added, and kept, so an unmounted NAS share still shows as a NAS. ``id`` comes from the path, so a root that is
removed and added again keeps its links. Nothing here writes to a root folder or lists folders for the page: the
check looks only at the one path it is given.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import time
from pathlib import PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlparse

from .index import NONE, iter_runs, normalize

NETWORK_FS = {"smbfs", "nfs", "afpfs", "cifs", "webdav", "smb", "smb2", "smb3", "nfs4", "fuse.sshfs", "davfs"}
CHECK_TIMEOUT_S = 2.0          # a folder that doesn't answer within this is reported as such
SCAN_BUDGET_S = 1.0            # how long the check looks for runs
SCAN_CAP = 1000                # ... and how many it counts at most


class NoAnswer(Exception):
    """The folder didn't answer in time (a dropped or slow network share)."""


def within(fn, timeout: float):
    """``fn()``, or :class:`NoAnswer` if it takes longer than *timeout*. A hung call is left in its own daemon
    thread, so a dead network share can't block the request."""
    out: dict = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as exc:            # noqa: BLE001 - handed back to the caller
            out["error"] = exc

    t = threading.Thread(target=run, name="root-check", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise NoAnswer
    if "error" in out:
        raise out["error"]
    return out.get("value")


# ── a pasted path ────────────────────────────────────────────────────

def _windows(platform: str | None) -> bool:
    return (platform or sys.platform).startswith("win")


def _pure(platform: str | None = None):
    """The path rules of *platform* (default: this machine's). ``PureWindowsPath`` follows Windows rules on any
    system, so the tests on a Mac run the same code a Windows PC does."""
    return PureWindowsPath if _windows(platform) else PurePosixPath


def clean_path(text: str, platform: str | None = None) -> str:
    """The path in what was pasted: spaces at the ends, quotes (Explorer's "Copy as path"), a ``file://`` URL,
    ``~`` and a trailing slash are dealt with (``C:\\`` and ``\\\\server\\share\\`` stay whole). Not checked
    against the disk."""
    win = _windows(platform)
    p = (text or "").strip()
    if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'":
        p = p[1:-1].strip()
    if p.lower().startswith("file:"):
        u = urlparse(p)
        path = unquote(u.path)
        if win:
            if u.netloc and u.netloc.lower() != "localhost":
                path = f"//{u.netloc}{path}"              # file://nas/lab/data -> \\nas\lab\data
            elif len(path) > 2 and path[0] == "/" and path[2] == ":":
                path = path[1:]                           # file:///C:/data -> C:/data
        p = path
    if p.startswith("~"):
        p = os.path.expanduser(p)                         # the home of the machine the App runs on
    return str(_pure(platform)(p)) if p else ""        # separators, trailing slash; C:\ and \\nas\share\ kept


def is_absolute(path: str, platform: str | None = None) -> bool:
    """``/data``; on Windows ``Z:\\data`` or ``\\\\nas\\lab`` (not ``data``, ``\\data`` or ``Z:data``)."""
    return _pure(platform)(path).is_absolute()


# ── local or NAS ─────────────────────────────────────────────────────

def mounts() -> list[tuple[str, str]]:
    """``(mount point, filesystem type)`` pairs from ``mount`` (macOS, Linux), longest mount point first."""
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found = []
    for line in out.splitlines():
        # macOS: "//user@nas/share on /Volumes/share (smbfs, nodev, ...)"; Linux: "x on /mnt type nfs (...)"
        if " on " not in line:
            continue
        rest = line.split(" on ", 1)[1]
        if " type " in rest:
            point, fstype = rest.split(" type ", 1)
            fstype = fstype.split(" ", 1)[0]
        elif " (" in rest:
            point, opts = rest.rsplit(" (", 1)
            fstype = opts.split(",", 1)[0].strip(")")
        else:
            continue
        found.append((point, fstype))
    return sorted(found, key=lambda m: len(m[0]), reverse=True)


def is_network(path: str, mount_table: list[tuple[str, str]]) -> bool:
    """Whether the mount *path* is on (the longest mount point that holds it) is a network filesystem."""
    p = PurePosixPath(path)
    for point, fstype in mount_table:
        if p.is_relative_to(point):
            return fstype.lower() in NETWORK_FS
    return False


def _windows_drive_is_remote(letter: str) -> bool:
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\") == 4      # DRIVE_REMOTE
    except Exception:                                                        # noqa: BLE001 - not on Windows
        return False


def detect_kind(path: str, *, platform: str | None = None, mount_table=None, drive_is_remote=None) -> str:
    """``"nas"`` or ``"local"``. Windows: a ``\\\\server\\share`` path or a mapped network drive. macOS and Linux:
    the mount table's filesystem type."""
    if _windows(platform):
        drive = PureWindowsPath(path).drive               # "Z:" or "\\\\nas\\lab"
        if drive.startswith("\\\\"):
            return "nas"
        if len(drive) == 2 and (drive_is_remote or _windows_drive_is_remote)(drive[0].upper()):
            return "nas"
        return "local"
    return "nas" if is_network(path, mounts() if mount_table is None else mount_table) else "local"


# ── ids and names ────────────────────────────────────────────────────

def root_id(path: str) -> str:
    """A short id from the path: never all digits, so it can't be mistaken for an old position-based link."""
    key = os.path.normcase(path)
    return "r" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:7]


def make_entry(path: str, *, kind: str | None = None, label: str | None = None) -> dict:
    path = normalize(path)
    return {"id": root_id(path), "path": path, "label": label, "kind": kind or detect_kind(path)}


def _parts(path: str, platform: str | None = None) -> list[str]:
    """The folders of *path*, its share counted (``\\\\nas\\lab\\data`` -> nas, lab, data), a drive or ``/`` not."""
    p = _pure(platform)(path)
    share = [x for x in p.anchor.replace("\\", "/").split("/") if x and not x.endswith(":")]
    return share + list(p.parts[1:] if p.anchor else p.parts)


def display_names(entries: list[dict], platform: str | None = None) -> dict[str, str]:
    """``id → name``: the label if one was given, else ``parent/folder``, with more parent levels where two
    roots would read the same."""
    names, depth = {}, {e["id"]: 2 for e in entries}
    for _ in range(8):
        names = {}
        for e in entries:
            parts = _parts(e["path"], platform) or [e["path"]]
            names[e["id"]] = e.get("label") or "/".join(parts[-depth[e["id"]]:])
        seen: dict[str, list[str]] = {}
        for i, n in names.items():
            seen.setdefault(n, []).append(i)
        clashes = [ids for ids in seen.values() if len(ids) > 1]
        if not clashes:
            break
        for ids in clashes:
            for i in ids:
                depth[i] += 1
    return names


# ── the check before adding ──────────────────────────────────────────

def _overlap(path: str, entries: list[dict], platform: str | None = None) -> tuple[str, dict] | None:
    """``("already" | "inside" | "contains", root)`` if *path* is a root, inside one, or holds one. Windows paths
    compare without case; paths on different drives never overlap."""
    pure = _pure(platform)
    me = pure(path)
    for e in entries:
        if pure(e["path"]) == me:
            return "already", e
    for e in entries:
        other = pure(e["path"])
        if me.is_relative_to(other):
            return "inside", e
        if other.is_relative_to(me):
            return "contains", e
    return None


def _look(path: str) -> dict:
    """Whether *path* is a readable folder, and the runs a short look finds in it."""
    if not os.path.exists(path):
        return {"code": "missing"}
    if not os.path.isdir(path):
        return {"code": "not_folder"}
    try:
        with os.scandir(path) as it:
            next(it, None)
    except PermissionError:
        return {"code": "unreadable"}
    except OSError:
        return {"code": "unreadable"}
    days, runs, capped, start = set(), 0, False, time.monotonic()
    for _, day, _ in iter_runs(path):
        runs += 1
        if day != NONE:
            days.add(day)
        if runs >= SCAN_CAP or time.monotonic() - start > SCAN_BUDGET_S:
            capped = True
            break
    return {"code": "ok" if runs else "empty", "runs": runs, "days": len(days), "capped": capped}


def check(text: str, entries: list[dict], *, timeout: float = CHECK_TIMEOUT_S) -> dict:
    """What the page shows under the field. ``code`` is one of ``ok`` and ``empty`` (both can be added) or
    ``invalid``, ``missing``, ``not_folder``, ``unreadable``, ``already``, ``inside``, ``contains``, ``timeout``."""
    path = clean_path(text)
    out: dict = {"path": path}
    if not path:
        return {**out, "code": "invalid"}
    if not is_absolute(path):
        return {**out, "code": "missing"}
    try:
        full = within(lambda: normalize(path), timeout)
    except NoAnswer:
        return {**out, "code": "timeout"}
    out["path"] = full
    hit = _overlap(full, entries)
    if hit:
        names = display_names(entries)
        return {**out, "code": hit[0], "root": names.get(hit[1]["id"], hit[1]["path"]), "root_id": hit[1]["id"]}
    try:
        look = within(lambda: _look(full), timeout)
    except NoAnswer:
        return {**out, "code": "timeout"}
    out.update(look)
    if look["code"] in ("ok", "empty"):
        out["kind"] = detect_kind(full)
    return out
