"""The Plot page's own JavaScript, run in headless Chrome over the DevTools protocol (pytest runs no page JS
otherwise): what the page does with saved state it doesn't fully understand (polish-01 B1), with colours saved
before the Okabe–Ito palette (polish-01 X3), stacked axes, and Plot 1 as the run's preview in Browse. Skipped when Chrome or the ``websockets`` package isn't there."""

import asyncio
import json
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from orchid.databrowser import create_app
from orchid.databrowser.store import Store

websockets = pytest.importorskip("websockets")

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
RUN = "2026-12-03/iceox/0001"                                   # 1D: current and phase against Vgt
CUBE = "2026-12-04/iceox/0001"                                  # 2D: current over B × Vsd × Vgt
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "chromium-browser"]
CHROME = next((c for c in CHROMES if shutil.which(c) or Path(c).is_file()), None)

pytestmark = [pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout"),
              pytest.mark.skipif(CHROME is None, reason="no Chrome to run the page in")]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from werkzeug.serving import make_server
    tmp = tmp_path_factory.mktemp("page")
    root = tmp / "data"
    for run in (RUN, CUBE):
        shutil.copytree(DATA / run, root / run, ignore=shutil.ignore_patterns(".orchid"))
    srv = make_server("127.0.0.1", 0, create_app([root], store=Store(tmp / "home"), workers=1), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    rid = json.load(urllib.request.urlopen(f"{base}/api/roots"))[0]["id"]
    yield {"base": base, "rid": rid, "run_dir": root / RUN}
    srv.shutdown()


@pytest.fixture(scope="module")
def chrome(tmp_path_factory):
    prof = tmp_path_factory.mktemp("chrome")
    proc = subprocess.Popen([shutil.which(CHROME) or CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                             f"--user-data-dir={prof}", "--remote-debugging-port=0", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    port_file = prof / "DevToolsActivePort"
    for _ in range(100):
        if port_file.is_file() and port_file.read_text().strip():
            break
        time.sleep(0.1)
    else:
        proc.terminate()
        pytest.skip("Chrome didn't start its DevTools port")
    port = int(port_file.read_text().split()[0])
    yield port
    proc.terminate()
    proc.wait(timeout=10)


async def _flow(port, steps, timeout=20.0):
    """Run ``steps`` in one new tab, in order: ``("go", url)`` navigates, ``("run", expr)`` evaluates, ``("until",
    expr)`` polls the expression until it gives JSON other than null. Returns the last ``until`` value."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/json/new?about:blank", method="PUT")
    tab = json.load(urllib.request.urlopen(req))
    try:
        async with websockets.connect(tab["webSocketDebuggerUrl"], max_size=20_000_000) as ws:
            n = 0

            async def send(method, **params):
                nonlocal n
                n += 1
                await ws.send(json.dumps({"id": n, "method": method, "params": params}))
                while True:
                    msg = json.loads(await ws.recv())
                    if msg.get("id") == n:
                        return msg.get("result", {})

            value = None
            for kind, arg in steps:
                if kind == "go":
                    await send("Page.navigate", url=arg)
                elif kind == "run":
                    await send("Runtime.evaluate", expression=arg, awaitPromise=True)
                else:
                    end = time.monotonic() + timeout
                    while True:
                        r = await send("Runtime.evaluate", expression=arg, returnByValue=True)
                        value = r.get("result", {}).get("value")
                        if value is not None:
                            break
                        if time.monotonic() > end:
                            raise AssertionError(f"the page never got to: {arg}")
                        await asyncio.sleep(0.05)
            return value
    finally:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{tab['id']}")


async def _page(port, url, until, timeout=20.0):
    """Open ``url`` in a new tab; poll the expression ``until`` (JSON, or null while not ready) and return it."""
    return await _flow(port, [("go", url), ("until", until)], timeout)


def open_plot(server, chrome, until, state=None, run=RUN):
    url = f"{server['base']}/plot?root={server['rid']}&run={run}"
    if state is not None:
        url += "#s=" + urllib.parse.quote(json.dumps(state))
    return asyncio.run(_page(chrome, url, until))


# The plots once the page has drawn them, with the toast's text while it shows (null until both are there).
READY = """(() => { const a = window.plotApp, t = document.querySelector('#toast');
  if (!a || !a.s || !document.querySelector('.pc .js-plotly-plot')) return null;
  return {plots: a.s.plots.map(p => ({y: p.y, color: p.color, steps: p.steps})), toast: t && t.classList.contains('show') ? t.textContent : ''}; })()"""
TOASTED = READY.replace("return {plots", "if (!t || !t.classList.contains('show')) return null; return {plots")


class TestSavedStateItDoesntKnow:
    def test_an_unknown_step_is_skipped_with_a_toast_and_the_others_kept(self, server, chrome):
        state = {"plots": [{"y": "current", "x": "Vgt", "steps": [
            {"op": "smooth", "on": True, "window": 7}, {"op": "deriv"}, {"op": "normalize", "on": False}]}]}
        got = open_plot(server, chrome, TOASTED, state)
        assert got["toast"] == "Skipped 1 step this version doesn’t know"
        assert got["plots"][0]["steps"] == [{"op": "smooth", "on": True, "window": 7}, {"op": "normalize", "on": False}]

    def test_a_step_with_settings_that_dont_fit_is_skipped_too(self, server, chrome):
        state = {"plots": [{"y": "current", "x": "Vgt", "steps": [
            {"op": "smooth", "on": True, "window": 0}, {"op": "background", "on": True, "mode": "cubic", "region": 15},
            {"op": "offset_scale", "on": True, "a": "x", "b": 0}, {"op": "derivative", "on": True}]}]}
        got = open_plot(server, chrome, TOASTED, state)
        assert got["toast"] == "Skipped 3 steps this version doesn’t know"
        assert [st["op"] for st in got["plots"][0]["steps"]] == ["derivative"]

    def test_fields_of_a_saved_plot_that_dont_fit_take_their_defaults(self, server, chrome):
        state = {"plots": [{"y": "current", "x": "Vgt", "draw": "spline", "color": "#123456", "index": "yes"}]}
        got = open_plot(server, chrome, READY, state)
        assert got["plots"][0]["color"] is None and got["toast"] == ""


class TestColoursSavedBeforeOkabeIto:
    def test_a_workspace_saved_with_the_old_ochre_opens_amber(self, server, chrome):
        ws = {"version": 3, "plots": [{"y": "current", "x": "Vgt", "color": "#AD7E00", "steps": []},
                                      {"y": "phase", "x": "Vgt", "color": "#9a5b2e", "steps": []},
                                      {"y": "current", "x": "Vgt", "color": "#56B4E9", "steps": []}], "sel": 0}
        folder = server["run_dir"] / ".orchid"
        folder.mkdir(exist_ok=True)
        (folder / "workspace.json").write_text(json.dumps(ws))
        try:
            got = open_plot(server, chrome, READY)
        finally:
            shutil.rmtree(folder)
        # same place in the list: ochre (2nd) -> amber, brown (7th) -> ink; a new colour is kept as it is
        assert [p["color"] for p in got["plots"]] == ["#E69F00", "#181817", "#56B4E9"]


class TestStackedAxes:
    # The map's x is Vsd ▸ Vgt: tick labels are the outer value only, never rotated, the unit in the title; every k-th
    # block start is labelled so the labels don't overlap, with a full separator at each; chips have no `#n ·` index.
    STATE = {"plots": [{"type": "heat", "z": "current", "x": "stack:Vsd,Vgt", "y": "B"},
                       {"type": "line", "y": "current", "x": "stack:Vsd,Vgt", "cut": True, "map": 0}], "sel": 0}
    LAID_OUT = """(() => { const gds = [...document.querySelectorAll('.pc .js-plotly-plot')], chip = document.querySelector('.chip-map');
      if (gds.length < 2 || !chip || !gds.every(g => g._fullLayout && g.layout.xaxis.ticktext)) return null;
      return {chip: chip.textContent, axes: gds.map(g => ({title: g.layout.xaxis.title.text, text: g.layout.xaxis.ticktext,
        vals: g.layout.xaxis.tickvals, angle: g.layout.xaxis.tickangle,
        full: g.layout.shapes.filter(s => !s.ysizemode).map(s => s.x0 + 0.5)}))}; })()"""

    def test_labels_title_separators_and_chip(self, server, chrome):
        got = open_plot(server, chrome, self.LAID_OUT, self.STATE, run=CUBE)
        assert "#" not in got["chip"] and got["chip"].startswith("Vsd 0 mV · Vgt 0 V · B 0.5 T · ")
        for ax in got["axes"]:
            assert ax["title"] == "Vsd (mV) ▸ Vgt" and ax["angle"] == 0
            assert ax["text"][0] == "−5" and all("mV" not in t for t in ax["text"])
            every = ax["vals"][1] // 41                                    # Vgt has 41 points per Vsd block
            assert every >= 1 and all(v % (41 * every) == 0 for v in ax["vals"])
            assert ax["full"] == [v for v in ax["vals"] if v > 0]       # full separators only at labelled starts


def plot_url(server, state, run=RUN):
    return f"{server['base']}/plot?root={server['rid']}&run={run}#s=" + urllib.parse.quote(json.dumps(state))


def saved_spec(server):
    f = server["run_dir"] / ".orchid" / "preview.json"
    return json.loads(f.read_text()).get("spec") if f.is_file() else None


class TestPlotOneIsThePreview:
    # Plot 1 is always the run's preview: no "Preview in Browse" in the right panel, a change of another plot writes
    # nothing, a change of Plot 1 does; Browse, back from the Plot page, shows the new thumbnail.
    STATE = {"plots": [{"y": "current", "x": "Vgt"}, {"y": "phase", "x": "Vgt"}], "sel": 1}
    SHOWN = "window.plotApp && document.querySelector('.pc .js-plotly-plot') ? !document.querySelector('.rt-prev') : null"
    SETTLED = "new Promise(r => setTimeout(() => r(1), 900))"           # past the page's 400 ms preview debounce

    @pytest.fixture(autouse=True)
    def no_preview(self, server):
        shutil.rmtree(server["run_dir"] / ".orchid", ignore_errors=True)
        yield
        shutil.rmtree(server["run_dir"] / ".orchid", ignore_errors=True)

    def test_only_a_change_of_plot_1_writes_the_preview(self, server, chrome):
        gone = asyncio.run(_flow(chrome, [("go", plot_url(server, self.STATE)), ("until", self.SHOWN),
                                          ("run", "plotApp.addStep('smooth')"), ("run", self.SETTLED)]))
        assert gone is True and saved_spec(server) is None                 # Plot 2 changed: nothing written
        asyncio.run(_flow(chrome, [("go", plot_url(server, {**self.STATE, "sel": 0})), ("until", self.SHOWN),
                                   ("run", "plotApp.addStep('derivative')"), ("run", self.SETTLED)]))
        spec = saved_spec(server)
        assert spec["q"] == "current" and [st["op"] for st in spec["steps"]] == ["derivative"]

    def test_browse_shows_the_new_preview_when_you_go_back(self, server, chrome):
        browse = f"{server['base']}/#root={server['rid']}&day={RUN.split('/')[0]}"
        thumb = f"(() => {{ const r = window.__browse?.thumbs.get('{RUN}'); return r ? JSON.stringify(r.source) : null; }})()"
        got = asyncio.run(_flow(chrome, [
            ("go", browse), ("until", thumb), ("run", "window.__kept = true"),
            ("run", f"location.href = {json.dumps(plot_url(server, {**self.STATE, 'sel': 0}))}"), ("until", self.SHOWN),
            ("run", "plotApp.addStep('derivative')"), ("run", "plotApp.back()"),
            ("until", thumb.replace("JSON.stringify(r.source) : null", "(JSON.stringify(r.source).includes('saved preview') ? "
                                    "{source: r.source, kept: !!window.__kept} : null) : null")),
        ]))
        assert "d/dVgt" in json.dumps(got["source"]) or "deriv" in json.dumps(got["source"]).lower(), got
        assert got["kept"] is True                                         # Browse came back from the page cache
