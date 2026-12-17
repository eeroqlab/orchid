"""The Plot page's right panel shows one section at a time (brief plot-2d/right-panel-sections, R1–R3).

Runs the page in headless Chrome (as test_databrowser_page does) on copies of the sample runs: a 1D sweep, the 2D
cube and the events monitor. Covers which sections each run gets, the menu's roles and keyboard, the open section
remembered per run (URL and workspace.json) with the fall back to Processing, and the two automatic switches: the
page's first pin opens Pinned cuts, a click on an event strip's tick opens Events."""

import asyncio
import json
import shutil
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from orchid.databrowser import create_app
from orchid.databrowser.store import Store

from test_databrowser_page import CHROME, _flow, chrome  # noqa: F401  (the headless Chrome fixture)

REPO = Path(__file__).parents[1]
DATA = REPO / "docs" / "design" / "data"
SWEEP = "2026-12-03/iceox/0001"                       # 1D sweep: current and phase against Vgt
CUBE = "2026-12-04/iceox/0001"                        # 2D cube B × Vsd × Vgt: a map and its two cuts
EV = "2026-12-04/bluefors/0002"                       # monitor with 262 events; current, phase and the spectrum map
SAVED = "2026-12-03/iceox/0002"                       # a copy of SWEEP whose workspace.json the tests write
CUBE_EDIT = "2026-12-04/iceox/0002"                   # a copy of CUBE whose map a test removes (and saves)

pytestmark = [pytest.mark.skipif(not DATA.is_dir(), reason="docs/design/data (sample runs) is not in this checkout"),
              pytest.mark.skipif(CHROME is None, reason="no Chrome to run the page in")]

LINE = {"type": "line", "cut": False, "at": {}, "index": False, "draw": "auto", "color": None, "steps": [], "find": "auto"}
TIME = [{**LINE, "y": "current", "x": "time"}, {**LINE, "y": "phase", "x": "time"}]
MAP = {"type": "heat", "z": "spectrum", "x": "time", "y": "freq", "at": {}, "cmap": "auto", "rev": False, "range": "auto",
       "crange": None, "pins": [], "steps": []}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    pytest.importorskip("websockets")
    from werkzeug.serving import make_server
    root = tmp_path_factory.mktemp("right") / "data"
    for run in (SWEEP, CUBE, EV):
        shutil.copytree(DATA / run, root / run, ignore=shutil.ignore_patterns(".orchid"))
    shutil.copytree(root / SWEEP, root / SAVED)
    shutil.copytree(root / CUBE, root / CUBE_EDIT)
    srv = make_server("127.0.0.1", 0, create_app([root], store=Store(tmp_path_factory.mktemp("home")), workers=1), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    rid = json.load(urllib.request.urlopen(f"{base}/api/roots"))[0]["id"]
    yield {"base": base, "rid": rid, "root": root}
    srv.shutdown()


def url(server, run, state=None):
    u = f"{server['base']}/plot?root={server['rid']}&run={run}"
    return u + ("#s=" + urllib.parse.quote(json.dumps(state)) if state is not None else "")


def flow(chrome, steps):
    return asyncio.run(_flow(chrome, steps, timeout=25.0))


READY = "window.plotApp?.s && document.querySelector('.rt-tab') && document.querySelector('.pc .js-plotly-plot') ? true : null"
# The menu and the section shown under it.
MENU = """(() => ({tabs: [...document.querySelectorAll('.rt-tab')].map(b => b.dataset.sec),
  open: [...document.querySelectorAll('.rt-tab.on')].map(b => b.dataset.sec),
  shown: [...document.querySelectorAll('.rt-sec')].filter(s => !s.hidden).map(s => s.dataset.sec),
  panel: plotApp.s.panel}))()"""


def menu(server, chrome, run, state=None, then=()):
    return flow(chrome, [("go", url(server, run, state)), ("until", READY), *then, ("until", MENU)])


def test_a_1d_sweep_shows_processing_and_measurements_with_processing_open(server, chrome):
    got = flow(chrome, [("go", url(server, SWEEP)), ("until", READY), ("until", """(() => {
      const on = document.querySelector('.rt-tab.on'), name = on.querySelector('.rt-tab-name'), off = document.querySelector('.rt-tab:not(.on)');
      const sec = document.querySelector('.rt-sec:not([hidden])'), head = sec.querySelector('.rt-head');
      if (getComputedStyle(name).opacity !== '1') return null;                      // once the name has grown in
      return {tabs: [...document.querySelectorAll('.rt-tab')].map(b => [b.getAttribute('aria-label'), b.getAttribute('title'), b.getAttribute('aria-selected'), b.tabIndex]),
              list: [document.querySelector('.rt-tabs').getAttribute('role'), document.querySelector('.rt-tabs').getAttribute('aria-label')],
              panel: [sec.getAttribute('role'), sec.getAttribute('aria-labelledby'), on.id, on.getAttribute('aria-controls'), sec.id],
              icon: [getComputedStyle(on).color, getComputedStyle(off).color], name: [name.textContent, getComputedStyle(name).color, getComputedStyle(name).fontSize],
              hiddenName: getComputedStyle(off.querySelector('.rt-tab-name')).maxWidth,
              head: [head === sec.querySelector('.rt-proc').firstElementChild, head.querySelector('h2').textContent, head.querySelector('h2').getBoundingClientRect().width,
                     [...head.children].filter(e => !e.classList.contains('sr-only')).map(e => e.textContent).join(' ').trim(), getComputedStyle(head.querySelector('.plot-sub')).fontSize, getComputedStyle(head.querySelector('.plot-sub')).textAlign],
              fold: document.querySelectorAll('[data-act="meas-toggle"], .meas-toggle').length,
              track: getComputedStyle(document.querySelector('.rt-tabs')).backgroundColor}; })()""")])
    assert got["tabs"] == [["Processing", "Processing", "true", 0], ["Measurements", "Measurements", "false", -1]]
    assert got["list"] == ["tablist", "Right panel sections"]
    assert got["panel"] == ["tabpanel", "rt-tab-proc", "rt-tab-proc", "rt-panel-proc", "rt-panel-proc"]
    assert got["icon"] == ["rgb(244, 81, 30)", "rgb(58, 58, 55)"]                      # the open one orange, the others ink
    assert got["name"] == ["Processing", "rgb(24, 24, 23)", "14px"] and got["hiddenName"] == "0px"
    # Follow-up: no visible section name (the tab shows it), one row with the selected plot; the name stays for screen readers.
    assert got["head"] == [True, "Processing", 1, "Plot 1 · current vs Vgt", "12px", "start"]
    assert got["fold"] == 0 and got["track"] == "rgb(239, 239, 236)"


def test_which_sections_each_run_gets(server, chrome):
    cube = menu(server, chrome, CUBE)
    monitor = menu(server, chrome, EV, {"plots": TIME, "layout": "stack2", "sel": 0})
    with_map = menu(server, chrome, EV, {"plots": [*TIME, MAP], "layout": "stack2", "sel": 0})
    assert cube["tabs"] == ["proc", "meas", "pins"]                                   # a map: Pinned cuts; no events
    assert monitor["tabs"] == ["proc", "meas", "events"]                              # events, no map
    assert with_map["tabs"] == ["proc", "meas", "pins", "events"]                     # the spectrum map can be pinned too
    for got in (cube, monitor, with_map):
        assert got["open"] == got["shown"] == ["proc"] and got["panel"] == "proc"


def test_switching_shows_one_section_and_keeps_the_selection(server, chrome):
    state = {"plots": TIME, "layout": "stack2", "sel": 1, "ev": {"sel": 32, "view": "list", "off": [], "lanes": True}}
    got = flow(chrome, [("go", url(server, EV, state)), ("until", READY),
                        ("run", "document.querySelector('.rt-tab[data-sec=\"meas\"]').click()"),
                        ("until", """plotApp.s.panel === 'meas' ? {shown: [...document.querySelectorAll('.rt-sec')].filter(s => !s.hidden).map(s => s.dataset.sec),
                          table: !!document.querySelector('#rt-panel-meas .meas, #rt-panel-meas .note'), sel: plotApp.s.sel, ev: plotApp.s.ev.sel,
                          hash: JSON.parse(decodeURIComponent(location.hash.slice(3))).panel} : null"""),
                        ("run", "document.querySelector('.rt-tab[data-sec=\"events\"]').click()"),
                        ("until", """plotApp.s.panel === 'events' ? {ev: plotApp.s.ev.sel, sel: plotApp.s.sel,
                          fill: Math.round(document.querySelector('.pane.right .pane-body').getBoundingClientRect().bottom - document.querySelector('.ev-list').getBoundingClientRect().bottom),
                          head: [...document.querySelector('#rt-panel-events .rt-head').children].filter(e => !e.classList.contains('sr-only')).map(e => e.textContent).join(' ').trim(), foot: document.querySelectorAll('.ev-foot').length} : null""")])
    assert got["ev"] == 32 and got["sel"] == 1
    assert 0 <= got["fill"] <= 24                                                     # the list fills the panel to its bottom
    assert got["head"] == "262 of 262 events" and got["foot"] == 0                    # the count moved up into the first row


def test_keyboard_moves_between_items_and_enter_opens_one(server, chrome):
    key = "k => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true}))"
    got = flow(chrome, [("go", url(server, CUBE)), ("until", READY),
                        ("run", f"window.__k = {key}; document.querySelector('.rt-tab.on').focus(); __k('ArrowRight')"),
                        ("run", "window.__a = [document.activeElement.dataset.sec, plotApp.s.panel]; __k('ArrowLeft'); __k('ArrowLeft')"),
                        ("run", "window.__b = [document.activeElement.dataset.sec, plotApp.s.panel, [...document.querySelectorAll('.rt-tab')].map(b => b.tabIndex)]; __k('End')"),
                        ("run", "window.__c = document.activeElement.dataset.sec; document.activeElement.click()"),
                        ("until", "plotApp.s.panel === 'pins' ? {a: __a, b: __b, c: __c, focus: document.activeElement.dataset.sec, selected: document.activeElement.getAttribute('aria-selected')} : null")])
    assert got["a"] == ["meas", "proc"]                                               # → moves the focus, opens nothing
    assert got["b"] == ["pins", "proc", [-1, -1, 0]]                                  # ← wraps round; one item in the Tab order
    assert got["c"] == "pins" and got["focus"] == "pins" and got["selected"] == "true"


def test_the_open_section_is_remembered_per_run(server, chrome):
    ws = server["root"] / SAVED / ".orchid" / "workspace.json"
    flow(chrome, [("go", url(server, SAVED)), ("until", READY), ("run", "plotApp.openPanel('meas')"),
                  ("until", f"fetch('/api/plot/run?root={server['rid']}&path={SAVED}').then(r => r.json()).then(j => window.__p = j.workspace?.panel), "
                            "window.__p === 'meas' ? true : null")])
    assert json.loads(ws.read_text())["panel"] == "meas"
    assert menu(server, chrome, SAVED)["open"] == ["meas"]                             # reopening restores it
    assert menu(server, chrome, SWEEP)["open"] == ["proc"]                             # another run: its own (the default)


def test_a_saved_section_that_does_not_apply_falls_back_to_processing(server, chrome):
    events_on_a_sweep = menu(server, chrome, SWEEP, {"plots": [{"y": "current", "x": "Vgt"}], "sel": 0, "panel": "events"})
    pins_without_a_map = menu(server, chrome, EV, {"plots": TIME, "layout": "stack2", "sel": 0, "panel": "pins"})
    nonsense = menu(server, chrome, SWEEP, {"plots": [{"y": "current", "x": "Vgt"}], "sel": 0, "panel": "nope"})
    for got in (events_on_a_sweep, pins_without_a_map, nonsense):
        assert got["open"] == got["shown"] == ["proc"] and got["panel"] == "proc"
    # Removing the page's only map while Pinned cuts is open: Processing.
    got = menu(server, chrome, CUBE_EDIT, None, [("run", "plotApp.openPanel('pins')"), ("until", "plotApp.s.panel === 'pins' ? true : null"),
                                             ("run", "plotApp.remove(0)"), ("until", "plotApp.s.plots.every(p => p.type !== 'heat') ? true : null")])
    assert got["tabs"] == ["proc", "meas"] and got["open"] == ["proc"]


def test_the_first_pin_opens_pinned_cuts_and_later_ones_do_not(server, chrome):
    enter = ("document.querySelector('.pc.heat .pc-area').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}))")
    got = flow(chrome, [("go", url(server, CUBE)), ("until", READY),
                        ("until", "[...plotApp.center?.cards?.values() ?? []].some(c => c.kind === 'heat' && c.drawn) || document.querySelector('.pc.heat .main-svg') ? true : null"),
                        ("run", "plotApp.openPanel('meas')"),
                        ("run", enter),
                        ("until", """plotApp.s.plots[0].pins.length === 1 ? {panel: plotApp.s.panel, rows: document.querySelectorAll('#rt-panel-pins .pin-row').length,
                          head: [...document.querySelector('#rt-panel-pins .rt-head').children].filter(e => !e.classList.contains('sr-only')).map(e => e.textContent).join(' ').trim()} : null"""),
                        ("run", "window.__first = {panel: plotApp.s.panel}; plotApp.openPanel('meas'); plotApp.setMapCursor({Vgt: 5, Vsd: 5})"),
                        ("run", enter),
                        ("until", "plotApp.s.plots[0].pins.length === 2 ? {first: __first, panel: plotApp.s.panel} : null")])
    assert got == {"first": {"panel": "pins"}, "panel": "meas"}                       # the second pin leaves Measurements open

    got = flow(chrome, [("go", url(server, CUBE)), ("until", READY), ("run", "plotApp.openPanel('pins')"),
                        ("until", """(() => { const h = document.querySelector('#rt-panel-pins .rt-head'); const k = h.querySelector('.key');
                          return k ? {text: [h.querySelector('.plot-sub').textContent, k.textContent], right: Math.round(h.getBoundingClientRect().right - k.getBoundingClientRect().right)} : null; })()""")])
    assert got["text"][0].startswith("Plot 1 · current") and got["text"][1] == "Clear all" and got["right"] == 0   # the action on the right


def test_a_click_on_an_event_tick_opens_events(server, chrome):
    click = """(() => { const strip = document.querySelector('.ev-strip'), gd = strip.closest('.pc').querySelector('.js-plotly-plot'), r = strip.getBoundingClientRect();
      const x = r.left + gd._fullLayout.xaxis.l2p(plotApp.ev.rows[40].t);
      strip.dispatchEvent(new MouseEvent('click', {bubbles: true, clientX: x, clientY: r.top + r.height / 2})); })()"""
    got = flow(chrome, [("go", url(server, EV, {"plots": TIME, "layout": "stack2", "sel": 1, "panel": "meas"})), ("until", READY),
                        ("until", "document.querySelector('.ev-strip svg') && plotApp.s.panel === 'meas' ? true : null"),
                        ("run", "plotApp.selectEvent(12)"),
                        ("run", "window.__still = plotApp.s.panel"),                     # choosing from the code (or the list, lanes): no switch
                        ("run", click),
                        ("until", """plotApp.s.panel === 'events' ? {still: __still, ev: plotApp.s.ev.sel, sel: plotApp.s.sel,
                          row: !!document.querySelector('.ev-row.sel'), shown: [...document.querySelectorAll('.rt-sec')].filter(s => !s.hidden).map(s => s.dataset.sec)} : null""")])
    assert got == {"still": "meas", "ev": 40, "sel": 1, "row": True, "shown": ["events"]}
