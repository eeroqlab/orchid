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
import yaml

from orchid.databrowser import create_app
from orchid.databrowser.store import Store

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
EV = "2026-12-04/bluefors/0002"                       # monitor: current, phase, spectrum; 262 events (Vgt, RF, Vsd, B)
TEXT = "2026-12-04/bluefors/0004"                     # a copy of EV with a text parameter, Config
PLAIN = "2026-12-03/bluefors/0001"                    # a monitor without events.yaml
SWEEP = "2026-12-03/iceox/0001"                       # 1D sweep: current and phase against Vgt
ONE_D = "2026-12-04/bluefors/0009"                    # a monitor of one scalar with events, written by the runner
REOPEN = "2026-12-04/bluefors/0005"                   # a copy of EV for the reopen test (its workspace.json is written)
COPY = ("2026-12-04/bluefors/0001", EV, "2026-12-04/iceox/0003", PLAIN, SWEEP)
# The real run's saved view: current and phase against time, stacked, and the spectrum map below.
WS = {"version": 3, "layout": "stack2", "hover": True, "outline": True, "raw": True, "meas": True, "sel": 0, "plots": [
    {"type": "line", "y": "current", "x": "time", "cut": False, "at": {}, "index": False, "draw": "auto", "color": None, "steps": [], "find": "auto"},
    {"type": "line", "y": "phase", "x": "time", "cut": False, "at": {}, "index": False, "draw": "auto", "color": None, "steps": [], "find": "auto"},
    {"type": "heat", "z": "spectrum", "x": "time", "y": "freq", "at": {}, "cmap": "auto", "rev": False, "range": "auto", "crange": None, "pins": [], "steps": []}]}

pytestmark = pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout")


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
    """A monitor of one scalar whose hook sets Vgt (V) and RF: events.yaml as the runner writes it."""
    from orchid import Bench, ExperimentRunner, MonitorProcedure
    bench = Bench(data_root=root / "_written")
    state = {"Vgt": 0.0, "RF": False, "n": 0}
    bench.add_controller("Vgt", get_func=lambda: state["Vgt"], set_func=lambda v: state.update(Vgt=v), unit="V")
    bench.add_controller("RF", get_func=lambda: state["RF"], set_func=lambda v: state.update(RF=v))

    def reading():
        state["n"] += 1
        return state["Vgt"] + 0.001 * state["n"]

    bench.add_readout("current", kind="scalar", unit="nA", get_func=reading)

    def step(i, data):
        if i and i % 6 == 0:
            bench["Vgt"] = 0.1 * (i // 6)
        if i and i % 9 == 0:
            bench["RF"] = not state["RF"]

    proc = MonitorProcedure(name="mon", bench=bench, readouts=["current"], interval=0.005, duration=0.25, chunk_size=8, after_point=step)
    ExperimentRunner(use_experiment_id=False).run_monitor(proc, plotter=None, save_plot=False)
    shutil.move(root / "_written" / "mon", root / ONE_D)
    shutil.rmtree(root / "_written")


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
        from orchid.vault import open_run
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
        from orchid.vault import open_run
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
        assert "from orchid.utils import read_events" in text
        assert "events = read_events(" in text and "# list of dicts: time, elapsed, param, value" in text
        scope = {}
        exec(compile(text, "copy-python", "exec"), scope)
        assert len(scope["events"]) == 262 and scope["events"][0]["param"] == "Vgt"
        one_d = client.post("/api/plot/python", json={"root": 0, "path": ONE_D, "plots": [{"y": "current", "x": "time", "steps": []}]}).get_json()["text"]
        assert "read_events(" in one_d
        sweep = client.post("/api/plot/python", json={"root": 0, "path": SWEEP, "plots": [{"y": "current", "x": "Vgt", "steps": []}]}).get_json()["text"]
        assert "read_events" not in sweep

    def test_the_browse_inspector_gets_the_count_and_parameters(self, client):
        d = client.get(f"/api/run?root=0&path={EV}").get_json()
        assert d["event_count"] == 262 and d["event_params"] == ["Vgt", "RF", "Vsd", "B"]

    def test_the_runner_writes_events_the_page_reads(self, client):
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


# Each test opens a run with this state in the URL (it wins over workspace.json, which other tests change).
START = {"plots": WS["plots"], "layout": "stack2", "sel": 0, "raw": True, "hover": True, "outline": True, "meas": True,
         "ev": {"sel": None, "view": "list", "off": [], "lanes": True}}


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
        assert got["eight"] == [sky, green, verm, pink, sky, green, verm, pink]             # repeats, never a line's
        assert got["every"] == {"a": sky, "b": green}                                     # all on lines: the list as is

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
                  rows: document.querySelectorAll('.ev-row').length, foot: document.querySelector('.ev-foot').textContent,
                  colours: Object.fromEntries(plotApp.ev.params.map(p => [p.name, p.color])),
                  heading: document.querySelector('#rt-ev').textContent,
                  order: [...document.querySelectorAll('.rt-sec:not([hidden])')].map(s => s.getAttribute('aria-labelledby'))}; })()""")])
        assert got["strips"] == [True, True, True]                       # current, phase and the map all against time
        assert got["lanes"] == [["Vgt", "−0.5 … 0.5 V"], ["RF", "on/off"], ["Vsd", "−2 … 2 mV"], ["B", "constant 0.3 T"]]
        assert got["bands"] == 33                                       # RF on 33 times
        assert got["chips"] == ["Vgt98", "RF66", "Vsd65", "B33"] and got["rows"] == 262 and got["foot"] == "262 of 262 events"
        assert got["colours"] == {"Vgt": "#56B4E9", "RF": "#009E73", "Vsd": "#D55E00", "B": "#CC79A7"}
        assert got["heading"] == "Events" and got["order"][-1] == "rt-ev"

    def test_an_event_marks_every_plot_and_lane_moves_the_chips_and_steps_with_arrows(self, server, chrome):
        pick = "plotApp.ev.rows.findIndex(r => r.param === 'Vgt' && Math.abs(r.t - 5.01) < 0.02)"
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", f"document.querySelector(`#ev-${{{pick}}}`).click()"),
                            ("until", """(() => { const m = [...document.querySelectorAll('.ev-mark')].map(e => e.textContent); if (m.length < 3) return null;
                              return {marks: m, chips: [...document.querySelectorAll('.chip-v')].map(e => e.textContent),
                                      lines: [...document.querySelectorAll('.ev-line')].map(e => e.style.background),
                                      laneMarks: [...document.querySelectorAll('.ev-lane svg rect[width="2"]')].length,
                                      sel: document.querySelector('.ev-row.sel')?.textContent, focus: document.activeElement?.className}; })()"""),
                            ("run", "window.__a = plotApp.s.ev.sel; document.querySelector('.ev-list').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))"),
                            ("until", "plotApp.s.ev.sel !== window.__a ? {down: plotApp.s.ev.sel - window.__a} : null")])
        assert got == {"down": 1}
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("run", f"plotApp.selectEvent({pick})"),
                            ("until", """(() => { const m = [...document.querySelectorAll('.ev-mark')].map(e => e.textContent); if (m.length < 3) return null;
                              return {marks: m, chips: [...document.querySelectorAll('.chip-v')].map(e => e.textContent),
                                      lines: [...document.querySelectorAll('.ev-line')].map(e => e.style.background),
                                      laneMarks: document.querySelectorAll('.ev-lane svg rect[width="2"]').length}; })()"""),
                            ("run", "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"),
                            ("until", "plotApp.s.ev.sel === null ? {left: location.pathname, marks: document.querySelectorAll('.ev-mark, .ev-line').length} : null")])
        assert got == {"left": "/plot", "marks": 0}

    def test_the_value_chips_read_the_point_nearest_the_event(self, server, chrome):
        pick = "plotApp.ev.rows.findIndex(r => r.param === 'Vgt' && Math.abs(r.t - 5.01) < 0.02)"
        got = flow(chrome, [("go", url(server)), ("until", DRAWN), ("run", f"plotApp.selectEvent({pick})"),
                            ("until", """(() => { const m = [...document.querySelectorAll('.ev-mark')]; if (m.length < 3) return null;
                              return {marks: m.map(e => e.textContent), chips: [...document.querySelectorAll('.chip-v')].map(e => e.textContent),
                                      lines: [...document.querySelectorAll('.ev-line')].map(e => e.style.background),
                                      laneMarks: document.querySelectorAll('.ev-lane svg rect[width="2"]').length}; })()""")])
        assert got["marks"] == ["t 5.01 s · Vgt −0.5 → 0.25 V"] * 3
        assert got["chips"] == ["−0.3767 nA", "−55.87 deg"]
        assert got["lines"] == ["rgb(86, 180, 233)"] * 3 and got["laneMarks"] == 4

    def test_hiding_a_parameter_hides_its_ticks_lane_rows_and_column(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", "window.__ticks = document.querySelector('.ev-strip svg').children.length; plotApp.setEvView('state')"),
                            ("run", "document.querySelector('[data-act=\"ev-chip\"][data-name=\"Vgt\"]').click()"),
                            ("until", """(() => { if (!plotApp.s.ev.off.includes('Vgt')) return null;
                              return {ticks: [window.__ticks, document.querySelector('.ev-strip svg').children.length],
                                      lanes: [...document.querySelectorAll('.ev-lane-name')].map(e => e.textContent),
                                      cols: [...document.querySelectorAll('.ev-shead .ev-pill')].map(e => e.textContent),
                                      foot: document.querySelector('.ev-foot').textContent, pressed: document.querySelector('[data-name="Vgt"]').getAttribute('aria-pressed'),
                                      dot: getComputedStyle(document.querySelector('[data-name="Vgt"] i')).backgroundColor}; })()""")])
        assert got["ticks"] == [262, 164] and got["lanes"] == got["cols"] == ["RF", "Vsd", "B"]
        assert got["foot"] == "164 of 262 events" and got["pressed"] == "false" and got["dot"] == "rgb(180, 180, 175)"

    def test_colours_stay_while_plots_are_edited(self, server, chrome):
        got = flow(chrome, [("go", url(server)), ("until", DRAWN),
                            ("run", "window.__c = JSON.stringify(plotApp.ev.params.map(p => p.color)); plotApp.remove(0)"),
                            ("until", "plotApp.s.plots.length === 2 ? true : null"),
                            ("run", "plotApp.addPlot(); plotApp.formChange('color', '#56B4E9'); plotApp.doneForm()"),
                            ("until", """plotApp.s.plots.length === 3 ? {same: JSON.stringify(plotApp.ev.params.map(p => p.color)) === window.__c,
                                lane: document.querySelector('.ev-lane-name').style.color} : null""")])
        assert got == {"same": True, "lane": "rgb(86, 180, 233)"}

    def test_reopening_restores_the_event_view_chips_and_lanes(self, server, chrome):
        state = "plotApp.selectEvent(32); plotApp.setEvView('state'); plotApp.toggleEvParam('B'); plotApp.setEvLanes(false)"
        flow(chrome, [("go", url(server, REOPEN)), ("until", DRAWN), ("run", state),
                      ("until", "fetch('/api/plot/run?root=' + new URLSearchParams(location.search).get('root') + '&path=" + REOPEN + "')"
                                ".then(r => r.json()).then(j => window.__ws = j.workspace?.events), window.__ws?.sel === 32 ? window.__ws : null")])
        got = flow(chrome, [("go", url(server, REOPEN, None)), ("until", "window.plotApp?.ev && document.querySelector('.ev-list') ? true : null"),
                            ("until", """(() => ({ev: plotApp.s.ev, lanes: document.querySelector('.ct-lanes').hidden,
                              view: document.querySelector('.ev-track .on').textContent, sel: document.querySelector('.ev-srow.sel')?.id,
                              marks: document.querySelectorAll('.ev-line').length}))()""")])
        assert got["ev"] == {"sel": 32, "view": "state", "off": ["B"], "lanes": False}
        assert got["lanes"] is True and got["view"] == "State" and got["sel"] == "ev-32" and got["marks"] >= 2
        ws = json.loads((server["root"] / REOPEN / ".orchid" / "workspace.json").read_text())
        assert ws["events"] == {"sel": 32, "view": "state", "off": ["B"], "lanes": False}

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
                                    lanes: document.querySelector('.ct-lanes').hidden})""")])
            assert got["ev"] is None and got["sec"] is True and got["strips"] == 0 and got["lanes"] is True, run

    def test_a_1d_monitor_moves_its_cursor_to_the_event(self, server, chrome):
        got = flow(chrome, [("go", url(server, ONE_D)), ("until", DRAWN), ("run", "plotApp.selectEvent(2)"),
                            ("until", """(() => { const k = plotApp.s.cur, c = [...document.querySelectorAll('.ev-mark')]; if (!c.length) return null;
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
