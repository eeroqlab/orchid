"""Earlier runs in the viewer: the client keeps the runs the user chose (up to a limit) and lets an unkept run go when
the next one starts, the page lets each tab look at one of them, and a run let go is really gone from memory."""

import gc
import json
import re
import time
import weakref

import numpy as np
import pytest

from orchid.live.client import LiveClient
from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.themes import THEMES
from orchid.live.viewer.app import create_app
from orchid.live.viewer.page.runs import _runs_list, _view_state
from orchid.live.viewer.viewing import _viewed
from orchid.live.viewer.figures import figure_for
from orchid.live.viewer.layout import LayoutStore
from orchid.live.viewer.state import ViewerState
from test_viewer_app import call, figures_request, post, send

S = ReadoutInfo("s", "scalar", unit="A")


def make_run(run_id, name="scan", points=3):
    run = LiveRun(run_id=run_id, kind="sweep", name=name, readouts=[S], started=1.0,
                  axes=[AxisInfo("x", 0, "V", np.arange(float(points)))])
    return run


def start(client, run):
    """What the connection thread does when a run_started arrives."""
    client._handle(run.to_started_message())
    return client.run


def finish(client, status="completed"):
    client.run.finish(status, 2.0)


class TestKeepingRuns:
    def test_an_unkept_run_is_let_go_when_the_next_one_starts(self):
        client = LiveClient("ws://x", keep_runs=5)
        first = start(client, make_run("r1"))
        finish(client)
        assert client.held_runs() == [first]                       # ended: still the current run until the next one
        ref = weakref.ref(first)
        del first
        second = start(client, make_run("r2"))
        gc.collect()
        assert client.held_runs() == [second] and ref() is None and client.find("r1") is None

    def test_without_keep_runs_nothing_earlier_is_held(self):
        client = LiveClient("ws://x")
        start(client, make_run("r1"))
        start(client, make_run("r2"))
        assert [r.run_id for r in client.held_runs()] == ["r2"]
        with pytest.raises(ValueError, match="turned off"):
            client.keep("r2")

    def test_a_kept_run_outlives_the_next_runs(self):
        client = LiveClient("ws://x", keep_runs=5)
        start(client, make_run("r1"))
        client.keep("r1")                                           # kept while it is still the current run
        start(client, make_run("r2"))
        start(client, make_run("r3"))
        assert [r.run_id for r in client.held_runs()] == ["r3", "r1"]          # r2 was not kept: gone
        assert client.is_kept("r1") and not client.is_kept("r3")

    def test_keeping_more_than_the_limit_is_refused(self):
        client = LiveClient("ws://x", keep_runs=2)
        for i in range(3):
            start(client, make_run(f"r{i}"))
            if i < 2:
                client.keep(f"r{i}")
        with pytest.raises(ValueError, match="2 runs are kept already; remove a kept run first"):
            client.keep("r2")
        assert [r.run_id for r in client.kept] == ["r0", "r1"]     # nothing was dropped to make room

    def test_keeping_twice_is_harmless_and_a_gone_run_cannot_be_kept(self):
        client = LiveClient("ws://x", keep_runs=2)
        start(client, make_run("r1"))
        client.keep("r1")
        client.keep("r1")
        assert len(client.kept) == 1
        with pytest.raises(ValueError, match="no longer in memory"):
            client.keep("nope")

    def test_release_clear_and_restore(self):
        client = LiveClient("ws://x", keep_runs=3)
        runs = []
        for i in range(3):
            runs.append(start(client, make_run(f"r{i}")))
            client.keep(f"r{i}")
        start(client, make_run("r3"))
        assert client.release("r0") is runs[0] and client.release("r0") is None
        assert client.find("r0") is None
        cleared = client.clear()
        assert cleared == runs[1:] and client.kept == []
        assert client.find("r1") is None and client.find("r2") is None
        assert client.restore(cleared + [runs[0]]) == runs[1:] + [runs[0]]
        assert client.restore([runs[0]]) == []                                    # already there / no room

    def test_a_reconnect_resending_the_same_run_does_not_count_twice(self):
        client = LiveClient("ws://x", keep_runs=3)
        start(client, make_run("r1"))
        start(client, make_run("r2"))
        client.keep("r2")
        again = start(client, make_run("r2"))                       # the server resends run_started after a reconnect
        assert client.run is again and client.kept == [again]
        assert [r.run_id for r in client.held_runs()] == ["r2"]

    def test_a_run_knows_its_size(self):
        run = make_run("r1", points=10)
        assert run.nbytes == 10 * 4 + 10 * 1 + 10 * 8 + 10 * 8      # float32 values, written, stamps, coordinates
        monitor = LiveRun(run_id="m", kind="monitor", name="m", readouts=[S], started=1.0, capacity=16)
        assert monitor.nbytes == 16 * 8 + 16 * 4


# ── panels for an earlier run ─────────────────────────────────────────


T = ReadoutInfo("t", "scalar", unit="V")


def connected(keep_runs=5):
    client = LiveClient("ws://x", keep_runs=keep_runs)
    client.connection = "connected"
    client.send_stop = lambda: True
    return client


def other_run(run_id, name="other"):
    return LiveRun(run_id=run_id, kind="sweep", name=name, readouts=[S, T], started=1.0,
                   axes=[AxisInfo("v", 0, "V", np.arange(4.0))])


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))


class TestPanelsForEarlierRuns:
    def test_an_earlier_run_of_the_same_name_shares_the_panels(self, tmp_path):
        client = connected()
        state = ViewerState(client, LayoutStore(tmp_path))
        old = start(client, make_run("r1"))
        state.sync()
        start(client, make_run("r2"))
        state.sync()
        added = state.add("line", "s", "axis:x", run=old)                  # edited while looking at the old run
        assert added in state.panels and state.panels_for(old) == state.panels
        assert added.id in [p.id for p in LayoutStore(tmp_path).load("scan").panels]

    def test_an_earlier_run_of_another_name_has_its_own_panels(self, tmp_path):
        client = connected()
        state = ViewerState(client, LayoutStore(tmp_path))
        old = start(client, other_run("o1"))
        state.sync()
        state.set_layout("single")
        start(client, make_run("r2"))
        state.sync()
        assert state.arrangement == "main2r" and state.layout_for(old) == "single"     # each name keeps its own layout
        state.remove(state.panels_for(old)[0].id, run=old)
        assert len(state.panels_for(old)) == 1 and len(LayoutStore(tmp_path).load("other").panels) == 1
        assert [p.readout for p in state.panels] == ["s"]                  # the live run's plots are untouched

    def test_a_layout_is_loaded_for_a_kept_run_whose_view_was_dropped(self, tmp_path):
        client = connected()
        state = ViewerState(client, LayoutStore(tmp_path))
        old = start(client, other_run("o1"))
        state.sync()
        state.set_layout("single")
        client.keep("o1")
        for i in range(3):                                                  # other names come and go
            start(client, make_run(f"r{i}", name=f"n{i}"))
            state.sync()
        assert state.layout_for(old) == "single"

    def test_a_shared_plot_that_does_not_fit_the_earlier_run_says_so(self, tmp_path):
        client = connected()
        state = ViewerState(client, LayoutStore(tmp_path))
        old = start(client, make_run("r1"))
        state.sync()
        live = start(client, LiveRun(run_id="r2", kind="sweep", name="scan", readouts=[S, T], started=1.0,
                                     axes=[AxisInfo("x", 0, "V", np.arange(3.0))]))
        state.sync()
        state.add("line", "t", "axis:x")                                    # 't' is not in the old run
        panel = state.panels_for(old)[-1]
        notes = [a["text"] for a in figure_for(old, panel, THEMES["orchid"])["layout"]["annotations"]]
        assert "readout 't' is not in this run" in notes and panel in state.panels_for(live)


class TestLettingGo:
    def make(self, tmp_path):
        client = connected(keep_runs=2)
        state = ViewerState(client, LayoutStore(tmp_path))
        start(client, make_run("r1"))
        client.keep("r1")
        start(client, make_run("r2"))
        start(client, make_run("r3"))
        state.sync()
        return client, state

    def test_undo_keeps_it_again_for_a_few_seconds(self, tmp_path):
        client, state = self.make(tmp_path)
        state.release_runs(["r1"])
        assert client.find("r1") is None and [r.run_id for r in state.recently_released()] == ["r1"]
        assert [r.run_id for r in state.undo_release()] == ["r1"] and client.is_kept("r1")

    def test_after_the_undo_time_the_run_is_forgotten_and_freed(self, tmp_path):
        client, state = self.make(tmp_path)
        ref = weakref.ref(client.find("r1"))
        state.release_runs()
        assert state.recently_released(now=state._released[1] + state.UNDO_SECONDS + 0.1) == []
        gc.collect()
        assert ref() is None

    def test_a_run_shown_on_the_page_is_freed_too(self, tmp_path):
        client, state = self.make(tmp_path)
        app = create_app(client, state=state)
        view = {"run_id": "r1", "name": "scan", "live": "r3"}
        state.add("line", "s", "axis:x", run=client.find("r1"))
        structure = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)],
                         [("lp-structure", "data", "idle")], view=view)
        figures_request(app, structure=structure["lp-structure"]["data"], view=view, run=client.find("r1"))
        call(app, "lp-run-name", [("lp-poll", "n_intervals", 1)], view=view)
        call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)], view=view)
        ref = weakref.ref(client.find("r1"))
        state.release_runs()
        state._released = (state._released[0], 0.0)                        # long ago
        state.recently_released()
        gc.collect()
        assert ref() is None


# ── the page ──────────────────────────────────────────────────────────

def page(tmp_path, keep_runs=2):
    client = connected(keep_runs)
    state = ViewerState(client, LayoutStore(tmp_path))
    app = create_app(client, state=state)
    return client, state, app


def texts(children):
    return json.dumps(children, default=lambda o: o.to_plotly_json(), ensure_ascii=False)


def walk(component):
    """Every Dash component under (and with) ``component``."""
    yield component
    kids = getattr(component, "children", None)
    for kid in kids if isinstance(kids, list) else [kids] if kids is not None and not isinstance(kids, str) else []:
        yield from walk(kid)


def by_class(component, name):
    return [c for c in walk(component) if name in (getattr(c, "className", None) or "").split()]


def text(component):
    return getattr(component, "children", None)


def card(client, state, view=None):
    """The Runs card in plain terms: its label texts, each section's rows, the note."""
    from dash import html

    root = html.Div(_runs_list(client, _viewed(client, state, view), state))
    labels = [text(c) for c in by_class(root, "ov-runs-label")]
    lists = by_class(root, "ov-runs-list")
    sections = []
    for ul in lists:
        rows = []
        for li in text(ul):
            if "ov-run-empty" in li.className:
                rows.append("empty")
                continue
            ind, main, *extra = li.children
            rows.append({
                "id": text(by_class(main, "ov-run-id")[0]), "name": text(by_class(main, "ov-run-name")[0]),
                "size": text(by_class(main, "ov-run-size")[0]), "meta": text(by_class(main, "ov-run-meta")[0]),
                "state": getattr(ind, "data-state"), "label": getattr(ind, "aria-label"),
                "pressed": getattr(ind, "aria-pressed"), "disabled": bool(ind.disabled), "title": ind.title,
                "pick": main.id["run"], "shown": getattr(main, "aria-pressed") == "true",
                "live_tint": "is-live" in li.className, "selected": "is-selected" in li.className,
                "glyphs": [c.className for c in walk(ind) if getattr(c, "className", "").startswith("ov-ind-") and c is not ind],
                "overlay": getattr(extra[0], "aria-pressed") if extra else None,
            })
        sections.append(rows)
    note = [text(c) for c in by_class(root, "ov-runs-note")]
    return labels, sections, note


class TestRunsList:
    def names(self, client):
        from orchid.live.viewer.page.runs import _run_sections
        return {section: [r.run_id for r in runs] for section, runs in _run_sections(client)}

    def test_live_then_kept_each_run_once_and_no_keep_button(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        start(client, make_run("k1", name="vna"))
        finish(client)
        client.keep("k1")
        start(client, make_run("p1", name="record"))
        finish(client)                                          # not kept: gone when the next run starts
        start(client, make_run("l1", name="scan"))
        assert self.names(client) == {"live": ["l1"], "kept": ["k1"]}
        labels, (live, kept), note = card(client, state)
        assert labels == ["Live", "Kept · 1"] and note == ["Unkept runs are cleared when the next run starts."]
        assert [r["name"] for r in live + kept] == ["scan", "vna"]
        assert live[0]["meta"].endswith(" · running") and kept[0]["meta"].endswith(" · done") and live[0]["size"]
        assert live[0]["live_tint"] and not kept[0]["live_tint"]
        body = texts(_runs_list(client, _viewed(client, state, None)))
        assert '"Keep"' not in body and "Clear all" not in body and "lp-btn" not in body     # no Keep button, no Clear all

    def test_the_four_indicator_states_and_their_hover_icons(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        start(client, make_run("r1"))
        (live,), _ = card(client, state)[1]
        assert live["state"] == "live-running" and live["glyphs"] == ["ov-ind-idle", "ov-ind-dot", "ov-ind-hover", "ov-ind-bm-outline"]
        client.keep("r1")                                       # kept while it goes: at the top of Kept
        _, (live, (kept,)), _ = card(client, state)
        assert live == ["empty"] and kept["state"] == "kept-running"
        assert kept["glyphs"] == ["ov-ind-idle", "ov-ind-bm", "ov-ind-hover", "ov-ind-bm-off"]
        finish(client)
        assert card(client, state)[1][1][0]["state"] == "kept-done"
        client.release("r1")
        (live,), _ = card(client, state)[1]                    # unkept: back to Live, as it is the current run
        assert live["state"] == "live-done" and live["glyphs"][1] == "ov-ind-ring" and live["meta"].endswith(" · done")

    def test_the_indicator_says_what_a_click_does(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        run = make_run("r1", name="parametric")
        run.data_dir = "/data/2026/0128"
        start(client, run)
        (live,), _ = card(client, state)[1]
        assert (live["label"], live["pressed"]) == ("Keep run 0128", "false")
        client.keep("r1")
        kept = card(client, state)[1][1][0]
        assert (kept["label"], kept["pressed"]) == ("Unkeep run 0128", "true")

    def test_the_kept_runs_newest_first(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        for k, rid in enumerate(("a", "b", "c")):
            run = make_run(rid)
            run.started = 100.0 + k
            start(client, run)
            client.keep(rid)                                    # kept oldest first
        _, (live, kept), _ = card(client, state)
        assert live == ["empty"] and [r["pick"] for r in kept] == ["live", "b", "a"]   # c, the current run, follows live

    def test_a_finished_run_stays_live_until_the_next_one_starts(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        start(client, make_run("p1"))
        finish(client)
        labels, ((live,), kept), _ = card(client, state)
        assert labels == ["Live", "Kept · 0"] and kept == [] and live["pick"] == "live" and live["shown"]
        start(client, make_run("l1"))
        assert self.names(client) == {"live": ["l1"], "kept": []}                      # p1 was not kept: gone

    def test_an_earlier_run_shown_is_outlined(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=3)
        start(client, make_run("p1"))
        client.keep("p1")
        start(client, make_run("l1"))
        _, ((live,), (kept,)), _ = card(client, state, {"run_id": "p1"})
        assert kept["selected"] and kept["shown"] and not live["shown"] and not live["selected"]
        _, ((live,), (kept,)), _ = card(client, state)
        assert live["shown"] and not live["selected"] and not kept["selected"]          # following live: no outline

    def test_nothing_is_listed_when_earlier_runs_are_off(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=0)
        start(client, make_run("r1"))
        assert _runs_list(client, _viewed(client, state, None)) == []

    def test_keep_is_disabled_when_full_and_says_why(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=1)
        start(client, make_run("r1"))
        client.keep("r1")
        start(client, make_run("r2"))
        labels, ((live,), (kept,)), note = card(client, state)
        assert live["disabled"] and live["title"] == "1 runs kept · unkeep one to keep this run" and not kept["disabled"]
        assert labels == ["Live", "Kept · 1"] and note == ["1 runs kept, the most there is room for. Unkeep one to keep another."]

    def test_the_list_is_rebuilt_only_when_what_it_shows_changes(self, tmp_path):
        client, state, app = page(tmp_path)
        start(client, make_run("r1"))
        first = call(app, "lp-runs", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-runs-seen", "data", None)])
        seen = first["lp-runs-seen"]["data"]
        client.run.set_point((0,), {"s": 1.0})                              # the live run grows
        assert call(app, "lp-runs", [("lp-poll", "n_intervals", 2), ("lp-tick", "data", 0)], [("lp-runs-seen", "data", seen)]) == {}
        client.keep("r1")
        assert call(app, "lp-runs", [("lp-poll", "n_intervals", 3), ("lp-tick", "data", 0)], [("lp-runs-seen", "data", seen)]) != {}


def pick(app, run, tick=0, view=None, back=False):
    key = next(k for k in app.callback_map if k.startswith("..lp-view.data"))
    picks = [{"id": {"type": "lp-run-pick", "run": r}, "property": "n_clicks", "value": 1 if r == run else 0}
             for r in ("live", "r1", "r2")]
    changed = "lp-back-live.n_clicks" if back else json.dumps({"run": run, "type": "lp-run-pick"}, separators=(",", ":")) + ".n_clicks"
    reply = send(app, {
        "output": key,
        "outputs": [{"id": "lp-view", "property": "data"}, {"id": "lp-tick", "property": "data"},
                    {"id": "lp-draft", "property": "data"}, {"id": "vev-selection", "property": "data"}],
        "inputs": [picks, {"id": "lp-back-live", "property": "n_clicks", "value": 1 if back else 0}],
        "state": [{"id": "lp-tick", "property": "data", "value": tick}], "changedPropIds": [changed],
    }, view)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json().get("response", {})


class TestChoosingARun:
    def setup(self, tmp_path):
        client, state, app = page(tmp_path)
        start(client, make_run("r1", name="old scan"))
        client.run.set_point((0,), {"s": 1.0})
        finish(client, "stopped")
        client.keep("r1")                                       # else the next run lets it go
        start(client, make_run("r2"))
        state.sync()
        return client, state, app

    def test_picking_an_earlier_run_shows_it_in_this_tab(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        reply = pick(app, "r1")
        view = reply["lp-view"]["data"]
        assert view == {"run_id": "r1", "name": "old scan", "live": "r2"}
        assert reply["lp-tick"]["data"] == 1 and reply["lp-draft"]["data"] is None and reply["vev-selection"]["data"] is None
        header = call(app, "lp-run-name", [("lp-poll", "n_intervals", 1)], view=view)
        assert header["lp-run-name"]["children"] == "old scan" and header["lp-status-text"]["children"] == "Stopped"
        assert "vev-hidden" in header["lp-stop-btn"]["className"]                       # Stop is for the live run
        structure = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 1)],
                         [("lp-structure", "data", "r2|1")], view=view)
        assert structure["lp-structure"]["data"].startswith("r1|")
        live = call(app, "lp-run-name", [("lp-poll", "n_intervals", 1)])
        assert live["lp-run-name"]["children"] == "scan" and "vev-hidden" not in live["lp-stop-btn"]["className"]

    def test_choosing_the_latest_finished_run_stays_on_it_when_the_next_run_starts(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        finish(client)                                          # r2 ends: it stays the current run, as Latest
        view = pick(app, "r2")["lp-view"]["data"]
        assert view == {"run_id": "r2", "name": "scan", "live": "r2"}
        assert _view_state(client, _viewed(client, state, view), view)["tag"] is None       # nothing newer yet
        client.keep("r2")
        start(client, make_run("r3", name="next"))
        assert _viewed(client, state, view).run.run_id == "r2"                                # stays put
        said = _view_state(client, _viewed(client, state, view), view)
        assert said["tag"] == "earlier run · " + time.strftime("%H:%M", time.localtime(1.0)) and said["button"] == "New run: next"
        assert _viewed(client, state, None).run.run_id == "r3"                                # a tab on Live follows

    def test_back_to_live(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        view = {"run_id": "r1", "name": "old scan", "live": "r2"}
        assert pick(app, None, view=view, back=True)["lp-view"]["data"] is None
        assert pick(app, "live", view=view)["lp-view"]["data"] is None
        assert pick(app, "live") == {}                                        # already live: nothing changes

    def test_the_header_says_which_run_and_when_a_new_one_starts(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        view = {"run_id": "r1", "name": "old scan", "live": "r2"}
        said = _view_state(client, _viewed(client, state, view), view)
        assert said["tag"].startswith("earlier run · ") and said["button"] == "Back to live" and said["gone"] is None
        start(client, make_run("r3", name="next"))                         # r1 is kept (setup), so it stays
        said = _view_state(client, _viewed(client, state, view), view)
        assert said["button"] == "New run: next" and "A new run started" in said["title"]
        assert _view_state(client, _viewed(client, state, None), None) == {"tag": None, "button": None, "title": None, "gone": None}

    def test_the_page_shows_the_tag_and_back_to_live_in_the_header(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        view = {"run_id": "r1", "name": "old scan", "live": "r2"}
        reply = call(app, "lp-run-tag", [("lp-poll", "n_intervals", 1), ("lp-view", "data", view)], [("lp-flash-data", "data", None)])
        assert reply["lp-run-tag"]["className"] == "lp-run-tag" and reply["lp-back-live"]["className"] == "lp-btn lp-btn-back"
        assert reply["lp-back-live"]["children"] == "Back to live" and "vev-hidden" in reply["lp-flash"]["className"]
        live = call(app, "lp-run-tag", [("lp-poll", "n_intervals", 1), ("lp-view", "data", None)], [("lp-flash-data", "data", None)])
        assert "vev-hidden" in live["lp-run-tag"]["className"] and "vev-hidden" in live["lp-back-live"]["className"]

    def test_a_run_no_longer_in_memory_falls_back_to_live_and_says_so_at_the_bottom(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        view = {"run_id": "gone", "name": "vna", "live": "r2"}
        assert _viewed(client, state, view).run is client.run
        assert _view_state(client, _viewed(client, state, view), view)["gone"] == "vna"
        reply = call(app, "lp-run-tag", [("lp-poll", "n_intervals", 1), ("lp-view", "data", view)], [("lp-flash-data", "data", None)])
        assert reply["lp-view"]["data"] is None                                               # back to live
        assert reply["lp-flash"]["children"] == "‘vna’ is no longer in memory; showing the live run."
        assert reply["lp-flash"]["className"] == "lp-toast lp-flash" and reply["lp-flash-data"]["data"]["until"] > time.time()
        later = call(app, "lp-run-tag", [("lp-poll", "n_intervals", 2), ("lp-view", "data", None)],
                     [("lp-flash-data", "data", {"text": "x", "until": time.time() - 1})])
        assert "vev-hidden" in later["lp-flash"]["className"]                                 # gone by itself

    def test_edits_on_an_earlier_run_go_to_its_plots(self, tmp_path):
        client, state, app = self.setup(tmp_path)
        client.keep("r2")
        start(client, other_run("r3"))
        state.sync()
        view = {"run_id": "r2", "name": "scan", "live": "r3"}
        before = len(state.panels_for(client.find("r2")))
        key = next(k for k in app.callback_map if k.startswith("..lp-draft.data...lp-tick.data"))
        spec = app.callback_map[key]
        inputs = []
        for dep in spec["inputs"]:
            if dep["id"].startswith("{"):
                inputs.append([])
            else:
                inputs.append({"id": dep["id"], "property": dep["property"], "value": 1 if dep["id"] == "lp-reset" else None})
        outputs = [{"id": o.component_id, "property": o.component_property.split("@")[0]} for o in spec["output"]]
        reply = send(app, {"output": key, "outputs": outputs,
                           "inputs": inputs, "state": [{"id": "lp-draft", "property": "data", "value": None},
                                                       {"id": "lp-tick", "property": "data", "value": 0}],
                           "changedPropIds": ["lp-reset.n_clicks"]}, view)
        assert reply.status_code == 200, reply.get_data(as_text=True)
        state.remove(state.panels_for(client.find("r2"))[0].id, run=client.find("r2"))
        assert len(state.panels_for(client.find("r2"))) == before - 1
        assert [p.readout for p in state.panels] == ["s", "t"]             # the live run (another name) is untouched


def keep_post(app, trigger, kept_ids=("r1", "r2"), tick=0):
    key = next(k for k in app.callback_map if "lp-runs-error" in k and "lp-runs.children" not in k)
    keeps = [{"id": {"type": "lp-run-keep", "run": r}, "property": "n_clicks", "value": 1 if r == trigger else 0} for r in kept_ids]
    changed = json.dumps({"run": trigger, "type": "lp-run-keep"}, separators=(",", ":")) + ".n_clicks"
    reply = send(app, {
        "output": key, "outputs": [{"id": "lp-tick", "property": "data"}, {"id": "lp-runs-error", "property": "children"}],
        "inputs": [keeps], "state": [{"id": "lp-tick", "property": "data", "value": tick}], "changedPropIds": [changed],
    })
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


class TestKeepingFromThePage:
    def test_the_indicator_keeps_and_unkeeps_and_unkeep_offers_undo(self, tmp_path):
        client, state, app = page(tmp_path, keep_runs=1)
        start(client, make_run("r1"))
        assert keep_post(app, "r1")["lp-runs-error"]["children"] == "" and client.is_kept("r1")
        start(client, make_run("r2"))
        reply = keep_post(app, "r2")                            # the button is disabled; the refusal is still said
        assert reply["lp-runs-error"]["children"] == "1 runs are kept already; remove a kept run first."
        keep_post(app, "r1")
        assert not client.is_kept("r1")
        toast = call(app, "lp-toast", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 1)],
                     [("lp-toast", "className", "lp-toast vev-hidden")])
        assert toast["lp-toast-text"]["children"] == "Stopped keeping ‘scan’" and toast["lp-toast"]["className"] == "lp-toast"
        undo = next(k for k in app.callback_map if "lp-undo-btn" not in k and "lp-tick.data@" in k and "lp-toast.className" in k)
        post(app, undo, [{"id": "lp-tick", "property": "data"}, {"id": "lp-toast", "property": "className"}],
             [("lp-undo-btn", "n_clicks", 1)], [("lp-tick", "data", 2)])
        assert client.is_kept("r1")

    def test_a_keep_click_does_not_pick_the_run(self, tmp_path):
        from dash import html

        client, state, app = page(tmp_path, keep_runs=2)
        start(client, make_run("r1"))
        (row,) = by_class(html.Div(_runs_list(client, _viewed(client, state, None))), "ov-run-row")
        ind, main = row.children                                # siblings: a click on one is not a click on the other
        assert ind.id["type"] == "lp-run-keep" and main.id["type"] == "lp-run-pick"
        assert not [c for c in walk(ind) if c is not ind and getattr(c, "id", None)]
        assert not [c for c in walk(main) if c is not main and getattr(c, "id", None)]


def test_the_viewer_command_keeps_five_runs_by_default():
    from orchid.live.viewer.cli import build_parser

    assert build_parser().parse_args([]).keep_runs == 5
    assert build_parser().parse_args(["--keep-runs", "0"]).keep_runs == 0


def test_a_run_is_named_by_its_experiment_id_with_the_procedure_beside_it(tmp_path):
    client, state, app = page(tmp_path, keep_runs=3)
    run = make_run("r1", name="parametric")
    run.data_dir = "/data/2026/0023"
    start(client, run)
    (row,), _ = card(client, state)[1]
    assert (row["id"], row["name"]) == ("0023", "parametric")
    unsaved = make_run("r2", name="record")                            # saves nothing: no id, its name
    unsaved.data_dir = ""
    start(client, unsaved)
    (row,), _ = card(client, state)[1]
    assert (row["id"], row["name"], row["label"]) == ("—", "record", "Keep run record")
