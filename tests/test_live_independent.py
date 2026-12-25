"""orchid.live (the live endpoint and the viewer) uses nothing else from orchid, so that it can become its own package."""

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import orchid

ORCHID = Path(orchid.__file__).parent
LIVE = ORCHID / "live"
FILES = sorted(LIVE.rglob("*.py"))


def _imports(path):
    """(line, module) of every import in the file, also the ones inside functions; relative ones in full."""
    package = ("orchid", *path.relative_to(ORCHID).parts[:-1])
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = ".".join((*package[:len(package) - node.level + 1], *filter(None, [node.module])))
                yield from ((node.lineno, f"{base}.{alias.name}") for alias in node.names)
            else:
                yield node.lineno, node.module


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(LIVE)))
def test_no_file_imports_the_rest_of_orchid(path):
    outside = [(line, name) for line, name in _imports(path)
               if name.split(".")[0] == "orchid" and not f"{name}.".startswith("orchid.live.")]
    assert not outside


@pytest.mark.parametrize("path", [p for p in FILES if "viewer" not in p.relative_to(LIVE).parts], ids=lambda p: p.name)
def test_the_connection_does_not_need_the_viewer(path):
    assert not [name for _, name in _imports(path) if name.startswith(("orchid.live.viewer", "dash", "plotly"))]


def test_a_copy_of_the_folder_works_without_orchid(tmp_path):
    shutil.copytree(LIVE, tmp_path / "orchid_live", ignore=shutil.ignore_patterns("__pycache__"))
    code = """
import importlib, pkgutil, sys, urllib.request
sys.modules["orchid"] = None                       # any import of orchid now fails
import orchid_live
for module in pkgutil.walk_packages(orchid_live.__path__, "orchid_live."):
    if not module.name.endswith("__main__"):
        importlib.import_module(module.name)
from orchid_live.client import LiveClient
from orchid_live.viewer.app import create_app
app = create_app(LiveClient(token="none"))
page = app.server.test_client().get("/").text
for name in ("liveplot.css", "viewer.css", "viewer.js"):
    assert f"assets/{name}" in page, name
print("fine")
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip().endswith("fine"), done.stderr[-2000:]


def test_each_app_serves_only_its_own_styles():
    ours = {p.name for p in (ORCHID / "assets").rglob("*.*")}
    viewers = {p.name for p in (LIVE / "viewer" / "assets").rglob("*.*")}
    assert "style.css" in ours and {"liveplot.css", "viewer.css", "viewer.js"} <= viewers
    assert not ours & viewers
