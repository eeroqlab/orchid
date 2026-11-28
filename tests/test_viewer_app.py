"""The Dash layer, driven through Flask's test client: layout, header texts, panels and figures as the
browser would ask for them. (How it looks was checked by hand in a browser.)"""

import json

import numpy as np
import pytest

from orchid.endpoint.state import AxisInfo, LiveRun, ReadoutInfo
from orchid.viewer.app import create_app


class FakeClient:
    def __init__(self, connection="connected", run=None):
        self.connection, self.run, self.error, self.info = connection, run, None, {}
        self.version, self.last_update = 1, None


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
    return post(app, key, outputs, inputs, state)


def test_the_page_is_served_with_the_chosen_theme():
    app = create_app(FakeClient(), theme="t1000")
    client = app.server.test_client()
    assert client.get("/").status_code == 200
    layout = json.dumps(client.get("/_dash-layout").get_json())
    assert "theme-t1000" in layout and "lp-stop" not in layout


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
    first = call(app, "lp-plots", [("lp-poll", "n_intervals", 1)], [("lp-structure", "data", "idle")])
    assert first["lp-structure"]["data"] == "r1|heatmap:s"
    assert "lp-graph" in json.dumps(first["lp-plots"]["children"])
    again = call(app, "lp-plots", [("lp-poll", "n_intervals", 2)], [("lp-structure", "data", "r1|heatmap:s")])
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
