"""The Data Browser stands on its own: it imports nothing from orchid outside ``orchid.databrowser``, reads runs with
its own reader (``orchid.databrowser.runs``, the same as ``orchid.vault``), and its Copy Python needs zarro alone
for runs zarro reads the same way (separating the viewer, step 1)."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import zarr
from zarro import open_vault

from orchid.databrowser import create_app, store
from orchid.databrowser import runs
from orchid.databrowser.store import Store

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "src" / "orchid" / "databrowser"
from databrowser_data import DATA  # noqa: E402  (the demo runs, written for this session)
DEMO = sorted(p for p in DATA.glob("*/*/*") if (p / "vault.zarr" / "zarr.json").is_file())
LINE = "2026-12-03/iceox/0001"            # 1D sweep, vault records scan: plain
SNAKE = "2026-12-03/iceox/0003"           # 2D snake sweep from before the vault recorded scan: not plain


# ── imports ───────────────────────────────────────────────────────────

def _outside(module: str) -> bool:
    return module == "orchid" or (module.startswith("orchid.") and not module.startswith("orchid.databrowser"))


def test_the_viewer_imports_nothing_else_from_orchid():
    bad = []
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG)
        depth = len(rel.parts) - 1                      # a module in a subfolder may go up that many levels
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.ImportFrom):
                if node.level > depth + 1 or (node.level == 0 and _outside(node.module or "")):
                    bad.append(f"{rel}:{node.lineno} from {'.' * node.level}{node.module or ''}")
            elif isinstance(node, ast.Import):
                bad += [f"{rel}:{node.lineno} import {a.name}" for a in node.names if _outside(a.name)]
    assert not bad, bad


def test_its_tests_import_nothing_else_from_orchid():
    """The viewer's tests and their demo runs (tests/databrowser_data.py) move with it, so they use no runner, bench
    or orchid.vault; tests/test_runner_to_viewer.py checks the runner against the viewer and stays with orchid."""
    tests = Path(__file__).resolve().parent
    bad = []
    for path in [tests / "databrowser_data.py", *tests.glob("test_databrowser_*.py")]:
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else \
                    [a.name for a in node.names] if isinstance(node, ast.Import) else []
            bad += [f"{path.name}:{node.lineno} {m}" for m in names if _outside(m)]
    assert not bad, bad


def test_the_code_it_writes_imports_nothing_else_from_orchid():
    """Copy Python (Python and JS sources): ``from orchid.X`` / ``import orchid.X`` only for the viewer itself."""
    pattern = re.compile(r"(?:from|import)\s+(orchid(?:\.\w+)+)")              # a module, not prose
    bad = []
    for path in [*PKG.rglob("*.py"), *PKG.rglob("*.js")]:
        for n, line in enumerate(path.read_text().splitlines(), start=1):
            bad += [f"{path.relative_to(PKG)}:{n} {m}" for m in pattern.findall(line) if _outside(m)]
    assert not bad, bad


def test_the_home_folder_is_orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path))
    assert store.folder() == tmp_path / "databrowser"
    monkeypatch.delenv("ORCHID_HOME")
    assert store.folder() == Path.home() / ".orchid" / "databrowser"


# ── the reader ────────────────────────────────────────────────────────

@pytest.mark.parametrize("path", [p for p in DEMO if runs.open_run(p).plain], ids=lambda p: "/".join(p.parts[-3:]))
def test_a_plain_run_reads_the_same_in_zarro_alone(path):
    mine, plain = runs.open_run(path), open_vault(path)
    assert (plain.status, plain.shape) == (mine.status, mine.shape)
    for name in mine.readouts:
        assert np.array_equal(plain.values(name), mine.values(name), equal_nan=True), name


def test_old_runs_are_not_plain(tmp_path):
    assert runs.open_run(DATA / SNAKE).plain is False                 # snake, but its vault doesn't say so
    bare = tmp_path / "bare"
    shutil.copytree(DATA / LINE, bare, ignore=shutil.ignore_patterns(".orchid"))
    group = zarr.open_group(str(bare / "vault.zarr"), mode="r+")
    attrs = dict(group.attrs)
    attrs.pop("zarro")
    group.attrs.clear()
    group.attrs.update(attrs)
    run = runs.open_run(bare)                                         # the structure from procedure.yaml
    assert run.plain is False and list(run.axes) == ["Vgt"]


# ── Copy Python ───────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def root(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("independent") / "data"
    for rel in (LINE, SNAKE):
        shutil.copytree(DATA / rel, tmp / rel, ignore=shutil.ignore_patterns(".orchid"))
    return tmp


@pytest.fixture(scope="module")
def client(root, tmp_path_factory):
    return create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1).test_client()


def copied(client, path, plots, cursor=None) -> str:
    r = client.post("/api/plot/python", json={"root": 0, "path": path, "plots": plots, "cursor": cursor or {}})
    assert r.status_code == 200, r.data
    return r.get_json()["text"]


def test_without_steps_a_plain_run_copies_as_zarro_only_python(client, root, tmp_path):
    text = copied(client, LINE, [{"y": "current", "x": "Vgt", "steps": []}])
    assert "from zarro import open_vault" in text and "orchid" not in text
    script = tmp_path / "copied.py"
    script.write_text(text + "print(float(y1[100]), len(x1))\n")
    hide = "import sys; sys.modules['orchid'] = None; exec(open(sys.argv[1]).read())"   # orchid can't be imported
    out = subprocess.run([sys.executable, "-c", hide, str(script)], capture_output=True, text=True, check=True).stdout
    value, n = out.split()
    assert int(n) == 201 and np.isclose(float(value), runs.open_run(root / LINE).values("current")[100])


def test_with_steps_it_adds_the_viewers_processing(client):
    text = copied(client, LINE, [{"y": "current", "x": "Vgt", "steps": [{"op": "derivative"}]}])
    assert "from zarro import open_vault" in text and "from orchid.databrowser import process as P" in text
    scope: dict = {}
    exec(compile(text, "<copied>", "exec"), scope)
    assert scope["y1"].shape == (201,)


def test_an_old_snake_run_copies_with_the_viewers_reader_and_gives_the_page_map(client, root):
    text = copied(client, SNAKE, [{"type": "heat", "z": "current", "x": "Vgt", "y": "Vsd", "at": {}, "steps": []}])
    assert text.startswith("import numpy as np\nfrom orchid.databrowser.runs import open_run\n"), text
    assert "process as P" not in text
    scope: dict = {}
    exec(compile(text, "<copied>", "exec"), scope)
    assert np.array_equal(scope["z1"], runs.open_run(root / SNAKE).values("current"), equal_nan=True)


def test_the_browse_inspector_is_told_which_opener_to_use(client):
    assert client.get(f"/api/run?root=0&path={LINE}").get_json()["plain"] is True
    assert client.get(f"/api/run?root=0&path={SNAKE}").get_json()["plain"] is False


def test_the_inspector_snippet_follows_plain():
    js = (PKG / "assets" / "js" / "inspector.js").read_text()
    assert "plain ? 'from zarro import open_vault' : 'from orchid.databrowser.runs import open_run'" in js
    assert "d.plain === true" in js
