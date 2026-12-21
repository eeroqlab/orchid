"""Events on plots for monitor runs (brief plot-1d/events, E1–E7).

The server part goes through the Flask test client: events served with the run (on the plots' time axis, kinds,
units and where they came from), Copy Python, the Browse inspector's row. The page part runs the Plot page's own
JavaScript in headless Chrome (as test_databrowser_page does): the pure helpers of ``plot/events.js`` (parameter
colours, the State view's snapshot and cells, segments, the nearest point, events.csv) and the page itself on
bluefors 0002 (262 events), a run with a text parameter, a 1D monitor written by the runner, and runs without
events."""

import asyncio
import json
import shutil
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
import numpy as np
import yaml

from orchid.databrowser import create_app
from orchid.databrowser.store import Store

REPO = Path(__file__).parents[1]
from databrowser_data import DATA, write_monitor  # noqa: E402  (the demo runs, written for this session)
EV = "2026-12-04/bluefors/0002"                       # monitor: current, phase, spectrum; 262 events (Vgt, RF, Vsd, B)
TEXT = "2026-12-04/bluefors/0004"                     # a copy of EV with a text parameter, Config
PLAIN = "2026-12-03/bluefors/0001"                    # a monitor without events.yaml
SWEEP = "2026-12-03/iceox/0001"                       # 1D sweep: current and phase against Vgt
ONE_D = "2026-12-04/bluefors/0009"                    # a monitor of one scalar with events, as the runner writes it
REOPEN = "2026-12-04/bluefors/0005"                   # a copy of EV for the reopen test (its workspace.json is written)
COPY = ("2026-12-04/bluefors/0001", EV, "2026-12-04/iceox/0003", PLAIN, SWEEP)
# The real run's saved view: current and phase against time, stacked, and the spectrum map below.
WS = {"version": 3, "layout": "stack2", "hover": True, "outline": True, "raw": True, "meas": True, "sel": 0, "plots": [
    {"type": "line", "y": "current", "x": "time", "cut": False, "at": {}, "index": False, "draw": "auto", "color": None, "steps": [], "find": "auto"},
    {"type": "line", "y": "phase", "x": "time", "cut": False, "at": {}, "index": False, "draw": "auto", "color": None, "steps": [], "find": "auto"},
    {"type": "heat", "z": "spectrum", "x": "time", "y": "freq", "at": {}, "cmap": "auto", "rev": False, "range": "auto", "crange": None, "pins": [], "steps": []}]}



def chips_at(t_near: float) -> list[str]:
    """The value chips for the Vgt event nearest ``t_near`` s: current and phase at the sample nearest it."""
    from orchid.databrowser.runs import open_run
    run = open_run(DATA / EV)
    events = yaml.safe_load((DATA / EV / "events.yaml").read_text())
    t = run.time - run.time[0]
    at = min((e["time"] - run.time[0] for e in events if e["param"] == "Vgt"), key=lambda x: abs(x - t_near))
    k = int(np.argmin(np.abs(t - at)))
    return [f"{float(run.values(name)[k]):.4g} {unit}".replace("-", "−") for name, unit in (("current", "nA"), ("phase", "deg"))]


def text_run(root):
    """bluefors 0002 with a `Config` parameter (G1, G2, …) set every 5.6 s: the sample run has no strings."""
    shutil.copytree(root / EV, root / TEXT)
    ev = yaml.safe_load((root / TEXT / "events.yaml").read_text())
    t0 = ev[0]["time"] - ev[0]["elapsed"]
    for k, c in enumerate(["G1", "G2", "G1", "gate-sweep-long-name", "G2", "G3", "G1"]):
        ev.append({"elapsed": round(0.05 + 5.6 * k, 3), "param": "Config", "time": t0 + 0.05 + 5.6 * k, "value": c})
    ev.sort(key=lambda e: e["time"])
    (root / TEXT / "events.yaml").write_text(yaml.safe_dump(ev, sort_keys=True))


def runner_monitor(root):
    """A monitor of one scalar whose hook sets Vgt (V) every 6 samples and toggles RF every 9: events.yaml as the
    runner writes it (time, elapsed, param, value; no unit). tests/test_runner_to_viewer.py runs the real runner."""
    n = np.arange(50)
    vgt = 0.1 * (n // 6)
    events = sorted([(0.005 * i, "Vgt", round(0.1 * (i // 6), 10)) for i in n if i and i % 6 == 0]
                    + [(0.005 * i, "RF", bool((i // 9) % 2)) for i in n if i and i % 9 == 0])
    write_monitor(root / ONE_D, 0.005 * n, {"current": {"unit": "nA", "values": vgt + 0.001 * (n + 1)}}, events=events)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    root = tmp_path_factory.mktemp("events") / "data"
    for run in COPY:
        shutil.copytree(DATA / run, root / run, ignore=shutil.ignore_patterns(".orchid"))
    text_run(root)
    shutil.copytree(root / EV, root / REOPEN)
    runner_monitor(root)
    for run in (EV, TEXT, REOPEN):
        (root / run / ".orchid").mkdir(exist_ok=True)
        (root / run / ".orchid" / "workspace.json").write_text(json.dumps(WS))
    return root


@pytest.fixture(scope="module")
def client(root, tmp_path_factory):
    return create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1).test_client()


def run_json(client, path):
    r = client.get(f"/api/plot/run?root=0&path={path}")
    assert r.status_code == 200, r.data
    return r.get_json()


# ── server ───────────────────────────────────────────────────────────

class TestServed:
    def test_the_events_come_with_the_run_on_the_plots_time_axis(self, client, root):
        d = run_json(client, EV)
        ev = d["events"]
        assert ev["count"] == len(ev["list"]) == 262
        assert [(p["name"], p["kind"], p["count"]) for p in ev["params"]] == [("Vgt", "number", 98), ("RF", "bool", 66), ("Vsd", "number", 65), ("B", "number", 33)]
        raw = yaml.safe_load((root / EV / "events.yaml").read_text())
        from orchid.databrowser.runs import open_run
        t0 = float(open_run(root / EV).time[0])
        assert [e["t"] for e in ev["list"][:3]] == [round(r["time"] - t0, 6) for r in raw[:3]]     # time - first sample
        five = [e for e in ev["list"] if e["param"] == "Vgt" and 4.9 < e["t"] < 5.1]
        assert len(five) == 1 and f"{five[0]['t']:.2f}" == "5.01" and five[0]["value"] == 0.25
        b = ev["params"][3]
        assert (b["min"], b["max"]) == (0.3, 0.3) and 39.9 < ev["end"] < 40.1

    def test_units_come_from_the_run_or_the_newest_run_that_sweeps_the_controller(self, client):
        # E6: events.yaml has no units and this monitor records no controllers: Vgt and Vsd from the bluefors
        # sweep of the same day, B from iceox; RF is on/off, so no unit.
        ps = {p["name"]: (p["unit"], p["unit_from"]) for p in run_json(client, EV)["events"]["params"]}
        assert ps == {"Vgt": ("V", "2026-12-04/bluefors/0001"), "Vsd": ("mV", "2026-12-04/bluefors/0001"),
                      "B": ("T", "2026-12-04/iceox/0003"), "RF": (None, None)}

    def test_a_unit_on_an_event_wins(self, root, tmp_path):
        from orchid.databrowser import events
        from orchid.databrowser.runs import open_run
        run_dir = tmp_path / "r"
        shutil.copytree(root / ONE_D, run_dir)
        ev = yaml.safe_load((run_dir / "events.yaml").read_text())
        for e in ev:
            if e["param"] == "Vgt":
                e["unit"] = "mV"
        (run_dir / "events.yaml").write_text(yaml.safe_dump(ev))
        d = events.describe(str(run_dir), open_run(run_dir), [], None)
        assert {p["name"]: (p["unit"], p["unit_from"]) for p in d["params"]}["Vgt"] == ("mV", "event")

    def test_a_text_parameter_is_text(self, client):
        ps = run_json(client, TEXT)["events"]["params"]
        assert ps[0]["name"] == "Config" and ps[0]["kind"] == "text" and ps[0]["unit"] is None and ps[0]["count"] == 7

    def test_runs_without_events_have_none(self, client):
        assert run_json(client, PLAIN)["events"] is None
        assert run_json(client, SWEEP)["events"] is None

    def test_copy_python_reads_the_events_and_runs(self, client, root):
        body = {"root": 0, "path": EV, "plots": [{"type": "line", "y": "current", "x": "time", "cut": False, "at": {}, "steps": []}]}
        text = client.post("/api/plot/python", json=body).get_json()["text"]
        assert "import yaml" in text and "orchid.utils" not in text
        assert "events = yaml.safe_load(open(" in text and "# list of dicts: time, elapsed, param, value" in text
        scope = {}
        exec(compile(text, "copy-python", "exec"), scope)
        assert len(scope["events"]) == 262 and scope["events"][0]["param"] == "Vgt"
        one_d = client.post("/api/plot/python", json={"root": 0, "path": ONE_D, "plots": [{"y": "current", "x": "time", "steps": []}]}).get_json()["text"]
        assert "events = yaml.safe_load(" in one_d
        sweep = client.post("/api/plot/python", json={"root": 0, "path": SWEEP, "plots": [{"y": "current", "x": "Vgt", "steps": []}]}).get_json()["text"]
        assert "events =" not in sweep and "import yaml" not in sweep

    def test_the_browse_inspector_gets_the_count_and_parameters(self, client):
        d = client.get(f"/api/run?root=0&path={EV}").get_json()
        assert d["event_count"] == 262 and d["event_params"] == ["Vgt", "RF", "Vsd", "B"]

    def test_events_as_the_runner_writes_them(self, client):
        ev = run_json(client, ONE_D)["events"]
        assert [p["name"] for p in ev["params"]] == ["Vgt", "RF"]
        assert (ev["params"][0]["unit"], ev["params"][0]["unit_from"]) == ("V", "2026-12-04/bluefors/0001")    # not in the run (E6)
        assert ev["params"][1]["kind"] == "bool" and all(e["t"] >= 0 for e in ev["list"])


# ── page ─────────────────────────────────────────────────────────────

from test_databrowser_page import CHROME, _flow, chrome  # noqa: E402,F401  (the headless Chrome fixture)

page = pytest.mark.skipif(CHROME is None, reason="no Chrome to run the page in")


@pytest.fixture(scope="module")
def server(root, tmp_path_factory):
    pytest.importorskip("websockets")
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, create_app([root], store=Store(tmp_path_factory.mktemp("home2")), workers=1), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    rid = json.load(urllib.request.urlopen(f"{base}/api/roots"))[0]["id"]
    yield {"base": base, "rid": rid, "root": root}
    srv.shutdown()


# Each test opens a run with this state in the URL (it wins over workspace.json, which other tests change): current
# and phase against time, stacked, so the lanes hang from phase, in the grid. WITH_MAP adds the spectrum map below.
START = {"plots": WS["plots"][:2], "layout": "stack2", "sel": 0, "raw": True, "hover": True, "outline": True, "panel": "events",
         "ev": {"sel": None, "view": "list", "off": [], "lanes": True}}


WITH_MAP = {**START, "plots": WS["plots"]}
SKY = "rgb(86, 180, 233)"


def url(server, run=EV, state=START):
    u = f"{server['base']}/plot?root={server['rid']}&run={run}"
    return u + ("#s=" + urllib.parse.quote(json.dumps(state)) if state is not None else "")


def helpers(server, chrome, body):
    """Run ``body`` (JS using ``E``, the plot/events.js module) on a blank page; returns its JSON value."""
    run = f"import('/assets/js/plot/events.js').then(E => {{ window.__t = JSON.stringify((() => {{ {body} }})()); }})"
    return asyncio.run(_flow(chrome, [("go", f"{server['base']}/assets/plot.html?x"), ("run", run),
                                      ("until", "window.__t ? JSON.parse(window.__t) : null")]))


def flow(chrome, steps):
    return asyncio.run(_flow(chrome, steps, timeout=25.0))


# The page once its plots, strips and lanes are drawn.
DRAWN = """(() => { const a = window.plotApp; if (!a?.ev || !document.querySelector('.ev-strip') || !document.querySelector('.ev-lane')) return null;
  return true; })()"""

LIST = [{"t": 0.1, "param": "Vgt", "value": 0.25}, {"t": 0.2, "param": "RF", "value": True}, {"t": 0.3, "param": "Vgt", "value": 0.5},
        {"t": 0.4, "param": "RF", "value": False}, {"t": 0.5, "param": "B", "value": 0.3}, {"t": 0.6, "param": "B", "value": 0.3}]


@page
class TestHelpers:
    def test_parameter_colours_skip_the_plotted_line_colours(self, server, chrome):
        got = helpers(server, chrome, """
          const slots = ['#0072B2', '#E69F00', '#CC79A7'], names = ['Vgt', 'RF', 'Vsd', 'B'];
          return {brief: E.paramColours(names, ['#0072B2', '#E69F00'], slots),
                  pink: E.paramColours(names, ['#CC79A7'], slots),
                  none: E.paramColours(names, [], ['#0072B2']),
                  eight: Object.values(E.paramColours(['a','b','c','d','e','f','g','h'], ['#0072B2', '#E69F00'], slots)),
                  every: E.paramColours(['a', 'b'], E.OKABE, slots)}; """)
        sky, green, verm, blue, amber, pink = "#56B4E9", "#009E73", "#D55E00", "#0072B2", "#E69F00", "#CC79A7"
        assert got["brief"] == {"Vgt": sky, "RF": green, "Vsd": verm, "B": pink}           # the brief's example
        assert got["pink"] == {"Vgt": sky, "RF": green, "Vsd": verm, "B": blue}            # a cut in the readout's pink
        assert got["none"] == {"Vgt": amber, "RF": pink, "Vsd": sky, "B": green}           # one readout: its blue last
        ink, grey = "#181817", "#8E8E88"
        assert got["eight"] == [sky, green, verm, pink, ink, grey, grey, grey]           # then ink, then grey: no repeats
        assert got["every"] == {"a": ink, "b": grey}                                    # every colour on a line

    def test_saved_colours_stay_and_a_new_parameter_takes_a_free_one(self, server, chrome):
        got = helpers(server, chrome, """
          const slots = ['#0072B2', '#E69F00', '#CC79A7'], plotted = ['#0072B2', '#E69F00'];
          return {kept: E.paramColours(['Vgt', 'RF', 'Vsd', 'B'], plotted, slots, {Vgt: '#d55e00', B: '#56B4E9'}),
                  added: E.paramColours(['Config', 'Vgt', 'RF'], plotted, slots, {Vgt: '#56B4E9', RF: '#009E73'}),
                  bad: E.paramColours(['Vgt'], plotted, slots, {Vgt: 'red'}),
                  state: E.evStateIn({colors: {Vgt: '#56b4e9', Gone: '#009E73', RF: 'nope'}}, {list: [{}], params: [{name: 'Vgt'}, {name: 'RF'}]})}; """)
        sky, green, verm, pink = "#56B4E9", "#009E73", "#D55E00", "#CC79A7"
        assert got["kept"] == {"Vgt": verm, "RF": green, "Vsd": pink, "B": sky}          # saved ones first, the rest skip them
        assert got["added"] == {"Config": verm, "Vgt": sky, "RF": green}                 # a parameter added later: a free one
        assert got["bad"] == {"Vgt": sky}
        assert got["state"]["colors"] == {"Vgt": sky}                                   # known names, real colours only

    def test_the_state_at_an_event_and_the_state_views_cells(self, server, chrome):
        got = helpers(server, chrome, f"""
          const list = {json.dumps(LIST)}, rows = E.eventRows(list);
          const ps = [{{name: 'Vgt', kind: 'number'}}, {{name: 'RF', kind: 'bool'}}, {{name: 'B', kind: 'number'}}];
          return {{at2: E.stateAt(list, 2), at0: E.stateAt(list, 0), row2: rows[2].values,
                  firsts: rows.map(r => r.first), froms: rows.map(r => r.from ?? null),
                  cells: rows.map(r => E.stateCells(r, ps).map(c => c.show + (c.value === undefined ? '' : ':' + c.value)))}}; """)
        assert got["at0"] == {"Vgt": 0.25} and got["at2"] == got["row2"] == {"Vgt": 0.5, "RF": True}
        assert got["firsts"] == [True, True, False, False, True, False]
        assert got["froms"] == [None, None, 0.25, True, None, 0.3]
        # the changed value boxed, the others faint, a parameter not set yet empty; on/off only on its own row
        assert got["cells"] == [
            ["changed:0.25", "empty", "empty"],
            ["faint:0.25", "switch:true", "empty"],
            ["changed:0.5", "empty", "empty"],
            ["faint:0.5", "switch:false", "empty"],
            ["faint:0.5", "empty", "changed:0.3"],
            ["faint:0.5", "empty", "changed:0.3"]]

    def test_on_off_is_shown_only_where_it_changed(self, server, chrome):
        got = helpers(server, chrome, f"""
          const rows = E.eventRows({json.dumps(LIST)}), ps = [{{name: 'RF', kind: 'bool'}}];
          return rows.map(r => E.stateCells(r, ps)[0].show); """)
        assert got == ["empty", "switch", "empty", "switch", "empty", "empty"]

    def test_text_segments_hold_until_the_next_value_and_join_repeats(self, server, chrome):
        got = helpers(server, chrome, """
          const list = [{t: 1, param: 'Config', value: 'G1'}, {t: 2, param: 'Vgt', value: 1}, {t: 3, param: 'Config', value: 'G2'},
                        {t: 5, param: 'Config', value: 'G2'}, {t: 7, param: 'Config', value: 'G1'}];
          return {text: E.segments(list, 'Config', 10), num: E.segments(list, 'Vgt', 10)}; """)
        assert got["text"] == [{"t0": 1, "t1": 3, "v": "G1"}, {"t0": 3, "t1": 7, "v": "G2"}, {"t0": 7, "t1": 10, "v": "G1"}]
        assert got["num"] == [{"t0": 2, "t1": 10, "v": 1}]

    def test_the_nearest_point_for_the_value_chips(self, server, chrome):
        got = helpers(server, chrome, """
          const X = Float32Array.from([0, 0.5, 1.0, 1.5, 2.0]);
          return [E.nearestK(X, 1.2), E.nearestK(X, 1.3), E.nearestK(X, -4), E.nearestK(X, 9), E.nearestK(Float32Array.from([NaN, 1, 2]), 0),
                  E.nearestK(new Float32Array(0), 1)]; """)
        assert got == [2, 3, 0, 4, 1, None]

    def test_events_csv_and_text(self, server, chrome):
        got = helpers(server, chrome, """
          const list = [{t: 0.1444, param: 'Vgt', value: 0.25}, {t: 0.3, param: 'RF', value: true}, {t: 1, param: 'Config', value: 'a, "b"'}];
          const rows = E.eventRows([{t: 4.2, param: 'Vgt', value: -0.5}, {t: 5.0079, param: 'Vgt', value: 0.25}, {t: 5.2, param: 'RF', value: true}]);
          return {csv: E.eventsCsv(list), tip: E.eventText(rows[1], {kind: 'number', unit: 'V'}), first: E.eventText(rows[0], {kind: 'number', unit: 'V'}),
                  bool: E.eventText(rows[2], {kind: 'bool'})}; """)
        assert got["csv"] == 't_s,param,value\n0.1444,Vgt,0.25\n0.3,RF,true\n1,Config,"a, ""b"""\n'
        assert got["tip"] == "5.01 s · Vgt −0.5 → 0.25 V" and got["first"] == "4.20 s · Vgt −0.5 V"
        assert got["bool"] == "5.20 s · RF on"


@page
class TestPage:
    def test_the_run_opens_with_strips_lanes_and_the_events_section(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("until", """(() => {
          const lanes = [...document.querySelectorAll('.ev-lane')];
          return {strips: [...document.querySelectorAll('.pc')].map(c => !!c.querySelector('.ev-strip')),
                  lanes: lanes.map(l => [l.querySelector('.ev-lane-name').textContent, l.querySelector('.ev-lane-range')?.textContent || '']),
                  bands: lanes[1].querySelectorAll('rect').length,
                  chips: [...document.querySelectorAll('.ev-chip')].map(c => c.textContent),
                  rows: document.querySelectorAll('.ev-row').length, foot: document.querySelector('.ev-count').textContent,
                  colours: Object.fromEntries(plotApp.ev.params.map(p => [p.name, p.color])),
                  heading: document.querySelector('#rt-ev').textContent,
                  host: document.querySelector('.ct-lanes').closest('.pc').querySelector('.pc-title').textContent,
                  tip: lanes.map(l => l.querySelector('.ev-lane-range')?.title || ''),
                  listMin: getComputedStyle(document.querySelector('.ev-list')).minHeight,
                  tabs: [...document.querySelectorAll('.rt-tab')].map(b => b.dataset.sec),
                  order: [...document.querySelectorAll('.rt-sec:not([hidden])')].map(s => s.getAttribute('aria-labelledby'))}; })()""")])
        assert got["strips"] == [True, True]                             # current and phase, both against time
        assert got["lanes"] == [["Vgt", "−0.5 … 0.5 V"], ["RF", "on/off"], ["Vsd", "−2 … 2 mV"], ["B", "constant 0.3 T"]]
        assert got["bands"] == 33                                       # RF on 33 times
        assert got["chips"] == ["Vgt98", "RF66", "Vsd65", "B33"] and got["rows"] == 262 and got["foot"] == "262 of 262 events"
        assert got["colours"] == {"Vgt": "#56B4E9", "RF": "#009E73", "Vsd": "#D55E00", "B": "#CC79A7"}
        assert got["heading"] == "Events" and got["tabs"][-1] == "events" and got["order"] == ["rt-tab-events"]   # the last item
        assert got["host"].startswith("Plot 2") and got["listMin"] == "320px"
        assert got["tip"] == ["unit from 2026-12-04/bluefors/0001", "", "unit from 2026-12-04/bluefors/0001", "unit from 2026-12-04/iceox/0003"]

    def test_an_event_marks_every_plot_and_lane_moves_the_chips_and_steps_with_arrows(self, server, chrome):
        pick = "plotApp.ev.rows.findIndex(r => r.param === 'Vgt' && Math.abs(r.t - 5.01) < 0.02)"
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", f"document.querySelector(`#ev-${{{pick}}}`).click()"),
                            ("until", "document.querySelector('.ev-echip:not([hidden])') ? true : null"),
                            ("run", "window.__a = plotApp.s.ev.sel; document.querySelector('.ev-list').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))"),
                            ("until", "plotApp.s.ev.sel !== window.__a ? {down: plotApp.s.ev.sel - window.__a} : null")])
        assert got == {"down": 1}
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("run", f"plotApp.selectEvent({pick})"),
                            ("until", "document.querySelector('.ev-echip:not([hidden])') ? true : null"),
                            ("run", "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"),
                            ("until", "plotApp.s.ev.sel === null && document.querySelector('.ev-echip').hidden ? {left: location.pathname, "
                                      "marks: document.querySelectorAll('.ev-line').length, chip: true} : null")])
        assert got == {"left": "/plot", "marks": 0, "chip": True}

    def test_the_value_chips_read_the_point_nearest_the_event(self, server, chrome):
        pick = "plotApp.ev.rows.findIndex(r => r.param === 'Vgt' && Math.abs(r.t - 5.01) < 0.02)"
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("run", f"plotApp.selectEvent({pick})"),
                            ("until", """(() => { const m = [...document.querySelectorAll('.ev-echip:not([hidden])')]; if (!m.length || document.querySelectorAll('.chip-v').length < 2) return null;
                              const pc = m[0].closest('.pc'), a = pc.querySelector('.pc-area').getBoundingClientRect(), chip = m[0].getBoundingClientRect();
                              const ticks = [...pc.querySelectorAll('.xtick text')].map(t => t.getBoundingClientRect().top);
                              const lanes = pc.querySelector('.ct-lanes').getBoundingClientRect(), data = pc.querySelector('.pc-frame').getBoundingClientRect();
                              const order = [...pc.querySelector('.pc-area').children].map(e => e.className.split(' ')[0]);
                              return {marks: m.map(e => e.textContent), host: pc.querySelector('.pc-title').textContent,
                                      chips: [...document.querySelectorAll('.chip-v')].map(e => e.textContent),
                                      xchips: [...document.querySelectorAll('.chip-x')].map(e => e.textContent),
                                      lines: [...document.querySelectorAll('.ev-line')].map(e => e.style.background),
                                      laneMarks: document.querySelectorAll('.ev-lane svg rect[width="2"]').length,
                                      stack: [data.bottom < lanes.top, lanes.bottom < Math.min(...ticks), Math.max(...ticks) < chip.top, chip.bottom <= a.bottom + 1],
                                      underChips: order.indexOf('pc-ev') < order.indexOf('pc-layer')}; })()""")])
        assert got["marks"] == ["t 5.01 s · Vgt −0.5 → 0.25 V"] and got["host"].startswith("Plot 2")     # once, under the lowest time axis
        assert got["chips"] == chips_at(5.01)                    # the samples nearest the event, as the page writes them
        assert all(x.startswith("time 5.0") for x in got["xchips"]) and len(got["xchips"]) == 2         # the plots keep their x chip
        assert got["lines"] == [SKY] * 2 and got["laneMarks"] == 4
        assert got["stack"] == [True, True, True, True]           # data, then lanes, then the time axis, then the event chip
        assert got["underChips"] is True                          # the line is painted before (under) the value chips

    def test_lanes_off_the_chip_sits_under_the_time_axis_and_the_rows_share_the_room(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("run", "plotApp.selectEvent(32)"),
                            ("until", "document.querySelector('.ev-echip:not([hidden])') ? true : null"),
                            ("run", "window.__h = [...document.querySelectorAll('.pc')].map(c => c.offsetHeight); plotApp.setEvLanes(false)"),
                            ("until", """(() => { const gd = document.querySelectorAll('.pc')[1].querySelector('.js-plotly-plot'); if (gd._fullLayout.xaxis.ticklabelstandoff) return null;
                              const chip = document.querySelector('.ev-echip'), ticks = [...gd.querySelectorAll('.xtick text')].map(t => t.getBoundingClientRect().bottom);
                              if (!(Math.max(...ticks) < chip.getBoundingClientRect().top)) return null;      // once the plot is laid out again
                              const h = [...document.querySelectorAll('.pc')].map(c => c.offsetHeight);
                              return {lanes: !document.querySelector('.ev-lane'), shown: !chip.hidden, grew: [h[0] - window.__h[0], h[1] - window.__h[1]]}; })()""")])
        room = 4 * 26 + 3 * 4 + 20                                # the lanes and their gaps, now shared by both rows
        assert got == {"lanes": True, "shown": True, "grew": [room / 2, -room / 2]}

    def test_a_time_map_below_the_grid_hosts_the_lanes(self, server, chrome):
        got = flow(chrome, [("go", url(server, EV, WITH_MAP)), ("until", "window.plotApp?.ev && document.querySelectorAll('.pc').length === 3 ? true : null"),
                            ("run", "document.querySelectorAll('.pc')[2].scrollIntoView({block: 'end'})"),
                            ("until", """(() => { const lane = document.querySelector('.ev-lane'); if (!lane) return null;
                              const pc = lane.closest('.pc'); return {host: pc.querySelector('.pc-title').textContent.slice(0, 6), heat: pc.classList.contains('heat'),
                                strips: document.querySelectorAll('.ev-strip').length, height: pc.offsetHeight}; })()""")])
        assert got == {"host": "Plot 3", "heat": True, "strips": 3, "height": 240 + 4 * 26 + 3 * 4 + 20 + 32}

    def test_hiding_a_parameter_hides_its_ticks_lane_rows_and_column(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", "window.__ticks = document.querySelector('.ev-strip svg').children.length; plotApp.setEvView('state')"),
                            ("run", "document.querySelector('[data-act=\"ev-chip\"][data-name=\"Vgt\"]').click()"),
                            ("until", """(() => { if (!plotApp.s.ev.off.includes('Vgt')) return null;
                              return {ticks: [window.__ticks, document.querySelector('.ev-strip svg').children.length],
                                      lanes: [...document.querySelectorAll('.ev-lane-name')].map(e => e.textContent),
                                      cols: [...document.querySelectorAll('.ev-shead .ev-pill')].map(e => e.textContent),
                                      foot: document.querySelector('.ev-count').textContent, pressed: document.querySelector('[data-name="Vgt"]').getAttribute('aria-pressed'),
                                      dot: getComputedStyle(document.querySelector('[data-name="Vgt"] i')).backgroundColor}; })()""")])
        assert got["ticks"] == [262, 164] and got["lanes"] == got["cols"] == ["RF", "Vsd", "B"]
        assert got["foot"] == "164 of 262 events" and got["pressed"] == "false" and got["dot"] == "rgb(180, 180, 175)"

    def test_colours_stay_while_plots_are_edited(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", "window.__c = JSON.stringify(plotApp.ev.params.map(p => p.color)); plotApp.remove(0)"),
                            ("until", "plotApp.s.plots.length === 1 ? true : null"),
                            ("run", "plotApp.addPlot(); plotApp.formChange('color', '#56B4E9'); plotApp.doneForm()"),
                            ("until", """plotApp.s.plots.length === 2 ? {same: JSON.stringify(plotApp.ev.params.map(p => p.color)) === window.__c,
                                lane: document.querySelector('.ev-lane-name').style.color} : null""")])
        assert got == {"same": True, "lane": SKY}

    def test_reopening_restores_the_event_view_chips_and_lanes(self, server, chrome):
        state = "plotApp.selectEvent(32); plotApp.setEvView('state'); plotApp.toggleEvParam('B'); plotApp.setEvLanes(false)"
        flow(chrome, [("go", url(server, REOPEN)), ("until", DRAWN), ("run", state),
                      ("until", "fetch('/api/plot/run?root=' + new URLSearchParams(location.search).get('root') + '&path=" + REOPEN + "')"
                                ".then(r => r.json()).then(j => window.__ws = j.workspace?.events), window.__ws?.sel === 32 ? window.__ws : null")])
        got = flow(chrome, [("go", url(server, REOPEN, None)), ("until", "window.plotApp?.ev && document.querySelector('.ev-list') ? true : null"),
                            ("until", """(() => ({ev: plotApp.s.ev, lanes: !document.querySelector('.ev-lane'),
                              view: document.querySelector('.ev-track .on').textContent, sel: document.querySelector('.ev-srow.sel')?.id,
                              marks: document.querySelectorAll('.ev-line').length}))()""")])
        colours = {"Vgt": "#56B4E9", "RF": "#009E73", "Vsd": "#D55E00", "B": "#CC79A7"}
        saved = {"sel": 32, "view": "state", "off": ["B"], "lanes": False, "colors": colours}
        assert got["ev"] == saved
        assert got["lanes"] is True and got["view"] == "State" and got["sel"] == "ev-32" and got["marks"] >= 2
        ws = json.loads((server["root"] / REOPEN / ".orchid" / "workspace.json").read_text())
        assert ws["events"] == saved                              # follow-up 2: each parameter's colour, kept

    def test_saved_colours_win_over_the_plotted_lines(self, server, chrome):
        state = {**START, "ev": {**START["ev"], "colors": {"Vgt": "#009E73", "RF": "#56B4E9"}}}
        got = flow(chrome, [("go", url(server, EV, state)), ("until", DRAWN),
                            ("until", "Object.fromEntries(plotApp.ev.params.map(p => [p.name, p.color]))")])
        assert got == {"Vgt": "#009E73", "RF": "#56B4E9", "Vsd": "#D55E00", "B": "#CC79A7"}

    def test_a_run_with_events_opens_on_processing_without_a_measurements_fold(self, server, chrome):
        # right-panel-sections R2/R3 replaced the follow-up's "Measurements starts folded on runs with events".
        got = flow(chrome, [("go", url(server, ONE_D, None)), ("until", DRAWN),
                            ("until", "({panel: plotApp.s.panel, fold: document.querySelectorAll('[data-act=\"meas-toggle\"]').length, meas: 'meas' in plotApp.s})")])
        assert got == {"panel": "proc", "fold": 0, "meas": False}

    def test_a_text_parameter_shows_labelled_segments(self, server, chrome):
        got = flow(chrome, [("go", url(server, TEXT)), ("until", DRAWN), ("until", """(() => {
          const lane = [...document.querySelectorAll('.ev-lane')].find(l => l.querySelector('.ev-lane-name').textContent === 'Config');
          return lane ? {segs: [...lane.querySelectorAll('.ev-seg')].map(s => s.textContent), tints: [...lane.querySelectorAll('rect')].map(r => r.getAttribute('fill').slice(-2)),
                         cut: getComputedStyle(lane.querySelector('.ev-seg')).textOverflow, range: lane.querySelector('.ev-lane-range')} : null; })()""")])
        assert got["segs"] == ["G1", "G2", "G1", "gate-sweep-long-name", "G2", "G3", "G1"]
        assert got["tints"] == ["1f", "3d"] * 3 + ["1f"] and got["cut"] == "ellipsis" and got["range"] is None

    def test_runs_without_events_show_none_of_it(self, server, chrome):
        for run in (PLAIN, SWEEP):
            got = flow(chrome, [("go", url(server, run)), ("until", "window.plotApp?.data && document.querySelector('.pc .js-plotly-plot') ? true : null"),
                                ("until", """({ev: plotApp.ev, sec: document.querySelector('.rt-ev-sec').hidden, strips: document.querySelectorAll('.ev-strip').length,
                                    lanes: document.querySelectorAll('.ev-lane, .ev-echip:not([hidden])').length})""")])
            assert got["ev"] is None and got["sec"] is True and got["strips"] == 0 and got["lanes"] == 0, run

    def test_a_1d_monitor_moves_its_cursor_to_the_event(self, server, chrome):
        got = flow(chrome, [("go", url(server, ONE_D)), ("until", DRAWN), ("run", "plotApp.selectEvent(2)"),
                            ("until", """(() => { const k = plotApp.s.cur, c = [...document.querySelectorAll('.ev-echip:not([hidden])')]; if (!c.length) return null;
                              const X = [...plotApp.data.byId.values()][0], x = plotApp.data.arrays[X.x];
                              return {oneD: plotApp.run.one_d && !plotApp.run.two_d, near: Math.abs(x[k] - plotApp.ev.rows[2].t) <= 0.02, mark: c[0].textContent.startsWith('t ')}; })()""")])
        assert got == {"oneD": True, "near": True, "mark": True}

    def test_csv_export_adds_events_csv(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", "window.__dl = []; HTMLAnchorElement.prototype.click = function () { window.__dl.push(this.download); }; "
                                    "document.querySelector('[data-act=\"export\"]').click()"),
                            ("run", "[...document.querySelectorAll('[role=\"option\"], .menu-item, button')].find(b => b.textContent.trim() === 'CSV')?.click()"),
                            ("until", "window.__dl.length >= 2 ? window.__dl : null")])
        assert got == ["0002-plots.csv", "0002-events.csv"]

    def test_keyboard_reaches_chips_checkbox_switch_and_list(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("until", """(() => {
          const sec = document.querySelector('.rt-ev'), items = [...sec.querySelectorAll('button, [tabindex]')].filter(e => e.tabIndex >= 0);
          return {kinds: items.map(e => e.dataset.act || (e.classList.contains('ev-list') ? 'list' : e.tagName)),
                  list: [document.querySelector('.ev-list').getAttribute('role'), document.querySelector('.ev-row').getAttribute('role'), document.querySelector('.ev-row').getAttribute('aria-selected')]}; })()""")])
        assert got["kinds"] == ["ev-chip"] * 4 + ["ev-lanes", "ev-view", "list"]
        assert got["list"] == ["listbox", "option", "false"]

    def test_the_browse_inspector_row(self, server, chrome):
        got = flow(chrome, [("go", f"{server['base']}/#root={server['rid']}&day=2026-12-04&sel={urllib.parse.quote(EV)}"),
                            ("until", "document.querySelector('.kv-events')?.innerText || null")])
        assert got.replace("\n", " ").replace("\t", " ") == "events 262 · Vgt, RF, Vsd, B"
        grid = flow(chrome, [("go", f"{server['base']}/#root={server['rid']}&day=2026-12-04&sel={urllib.parse.quote(EV)}"),
                             ("until", "document.querySelector('.kv-events') ? document.querySelector('.insp').innerText : null")])
        assert "with events" not in grid                         # follow-up 6: only the events row says it
