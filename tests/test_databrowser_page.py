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


# ── Browse polish-07: the left pane for busy labs, runs grouped by hour, one selection mark ──────────────────────

PROC = "kind: sweep\nname: {name}\nsweeps:\n- {{axis: 0, controller: x, n: 5, min: 0, max: 1, unit: V}}\n"


def _run(root, rel, name, started, status="completed"):
    d = root / rel
    (d / "vault.zarr").mkdir(parents=True)
    (d / "vault.zarr" / "zarr.json").write_text("{}")
    (d / "procedure.yaml").write_text(PROC.format(name=name))
    (d / "metadata.yaml").write_text(f"started: '{started}'\nstatus: {status}\nduration_s: 30\n")


@pytest.fixture(scope="module")
def browse(tmp_path_factory):
    """A root with today (the page's own date) busy, yesterday, and one run a day back 40 days, plus a second
    root. Today on fridge `a`: a `rep` series 0001–0004 at 09:58, 09:59, 10:00, 10:01 (it crosses an hour), then
    0005–0006 `line` at 14:10 and 14:20 (0006 stopped); on `b`: 0001 at 14:30 (error), 0002 at 23:05."""
    from datetime import date, timedelta
    from werkzeug.serving import make_server
    tmp = tmp_path_factory.mktemp("browse")
    root, other = tmp / "lab", tmp / "other"
    today = date.today()
    t = lambda d, hm: f"{d.isoformat()}T{hm}:00-06:00"                                 # noqa: E731
    for i, hm in enumerate(["09:58", "09:59", "10:00", "10:01"], 1):
        _run(root, f"{today}/a/{i:04d}", "rep", t(today, hm))
    _run(root, f"{today}/a/0005", "line", t(today, "14:10"))
    _run(root, f"{today}/a/0006", "line", t(today, "14:20"), "stopped")
    _run(root, f"{today}/b/0001", "scan", t(today, "14:30"), "error")
    _run(root, f"{today}/b/0002", "scan", t(today, "23:05"))
    for k in range(1, 41):
        d = today - timedelta(days=k)
        _run(root, f"{d}/a/0001", "line", t(d, "11:00"))
    _run(other, f"{today}/a/0001", "line", t(today, "08:00"))
    srv = make_server("127.0.0.1", 0, create_app([root, other], store=Store(tmp / "home"), workers=0), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    roots = json.load(urllib.request.urlopen(f"{base}/api/roots"))
    yield {"base": base, "rid": roots[0]["id"], "other": roots[1]["id"], "today": today.isoformat(),
           "back35": (today - timedelta(days=35)).isoformat()}
    srv.shutdown()


def model_eval(server, chrome, body):
    """Run ``body`` (JS using ``m``, the Browse model module) on a blank Browse page; returns its JSON value."""
    run = f"import('/assets/js/model.js').then(m => {{ window.__t = JSON.stringify((() => {{ {body} }})()); }})"
    return asyncio.run(_flow(chrome, [("go", f"{server['base']}/assets/index.html"), ("run", run),
                                      ("until", "window.__t ? JSON.parse(window.__t) : null")]))


def R(path, started, **kw):
    day, fridge, rid = path.split("/")
    return {"path": path, "day": day, "fridge": fridge, "id": rid, "number": int(rid), "name": "p", "kind": "sweep",
            "status": "completed", "started": started, "series": None, **kw}


class TestBrowseModel:
    def test_day_names_today_yesterday_weekdays_then_dates(self, server, chrome):
        got = model_eval(server, chrome, """const t = '2026-12-16';
          return ['2026-12-16', '2026-12-15', '2026-12-14', '2026-12-10', '2026-12-09', '2026-11-30', '2026-12-17', '—']
            .map(d => m.dayLabel(d, t));""")
        assert got == [{"name": "Today", "date": "Wed 12-16"}, {"name": "Yesterday", "date": "Tue 12-15"},
                       {"name": "Monday", "date": "12-14"}, {"name": "Thursday", "date": "12-10"},
                       {"name": "2026-12-09", "date": ""}, {"name": "2026-11-30", "date": ""},
                       {"name": "2026-12-17", "date": ""}, {"name": "—", "date": ""}]
        # across a month and a year, and the browser's own date
        got = model_eval(server, chrome, """return [m.dayLabel('2026-12-31', '2027-01-01'), m.dayLabel('2026-12-28', '2027-01-01'),
          m.localToday(new Date(2026, 11, 16, 23, 59)), m.thin(6214), m.thin(312), m.thin(1234567)]""")
        assert got == [{"name": "Yesterday", "date": "Thu 12-31"}, {"name": "Monday", "date": "12-28"},
                       "2026-12-16", "6 214", "312", "1 234 567"]

    def test_activity_strip_counts_runs_per_start_hour(self, server, chrome):
        got = model_eval(server, chrome, """
          const runs = ['09:05', '09:59', '14:00', '14:00', '14:01', '23:30'].map((hm, i) => ({started: `2026-12-16T${hm}:00-06:00`}))
            .concat([{started: null}, {started: '2026-12-16T00:10:00+01:00'}]);
          const hours = m.perHour(runs), bars = m.stripBars(hours);
          return {hours, f: bars.map(b => b.f), tips: [bars[14].tip, bars[9].tip, bars[0].tip, bars[23].tip, bars[5].tip],
                  empty: m.stripBars(new Array(24).fill(0)).every(b => b.f === 0)};""")
        assert got["hours"] == [1, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0, 0, 1]
        assert got["f"][14] == 1 and abs(got["f"][9] - 2 / 3) < 1e-9 and got["f"][1] == 0     # ÷ the busiest hour
        assert got["tips"] == ["14:00–15:00 · 3 runs", "09:00–10:00 · 2 runs", "00:00–01:00 · 1 run",
                               "23:00–00:00 · 1 run", "05:00–06:00 · 0 runs"]
        assert got["empty"] is True

    def test_one_day_groups_by_hour_and_a_fold_never_crosses_an_hour(self, server, chrome):
        runs = [R(f"2026-12-16/a/{i:04d}", f"2026-12-16T{hm}:00-06:00", series="S") for i, hm in
                enumerate(["09:58", "09:59", "10:00", "10:01", "10:02"], 1)]
        runs += [R("2026-12-16/b/0001", "2026-12-16T10:30:00-06:00"), R("2026-12-16/b/0002", "2026-12-16T14:00:00-06:00"),
                 R("2026-12-16/b/0003", None)]
        body = f"""const runs = {json.dumps(runs)};
          const out = s => m.sections(m.scopeRuns(runs, s, new Set()), s).map(sec => [sec.hour, m.items(sec, s, new Set(['S@10'])).map(it =>
            it.kind === 'series' ? ['fold', it.id, it.runs.map(r => r.id)] : [it.child ? 'child' : 'run', it.run.path])]);
          return {{day: out({{day: '2026-12-16'}}), oldest: out({{day: '2026-12-16', sort: 'oldest'}}).map(x => x[0]),
                  fridge: out({{day: '2026-12-16', fridge: 'a'}}).map(x => x[0]),
                  all: m.sections(runs, {{day: 'all'}}).map(s => [s.key, 'hour' in s]),
                  starred: m.byHour({{day: 'starred'}}), oneDay: m.byHour({{day: '2026-12-16'}})}};"""
        got = model_eval(server, chrome, body)
        day = dict((h, its) for h, its in got["day"])
        assert [h for h, _ in got["day"]] == [14, 10, 9, None]                 # newest hour first; no start time last
        assert day[9] == [["fold", "S@9", ["0002", "0001"]]]                   # 09:58 and 09:59: their own fold
        assert day[10] == [["run", "2026-12-16/b/0001"], ["fold", "S@10", ["0005", "0004", "0003"]],
                           ["child", "2026-12-16/a/0005"], ["child", "2026-12-16/a/0004"], ["child", "2026-12-16/a/0003"]]
        assert day[14] == [["run", "2026-12-16/b/0002"]] and day[None] == [["run", "2026-12-16/b/0003"]]
        assert got["oldest"] == [9, 10, 14, None] and got["fridge"] == [10, 9]
        assert got["all"] == [["2026-12-16/a", False], ["2026-12-16/b", False]]  # All days: by day and fridge, as before
        assert got["starred"] is False and got["oneDay"] is True

    def test_filter_counts_follow_the_day_or_fridge_and_the_other_filter(self, server, chrome):
        runs = [R("2026-12-16/a/0001", None), R("2026-12-16/a/0002", None, status="error"),
                R("2026-12-16/a/0003", None, kind="monitor"), R("2026-12-16/b/0001", None, status="stopped"),
                R("2026-12-16/b/0002", None, kind="monitor", status="error"), R("2026-12-15/a/0001", None)]
        body = f"""const runs = {json.dumps(runs)}, c = s => m.counts(m.scopeRuns(runs, s, new Set()), s);
          return [c({{day: '2026-12-16'}}), c({{day: '2026-12-16', fridge: 'a'}}), c({{day: '2026-12-16', status: 'error'}}),
                  c({{day: '2026-12-16', type: 'monitor'}}), c({{day: 'all'}}).type];"""
        day, fridge, error, monitor, alldays = model_eval(server, chrome, body)
        assert day["type"] == {"all": 5, "sweep": 3, "monitor": 2}
        assert day["status"] == {"all": 5, "completed": 2, "error": 2, "stopped": 1}
        assert fridge["type"] == {"all": 3, "sweep": 2, "monitor": 1} and fridge["status"] == {"all": 3, "completed": 2, "error": 1}
        assert error["type"] == {"all": 2, "sweep": 1, "monitor": 1}            # Type counts with Status = error applied
        assert error["status"]["all"] == 5                                     # its own counts don't apply itself
        assert monitor["status"] == {"all": 2, "completed": 1, "error": 1}
        assert alldays == {"all": 6, "sweep": 4, "monitor": 2}


def browse_url(b, **h):
    return f"{b['base']}/#" + urllib.parse.urlencode({"root": b["rid"], **h})


PANE = "document.querySelector('.days-tree .day') && window.__browse?.runs.length ? true : null"


class TestLeftPane:
    def test_the_pane_reads_card_places_days_then_show(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [("go", browse_url(browse)), ("until", PANE), ("until", """(() => {
          const lp = document.querySelector('#left'), text = lp.innerText;
          const order = ['.root-card', '.places', '.days-head', '.days-tree', '.lp-show'].map(s => lp.querySelector(s).getBoundingClientRect().top);
          const today = document.querySelector('.days-tree .day');
          return {order, text: [text.includes('Data root'), text.includes('Quick access')],
                  card: document.querySelector('.root-card').innerText, places: [...document.querySelectorAll('.place')].map(p => p.innerText.replace(/\\s+/g, ' ')),
                  today: today.getAttribute('aria-expanded'), names: [...document.querySelectorAll('.day-name')].slice(0, 3).map(e => e.textContent),
                  shown: document.querySelectorAll('.days-tree .day').length, earlier: document.querySelector('.earlier')?.textContent,
                  fridges: [...today.querySelectorAll('.fr .tr-name')].map(e => e.textContent),
                  tracks: [...document.querySelectorAll('.track')].map(t => [t.getAttribute('role'), [...t.querySelectorAll('.tseg')].map(s => s.getAttribute('aria-label'))])};
        })()""")]))
        assert got["order"] == sorted(got["order"]) and got["text"] == [False, False]
        name, sub = got["card"].split("\n")
        assert name.endswith("/lab") and sub == "local · 2 roots"
        assert got["places"] == ["Starred 0", "All days 48"]
        assert got["today"] == "true" and got["names"] == ["Today", "Yesterday", got["names"][2]] and got["fridges"] == ["a", "b"]
        assert got["shown"] == 14 and got["earlier"].startswith("Earlier: ") and got["earlier"].endswith(" ↓")
        assert got["tracks"][0] == ["radiogroup", ["All types, 8 runs", "Sweep, 8 runs", "Monitor, 0 runs"]]
        assert got["tracks"][1] == ["radiogroup", ["All statuses, 8 runs", "Completed, 6 runs", "Stopped, 1 run", "Error, 1 run"]]

    def test_the_strip_matches_the_start_hours_and_a_bar_scrolls_to_its_hour(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "window.__strip = [...document.querySelectorAll('.days-tree .day')[0].querySelectorAll('.hb')].map(b => "
                    "[+b.dataset.hour, b.firstElementChild.offsetHeight, b.title])"),
            ("run", "document.querySelector('.pane.center').style.height = '300px'"),     # so the list scrolls
            ("run", "document.querySelectorAll('.days-tree .day')[0].querySelector('.hb[data-hour=\"14\"]').click()"),
            ("until", """(() => { const sc = document.querySelector('.center-scroll'), pin = document.querySelector('.pin');
              return sc.scrollTop > 0 && !pin.hidden ? {strip: window.__strip, top: sc.scrollTop, pin: pin.innerText} : null; })()"""),
        ]))
        strip = {h: (px, tip) for h, px, tip in got["strip"]}
        assert len(strip) == 24
        assert {h for h, (px, _) in strip.items() if px > 1} == {9, 10, 14, 23}
        assert strip[14][0] == 12 and strip[9][0] == strip[10][0] == 8 and strip[23][0] == 4   # ÷ the busiest hour (3)
        assert strip[14][1] == "14:00–15:00 · 3 runs" and strip[5] == (1, "05:00–06:00 · 0 runs")
        assert got["pin"].startswith("14:00")                                      # the 14:00 group is at the top

    def test_go_to_date_opens_a_day_five_weeks_back(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.goto').click()"), ("until", "document.querySelector('.goto-pop') ? true : null"),
            ("run", f"""(() => {{ const want = '{browse['back35']}'.slice(0, 7);
               for (let i = 0; i < 3 && !document.querySelector('.goto-pop [data-day=\"{browse['back35']}\"]'); i++)
                 document.querySelector('.gp-nav[data-m=\"-1\"]').click();
               document.querySelector('.goto-pop [data-day=\"{browse['back35']}\"]').click(); }})()"""),
            ("until", f"""(() => {{ const d = document.querySelector('.days-tree .day[data-day="{browse['back35']}"]');
               return d && !document.querySelector('.goto-pop') ? {{day: __browse.s.day, open: d.getAttribute('aria-expanded'),
                 selected: d.getAttribute('aria-selected'), focus: document.activeElement === d, hash: location.hash,
                 none: [...document.querySelectorAll('.gp-day')].length}} : null; }})()"""),
        ]))
        assert got["day"] == browse["back35"] and got["open"] == "true" and got["selected"] == "true" and got["focus"] is True
        assert f"day={browse['back35']}" in got["hash"]

    def test_go_to_date_shades_days_by_runs_and_mutes_empty_ones(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.goto').click()"),
            ("until", """(() => { const p = document.querySelector('.goto-pop'); if (!p) return null;
               const t = p.querySelector('.gp-day.today'); return {today: t && [t.disabled, t.classList.contains('chosen'), t.title, t.style.background],
                 off: [...p.querySelectorAll('.gp-day:disabled')].every(b => !b.style.background), focus: document.activeElement === t}; })()"""),
        ]))
        assert got["today"] == [False, True, f"{browse['today']} · 8 runs", "rgb(201, 201, 195)"]   # the month's busiest day
        assert got["off"] is True and got["focus"] is True

    def test_keyboard_tree_tracks_and_root_menu(self, browse, chrome):
        key = lambda k: f"document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {{key: '{k}', bubbles: true}}))"   # noqa: E731
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.days-tree .day').focus()"),
            ("run", key("ArrowDown")), ("run", "window.__k = [document.activeElement.dataset.fid]"),
            ("run", key("Enter")), ("run", "window.__k.push(__browse.s.fridge)"),
            ("run", key("ArrowLeft")), ("run", "window.__k.push(document.activeElement.dataset.fid)"),
            ("run", key("ArrowLeft")), ("run", "window.__k.push(document.activeElement.getAttribute('aria-expanded'))"),
            ("run", key("ArrowRight")), ("run", "window.__k.push(document.activeElement.getAttribute('aria-expanded'))"),
            ("run", "document.querySelector('.tseg[data-fid=\"status:all\"]').focus()"),
            ("run", key("ArrowRight")), ("run", "window.__k.push(__browse.s.status, document.activeElement.dataset.fid)"),
            ("run", key("End")), ("run", "window.__k.push(__browse.s.status)"),
            ("run", "document.querySelector('.root-card').focus()"), ("run", key("ArrowDown")),
            ("run", "window.__k.push(document.activeElement.getAttribute('aria-checked'), !document.querySelector('.root-pop').hidden)"),
            ("run", key("ArrowDown")), ("run", key("Enter")),
            ("until", f"__browse.root === '{browse['other']}' ? window.__k.concat([document.querySelector('.root-pop').hidden]) : null"),
        ]))
        today = browse["today"]
        assert got == [f"fridge:{today}/a", "a", f"day:{today}", "false", "true",
                       "completed", "status:completed", "error", "true", True, True]

    def test_root_menu_lists_roots_with_a_tick_and_adds_and_removes(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.root-card').click()"),
            ("until", """(() => { const items = [...document.querySelectorAll('.rm-item')]; return items.length ? items.map(i =>
               [i.getAttribute('role'), i.getAttribute('aria-checked'), i.querySelector('.rm-name').textContent, !!i.querySelector('.rm-tick svg'), i.title]) : null; })()"""),
        ]))
        assert [g[:2] + g[3:4] for g in got] == [["menuitemradio", "true", True], ["menuitemradio", "false", False], ["menuitem", None, False]]
        assert got[0][2].endswith("/lab") and got[1][2].endswith("/other") and got[2][2] == "Add root…"
        assert got[0][4].endswith("/lab")                                          # the full path on hover
        opened = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.root-card').click()"), ("run", "document.querySelector('.rm-add').click()"),
            ("until", "document.activeElement?.id === 'add-field' ? [document.querySelector('.rm-add').hidden, "
                      "!document.querySelector('.root-pop').hidden] : null"),
        ]))
        assert opened == [True, True]

    def test_one_selection_mark_a_tint_and_a_short_straight_bar(self, browse, chrome):
        today = browse["today"]
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse, day=today, fridge="b", sel=f"{today}/b/0001")), ("until", PANE),
            ("until", """(() => { const row = document.querySelector('.row-wrap.selected'); if (!row) return null;
              const mark = el => { const b = el.querySelector(':scope > .selbar'), cs = b && getComputedStyle(b), r = el.getBoundingClientRect(), q = b && b.getBoundingClientRect();
                return b ? {w: q.width, top: q.top - r.top, bottom: r.bottom - q.bottom, left: q.left - r.left, bg: cs.backgroundColor, radius: cs.borderRadius, display: cs.display} : null; };
              const fr = document.querySelector('.fr.selected');
              return {fridge: mark(fr), frBg: getComputedStyle(fr).backgroundColor, row: mark(row),
                      ring: getComputedStyle(row.querySelector('.lrow')).boxShadow, rowBg: getComputedStyle(row.querySelector('.lrow')).backgroundColor,
                      selected: document.querySelectorAll('#left .selected').length, dayMarked: !!document.querySelector('.day-row.selected')}; })()"""),
        ]))
        bar = {"w": 3, "top": 9, "bottom": 9, "left": 0, "bg": "rgb(244, 81, 30)", "radius": "0px 2px 2px 0px", "display": "block"}
        assert got["fridge"] == bar and got["row"] == bar
        assert got["frBg"] == got["rowBg"] == "rgba(244, 81, 30, 0.08)" and got["ring"] == "none"
        assert got["selected"] == 1 and got["dayMarked"] is False              # one thing selected in the left pane

    def test_a_click_on_a_day_opens_it_and_a_second_closes_it(self, browse, chrome):
        day = "document.querySelectorAll('.days-tree .day')[1]"
        state = f"[{day}.dataset.day === __browse.s.day, {day}.getAttribute('aria-expanded'), {day}.querySelectorAll('.fr').length]"
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", f"window.__k = [{state}]"),
            ("run", f"{day}.querySelector('.day-row').click()"), ("run", f"window.__k.push({state})"),
            ("run", f"{day}.querySelector('.day-name').click()"), ("run", f"window.__k.push({state})"),
            ("run", f"{day}.focus()"),
            ("run", "document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}))"),
            ("until", f"window.__k.concat([{state}])"),
        ]))
        # Yesterday: closed; a click chooses and opens it; a second click closes it (still chosen); Enter opens it again
        assert got == [[False, "false", 0], [True, "true", 1], [True, "false", 0], [True, "true", 1]]

    def test_the_list_is_one_card_with_hour_headings_as_rows_inside_it(self, browse, chrome):
        # polish-07 follow-up 1: no card per hour; headings are 34 px rows in one card, no gaps, and the pinned copy
        # is the same row over the card. The same for All days.
        layout = """(() => { const R = e => e.getBoundingClientRect(), card = document.querySelectorAll('.blk-panel');
          if (!card.length) return null;
          const c = R(card[0]), blks = [...document.querySelectorAll('.vspace .blk:not(.blk-panel)')].map(e => [e.className, R(e)]).sort((a, b) => a[1].top - b[1].top);
          return {cards: card.length, heads: blks.filter(b => b[0].includes('blk-section')).map(b => [Math.round(b[1].height), b[1].left === c.left && b[1].right === c.right]),
                  gaps: blks.slice(1).map((b, i) => Math.round(b[1].top - blks[i][1].bottom)).filter(g => g !== 0),
                  ends: [Math.round(blks[0][1].top - c.top), Math.round(c.bottom - blks.at(-1)[1].bottom)],
                  lastBeforeHead: blks.filter((b, i) => blks[i + 1]?.[0].includes('blk-section')).map(b => b[0].includes(' last')),
                  names: [...document.querySelectorAll('.vspace .sec-name')].map(e => e.textContent),
                  insets: [...new Set([...document.querySelectorAll('.vspace .sec-name')].map(e => Math.round(e.getBoundingClientRect().left - c.left)))]}; })()"""
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse, day=browse["today"])), ("until", PANE), ("until", layout),
            ("run", "window.__day = " + layout),
            ("run", "document.querySelector('.pane.center').style.height = '260px'"),
            ("run", """(() => { const h = [...document.querySelectorAll('.vspace .blk-section')].find(e => e.textContent.startsWith('14:00'));
                       const sc = document.querySelector('.center-scroll'); sc.scrollTop = parseFloat(h.style.transform.match(/[\\d.]+/)[0]) + 20; })()"""),
            ("until", """(() => { const pin = document.querySelector('.pin'), pi = pin.querySelector('.pin-in'), c = document.querySelector('.blk-panel').getBoundingClientRect();
                         if (pin.hidden) return null; const r = pi.getBoundingClientRect();
                         return {pin: pi.innerText.split('\\n')[0], h: Math.round(r.height), edges: r.left === c.left && r.right === c.right, bg: getComputedStyle(pi).backgroundColor}; })()"""),
            ("run", "window.__pin = " + """(() => { const pi = document.querySelector('.pin-in'), c = document.querySelector('.blk-panel').getBoundingClientRect(), r = pi.getBoundingClientRect();
                       return {pin: pi.innerText.split('\\n')[0], h: Math.round(r.height), edges: r.left === c.left && r.right === c.right,
                               bg: getComputedStyle(pi).backgroundColor === getComputedStyle(document.querySelector('.blk-panel')).backgroundColor}; })()"""),
            ("go", browse_url(browse, day="all")), ("until", PANE), ("until", layout),
            ("until", "({day: window.__day, pin: window.__pin, all: " + layout + "})"),
        ]))
        day, pin, everything = got["day"], got["pin"], got["all"]
        assert day["cards"] == 1 and day["names"] == ["23:00", "14:00", "10:00", "09:00"]
        assert all(h == [34, True] for h in day["heads"]) and day["gaps"] == [] and day["ends"] == [0, 0]
        assert day["lastBeforeHead"] == [True, True, True]          # no hairline under a group's last row
        assert day["insets"] == [14]                                  # every heading, the first too, on the rows' inset
        assert pin == {"pin": "14:00", "h": 34, "edges": True, "bg": True}
        assert everything["cards"] == 1 and everything["gaps"] == [] and all(h == [34, True] for h in everything["heads"])
        assert len(everything["names"]) > 1

    def test_the_sort_menu_says_by_start_time_while_grouped_by_hour(self, browse, chrome):
        menu = "[...document.querySelectorAll('.sort-opt')].filter(o => !o.hidden).map(o => [o.querySelector('.sort-name').textContent, o.querySelector('.sort-hint').textContent])"
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse, day=browse["today"], sort="started")), ("until", PANE),
            ("until", f"document.querySelector('.vspace .sec-name') ? {{day: {menu}, key: document.querySelector('.sort-key').getAttribute('aria-label')}} : null"),
            ("run", f"window.__day = {{day: {menu}, key: document.querySelector('.sort-key').getAttribute('aria-label')}}"),
            ("go", browse_url(browse, day="all")), ("until", PANE),
            ("until", f"document.querySelector('.vspace .sec-name') ? {{grouped: window.__day, all: {menu}}} : null"),
        ]))
        # Start time is the same as Newest first there, so it is left out and a link with it shows Newest first.
        assert got["grouped"]["day"] == [["Newest first", "by start time"], ["Oldest first", "by start time"]]
        assert got["grouped"]["key"] == "Sort: Newest first, by start time"
        assert got["all"] == [["Newest first", "run ID"], ["Oldest first", "run ID"], ["Start time", "newest first"]]

    def test_go_to_date_fits_inside_the_left_pane(self, browse, chrome):
        got = asyncio.run(_flow(chrome, [
            ("go", browse_url(browse)), ("until", PANE),
            ("run", "document.querySelector('.goto').click()"),
            ("until", """(() => { const p = document.querySelector('.goto-pop'); if (!p) return null;
              const R = e => e.getBoundingClientRect(), pop = R(p), pane = R(document.querySelector('.pane.left')), card = R(document.querySelector('.root-card'));
              const cells = [...p.querySelectorAll('.gp-day')].map(c => R(c));
              return {inside: pop.left > pane.left && pop.right < pane.right, card: [pop.left === card.left, pop.right === card.right],
                      cells: cells.every(c => c.right <= pop.right && c.left >= pop.left), w: Math.round(pop.width)}; })()"""),
        ]))
        assert got["inside"] and got["card"] == [True, True] and got["cells"]
