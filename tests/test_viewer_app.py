"""The Dash layer, driven through Flask's test client: layout, header texts, panels and figures as the
browser would ask for them. (How it looks was checked by hand in a browser.)"""

import json

import numpy as np
import pytest

from orchid.live.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.live.viewer.app import create_app


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))


class FakeClient:
    def __init__(self, connection="connected", run=None):
        self.connection, self.run, self.error, self.info = connection, run, None, {}
        self.version, self.last_update, self.stops = 1, None, 0

    def send_stop(self):
        if self.connection != "connected":
            return False
        self.stops += 1
        return True


def make_run():
    run = LiveRun(run_id="r1", kind="sweep", name="my scan", started=1000.0, data_dir="/data/my_scan",
                  axes=[AxisInfo("x", 0, "V", np.arange(4.0)), AxisInfo("y", 1, "V", np.arange(3.0))],
                  readouts=[ReadoutInfo("s", "scalar", unit="A")])
    run.set_point((1, 2), {"s": 7.0})
    return run


def send(app, body, view=None):
    """Post a callback request; the tab's run choice (``lp-view``) is added to the states of callbacks that read it."""
    if any(s["id"] == "lp-view" for s in app.callback_map[body["output"]].get("state", [])):
        body = {**body, "state": [*body["state"], {"id": "lp-view", "property": "data", "value": view}]}
    return app.server.test_client().post("/_dash-update-component", json=body)


def post(app, key, outputs, inputs, state=(), view=None):
    """One callback request as the browser sends it; returns the ``response`` part of the reply."""
    body = {
        "output": key,
        "outputs": outputs,
        "inputs": [{"id": i, "property": p, "value": v} for i, p, v in inputs],
        "state": [{"id": i, "property": p, "value": v} for i, p, v in state],
        "changedPropIds": [f"{inputs[0][0]}.{inputs[0][1]}"],
    }
    reply = send(app, body, view)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


def figure_outputs(app, panel_ids, run=None):
    """Every output of refresh_figures for these panels: figures, lp-seen, title tooltips, chips and the line-cut controls."""
    from orchid.live.viewer.model import slice_notes

    state = app.orchid_state
    run = run if run is not None else state.client.run
    panels = {p.id: p for p in state.panels_for(run)} if run is not None else {}
    sliders = [{"type": "lp-slider", "panel": pid, "axis": d.id} for pid in panel_ids if pid in panels
               for d, _, _ in slice_notes(run, panels[pid])]

    def ids(kind, prop):
        return [{"id": {"type": kind, "index": pid}, "property": prop} for pid in panel_ids]

    def cut(kind, prop):
        return [{"id": {**s, "type": kind}, "property": prop} for s in sliders]

    return [ids("lp-graph", "figure"), {"id": "lp-seen", "property": "data"}, ids("lp-title", "title"), ids("lp-chip", "children"),
            cut("lp-slider", "value"), cut("lp-slider", "max"), cut("lp-pushed", "data"), cut("lp-cut-value", "children")]


def figures_request(app, panel_ids=None, *, seen=None, structure="x", theme="orchid", selection=None, width=900, zoom=None,
                    view=None, run=None):
    """One refresh_figures request for these panels (all of the run's by default); the ``response`` part."""
    state = app.orchid_state
    run = run if run is not None else state.client.run
    panel_ids = [p.id for p in state.panels_for(run)] if panel_ids is None and run is not None else (panel_ids or [])
    key = next(k for k in app.callback_map if "lp-seen" in k and "lp-graph" in k)
    return post(app, key, figure_outputs(app, panel_ids, run),
                [("lp-poll", "n_intervals", 1), ("lp-structure", "data", structure), ("lp-theme-radio", "value", theme),
                 ("vev-selection", "data", selection), ("lp-plot-width", "data", width)],
                [("lp-seen", "data", seen), ("lp-zoom", "data", zoom or {})], view=view)


def pattern_key(kind: str, panel_id: str) -> str:
    return json.dumps({"index": panel_id, "type": kind}, sort_keys=True, separators=(",", ":"))


def call(app, first_output, inputs, state=(), view=None):
    """Post to the callback whose outputs include ``first_output``, with all of its (plain) outputs."""
    key = next(k for k in app.callback_map if k.lstrip(".").startswith(first_output + "."))
    spec = app.callback_map[key]["output"]
    outputs = [{"id": o.component_id, "property": o.component_property} for o in (spec if isinstance(spec, list) else [spec])]
    return post(app, key, outputs if len(outputs) > 1 else outputs[0], inputs, state, view)


def test_the_page_is_served_with_the_chosen_theme():
    app = create_app(FakeClient(), theme="t1000")
    client = app.server.test_client()
    assert client.get("/").status_code == 200
    layout = json.dumps(client.get("/_dash-layout").get_json())
    assert "theme-t1000" in layout and "lp-stop-btn" in layout and "lp-now" in layout


def test_an_unknown_theme_is_refused():
    with pytest.raises(ValueError, match="unknown theme"):
        create_app(FakeClient(), theme="neon")


def test_the_header_shows_the_run_and_where_it_is_saved():
    response = call(create_app(FakeClient("connected", make_run())), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-run-name"]["children"] == "my scan"
    assert response["lp-status-text"]["children"] == "Running"
    assert "lp-dot-pulse" in response["lp-dot"]["className"]
    assert json.dumps(response["lp-data-info"]["children"]).count("my_scan") == 1
    assert response["lp-status-panel"]["children"].startswith("Connected") or response["lp-status-panel"]["children"] == "Running"
    assert response["lp-status-box"]["className"] == "lp-status lp-status-details lp-pill-running"      # the status pill
    assert response["lp-plot-notes"]["children"] == []


def test_the_header_of_an_idle_viewer_says_how_to_connect():
    response = call(create_app(FakeClient("disconnected")), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-status-text"]["children"] == "Not connected"
    assert "bench.serve()" in response["lp-status-panel"]["children"]                     # behind the status, with an ⓘ
    assert response["lp-status-box"]["className"].endswith("lp-status-alert")


def test_panels_are_rebuilt_only_when_the_run_or_its_panel_set_changed():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    first = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    assert first["lp-structure"]["data"] == "r1|1"
    assert "lp-graph" in json.dumps(first["lp-plots"]["children"]) and first["lp-now"]["className"] == "lp-now"
    assert "lp-plot-count" not in first                                             # no "N plots" line any more
    again = call(app, "lp-plots", [("lp-poll", "n_intervals", 2), ("lp-tick", "data", 0)], [("lp-structure", "data", "r1|1")])
    assert again == {}                                      # nothing to send


def test_figures_are_sent_when_the_data_changed_and_skipped_when_it_did_not():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    graph_key = pattern_key("lp-graph", "heatmap:s")

    def ask(seen):
        return figures_request(app, ["heatmap:s"], seen=seen, structure="r1|heatmap:s")

    sent = ask(None)
    figure = sent[graph_key]["figure"]
    assert figure["data"][0]["type"] == "heatmap" and figure["layout"]["paper_bgcolor"]
    assert figure["layout"]["uirevision"]                       # the user's zoom survives a redraw
    assert ask(sent["lp-seen"]["data"]) == {}                   # same data, same theme: nothing to send
    client.version += 1                                          # an update that did not touch this plot
    assert ask(sent["lp-seen"]["data"]) == {}
    client.run.set_point((2, 0), {"s": 3.0})                     # a new point in the heatmap
    again = ask(sent["lp-seen"]["data"])
    assert again[graph_key]["figure"]["data"][0]["type"] == "heatmap"


def test_a_zoomed_plot_keeps_its_zoom_when_it_is_redrawn():
    app, _ = app_with_run()
    zoom = {"r1:heatmap:s": {"xaxis": [0.5, 1.5], "yaxis": [1, 2]}}          # kept by uirevision (viewer.js zoom)
    figure = figures_request(app, ["heatmap:s"], zoom=zoom)[pattern_key("lp-graph", "heatmap:s")]["figure"]
    assert figure["layout"]["xaxis"]["range"] == [0.5, 1.5] and figure["layout"]["xaxis"]["autorange"] is False
    assert figure["layout"]["yaxis"]["range"] == [1, 2]


def test_an_idle_page_with_no_panels_gets_no_figures_and_no_error():
    app = create_app(FakeClient("disconnected"))
    assert figures_request(app, [], structure="idle") == {}



# ── the builder, the toolbar and the sliders ──────────────────────────

def edit_key(app):
    return next(k for k in app.callback_map if "lp-draft.data" in k and "lp-tick.data" in k)


def act(app, trigger, draft=None, tick=0, values=None, panels=(), full=False):
    """One edit_layout request. ``trigger`` is the prop id that changed; ``values`` its new value. Returns
    ``(draft, tick)`` ("unchanged" when not sent), or the whole response with ``full``."""
    state = app.orchid_state
    ids = [p.id for p in state.panels] if panels == () else panels
    def pattern(kind, prop, value=0):
        return [{"id": {"type": kind, "index": i}, "property": prop, "value": value} for i in ids]
    fields = []
    if draft and draft.get("kind"):
        from orchid.live.viewer.builder import form_fields
        names = form_fields(state.client.run, draft) if state.client.run is not None else ["kind"]
        fields = [{"id": {"type": "lp-field", "name": n}, "property": "value", "value": draft.get(n)} for n in names]
        fields += [{"id": {"type": "lp-field", "name": f"index_{n}"}, "property": "value",
                    "value": ["on"] if n in (draft.get("index") or []) else []} for n in ("x", "y") if n in names]
    buttons = [{"id": {"type": "lp-bbtn", "name": n}, "property": "n_clicks", "value": 0} for n in ("apply", "cancel")]
    slots = [{"id": {"type": "lp-slot-add", "index": n}, "property": "n_clicks", "value": 0} for n in range(2)]
    scales = [{"id": {"type": "lp-scale-pick", "axis": a, "value": v}, "property": "n_clicks", "value": 0}
              for a in ("x", "y") for v in ("auto", "linear", "log")] if fields else []
    inputs = [
        {"id": "lp-add", "property": "n_clicks", "value": 0}, pattern("lp-edit", "n_clicks"), pattern("lp-remove", "n_clicks"),
        pattern("lp-dup", "n_clicks"), fields, buttons, {"id": "lp-reset", "property": "n_clicks", "value": 0},
        slots, scales,
    ]
    component = json.dumps(trigger[0], sort_keys=True, separators=(",", ":")) if isinstance(trigger[0], dict) else trigger[0]
    changed = f"{component}.{trigger[1]}"
    # set the triggering value inside inputs
    def put(entry):
        if isinstance(entry, list):
            for e in entry:
                put(e)
        elif (entry["id"] == trigger[0]) and entry["property"] == trigger[1]:
            entry["value"] = values
    put(inputs)
    body = {
        "output": edit_key(app),
        "outputs": [{"id": "lp-draft", "property": "data"}, {"id": "lp-tick", "property": "data"}],
        "inputs": inputs,
        "state": [{"id": "lp-draft", "property": "data", "value": draft}, {"id": "lp-tick", "property": "data", "value": tick}],
        "changedPropIds": [changed],
    }
    reply = send(app, body)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    response = reply.get_json()["response"]
    if full:
        return response
    return response.get("lp-draft", {}).get("data", "unchanged"), response.get("lp-tick", {}).get("data", "unchanged")


def app_with_run():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    app.orchid_state.sync()
    return app, client


def test_add_opens_a_draft_and_apply_adds_the_panel_and_closes_the_form():
    app, _ = app_with_run()
    state = app.orchid_state
    before = len(state.panels)
    draft, tick = act(app, ("lp-add", "n_clicks"), values=1)
    assert draft["target"] == "new" and draft["kind"] == "line" and tick == "unchanged"
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft=draft, values=1)
    assert draft is None and tick == 1 and len(state.panels) == before + 1
    assert state.panels[-1].kind == "line"


def test_a_bad_draft_stays_open_with_the_reason():
    app, _ = app_with_run()
    bad = {"target": "new", "kind": "line", "readout": "ghost", "x": "axis:x", "y": None, "window": 0}
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft=bad, values=1)
    assert "not in this run" in draft["error"] and tick == "unchanged"


def test_cancel_closes_the_form_without_changes():
    app, _ = app_with_run()
    count = len(app.orchid_state.panels)
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "cancel"}, "n_clicks"),
                      draft={"target": "new", "kind": "line", "readout": "s", "x": "axis:x", "y": None, "window": 0}, values=1)
    assert draft is None and len(app.orchid_state.panels) == count


def test_edit_opens_the_draft_of_that_panel_and_apply_updates_it_in_place():
    app, _ = app_with_run()
    state = app.orchid_state
    target = state.panels[0].id
    draft, _ = act(app, ({"type": "lp-edit", "index": target}, "n_clicks"), values=1)
    assert draft["target"] == target and draft["kind"] == "heatmap"
    draft["kind"], draft["y"] = "line", None
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft={**draft, "x": "axis:x"}, values=1)
    assert state.panels[0].id == target and state.panels[0].kind == "line"


def test_after_apply_the_edit_form_stays_open_for_the_next_change():
    from orchid.live.viewer.page.form import _builder_children

    app, client = app_with_run()
    state = app.orchid_state
    target = state.panels[0].id
    draft, _ = act(app, ({"type": "lp-edit", "index": target}, "n_clicks"), values=1)
    draft = {**draft, "kind": "line", "x": "axis:x", "y": None}
    applied, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft=draft, values=1)
    assert applied["target"] == target and applied["applied"] is True and applied["kind"] == "line"     # still open
    assert tick == 1 and state.panels[0].kind == "line"
    buttons = json.dumps(_builder_children(client.run, applied), default=lambda o: o.to_plotly_json(), ensure_ascii=False)
    assert '"Applied"' in buttons and '"Close"' in buttons and '"Cancel"' not in buttons
    # the rebuilt form re-sends its values: nothing changes, the form still says Applied
    assert act(app, ({"type": "lp-field", "name": "kind"}, "value"), draft=applied, values="line") == ("unchanged", "unchanged")
    changed, _ = act(app, ({"type": "lp-field", "name": "kind"}, "value"), draft=applied, values="heatmap")
    assert changed["kind"] == "heatmap" and "applied" not in changed                                   # Apply again
    again, _ = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft=changed, values=1)
    assert again["applied"] is True and state.panels[0].kind == "heatmap"
    assert act(app, ({"type": "lp-bbtn", "name": "cancel"}, "n_clicks"), draft=again, values=1)[0] is None   # Close


def test_notes_about_the_plots_are_in_the_plots_card_not_above_the_plots():
    app, client = app_with_run()
    state = app.orchid_state
    state._views[client.run.name].notes.append("A saved plot was left out: readout 'ghost' is not in this run.")
    state.error = "could not save the layout"
    response = call(app, "lp-run-name", [("lp-poll", "n_intervals", 1)])
    notes = json.dumps(response["lp-plot-notes"]["children"])
    assert "left out" in notes and "lp-plot-note-err" in notes and "could not save" in notes
    layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json())
    assert '"lp-notice"' not in layout and layout.index('"id": "lp-add"') < layout.index('"id": "lp-plot-notes"') < layout.index('"id": "lp-plot-list"')


def test_the_sidebar_cards_have_plain_title_rows():
    app, _ = app_with_run()
    layout = layout_of(app)
    text = json.dumps(layout, ensure_ascii=False)
    assert '"data-card": "plots"' not in text and "lp-plots-body" not in text           # Plots does not fold
    assert text.count('"className": "ov-card-title"') >= 3                               # Runs, Plots, Run info (+ Events)



def test_changing_a_field_updates_the_draft():
    app, _ = app_with_run()
    draft, _ = act(app, ("lp-add", "n_clicks"), values=1)
    changed, _ = act(app, ({"type": "lp-field", "name": "kind"}, "value"), draft=draft, values="heatmap")
    assert changed["kind"] == "heatmap" and changed["y"] is not None


def test_picking_a_scale_in_a_menu_updates_the_draft():
    app, _ = app_with_run()
    draft, _ = act(app, ("lp-add", "n_clicks"), values=1)
    pick = {"type": "lp-scale-pick", "axis": "y", "value": "log"}
    changed, tick = act(app, (pick, "n_clicks"), draft=draft, values=1)
    assert changed["scales"] == {"y": "log"} and tick == "unchanged"
    assert act(app, (pick, "n_clicks"), draft=draft, values=0) == ("unchanged", "unchanged")      # only rebuilt, not clicked


def test_remove_while_the_run_goes_is_immediate_with_undo_and_asks_nothing():
    app, _ = app_with_run()
    state = app.orchid_state
    victim = state.panels[0].id
    draft, tick = act(app, ({"type": "lp-remove", "index": victim}, "n_clicks"), values=1)
    assert state.panels == [] and tick == 1 and draft == "unchanged"                 # no dialog: the live plots go on
    assert state.recently_removed().id == victim                                      # the toast offers Undo
    layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json())
    assert "lp-confirm-remove" not in layout and "lp-confirm-stop" in layout          # only Stop run… still asks


def test_remove_after_the_run_is_immediate():
    app, client = app_with_run()
    client.run.finish("completed")
    state = app.orchid_state
    draft, tick = act(app, ({"type": "lp-remove", "index": state.panels[0].id}, "n_clicks"), values=1)
    assert state.panels == [] and tick == 1 and draft == "unchanged"


def test_duplicate_and_reset():
    app, _ = app_with_run()
    state = app.orchid_state
    original = state.panels[0]
    _, tick = act(app, ({"type": "lp-dup", "index": original.id}, "n_clicks"), values=1)
    assert len(state.panels) == 2 and state.panels[1].kind == original.kind and tick == 1
    _, tick = act(app, ("lp-reset", "n_clicks"), values=1)
    assert len(state.panels) == 1 and tick == 1


def test_an_empty_slot_opens_the_add_form():
    app, _ = app_with_run()
    draft, _ = act(app, ({"type": "lp-slot-add", "index": 1}, "n_clicks"), values=1)
    assert draft["target"] == "new"


def test_add_without_a_run_explains_instead_of_failing():
    app = create_app(FakeClient("connected"))
    draft, _ = act(app, ("lp-add", "n_clicks"), values=1)
    assert draft["target"] == "none" and "Start a run" in draft["error"]


def slider_post(app, which, key, value, pushed=None):
    """follow_toggled (``which="follow"``) or slider_moved, as the browser asks them."""
    if which == "follow":
        k = next(k for k in app.callback_map if "lp-sink" in k and "lp-follow" not in k)
        outputs = {"id": {"type": "lp-sink", **key}, "property": "children"}
        inputs = [{"id": {"type": "lp-follow", **key}, "property": "value", "value": value}]
        state = []
        changed = json.dumps({"type": "lp-follow", **key}, sort_keys=True, separators=(",", ":")) + ".value"
    else:
        k = next(k for k in app.callback_map if "lp-follow" in k and "lp-sink" in k)
        outputs = [{"id": {"type": "lp-follow", **key}, "property": "value"}, {"id": {"type": "lp-sink", **key}, "property": "children"}]
        inputs = [{"id": {"type": "lp-slider", **key}, "property": "value", "value": value}]
        state = [{"id": {"type": "lp-pushed", **key}, "property": "data", "value": pushed}]
        changed = json.dumps({"type": "lp-slider", **key}, sort_keys=True, separators=(",", ":")) + ".value"
    reply = send(app, {"output": k, "outputs": outputs, "inputs": inputs, "state": state, "changedPropIds": [changed]})
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


def test_moving_the_slider_selects_that_row_and_unticks_follow():
    app, _ = app_with_run()
    state = app.orchid_state
    panel = state.add("line", "s", "axis:x")                    # y is free; the latest point is at y index 2
    key = {"panel": panel.id, "axis": "axis:y"}
    follow = json.dumps({"type": "lp-follow", **key}, sort_keys=True, separators=(",", ":"))
    response = slider_post(app, "slider", key, 1, pushed=2)
    assert response[follow] == {"value": []} and state.panel(panel.id).slices == {"axis:y": 1}
    slider_post(app, "follow", key, ["latest"])                 # ticking it goes back to the latest row
    assert state.panel(panel.id).slices == {}
    slider_post(app, "follow", key, [])                         # unticking it stays where the latest row is now
    assert state.panel(panel.id).slices == {"axis:y": 2}


def test_the_page_moving_a_following_slider_is_not_a_choice():
    app, _ = app_with_run()
    state = app.orchid_state
    panel = state.add("line", "s", "axis:x")
    assert slider_post(app, "slider", {"panel": panel.id, "axis": "axis:y"}, 2, pushed=2) == {}   # the value the page set
    assert state.panel(panel.id).slices == {}


def test_a_following_cut_moves_its_slider_and_says_where_it_is():
    app, _ = app_with_run()
    state = app.orchid_state
    panel = state.add("line", "s", "axis:x")
    response = figures_request(app, [panel.id])
    key = json.dumps({"axis": "axis:y", "panel": panel.id, "type": "lp-slider"}, sort_keys=True, separators=(",", ":"))
    pushed = json.dumps({"axis": "axis:y", "panel": panel.id, "type": "lp-pushed"}, sort_keys=True, separators=(",", ":"))
    value = json.dumps({"axis": "axis:y", "panel": panel.id, "type": "lp-cut-value"}, sort_keys=True, separators=(",", ":"))
    assert response[key] == {"value": 2, "max": 2} and response[pushed] == {"data": 2}
    assert response[value] == {"children": "2 V"}
    assert response[pattern_key("lp-title", panel.id)]["title"] == "Line cut — s vs x at y = 2 V (latest)\nClick to show it in the Plots list"


# ── progress, Stop and the rail ───────────────────────────────────────

def test_the_header_shows_progress_and_an_enabled_stop_while_a_run_is_going():
    response = call(create_app(FakeClient("connected", make_run())), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-progress-text"]["children"].startswith("1 / 12 pts")
    assert response["lp-progress-fill"]["style"] == {"transform": "scaleX(0.0833)"}          # a transform: no layout per poll
    stop = response["lp-stop-btn"]
    assert (stop["disabled"], stop["className"]) == (False, "lp-btn lp-btn-stop")
    assert icon_and_label(stop["children"]) == ("lp-icon lp-icon-stop", "Stop run…")


def test_an_idle_viewer_has_no_progress_and_a_disabled_stop():
    response = call(create_app(FakeClient("disconnected")), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-progress-text"]["children"] == "—" and response["lp-progress-fill"]["style"] == {"transform": "scaleX(0.0000)"}
    assert response["lp-stop-btn"]["disabled"] is True


def test_a_failed_run_colours_the_progress_bar():
    run = make_run()
    run.finish("error")
    response = call(create_app(FakeClient("connected", run)), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert "lp-progress-err" in response["lp-progress-fill"]["className"]
    assert response["lp-status-text"]["children"] == "Failed" and response["lp-stop-btn"]["disabled"] is True


def test_stop_asks_first_and_the_confirmation_sends_it_and_shows_stopping():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    assert call(app, "lp-confirm-stop", [("lp-stop-btn", "n_clicks", 1)]) == {"lp-confirm-stop": {"displayed": True}}
    assert client.stops == 0                                                    # nothing is sent before the answer
    response = call(app, "lp-stop-btn", [("lp-confirm-stop", "submit_n_clicks", 1)])
    assert client.stops == 1 and app.orchid_state.stop_requested == "r1"
    assert response["lp-stop-btn"]["children"] == "Stopping…" and response["lp-stop-btn"]["disabled"] is True
    header = call(app, "lp-run-name", [("lp-poll", "n_intervals", 2)])
    assert header["lp-stop-btn"]["children"] == "Stopping…"                    # and the next poll agrees


def test_stop_is_never_in_the_accent_colour():
    response = call(create_app(FakeClient("connected", make_run())), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert "lp-btn-primary" not in response["lp-stop-btn"]["className"]
    from pathlib import Path
    css = (Path(create_app.__code__.co_filename).resolve().parent / "assets" / "viewer.css").read_text()
    rule = css[css.index(".lp-btn.lp-btn-stop {"):]
    rule = rule[:rule.index("}")]
    assert "--danger" in rule and "--accent" not in rule


def test_a_phantom_click_does_nothing():
    client = FakeClient("connected", make_run())
    assert call(create_app(client), "lp-stop-btn", [("lp-confirm-stop", "submit_n_clicks", 0)]) == {}
    assert client.stops == 0


def test_the_stop_button_cannot_reach_a_lost_connection():
    client = FakeClient("disconnected", make_run())
    response = call(create_app(client), "lp-stop-btn", [("lp-confirm-stop", "submit_n_clicks", 1)])
    assert client.stops == 0 and icon_and_label(response["lp-stop-btn"]["children"])[1] == "Stop run…"
    assert response["lp-stop-btn"]["disabled"] is True


def test_the_rail_shows_the_position_and_the_latest_values():
    app, client = app_with_run()
    response = call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)])
    text = json.dumps(response["lp-rail-live"]["children"], ensure_ascii=False)
    labels = [item["props"]["children"][0]["props"]["children"] for item in response["lp-rail-live"]["children"][:2]]
    assert labels == ["x", "y"] and '"s"' in text and '7.000"' in text and '"2/4"' in text and "lp-reading-unit" in text
    stamp = response["lp-rail-seen"]["data"]
    assert call(app, "lp-rail-live", [("lp-poll", "n_intervals", 2)], [("lp-rail-seen", "data", stamp)]) == {}
    client.version += 1
    assert call(app, "lp-rail-live", [("lp-poll", "n_intervals", 3)], [("lp-rail-seen", "data", stamp)]) != {}


def test_the_structure_update_brings_the_schema():
    app, _ = app_with_run()
    response = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    assert response["lp-now"]["className"] == "lp-now" and response["lp-runinfo-sum"]["children"] == "sweep · 4 × 3"
    text = json.dumps(response["lp-rail-static"]["children"], ensure_ascii=False)
    for expected in ("my scan", "4 × 3 = 12 points", "1. x"):
        assert expected in text, expected
    assert "lp-rail-choose" not in response and "lp-readouts-choose" not in json.dumps(layout_of(app))   # no Choose


def readout_click(app, kind, name, names):
    """A click on a readout's × (kind "lp-hide-readout"), on an item of the "+N hidden" menu ("lp-show-readout") or on a
    readout's value ("lp-spark-readout")."""
    key = next(k for k in app.callback_map if "lp-rail-live.children@" in k)
    inputs = [[{"id": {"type": t, "name": n}, "property": "n_clicks", "value": 1 if (t, n) == (kind, name) else 0}
               for n in names.get(t, [])] for t in ("lp-hide-readout", "lp-show-readout", "lp-spark-readout")]
    changed = json.dumps({"name": name, "type": kind}, separators=(",", ":")) + ".n_clicks"
    reply = send(app, {"output": key, "outputs": {"id": "lp-rail-live", "property": "children"}, "inputs": inputs,
                       "state": [], "changedPropIds": [changed]})
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return json.dumps(reply.get_json()["response"]["lp-rail-live"]["children"], ensure_ascii=False)


def test_a_readouts_cross_hides_it_and_the_hidden_chip_brings_it_back():
    run = LiveRun(run_id="r1", kind="sweep", name="my scan", started=1000.0,
                  axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[ReadoutInfo("s", "scalar", unit="A"), ReadoutInfo("t", "scalar")])
    run.set_point((1,), {"s": 7.0, "t": 2.0})
    app = create_app(FakeClient("connected", run))
    app.orchid_state.sync()
    strip = json.dumps(call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)]), ensure_ascii=False)
    assert '"title": "Hide s"' in strip and "hidden" not in strip                        # a × per readout, no chip yet
    text = readout_click(app, "lp-hide-readout", "s", {"lp-hide-readout": ["s", "t"], "lp-show-readout": []})
    assert app.orchid_state.hidden_readouts == ["s"] and '"+1 hidden"' in text and '"Hide t"' in text
    text = readout_click(app, "lp-hide-readout", "t", {"lp-hide-readout": ["t"], "lp-show-readout": ["s"]})
    assert app.orchid_state.hidden_readouts == ["s", "t"] and '"+2 hidden"' in text and '"Show all"' in text
    assert "lp-now-group" in text                                                         # the line before it stays
    text = readout_click(app, "lp-show-readout", "t", {"lp-hide-readout": [], "lp-show-readout": ["s", "t", "*all*"]})
    assert app.orchid_state.hidden_readouts == ["s"] and '"Show all"' not in text           # one hidden: its own item only
    readout_click(app, "lp-hide-readout", "t", {"lp-hide-readout": ["t"], "lp-show-readout": ["s"]})
    text = readout_click(app, "lp-show-readout", "*all*", {"lp-hide-readout": [], "lp-show-readout": ["s", "t", "*all*"]})
    assert app.orchid_state.hidden_readouts == [] and "hidden" not in text


def two_readout_app():
    run = LiveRun(run_id="r1", kind="sweep", name="my scan", started=1000.0,
                  axes=[AxisInfo("x", 0, "V", np.arange(4.0))], readouts=[ReadoutInfo("s", "scalar", unit="A"), ReadoutInfo("t", "scalar")])
    for i in range(3):
        run.set_point((i,), {"s": float(i), "t": 2.0 * i})
    app = create_app(FakeClient("connected", run))
    app.orchid_state.sync()
    return app


def test_the_sparkline_sits_after_its_readout_and_a_click_on_another_value_moves_it():
    from orchid.live.viewer.page.strip import _rail_live
    from orchid.live.viewer.layout import LayoutStore

    app = two_readout_app()
    state = app.orchid_state

    def strip():
        return json.dumps(_rail_live(state.client.run, state), default=lambda o: o.to_plotly_json(), ensure_ascii=False)

    text = strip()
    assert text.index('"Hide s"') < text.index('"lp-spark"') < text.index('"Hide t"') and '"title": "s: the last 40 readings"' in text and "ov-now-followed" in text       # the first one
    text = readout_click(app, "lp-spark-readout", "t", {"lp-hide-readout": ["s", "t"], "lp-spark-readout": ["s", "t"]})
    assert state.spark_for() == "t" and text.index('"Hide t"') < text.index('"lp-spark"')                # now after t
    assert '"title": "t: the last 40 readings"' in text
    assert LayoutStore(state.store.directory).load("my scan").spark == "t"                                # remembered
    readout_click(app, "lp-hide-readout", "t", {"lp-hide-readout": ["s", "t"], "lp-spark-readout": ["s", "t"]})
    assert '"title": "s: the last 40 readings"' in strip()                       # t hidden: back to the first one shown


def test_without_a_run_the_now_strip_is_not_shown():
    layout = layout_of(create_app(FakeClient("disconnected")))
    assert find_component(layout, "lp-now")["className"] == "lp-now vev-hidden"


# ── events: selection, the log, the compare panel, the tabs, the chips ─

def make_monitor():
    run = LiveRun(run_id="m1", kind="monitor", name="mon", started=1000.0, readouts=[ReadoutInfo("s", "scalar", unit="A"), ReadoutInfo("u", "scalar")])
    for i in range(20):
        run.append(1000.0 + i, {"s": float(i), "u": -float(i)})
    run.add_event(1003.0, "Vg", 0.5, unit="V")
    run.add_event(1008.0, "RF", True)
    run.add_event(1012.0, "Vg", 0.9, unit="V")
    return run


def monitor_app():
    client = FakeClient("connected", make_monitor())
    app = create_app(client)
    app.orchid_state.sync()
    return app, client


def select_post(app, trigger, value, selection=None, mods=None, filter_key="all"):
    """One update_selection request; ``trigger`` is a component id (dict or str), ``value`` its new value."""
    run = app.orchid_state.client.run
    graphs = [{"id": {"type": "lp-graph", "index": p.id}, "property": "clickData", "value": None} for p in app.orchid_state.panels]
    rows = [{"id": {"type": "vev-row", "id": i}, "property": "n_clicks", "value": 0} for i in range(len(run.events))]
    clear = {"id": "vev-clear", "property": "n_clicks", "value": 0}
    for entry in graphs + rows + [clear]:
        if entry["id"] == trigger:
            entry["value"] = value
    prop = clear["property"] if trigger == "vev-clear" else next(e for e in graphs + rows if e["id"] == trigger)["property"]
    component = json.dumps(trigger, sort_keys=True, separators=(",", ":")) if isinstance(trigger, dict) else trigger
    key = next(k for k in app.callback_map if k.startswith("vev-selection."))
    body = {
        "output": key, "outputs": {"id": "vev-selection", "property": "data"},
        "inputs": [graphs, rows, clear],
        "state": [{"id": "vev-selection", "property": "data", "value": selection},
                  {"id": "vev-mods", "property": "data", "value": mods or {"shift": False}},
                  {"id": "vev-filter", "property": "value", "value": filter_key}],
        "changedPropIds": [f"{component}.{prop}"],
    }
    reply = send(app, body)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"].get("vev-selection", {}).get("data", "unchanged")


def strip_click(event_id, panel_id="line:s"):
    return {"points": [{"curveNumber": 1, "pointNumber": event_id, "customdata": event_id}]}


def panel_graph(app, index=0):
    return {"type": "lp-graph", "index": app.orchid_state.panels[index].id}


def test_clicking_a_marker_selects_that_event():
    app, _ = monitor_app()
    result = select_post(app, panel_graph(app), strip_click(1))
    assert result == {"run": "m1", "ids": [1], "anchor": 1}


def test_clicking_the_reading_itself_changes_nothing():
    app, _ = monitor_app()
    assert select_post(app, panel_graph(app), {"points": [{"x": 5.0, "y": 5.0}]}, {"run": "m1", "ids": [1], "anchor": 1}) == "unchanged"


def test_clicking_a_marker_again_deselects_it_and_id_zero_works():
    app, _ = monitor_app()
    first = select_post(app, panel_graph(app), strip_click(0))
    assert first["ids"] == [0]
    assert select_post(app, panel_graph(app), strip_click(0), first)["ids"] == []


def test_a_click_on_a_log_row_toggles_and_a_phantom_click_does_not():
    app, _ = monitor_app()
    assert select_post(app, {"type": "vev-row", "id": 2}, 1)["ids"] == [2]
    assert select_post(app, {"type": "vev-row", "id": 2}, 0) == "unchanged"


def test_shift_click_on_a_row_selects_the_range_from_the_anchor():
    app, _ = monitor_app()
    anchor = {"run": "m1", "ids": [0], "anchor": 0}
    result = select_post(app, {"type": "vev-row", "id": 2}, 1, anchor, {"shift": True})
    assert sorted(result["ids"]) == [0, 1, 2] and result["anchor"] == 2


def test_the_filter_decides_what_a_shift_range_covers():
    app, _ = monitor_app()
    anchor = {"run": "m1", "ids": [0], "anchor": 0}
    result = select_post(app, {"type": "vev-row", "id": 2}, 1, anchor, {"shift": True}, "num")        # events 0 and 2 are setpoints
    assert sorted(result["ids"]) == [0, 2]


def test_clear_and_a_selection_from_an_earlier_run():
    app, _ = monitor_app()
    assert select_post(app, "vev-clear", 1, {"run": "m1", "ids": [0, 1], "anchor": 1}) == {"run": "m1", "ids": [], "anchor": None}
    result = select_post(app, {"type": "vev-row", "id": 1}, 1, {"run": "old", "ids": [0, 2], "anchor": 2})
    assert result == {"run": "m1", "ids": [1], "anchor": 1}


def events_post(app, selection=None, filter_key="all", mode="settled", seen=None, theme="orchid", paused=False):
    return call(
        app, "vev-count",
        [("lp-poll", "n_intervals", 1), ("vev-selection", "data", selection), ("vev-filter", "value", filter_key),
         ("vev-mode", "value", mode), ("lp-theme-radio", "value", theme)],
        [("vev-seen", "data", seen), ("vev-paused", "data", paused)],
    )


def icon_and_label(children):
    """``(icon class, label)`` of a button's children as the browser receives them."""
    icon, label = children
    return icon["props"]["className"], label


def test_a_stopped_run_shows_a_check_and_the_glyph_buttons_are_icons_with_names():
    run = make_run()
    run.finish("stopped")
    response = call(create_app(FakeClient("connected", run)), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert icon_and_label(response["lp-stop-btn"]["children"]) == ("lp-icon lp-icon-check", "Stopped")
    app, _ = app_with_run()
    layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json(), ensure_ascii=False)
    assert "lp-icon lp-icon-plus" in layout                                             # + Add plot
    from orchid.live.viewer.page.plots import _panel_divs, _plot_list
    parts = json.dumps([_plot_list(app.orchid_state.client.run, app.orchid_state),
                        _panel_divs(app.orchid_state.client.run, app.orchid_state)],
                       default=lambda o: o.to_plotly_json(), ensure_ascii=False)
    assert parts.count("lp-icon lp-icon-dots") == len(app.orchid_state.panels)         # the ⋯ menu, drawn, once a plot
    rendered = layout + parts
    assert '"aria-label": "S map options"' in rendered
    assert not any(glyph in rendered for glyph in ("✕", "⏹", "＋", "«", "»"))


def text_of(component):
    return json.dumps(component, ensure_ascii=False)


def test_the_log_lists_the_events_newest_first_with_units_and_kinds():
    app, _ = monitor_app()
    response = events_post(app)
    assert response["vev-count"]["children"] == "3 entries"
    rows = text_of(response["vev-rows"]["children"])
    assert rows.index("0.9 V") < rows.index("ON") < rows.index("0.5 V")                    # newest first
    assert "setpoint" in rows and "enabled" in rows and "00:12.0" in rows
    assert response["vev-selbar"]["className"] == "vev-selbar vev-hidden" and response["vev-compare"]["className"] == "vev-cmp vev-hidden"


def test_the_filter_limits_the_log_but_not_the_selection():
    app, _ = monitor_app()
    selection = {"run": "m1", "ids": [1], "anchor": 1}                                      # the RF toggle
    response = events_post(app, selection, "num")
    assert response["vev-count"]["children"] == "2 entries"
    assert "ON" not in text_of(response["vev-rows"]["children"])
    assert response["vev-selnum"]["children"] == "1" and response["vev-selbar"]["className"] == "vev-selbar"


def test_selected_rows_are_marked_and_the_bar_counts_them():
    app, _ = monitor_app()
    response = events_post(app, {"run": "m1", "ids": [0, 2], "anchor": 2})
    assert text_of(response["vev-rows"]["children"]).count("vev-row-selected") == 2
    assert response["vev-selnum"]["children"] == "2"


def test_the_compare_panel_appears_with_two_selected_and_follows_the_mode():
    app, _ = monitor_app()
    one = events_post(app, {"run": "m1", "ids": [0], "anchor": 0})
    assert one["vev-compare"]["className"] == "vev-cmp vev-hidden"
    two = events_post(app, {"run": "m1", "ids": [2, 0], "anchor": 0})
    assert two["vev-compare"]["className"] == "vev-cmp" and two["vev-cmp-title"]["children"] == "Reading · s"
    text = text_of(two["vev-cmp-rows"]["children"])
    assert text.index("3.0s") < text.index("12.0s") and "+" in text                      # time order; the reading rises
    event_mode = events_post(app, {"run": "m1", "ids": [2, 0], "anchor": 0}, mode="event")
    assert text_of(event_mode["vev-cmp-rows"]["children"]) != text


def test_nothing_is_rebuilt_while_nothing_changed():
    app, _ = monitor_app()
    first = events_post(app)
    assert events_post(app, seen=first["vev-seen"]["data"]) == {}


def test_a_sweep_has_an_empty_log():
    app, _ = app_with_run()
    response = events_post(app)
    assert response["vev-count"]["children"] == "0 entries"


def test_the_events_card_is_there_for_monitors_only():
    app, _ = monitor_app()
    assert call(app, "lp-rail-events", [("lp-structure", "data", "x")]) == {"lp-rail-events": {"className": "ov-card lp-events-card"}}
    sweep, _ = app_with_run()
    assert call(sweep, "lp-rail-events", [("lp-structure", "data", "x")])["lp-rail-events"]["className"].endswith("vev-hidden")


def test_a_monitors_now_card_has_its_readouts_and_no_controllers_or_events():
    app, client = monitor_app()
    text = json.dumps(call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)])["lp-rail-live"]["children"])
    assert '"s"' in text and '"u"' in text and "lp-dir-chip" not in text and "Recent events" not in text


def figures_post(app, selection=None, width=900):
    state = app.orchid_state
    ids = [p.id for p in state.panels]
    response = figures_request(app, ids, structure=f"m1|{state.structure_version}", selection=selection, width=width)
    return {pid: response[pattern_key("lp-graph", pid)]["figure"] for pid in ids}


def test_selected_events_get_guides_on_every_monitor_plot_and_chips_on_the_top_one_only():
    app, _ = monitor_app()
    figures = figures_post(app, {"run": "m1", "ids": [0, 2], "anchor": 2})
    assert list(figures) == ["line:s", "line:u"]
    for figure in figures.values():
        assert len([s for s in figure["layout"]["shapes"] if s.get("name") == "event-guide"]) == 2
    chips = {k: [a for a in f["layout"].get("annotations", []) if a.get("name") == "event-chip"] for k, f in figures.items()}
    assert len(chips["line:s"]) == 2 and chips["line:u"] == []


def test_a_selection_from_another_run_draws_nothing():
    app, _ = monitor_app()
    figures = figures_post(app, {"run": "other", "ids": [0, 2], "anchor": 2})
    assert all(not [s for s in f["layout"]["shapes"] if s.get("name") == "event-guide"] for f in figures.values())


def test_the_log_holds_still_while_the_pointer_is_on_it_but_a_click_shows_at_once():
    app, client = monitor_app()
    stamp = events_post(app)["vev-seen"]["data"]
    client.run.add_event(1015.0, "Vg", 1.0, unit="V")
    assert events_post(app, seen=stamp, paused=True) == {}                   # a new event does not move the rows
    assert events_post(app, seen=stamp, paused=False)["vev-count"]["children"] == "4 entries"
    clicked = events_post(app, {"run": "m1", "ids": [0], "anchor": 0}, seen=stamp, paused=True)
    assert clicked["vev-selnum"]["children"] == "1"
    filtered = events_post(app, None, "num", seen=stamp, paused=True)
    assert filtered["vev-count"]["children"] == "3 entries"                  # and the new event is there once the list is rebuilt


def test_monitor_plots_hide_the_modebar_because_they_cannot_be_zoomed():
    app, _ = monitor_app()
    layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json())
    assert '"displayModeBar": false' in layout
    sweep, _ = app_with_run()
    assert '"displayModeBar"' not in json.dumps(sweep.server.test_client().get("/_dash-layout").get_json())


# ── the left rail ─────────────────────────────────────────────────────

def test_the_page_is_the_sidebar_then_the_now_strip_the_toolbar_and_the_plots_with_no_right_column():
    app, _ = app_with_run()
    layout = json.dumps(app.server.test_client().get("/_dash-layout").get_json())
    for expected in ("lp-left", "lp-add", "lp-reset", "lp-builder", "lp-plot-list", "lp-layout-current"):
        assert f'"id": "{expected}"' in layout, expected
    assert '"id": "lp-rail"' not in layout and "lp-right-toggle" not in layout and "lp-columns" not in layout
    assert (layout.index('"id": "lp-left"') < layout.index('"id": "lp-now"') < layout.index('"id": "lp-layout-current"')
            < layout.index('"id": "lp-plots"'))                                        # the picker on the Now strip's row
    assert "lp-plot-count" not in layout and "lp-plot-toolbar" not in layout
    assert layout.index('"id": "lp-plot-list"') < layout.index('"id": "lp-rail-static"') < layout.index('"id": "lp-rail-events"')


# ── readings ──────────────────────────────────────────────────────────

def test_a_reading_is_one_span_per_part_so_its_digits_stay_put():
    from orchid.live.viewer.page.strip import _reading_spans
    from orchid.live.viewer.rail import Reading

    spans = [c.to_plotly_json()["props"] for c in _reading_spans(Reading("\u2007\u22123.50", "mV", "\u20077/41"))]
    assert [s["className"] for s in spans] == ["lp-reading-num", "lp-reading-unit", "lp-reading-count"]
    number = [c.to_plotly_json()["props"] for c in spans[0]["children"]]
    assert [n["children"] for n in number] == ["\u2007", "\u2212", "3.50"] and number[1]["className"] == "lp-reading-sign"
    assert [c.to_plotly_json()["props"]["className"] for c in _reading_spans("—")] == ["lp-reading-num"]


def test_the_appearance_menu_closes_when_you_turn_elsewhere():
    from pathlib import Path

    script = (Path(create_app.__code__.co_filename).resolve().parent / "assets" / "viewer.js").read_text()
    assert "details.lp-appearance[open]" in script
    assert "addEventListener('pointerdown', function (e) { closeMenus(e.target); }, true)" in script
    assert "addEventListener('focusin', function (e) { closeMenus(e.target); })" in script
    assert "Esc closes the menu first" in script


def test_the_plot_list_names_each_plot_and_says_what_it_is():
    app, _ = app_with_run()
    app.orchid_state.add("line", "s", "axis:x")
    response = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    text = text_of(response["lp-plot-list"]["children"])
    assert "S map" in text and "Line cut" in text and "Heatmap · y × x" in text and "Line · x" in text
    assert text.count('"data-target"') == 2 and pattern_key("lp-card", "heatmap:s").replace('"', '\\"') in text
    for kind in ("lp-edit", "lp-dup", "lp-remove"):                                    # each row has the plot's ⋯ menu
        assert text.count(f'"type": "{kind}"') == 2, kind
    assert '"aria-label": "S map options"' in text


def test_a_card_is_its_title_subtitle_and_plot_with_no_menu_and_no_colour_map_chip():
    from orchid.live.viewer.page.plots import _panel_chip, _panel_divs
    from orchid.live.viewer.themes import THEMES

    app, client = app_with_run()
    state = app.orchid_state
    heatmap = state.panels[0]
    state.update(heatmap.id, "heatmap", "s", heatmap.x, heatmap.y, colormap="RdBu", centre=True)
    cards = json.dumps(_panel_divs(client.run, state), default=lambda o: o.to_plotly_json(), ensure_ascii=False)
    assert "lp-menu" not in cards and "lp-edit" not in cards and "ov-plot-title-btn" in cards
    assert "ov-plot-sub" not in cards and "lp-sub" not in cards                         # no description under the title
    assert '"title": "S map — s · y × x\\nClick to show it in the Plots list"' in cards   # it is the title's tooltip
    assert _panel_chip(client.run, state.panels[0], THEMES["orchid"]) is None           # the colour bar says it


def test_an_empty_plot_list_says_so():
    app, _ = app_with_run()
    state = app.orchid_state
    for panel in state.panels:
        state.remove(panel.id)
    response = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    assert "No plots yet." in text_of(response["lp-plot-list"]["children"])


def test_the_sidebar_is_always_open_with_nothing_to_fold_it():
    app, _ = app_with_run()
    layout = layout_of(app)
    assert find_component(layout, "lp-left")["className"] == "lp-left"
    text = json.dumps(layout)
    for gone in ("lp-left-toggle", "lp-add-mini", "lp-left-pref", "lp-win-width", "lp-left-collapsed"):
        assert gone not in text, gone


def find_component(node, component_id):
    """The first component with this id in a Dash layout (as JSON)."""
    if isinstance(node, dict):
        if node.get("props", {}).get("id") == component_id:
            return node["props"]
        for value in node.values():
            found = find_component(value, component_id)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = find_component(value, component_id)
            if found is not None:
                return found
    return None


def layout_of(app):
    return app.server.test_client().get("/_dash-layout").get_json()


def test_the_first_page_already_shows_the_right_cards():
    sweep, _ = app_with_run()
    layout = layout_of(sweep)
    assert find_component(layout, "lp-rail-events")["className"] == "ov-card lp-events-card vev-hidden"
    text = json.dumps(layout, ensure_ascii=False)
    assert '"Run info"' in text and "ov-runinfo" in text                                     # Run info, folded (no open)
    assert '"open": true' not in json.dumps(find_component(layout, "lp-rail-static"))
    assert text.index('"Plots"') < text.index('"Run info"') < text.index('"Events"')
    monitor, _ = monitor_app()
    layout = layout_of(monitor)
    assert find_component(layout, "lp-rail-events")["className"] == "ov-card lp-events-card"
    events = json.dumps(find_component(layout, "lp-rail-events"))
    assert '"data-card": "events"' in events and '"data-folded"' not in events                     # Events starts open


def test_the_first_page_without_a_run_has_no_now_strip_and_no_events():
    layout = layout_of(create_app(FakeClient("disconnected")))
    assert find_component(layout, "lp-now")["className"] == "lp-now vev-hidden"
    assert find_component(layout, "lp-rail-events")["className"] == "ov-card lp-events-card vev-hidden"


def test_the_first_page_has_the_cards_in_their_places_already():
    app, _ = app_with_run()
    app.orchid_state.add("line", "s", "axis:x")
    layout = layout_of(app)
    assert find_component(layout, "lp-plots")["style"]["--ov-rows"] == "2"
    assert find_component(layout, {"type": "lp-card", "index": "heatmap:s"})["style"] == {"gridRow": "1 / 3", "gridColumn": "1 / 5"}
    slots = find_component(layout, "lp-slots")["children"]
    assert len(slots) == 1 and slots[0]["props"]["className"] == "ov-slot-empty"          # Main + 2 right has 3 slots


def test_a_slider_row_is_one_short_line_with_latest_explained_on_hover():
    from orchid.live.viewer.page.plots import _control_bar

    app, client = app_with_run()
    panel = app.orchid_state.add("line", "s", "axis:x")
    (bar,) = _control_bar(client.run, panel)
    (row,) = bar.children
    name, slider, value, follow, *_ = row.children
    assert (name.children, value.className) == ("y", "ov-num ov-control-value")
    assert follow.title == "Follow the latest row" and follow.children[0].options == [{"label": "Latest", "value": "latest"}]


def test_the_sparkline_has_no_label_and_says_what_it_is_on_hover():
    from orchid.live.viewer.page.strip import _rail_live

    app, client = app_with_run()
    for i in range(3):
        client.run.set_point((i, 0), {"s": float(i)})
    text = json.dumps(_rail_live(client.run, app.orchid_state), default=lambda o: o.to_plotly_json(), ensure_ascii=False)
    assert "lp-spark" in text and "last 40 points" not in text
    assert '"title": "s: the last 40 readings"' in text


def test_the_now_card_and_the_layout_tile_share_one_row():
    app, _ = app_with_run()

    def by_class(node, name):
        if isinstance(node, dict):
            if node.get("props", {}).get("className") == name:
                return node["props"]
            node = list(node.values())
        for value in node if isinstance(node, list) else []:
            found = by_class(value, name)
            if found is not None:
                return found
        return None

    top = by_class(layout_of(app), "ov-topbar")
    assert [c["props"].get("id") for c in top["children"]] == ["lp-now", "lp-layout-menu"]      # one row: Now, then the tile
    tile = json.dumps(top["children"][1], ensure_ascii=False)
    assert '"children": "Layout", "className": "ov-layout-tile-label"' in tile and "lp-icon lp-icon-chevron" in tile


def test_the_closed_theme_menu_shows_the_chosen_themes_swatches():
    from orchid.live.viewer.themes import THEMES

    app = create_app(FakeClient("disconnected"))
    reply = call(app, "lp-root", [("lp-theme-radio", "value", "orchid-dark")])
    assert reply["lp-root"]["className"] == "theme-orchid-dark"
    colours = [s["props"]["style"]["backgroundColor"] for s in reply["lp-theme-swatches"]["children"]]
    assert colours == THEMES["orchid-dark"]["swatches"]
