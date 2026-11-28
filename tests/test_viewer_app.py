"""The Dash layer, driven through Flask's test client: layout, header texts, panels and figures as the
browser would ask for them. (How it looks was checked by hand in a browser.)"""

import json

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.viewer.app import create_app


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


def post(app, key, outputs, inputs, state=()):
    """One callback request as the browser sends it; returns the ``response`` part of the reply."""
    body = {
        "output": key,
        "outputs": outputs,
        "inputs": [{"id": i, "property": p, "value": v} for i, p, v in inputs],
        "state": [{"id": i, "property": p, "value": v} for i, p, v in state],
        "changedPropIds": [f"{inputs[0][0]}.{inputs[0][1]}"],
    }
    reply = app.server.test_client().post("/_dash-update-component", json=body)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


def call(app, first_output, inputs, state=()):
    """Post to the callback whose outputs include ``first_output``, with all of its (plain) outputs."""
    key = next(k for k in app.callback_map if k.lstrip(".").startswith(first_output + "."))
    spec = app.callback_map[key]["output"]
    outputs = [{"id": o.component_id, "property": o.component_property} for o in (spec if isinstance(spec, list) else [spec])]
    return post(app, key, outputs if len(outputs) > 1 else outputs[0], inputs, state)


def test_the_page_is_served_with_the_chosen_theme():
    app = create_app(FakeClient(), theme="t1000")
    client = app.server.test_client()
    assert client.get("/").status_code == 200
    layout = json.dumps(client.get("/_dash-layout").get_json())
    assert "theme-t1000" in layout and "lp-stop-btn" in layout and "lp-rail" in layout


def test_an_unknown_theme_is_refused():
    with pytest.raises(ValueError, match="unknown theme"):
        create_app(FakeClient(), theme="neon")


def test_the_header_shows_the_run_and_where_it_is_saved():
    response = call(create_app(FakeClient("connected", make_run())), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-run-name"]["children"] == "my scan"
    assert response["lp-status-text"]["children"] == "Running"
    assert "lp-dot-pulse" in response["lp-dot"]["className"]
    assert json.dumps(response["lp-data-info"]["children"]).count("my_scan") == 1
    assert response["lp-notice-slot"]["children"] == []


def test_the_header_of_an_idle_viewer_says_how_to_connect():
    response = call(create_app(FakeClient("disconnected")), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-status-text"]["children"] == "Not connected"
    assert "bench.serve()" in json.dumps(response["lp-notice-slot"]["children"])


def test_panels_are_rebuilt_only_when_the_run_or_its_panel_set_changed():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    first = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    assert first["lp-structure"]["data"] == "r1|1"
    assert "lp-graph" in json.dumps(first["lp-plots"]["children"])
    assert first["lp-plots"]["className"] == "lp-plots-grid lp-cols-2" and first["lp-columns"]["value"] == 2
    again = call(app, "lp-plots", [("lp-poll", "n_intervals", 2), ("lp-tick", "data", 0)], [("lp-structure", "data", "r1|1")])
    assert again == {}                                      # nothing to send


def test_figures_are_sent_when_the_data_changed_and_skipped_when_it_did_not():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    key = next(k for k in app.callback_map if "lp-seen" in k and "lp-graph" in k)
    graph = {"type": "lp-graph", "index": "heatmap:s"}
    graph_key = json.dumps(graph, sort_keys=True, separators=(",", ":"))

    def ask(seen):
        return post(
            app, key, [[{"id": graph, "property": "figure"}], {"id": "lp-seen", "property": "data"}],
            [("lp-poll", "n_intervals", 1), ("lp-structure", "data", "r1|heatmap:s"), ("lp-theme-radio", "value", "orchid")],
            [("lp-seen", "data", seen)],
        )

    sent = ask(None)
    figure = sent[graph_key]["figure"]
    assert figure["data"][0]["type"] == "heatmap" and figure["layout"]["paper_bgcolor"]
    assert ask(sent["lp-seen"]["data"]) == {}                   # same data, same theme: nothing to send
    client.version += 1                                          # something arrived
    assert ask(sent["lp-seen"]["data"]) != {}


def test_an_idle_page_with_no_panels_gets_no_figures_and_no_error():
    app = create_app(FakeClient("disconnected"))
    key = next(k for k in app.callback_map if "lp-seen" in k and "lp-graph" in k)
    response = post(app, key, [[], {"id": "lp-seen", "property": "data"}],
                    [("lp-poll", "n_intervals", 1), ("lp-structure", "data", "idle"), ("lp-theme-radio", "value", "orchid")],
                    [("lp-seen", "data", None)])
    assert response == {}



# ── the builder, the toolbar and the sliders ──────────────────────────

def edit_key(app):
    return next(k for k in app.callback_map if "lp-draft.data" in k and "lp-tick.data" in k)


def act(app, trigger, draft=None, tick=0, values=None, panels=()):
    """One edit_layout request. ``trigger`` is the prop id that changed; ``values`` its new value."""
    state = app.orchid_state
    ids = [p.id for p in state.panels] if panels == () else panels
    def pattern(kind, prop, value=0):
        return [{"id": {"type": kind, "index": i}, "property": prop, "value": value} for i in ids]
    fields = []
    if draft and draft.get("kind"):
        from orchid.viewer.builder import field_names
        fields = [{"id": {"type": "lp-field", "name": n}, "property": "value", "value": draft.get(n)} for n in field_names(draft["kind"])]
    buttons = [{"id": {"type": "lp-bbtn", "name": n}, "property": "n_clicks", "value": 0} for n in ("apply", "cancel")]
    inputs = [
        {"id": "lp-add", "property": "n_clicks", "value": 0}, pattern("lp-edit", "n_clicks"), pattern("lp-remove", "n_clicks"),
        fields, buttons, {"id": "lp-columns", "property": "value", "value": state.columns},
        {"id": "lp-reset", "property": "n_clicks", "value": 0},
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
        "output": "..lp-draft.data...lp-tick.data..",
        "outputs": [{"id": "lp-draft", "property": "data"}, {"id": "lp-tick", "property": "data"}],
        "inputs": inputs,
        "state": [{"id": "lp-draft", "property": "data", "value": draft}, {"id": "lp-tick", "property": "data", "value": tick}],
        "changedPropIds": [changed],
    }
    reply = app.server.test_client().post("/_dash-update-component", json=body)
    assert reply.status_code == 200, reply.get_data(as_text=True)
    response = reply.get_json()["response"]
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
    bad = {"target": "new", "kind": "line", "readout": "ghost", "x": "x", "y": None, "window": 0}
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft=bad, values=1)
    assert "not in this run" in draft["error"] and tick == "unchanged"


def test_cancel_closes_the_form_without_changes():
    app, _ = app_with_run()
    count = len(app.orchid_state.panels)
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "cancel"}, "n_clicks"),
                      draft={"target": "new", "kind": "line", "readout": "s", "x": "x", "y": None, "window": 0}, values=1)
    assert draft is None and len(app.orchid_state.panels) == count


def test_edit_opens_the_draft_of_that_panel_and_apply_updates_it_in_place():
    app, _ = app_with_run()
    state = app.orchid_state
    target = state.panels[0].id
    draft, _ = act(app, ({"type": "lp-edit", "index": target}, "n_clicks"), values=1)
    assert draft["target"] == target and draft["kind"] == "heatmap"
    draft["kind"], draft["y"] = "line", None
    draft, tick = act(app, ({"type": "lp-bbtn", "name": "apply"}, "n_clicks"), draft={**draft, "x": "x"}, values=1)
    assert state.panels[0].id == target and state.panels[0].kind == "line"


def test_changing_a_field_updates_the_draft():
    app, _ = app_with_run()
    draft, _ = act(app, ("lp-add", "n_clicks"), values=1)
    changed, _ = act(app, ({"type": "lp-field", "name": "kind"}, "value"), draft=draft, values="heatmap")
    assert changed["kind"] == "heatmap" and changed["y"] is not None


def test_remove_drops_the_panel_and_ticks():
    app, _ = app_with_run()
    state = app.orchid_state
    victim = state.panels[0].id
    draft, tick = act(app, ({"type": "lp-remove", "index": victim}, "n_clicks"), values=1)
    assert state.panels == [] and tick == 1 and draft == "unchanged"


def test_columns_and_reset():
    app, _ = app_with_run()
    state = app.orchid_state
    _, tick = act(app, ("lp-columns", "value"), values=1)
    assert state.columns == 1 and tick == 1
    state.remove(state.panels[0].id)
    _, tick = act(app, ("lp-reset", "n_clicks"), values=1)
    assert len(state.panels) == 1 and tick == 1


def test_add_without_a_run_explains_instead_of_failing():
    app = create_app(FakeClient("connected"))
    draft, _ = act(app, ("lp-add", "n_clicks"), values=1)
    assert draft["target"] == "none" and "Start a run" in draft["error"]


def slider_post(app, which, key, value):
    state = app.orchid_state
    if which == "follow":
        k = next(k for k in app.callback_map if "lp-sliderbox" in k)
        outputs = [{"id": {"type": "lp-sliderbox", **key}, "property": "className"},
                   {"id": {"type": "lp-slider", **key}, "property": "value"}]
        inputs = [{"id": {"type": "lp-follow", **key}, "property": "value", "value": value}]
        changed = json.dumps({"type": "lp-follow", **key}, sort_keys=True, separators=(",", ":")) + ".value"
    else:
        k = next(k for k in app.callback_map if "lp-sink" in k)
        outputs = [{"id": {"type": "lp-sink", **key}, "property": "children"}]
        inputs = [{"id": {"type": "lp-slider", **key}, "property": "value", "value": value}]
        changed = json.dumps({"type": "lp-slider", **key}, sort_keys=True, separators=(",", ":")) + ".value"
    reply = app.server.test_client().post("/_dash-update-component", json={
        "output": k, "outputs": outputs if len(outputs) > 1 else outputs[0], "inputs": inputs, "state": [], "changedPropIds": [changed],
    })
    assert reply.status_code == 200, reply.get_data(as_text=True)
    return reply.get_json()["response"]


def test_unfollowing_pins_where_the_latest_point_is_and_following_again_releases():
    app, _ = app_with_run()
    state = app.orchid_state
    panel = state.add("line", "s", ["x"])                       # y is free; the latest point is at y index 2
    key = {"panel": panel.id, "axis": "y"}
    response = slider_post(app, "follow", key, [])
    box = json.dumps({"type": "lp-sliderbox", **key}, sort_keys=True, separators=(",", ":"))
    slider = json.dumps({"type": "lp-slider", **key}, sort_keys=True, separators=(",", ":"))
    assert response[box] == {"className": "lp-slice-slider"} and response[slider] == {"value": 2}
    assert state.panel(panel.id).slices == {"y": 2}
    slider_post(app, "slider", key, 1)
    assert state.panel(panel.id).slices == {"y": 1}
    response = slider_post(app, "follow", key, ["latest"])
    assert response[box] == {"className": "lp-slice-slider lp-following"} and slider not in response
    assert state.panel(panel.id).slices == {}


def test_a_slider_that_is_following_does_not_pin():
    app, _ = app_with_run()
    state = app.orchid_state
    panel = state.add("line", "s", ["x"])
    slider_post(app, "slider", {"panel": panel.id, "axis": "y"}, 1)
    assert state.panel(panel.id).slices == {}


# ── progress, Stop and the rail ───────────────────────────────────────

def test_the_header_shows_progress_and_an_enabled_stop_while_a_run_is_going():
    response = call(create_app(FakeClient("connected", make_run())), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-progress-text"]["children"].startswith("1 / 12 points · 8%")
    assert response["lp-progress-fill"]["style"] == {"width": "8.3%"}
    assert response["lp-stop-btn"] == {"children": "⏹ Stop", "disabled": False, "className": "lp-btn lp-btn-stop"}


def test_an_idle_viewer_has_no_progress_and_a_disabled_stop():
    response = call(create_app(FakeClient("disconnected")), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert response["lp-progress-text"]["children"] == "—" and response["lp-progress-fill"]["style"] == {"width": "0.0%"}
    assert response["lp-stop-btn"]["disabled"] is True


def test_a_failed_run_colours_the_progress_bar():
    run = make_run()
    run.finish("error")
    response = call(create_app(FakeClient("connected", run)), "lp-run-name", [("lp-poll", "n_intervals", 1)])
    assert "lp-progress-err" in response["lp-progress-fill"]["className"]
    assert response["lp-status-text"]["children"] == "Failed" and response["lp-stop-btn"]["disabled"] is True


def test_one_click_on_stop_sends_it_and_shows_stopping():
    client = FakeClient("connected", make_run())
    app = create_app(client)
    response = call(app, "lp-stop-btn", [("lp-stop-btn", "n_clicks", 1)])
    assert client.stops == 1 and app.orchid_state.stop_requested == "r1"
    assert response["lp-stop-btn"]["children"] == "Stopping…" and response["lp-stop-btn"]["disabled"] is True
    header = call(app, "lp-run-name", [("lp-poll", "n_intervals", 2)])
    assert header["lp-stop-btn"]["children"] == "Stopping…"                    # and the next poll agrees


def test_a_phantom_click_does_nothing():
    client = FakeClient("connected", make_run())
    assert call(create_app(client), "lp-stop-btn", [("lp-stop-btn", "n_clicks", 0)]) == {}
    assert client.stops == 0


def test_the_stop_button_cannot_reach_a_lost_connection():
    client = FakeClient("disconnected", make_run())
    response = call(create_app(client), "lp-stop-btn", [("lp-stop-btn", "n_clicks", 1)])
    assert client.stops == 0 and response["lp-stop-btn"]["children"] == "⏹ Stop" and response["lp-stop-btn"]["disabled"] is True


def test_the_rail_shows_the_position_and_the_latest_values():
    app, client = app_with_run()
    response = call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)])
    text = json.dumps(response["lp-rail-live"]["children"], ensure_ascii=False)
    assert "Now" in text and "Readouts" in text and "7 A" in text and "1 V · 2/4" in text
    stamp = response["lp-rail-seen"]["data"]
    assert call(app, "lp-rail-live", [("lp-poll", "n_intervals", 2)], [("lp-rail-seen", "data", stamp)]) == {}
    client.version += 1
    assert call(app, "lp-rail-live", [("lp-poll", "n_intervals", 3)], [("lp-rail-seen", "data", stamp)]) != {}


def test_the_structure_update_brings_the_rail_with_the_schema_and_the_readout_choice():
    app, _ = app_with_run()
    response = call(app, "lp-plots", [("lp-poll", "n_intervals", 1), ("lp-tick", "data", 0)], [("lp-structure", "data", "idle")])
    assert response["lp-rail"]["className"] == "lp-rail"
    text = json.dumps(response["lp-rail-static"]["children"], ensure_ascii=False)
    for expected in ("Measurement", "my scan", "4 × 3 = 12 points", "1. x", "Choose readouts shown", "lp-rail-show"):
        assert expected in text, expected


def test_choosing_readouts_hides_the_others_from_the_rail_and_remembers_it():
    app, _ = app_with_run()
    call(app, "lp-rail-sink", [("lp-rail-show", "value", [])])
    assert app.orchid_state.hidden_readouts == ["s"]
    response = call(app, "lp-rail-live", [("lp-poll", "n_intervals", 1)], [("lp-rail-seen", "data", None)])
    assert "All scalar readouts are hidden." in json.dumps(response["lp-rail-live"]["children"])
    call(app, "lp-rail-sink", [("lp-rail-show", "value", ["s"])])
    assert app.orchid_state.hidden_readouts == []


def test_without_a_run_the_rail_is_not_shown():
    layout = json.dumps(create_app(FakeClient("disconnected")).server.test_client().get("/_dash-layout").get_json())
    assert '"id": "lp-rail", "className": ""' in layout or '"className": "", "id": "lp-rail"' in layout
