"""Data roots (polish-02): cleaning a pasted path on macOS/Linux and Windows, local or NAS, the names shown,
every answer of the check before adding, and the store's root entries."""

import os
import time

import pytest

from orchid.databrowser import roots as R
from orchid.databrowser.store import Store


@pytest.mark.parametrize("text, want", [
    ("  /data/lab/  ", "/data/lab"),
    ('"/data/lab"', "/data/lab"),
    ("'/data/my lab/'", "/data/my lab"),
    ("file:///data/my%20lab/", "/data/my lab"),
    ("/", "/"),
])
def test_clean_path_posix(text, want):
    assert R.clean_path(text, platform="darwin") == want


def test_clean_path_tilde():
    assert R.clean_path("~/data", platform="darwin") == os.path.expanduser("~/data")


@pytest.mark.parametrize("text, want", [
    ('"Z:\\data\\"', "Z:\\data"),                        # Explorer's "Copy as path" quotes
    ("Z:/data/", "Z:\\data"),
    ("Z:\\", "Z:\\"),
    ('"\\\\nas\\lab\\data"', "\\\\nas\\lab\\data"),
    ("\\\\nas\\lab\\", "\\\\nas\\lab\\"),
    ("file://nas/lab/data", "\\\\nas\\lab\\data"),
    ("file:///C:/Users/me/data/", "C:\\Users\\me\\data"),
])
def test_clean_path_windows(text, want):
    assert R.clean_path(text, platform="win32") == want


def test_is_absolute():
    assert R.is_absolute("/x", "darwin") and not R.is_absolute("x/y", "darwin")
    assert R.is_absolute("Z:\\data", "win32") and R.is_absolute("\\\\nas\\lab", "win32")
    assert not R.is_absolute("data", "win32")


def test_kind_from_the_mount_table():
    table = [("/Volumes/archive", "smbfs"), ("/mnt/nfs", "nfs"), ("/", "apfs")]
    assert R.detect_kind("/Volumes/archive/data", platform="darwin", mount_table=table) == "nas"
    assert R.detect_kind("/mnt/nfs", platform="linux", mount_table=table) == "nas"
    assert R.detect_kind("/Users/me/data", platform="darwin", mount_table=table) == "local"
    assert R.detect_kind("/Volumes/archived", platform="darwin", mount_table=table) == "local"


def test_kind_on_windows():
    remote = lambda letter: letter == "Z"                                     # noqa: E731
    assert R.detect_kind("\\\\nas\\lab\\data", platform="win32") == "nas"
    assert R.detect_kind("Z:\\data", platform="win32", drive_is_remote=remote) == "nas"
    assert R.detect_kind("C:\\data", platform="win32", drive_is_remote=remote) == "local"


def test_mount_lines_are_read(monkeypatch):
    class Out:
        stdout = ("//me@nas2/archive on /Volumes/archive (smbfs, nodev, nosuid, mounted by me)\n"
                  "/dev/disk3s1 on / (apfs, local, journaled)\n"
                  "srv:/export on /mnt/x type nfs4 (rw,relatime)\n")
    monkeypatch.setattr(R.subprocess, "run", lambda *a, **k: Out)
    assert R.mounts() == [("/Volumes/archive", "smbfs"), ("/mnt/x", "nfs4"), ("/", "apfs")]


def test_ids_are_stable_and_never_digits():
    a = R.root_id("/data/lab")
    assert a == R.root_id("/data/lab") and a != R.root_id("/data/lab2")
    assert a.startswith("r") and not a.isdigit() and len(a) == 8


def test_names_add_a_parent_level_when_two_read_the_same():
    e = lambda p, label=None: {"id": R.root_id(p), "path": p, "label": label, "kind": "local"}   # noqa: E731
    a, b, c = e("/Users/me/claude/data"), e("/Volumes/x/claude/data"), e("/srv/lab/data")
    names = R.display_names([a, b, c])
    assert names[c["id"]] == "lab/data"
    assert names[a["id"]] == "me/claude/data" and names[b["id"]] == "x/claude/data"
    assert R.display_names([e("/srv/lab/data", "Lab")])[R.root_id("/srv/lab/data")] == "Lab"
    win = lambda *paths: R.display_names([e(p) for p in paths], platform="win32")   # noqa: E731
    assert win("Z:\\lab\\data")[R.root_id("Z:\\lab\\data")] == "lab/data"
    assert win("\\\\nas\\lab\\")[R.root_id("\\\\nas\\lab\\")] == "nas/lab"           # a bare share
    names = win("Z:\\lab\\data", "\\\\nas\\lab\\data")
    assert win("\\\\nas\\lab\\data")[R.root_id("\\\\nas\\lab\\data")] == "lab/data"     # the share counts
    assert sorted(names.values()) == ["lab/data", "nas/lab/data"]


def test_overlap_follows_windows_rules():
    win = lambda path, roots: R._overlap(path, [{"id": r, "path": r} for r in roots], platform="win32")   # noqa: E731
    assert win("z:\\DATA", ["Z:\\data"])[0] == "already"                                # no case on Windows
    assert win("Z:\\Data\\2026-12-04", ["z:\\data"])[0] == "inside"
    assert win("\\\\nas\\lab", ["\\\\NAS\\lab\\data"])[0] == "contains"
    assert win("D:\\data", ["C:\\data"]) is None                                       # other drive
    assert win("Z:\\data2", ["Z:\\data"]) is None                                      # a sibling, not inside
    assert R._overlap("/Data", [{"id": "x", "path": "/data"}], platform="darwin") is None  # case kept elsewhere


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "lab" / "data"
    for run in ("2026-12-04/iceox/0001", "2026-12-04/iceox/0002", "2026-12-05/bluefors/0001"):
        (root / run / "vault.zarr").mkdir(parents=True)
        (root / run / "vault.zarr" / "zarr.json").write_text("{}")
    (tmp_path / "empty").mkdir()
    (tmp_path / "a-file").write_text("x")
    return tmp_path


def test_every_answer_of_the_check(tree, monkeypatch):
    entries = []
    ok = R.check(f'  "{tree}/lab/data/" ', entries)
    assert ok["code"] == "ok" and ok["runs"] == 3 and ok["days"] == 2 and ok["kind"] == "local"
    assert R.check(str(tree / "empty"), entries)["code"] == "empty"
    assert R.check(str(tree / "nope"), entries)["code"] == "missing"
    assert R.check("relative/path", entries)["code"] == "missing"
    assert R.check("   ", entries)["code"] == "invalid"
    assert R.check(str(tree / "a-file"), entries)["code"] == "not_folder"

    entries = [R.make_entry(str(tree / "lab" / "data"))]
    hit = R.check(str(tree / "lab" / "data"), entries)
    assert hit["code"] == "already" and hit["root"] == "lab/data" and hit["root_id"] == entries[0]["id"]
    assert R.check(str(tree / "lab" / "data" / "2026-12-04"), entries)["code"] == "inside"
    assert R.check(str(tree), entries)["code"] == "contains"

    locked = tree / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        if not os.access(locked, os.R_OK):                                 # root can read anything
            assert R.check(str(locked), [])["code"] == "unreadable"
    finally:
        locked.chmod(0o755)

    monkeypatch.setattr(R, "_look", lambda path: time.sleep(1) or {"code": "ok"})
    assert R.check(str(tree / "empty"), [], timeout=0.1)["code"] == "timeout"


def test_within_hands_back_errors():
    with pytest.raises(ZeroDivisionError):
        R.within(lambda: 1 / 0, 1)
    with pytest.raises(R.NoAnswer):
        R.within(lambda: time.sleep(1), 0.05)


def test_store_keeps_kind_and_order(tmp_path):
    s = Store(tmp_path)
    a = R.make_entry(str(tmp_path / "a"), kind="nas")
    b = R.make_entry(str(tmp_path / "b"), kind="local")
    s.add_root(a)
    s.add_root(b)
    s.add_root(dict(a))                                                       # no duplicates
    assert [r["id"] for r in s.roots()] == [a["id"], b["id"]]
    entry, at, left = s.remove_root(a["id"])
    assert entry == a and at == 0 and [r["id"] for r in left] == [b["id"]]
    s.add_root(entry, at)
    assert s.roots()[0] == a and s.roots()[0]["kind"] == "nas"              # an unmounted NAS stays a NAS
    assert s.remove_root("rmissing")[0] is None
