"""The documentation of the live viewer stays true: its code snippets run, the options it lists are the options
the command has, its defaults are the real defaults, its links resolve, and the examples table matches the files."""

import importlib.util
import re
import socket
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = (ROOT / "docs" / "orchid.md").read_text(encoding="utf-8")
EXAMPLES = ROOT / "examples"


def headings() -> list[tuple[int, int, str]]:
    """``(offset, level, title)`` of every heading of the docs, skipping lines inside code blocks."""
    found, offset, fenced = [], 0, False
    for line in DOCS.splitlines(keepends=True):
        if line.startswith("```"):
            fenced = not fenced
        elif not fenced and (match := re.match(r"(#{1,6}) (.+)", line)):
            found.append((offset, len(match.group(1)), match.group(2).strip()))
        offset += len(line)
    return found


def section(title: str, level: int = 3) -> str:
    """The text of one heading of the docs, up to the next heading of the same or a higher level."""
    marks = headings()
    index = next(i for i, (_, lvl, name) in enumerate(marks) if lvl == level and name == title)
    start = marks[index][0]
    end = next((offset for offset, lvl, _ in marks[index + 1:] if lvl <= level), len(DOCS))
    return DOCS[start:end]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ── snippets ──────────────────────────────────────────────────────────

def doc_test_blocks() -> list[str]:
    blocks = re.findall(r"```python\n(# doc-test\n.*?)```", DOCS, re.S)
    return blocks


def test_the_docs_mark_their_runnable_snippets():
    assert len(doc_test_blocks()) >= 3, "the viewer docs lost their runnable snippets"


def test_the_runnable_snippets_run(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ORCHID_PORT", str(free_port()))
    monkeypatch.chdir(tmp_path)
    import orchid
    from orchid import Bench

    state = dict.fromkeys(["Vgt", "Vbg", "B", "Vsd"], 0.0)
    bench = Bench(data_root=tmp_path / "data")
    for name in state:
        bench.add_controller(name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v), unit="V")
    bench.add_readout("signal", kind="scalar", unit="V", get_func=lambda: state["Vgt"] ** 2 + state["Vbg"])
    bench.add_readout("S21", kind="trace", shape=(5,), unit="dB", get_func=lambda: np.arange(5.0) + state["B"])
    namespace = {name: getattr(orchid, name) for name in dir(orchid) if not name.startswith("_")}
    namespace.update(np=np, bench=bench)
    try:
        for block in doc_test_blocks():
            exec(compile(block, "<docs/orchid.md>", "exec"), namespace)
        assert {"proc", "mon", "client", "nudge"} <= set(namespace), "a documented snippet did not run"
        assert namespace["client"].run.status == "completed" and namespace["client"].run.data("signal").shape == (101,)
    finally:
        bench.stop_serving()


# ── the command and its options ───────────────────────────────────────

def parser():
    from orchid.live.viewer.cli import build_parser
    return build_parser()


def test_every_option_the_docs_show_exists_and_every_option_is_documented():
    options = {o for action in parser()._actions for o in action.option_strings if o.startswith("--")}
    text = section("Step 7: Following a Run in the Live Viewer") + section("Live Viewer (orchid-viewer)")
    commands = re.findall(r"^(?:orchid-viewer|python -m orchid\.live\.viewer)\b.*$", text, re.M)      # command lines in code blocks
    documented = set(re.findall(r"--[a-z][a-z-]*", "\n".join(commands))) | set(re.findall(r"^\| `(--[a-z-]+)`", text, re.M))
    assert documented - {"--help"} <= options, documented - options
    assert options - {"--help"} <= documented, options - documented


BOTH = ("Step 7: Following a Run in the Live Viewer", "Live Viewer (orchid-viewer)")      # where the options are documented


def test_the_documented_defaults_are_the_real_ones():
    from orchid.live.server import DEFAULT_PORT
    from orchid.live.viewer.cli import DEFAULT_WEB_PORT
    assert DEFAULT_PORT == 8765
    for title in BOTH:
        text = section(title)
        assert f"| `--port` | `{DEFAULT_WEB_PORT}` |" in text, title
        assert "(8765)" in text, title
        assert f"| `--theme` | `{parser().get_default('theme')}` |" in text, title


def test_every_theme_is_listed_in_the_docs():
    from orchid.live.viewer.themes import THEMES
    choices = [a for a in parser()._actions if a.dest == "theme"][0].choices
    assert list(choices) == list(THEMES)
    for title in BOTH:
        text = section(title)
        assert all(f"`{key}`" in text for key in THEMES), title


def test_the_environment_variables_do_what_the_docs_say(tmp_path, monkeypatch):
    from orchid.live.server import default_port, orchid_home, token_path
    text = section("Live Viewer (orchid-viewer)")
    assert "ORCHID_PORT" in text and "ORCHID_HOME" in text
    monkeypatch.setenv("ORCHID_PORT", "9123")
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "elsewhere"))
    assert default_port() == 9123 and orchid_home() == tmp_path / "elsewhere" and token_path().name == "token"


# ── links ─────────────────────────────────────────────────────────────

def slug(heading: str) -> str:
    heading = heading.strip().lower()
    heading = re.sub(r"[^\w\s-]", "", heading)
    return re.sub(r"\s", "-", heading)


def test_every_link_in_the_new_parts_of_the_docs_resolves():
    slugs = {slug(name) for _, _, name in headings()}
    new_parts = "\n".join(section(t) for t in (
        "Step 7: Following a Run in the Live Viewer", "Live Viewer Recipes", "Live Viewer (orchid-viewer)", "LiveClient",
        "Live endpoint and viewer",
    ))
    links = re.findall(r"\]\(#([^)]+)\)", new_parts)
    assert links, "expected links"
    assert [l for l in links if l not in slugs] == []
    toc = DOCS[: DOCS.index("## Installation")]
    for title in ("Step 7: Following a Run in the Live Viewer", "Live Viewer Recipes", "Live Viewer (orchid-viewer)", "LiveClient"):
        assert f"(#{slug(title)})" in toc, f"{title} is missing from the table of contents"


# ── examples ──────────────────────────────────────────────────────────

def test_the_examples_table_lists_every_example_and_every_scenario():
    readme = (EXAMPLES / "README.md").read_text(encoding="utf-8")
    for path in EXAMPLES.iterdir():
        if path.suffix in {".py", ".ipynb"}:
            assert f"`{path.name}`" in readme, f"{path.name} is not in examples/README.md"
    spec = importlib.util.spec_from_file_location("live_viewer_scenarios", EXAMPLES / "live_viewer_scenarios.py")
    scenarios = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scenarios)
    for name in list(scenarios.SCENARIOS) + ["playlist"]:
        assert f"`{name}`" in readme, f"scenario {name} is not in examples/README.md"


def test_the_one_dimensional_example_runs(tmp_path, monkeypatch):
    import runpy
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    namespace = runpy.run_path(str(EXAMPLES / "example_1d_sweep.py"))
    vault = tmp_path / "example_data" / "0001" / "vault.zarr"
    assert vault.exists() and namespace["signal"].shape == (101,)
    assert abs(np.linspace(0, 1, 101)[namespace["signal"].argmax()] - 0.5) < 0.05
