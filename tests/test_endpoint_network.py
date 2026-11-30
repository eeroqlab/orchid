"""The endpoint over a real WebSocket on localhost: bench.serve(), the token, replay, reconnecting,
Stop from a viewer, slow viewers and shutdown."""

import asyncio
import contextlib
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

from orchid import TrailingDim
from orchid import (
    Bench, ExperimentRunner, MonitorProcedure, Procedure, Sweep, WriteMode,
)
from orchid.endpoint.client import LiveClient
from orchid.endpoint.protocol import decode, encode
from orchid.endpoint.server import EndpointError, default_port, read_token, token_path
from orchid.vault import open_run

FREQ = np.linspace(4e9, 8e9, 5)
MODES = [WriteMode.POINTWISE, WriteMode.SWEEPWISE, WriteMode.PLANEWISE, WriteMode.ALL]
GRID = [Sweep("x", [1.0, 2.0, 3.0]), Sweep("y", [10.0, 20.0, 30.0, 40.0])]


@pytest.fixture(autouse=True)
def orchid_home(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHID_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ORCHID_PORT", raising=False)


@pytest.fixture
def served(tmp_path):
    """A bench that is serving on a free port; stops serving afterwards."""
    benches = []

    def start(name="data", **options):
        bench = make_bench(tmp_path / name)
        bench.serve(port=options.pop("port", 0), batch_interval=0.01, **options)
        benches.append(bench)
        return bench

    yield start
    for bench in benches:
        bench.stop_serving()


def make_bench(root, fail_after=None, big=False):
    state = dict.fromkeys("xyzg", 0.0)
    reads = {"n": 0}
    bench = Bench(data_root=root)
    for name in state:
        bench.add_controller(
            name, get_func=lambda n=name: state[n], set_func=lambda v, n=name: state.__setitem__(n, v), unit="V",
        )

    def scalar():
        reads["n"] += 1
        if fail_after is not None and reads["n"] > fail_after:
            raise RuntimeError("instrument gone")
        return state["x"] * 100 + state["y"] + state["z"] * 0.25 + 1

    bench.add_readout("s", kind="scalar", unit="A", get_func=scalar)
    bench.add_readout("tr", kind="trace", shape=(5,), unit="dB",
                      trailing_dims=[TrailingDim("freq", unit="Hz", values=FREQ)],
                      get_func=lambda: np.arange(5.0) + state["x"] * 10 + state["y"] + 1)
    bench.add_readout("img", kind="image", shape=(3, 5), unit="a.u.", trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])],
                      get_func=lambda: np.full((3, 5), state["x"] + state["y"] + 1.0))
    if big:
        bench.add_readout("vna", kind="image", shape=(3, 1601), trailing_dims=[TrailingDim("component", values=["f", "mag", "phase"])],
                          get_func=lambda: np.full((3, 1601), state["x"] + state["y"] + 1.0))
    return bench


def follow(bench, **options):
    client = LiveClient(bench._server.url, **options).start()
    assert client.wait(lambda c: c.connection == "connected", 10), client.error
    return client


def finished(client):
    return client.wait(lambda c: c.run is not None and c.run.status is not None, 15)


def assert_same(run, vault):
    for name in run.readouts:
        np.testing.assert_array_equal(run.data(name), vault.values(name), err_msg=name)
    assert run.shape == vault.shape and not run.out_of_sync


def scan(bench, sweeps=None, after=None, readouts=("s", "tr", "img"), runner=None, name="p", **options):
    proc = Procedure(name=name, bench=bench, sweeps=sweeps or GRID, readouts=list(readouts),
                     after_point=after, **options)
    (runner or ExperimentRunner(use_experiment_id=False)).run(proc, save_plot=False)
    return open_run(bench.data_root / name)


# ── raw protocol client, to look at what the server sends ─────────────

@contextlib.contextmanager
def raw(server, token=None, hello=True, role="viewer", **kwargs):
    with connect(server.url, **kwargs) as connection:
        if hello:
            connection.send(encode("hello", token=token or read_token(), role=role))
        yield connection


def receive(connection, timeout=5.0):
    return decode(connection.recv(timeout=timeout))


class TestServing:
    def test_serve_starts_a_server_and_stop_serving_ends_it(self, served):
        bench = served()
        server = bench._server

        assert server.port > 0 and server.url == f"ws://127.0.0.1:{server.port}" and server.running
        assert bench._publisher is server.publisher

        bench.stop_serving()
        assert not server.running and bench._publisher is None and bench._server is None
        bench.serve(port=server.port, batch_interval=0.01)       # and it can start again
        assert bench._server.running

    def test_serving_twice_returns_the_same_server(self, served):
        bench = served()

        assert bench.serve(port=0) is bench._server and bench._server.running

    def test_a_second_bench_cannot_take_the_same_port(self, served):
        first = served("a")
        other = make_bench(first.data_root.parent / "b")

        with pytest.raises(EndpointError, match=f"port {first._server.port}.*already"):
            other.serve(port=first._server.port)
        assert other._server is None and other._publisher is None

    def test_a_stopped_port_is_free_again(self, served):
        first = served("a")
        port = first._server.port
        first.stop_serving()
        other = served("b", port=port)

        assert other._server.port == port

    def test_default_port_and_environment_override(self, monkeypatch):
        assert default_port() == 8765
        monkeypatch.setenv("ORCHID_PORT", "9123")
        assert default_port() == 9123
        for bad in ("abc", "0", "70000", "-1"):
            monkeypatch.setenv("ORCHID_PORT", bad)
            with pytest.raises(EndpointError, match="ORCHID_PORT"):
                default_port()

    def test_the_token_is_created_once_and_kept_private(self, served):
        served()
        first = token_path().read_text().strip()

        assert len(first) >= 32 and read_token() == first
        if sys.platform != "win32":
            assert token_path().stat().st_mode & 0o077 == 0
        served("again")
        assert token_path().read_text().strip() == first

    def test_a_given_token_is_used_and_not_saved(self, served):
        bench = served(token="my-secret")

        assert bench._server.token == "my-secret" and not token_path().exists()

    def test_reading_a_missing_token_explains_what_to_do(self):
        with pytest.raises(EndpointError, match=r"bench\.serve\(\)"):
            read_token()


class TestHandshake:
    def test_the_right_token_gets_hello_ok(self, served):
        server = served()._server

        with raw(server) as connection:
            reply = receive(connection)

        assert reply.type == "hello_ok" and reply.fields["run_state"] == "idle"
        assert reply.fields["orchid_version"]

    def test_a_wrong_token_is_refused_and_disconnected(self, served):
        server = served()._server

        with raw(server, token="nope") as connection:
            reply = receive(connection)
            with pytest.raises(ConnectionClosed) as closed:
                connection.recv(timeout=5)

        assert reply.type == "error" and reply.fields["code"] == "bad_token"
        assert closed.value.rcvd.code == 4401

    @pytest.mark.parametrize("first", [encode("stop"), "not json at all", b"\x00\x01"])
    def test_anything_but_a_hello_first_is_refused(self, served, first):
        server = served()._server

        with connect(server.url) as connection:
            connection.send(first)
            with pytest.raises(ConnectionClosed):
                for _ in range(3):
                    connection.recv(timeout=5)

    def test_an_unknown_role_is_refused(self, served):
        server = served()._server

        with connect(server.url) as connection:
            connection.send('{"type":"hello","v":1,"token":"%s","role":"admin"}' % read_token())
            with pytest.raises(ConnectionClosed):
                for _ in range(3):
                    connection.recv(timeout=5)

    def test_silence_is_cut_off(self, tmp_path):
        bench = make_bench(tmp_path / "d")
        bench.serve(port=0, hello_timeout=0.3)
        try:
            with connect(bench._server.url) as connection:
                with pytest.raises(ConnectionClosed) as closed:
                    connection.recv(timeout=5)
            assert closed.value.rcvd.code == 4408
        finally:
            bench.stop_serving()

    def test_a_web_page_cannot_connect(self, served):
        server = served()._server

        with pytest.raises(InvalidStatus) as refused:
            connect(server.url, origin="http://evil.example")

        assert refused.value.response.status_code == 403

    def test_unsupported_messages_get_an_error_and_the_connection_stays(self, served):
        server = served()._server

        with raw(server) as connection:
            receive(connection)
            connection.send(encode("run_finished", run_id="r", status="completed", finished=1.0))
            error = receive(connection)
            connection.send(encode("resync"))
            assert error.type == "error" and error.fields["code"] == "unsupported"

    def test_a_malformed_frame_after_the_handshake_closes_the_connection(self, served):
        server = served()._server

        with raw(server) as connection:
            receive(connection)
            connection.send("garbage")
            with pytest.raises(ConnectionClosed):
                for _ in range(3):
                    connection.recv(timeout=5)

    def test_stop_while_nothing_runs_is_harmless(self, served):
        server = served()._server

        with raw(server) as connection:
            receive(connection)
            connection.send(encode("stop"))
            connection.send(encode("resync"))
            with pytest.raises(TimeoutError):      # nothing runs, so there is nothing to answer
                connection.recv(timeout=0.3)
            connection.send(encode("resync"))      # and the connection is still open


class TestFollowingRuns:
    @pytest.mark.parametrize("mode", MODES)
    def test_a_scan_over_the_network_is_identical_to_the_vault(self, served, mode):
        bench = served()
        client = follow(bench)

        vault = scan(bench, write_mode=mode, snake=True)

        assert finished(client)
        assert client.run.status == "completed" == vault.status
        assert_same(client.run, vault)
        client.close()

    def test_a_client_waiting_before_any_run_gets_it(self, served):
        bench = served()
        client = follow(bench)
        assert client.run is None and client.info["run_state"] == "idle"

        scan(bench)

        assert finished(client) and client.run.name == "p" and client.run.status == "completed"
        client.close()

    def test_a_second_run_replaces_the_first(self, served):
        bench = served()
        client = follow(bench)
        scan(bench)
        assert finished(client)
        first = client.run.run_id

        proc = Procedure(name="q", bench=bench, sweeps=GRID[:1], readouts=["s"])
        ExperimentRunner(use_experiment_id=False).run(proc, save_plot=False)

        assert client.wait(lambda c: c.run.name == "q" and c.run.status == "completed", 10)
        assert client.run.run_id != first
        client.close()

    def test_stop_sent_from_the_viewer_stops_the_run(self, served):
        bench = served()
        client = follow(bench)
        count = {"n": 0}

        def hook(index):
            count["n"] += 1
            if count["n"] == 5:
                assert client.send_stop() is True
                time.sleep(0.4)

        vault = scan(bench, after=hook)

        assert finished(client)
        assert vault.status == "stopped" == client.run.status
        assert client.run.done < client.run.total
        assert_same(client.run, vault)
        client.close()

    def test_an_error_and_ctrl_c_reach_the_viewer(self, served, tmp_path):
        bench = served()
        client = follow(bench)

        failing = make_bench(tmp_path / "failing", fail_after=4)
        failing._publisher, failing._server = bench._publisher, bench._server
        with pytest.raises(RuntimeError, match="instrument gone"):
            scan(failing)
        assert finished(client) and client.run.status == "error" and client.run.done == 4

        def interrupt(index):
            raise KeyboardInterrupt

        scan(bench, after=interrupt)
        assert client.wait(lambda c: c.run.status == "interrupted", 10) and client.run.done == 1
        client.close()

    def test_a_monitor_run_with_controller_changes(self, served):
        bench = served()
        client = follow(bench)

        def hook(sample_idx, data):
            if sample_idx % 3 == 1:
                bench["g"] = 0.1 * sample_idx

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s", "tr"], interval=0.005, duration=0.1,
                                chunk_size=4, after_point=hook)
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)
        vault = open_run(bench.data_root / "p")

        assert finished(client)
        np.testing.assert_allclose(client.run.time, vault.time)
        for name in client.run.readouts:
            np.testing.assert_array_equal(client.run.data(name), vault.values(name))
        assert client.run.events and all(e["param"] == "g" for e in client.run.events)
        client.close()

    def test_stop_from_the_viewer_ends_a_monitor(self, served):
        bench = served()
        client = follow(bench)

        def hook(sample_idx, data):
            if sample_idx == 4:
                client.send_stop()
                time.sleep(0.3)

        proc = MonitorProcedure(name="p", bench=bench, readouts=["s"], interval=0.005, duration=30.0, after_point=hook)
        started = time.time()
        ExperimentRunner(use_experiment_id=False).run_monitor(proc, save_plot=False)

        assert time.time() - started < 10 and finished(client)
        assert client.run.status == "stopped"
        client.close()

    def test_a_viewer_that_joins_mid_run_catches_up(self, served):
        bench = served()
        late = {}

        def join(index):
            if index == (1, 1):
                late["client"] = follow(bench)
                assert late["client"].wait(lambda c: c.run is not None and c.run.done >= 6, 10)

        vault = scan(bench, after=join)

        assert finished(late["client"])
        assert_same(late["client"].run, vault)
        late["client"].close()

    def test_several_viewers_and_a_panel_see_the_same_run(self, served):
        bench = served()
        clients = [follow(bench), follow(bench), follow(bench, role="panel")]

        vault = scan(bench, write_mode=WriteMode.SWEEPWISE)

        for client in clients:
            assert finished(client)
            assert_same(client.run, vault)
            client.close()

    def test_a_large_snapshot_gets_through(self, served, tmp_path):
        bench = served()
        big = make_bench(tmp_path / "big", big=True)
        big._publisher, big._server = bench._publisher, bench._server
        sweeps = [Sweep("x", list(np.arange(1.0, 31.0))), Sweep("y", list(np.arange(10.0, 40.0)))]
        vault = scan(big, sweeps=sweeps, readouts=("s", "vna"))
        late = follow(bench)

        assert finished(late)
        assert late.run.data("vna").nbytes > 15_000_000
        assert_same(late.run, vault)
        late.close()

    def test_it_works_inside_a_running_event_loop_like_a_notebook(self, served):
        bench = served()
        client = follow(bench)

        async def notebook_cell():
            return scan(bench)

        vault = asyncio.run(notebook_cell())

        assert finished(client)
        assert_same(client.run, vault)
        client.close()


class TestReconnecting:
    def test_the_client_keeps_the_last_run_and_reconnects_to_a_restarted_server(self, served):
        bench = served()
        port = bench._server.port
        client = follow(bench, retry_delay=0.05, max_retry_delay=0.2)
        scan(bench)
        assert finished(client)
        first = client.run.run_id

        bench.stop_serving()
        assert client.wait(lambda c: c.connection != "connected", 10)
        assert client.run.run_id == first and client.run.status == "completed"      # still on screen

        bench.serve(port=port, batch_interval=0.01)
        assert client.wait(lambda c: c.connection == "connected", 10)
        assert client.run.run_id == first                                           # nothing new yet
        scan(bench, name="q")
        assert client.wait(lambda c: c.run.run_id != first and c.run.status == "completed", 10)
        client.close()
        bench.stop_serving()

    def test_a_client_started_before_the_server_connects_when_it_appears(self, tmp_path):
        bench = make_bench(tmp_path / "d")
        probe = bench.serve(port=0)
        port = probe.port
        bench.stop_serving()
        client = LiveClient(f"ws://127.0.0.1:{port}", retry_delay=0.05, max_retry_delay=0.2).start()
        try:
            time.sleep(0.3)
            assert client.connection != "connected"

            bench.serve(port=port, batch_interval=0.01)

            assert client.wait(lambda c: c.connection == "connected", 10)
        finally:
            client.close()
            bench.stop_serving()

    def test_without_reconnect_the_client_stays_disconnected(self, served):
        bench = served()
        client = follow(bench, reconnect=False)

        bench.stop_serving()

        assert client.wait(lambda c: c.connection == "disconnected", 10)
        time.sleep(0.3)
        assert client.connection == "disconnected"
        client.close()

    def test_a_wrong_token_is_reported_not_retried_forever(self, served):
        bench = served()
        client = LiveClient(bench._server.url, token="wrong", retry_delay=0.05).start()
        try:
            assert client.wait(lambda c: c.error is not None, 10)
            assert "token" in client.error
        finally:
            client.close()

    def test_close_ends_the_client_thread(self, served):
        bench = served()
        client = follow(bench)

        client.close()

        assert not any(t.name.startswith("orchid-client") for t in threading.enumerate())


class TestShutdown:
    def test_stop_serving_disconnects_viewers_and_ends_the_threads(self, served):
        bench = served()
        client = follow(bench, reconnect=False)

        bench.stop_serving()

        assert client.wait(lambda c: c.connection == "disconnected", 10)
        client.close()
        time.sleep(0.2)
        assert not any(t.name.startswith("orchid-endpoint") for t in threading.enumerate())

    def test_exiting_without_stopping_does_not_hang(self, tmp_path):
        script = textwrap.dedent(f"""
            import os, sys, time
            os.environ["ORCHID_HOME"] = {str(tmp_path / "home2")!r}
            from orchid import Bench
            from orchid.endpoint.client import LiveClient
            bench = Bench(data_root={str(tmp_path / "d2")!r})
            bench.serve(port=0)
            client = LiveClient(bench._server.url).start()
            assert client.wait(lambda c: c.connection == "connected", 10)
            print("ready", flush=True)
            # the process ends here with the server and a connected viewer still running
        """)

        started = time.time()
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)

        assert result.returncode == 0, result.stderr
        assert "ready" in result.stdout and time.time() - started < 40


class TestShutdownDelivers:
    def test_closing_right_after_a_run_still_delivers_the_end_of_it(self, tmp_path):
        bench = make_bench(tmp_path / "d")
        bench.serve(port=0, batch_interval=1.0)                 # the sender is slow to wake up
        client = follow(bench)
        try:
            vault = scan(bench)
            bench.stop_serving()                                 # a script that ends right after its run
            assert finished(client)
            assert client.run.status == "completed"
            assert_same(client.run, vault)
        finally:
            client.close()

    def test_closing_while_nothing_is_pending_is_quick(self, served):
        bench = served()
        client = follow(bench)
        began = time.time()
        bench.stop_serving()
        assert time.time() - began < 3
        client.close()


class TestSlowViewers:
    def test_a_viewer_that_never_reads_does_not_hold_up_the_experiment(self, served, tmp_path):
        sweeps = [Sweep("x", list(np.arange(1.0, 25.0))), Sweep("y", list(np.arange(10.0, 40.0)))]
        baseline_bench = served("base")
        started = time.time()
        scan(make_with(baseline_bench, tmp_path / "base2", big=True), sweeps=sweeps, readouts=("s", "vna"))
        baseline = time.time() - started

        bench = served("slow", close_timeout=1)
        good = follow(bench)
        stack = contextlib.ExitStack()
        stack.enter_context(raw(bench._server))     # connected and authenticated, but never reads
        time.sleep(0.2)
        started = time.time()
        vault = scan(make_with(bench, tmp_path / "slow2", big=True), sweeps=sweeps, readouts=("s", "vna"))
        elapsed = time.time() - started

        assert finished(good)
        assert_same(good.run, vault)
        assert elapsed < 4 * baseline + 3
        began = time.time()
        bench.stop_serving()
        assert time.time() - began < 8               # the stuck connection does not block shutdown
        stack.close()
        good.close()


def make_with(bench, root, big=False):
    """A fresh bench that publishes to ``bench``'s endpoint."""
    other = make_bench(root, big=big)
    other._publisher, other._server = bench._publisher, bench._server
    return other


class TestVersions:
    def test_a_viewer_meeting_an_endpoint_of_another_version_says_so_and_stops(self):
        import json
        from websockets.sync.server import serve as ws_serve
        from orchid.endpoint.protocol import PROTOCOL_VERSION
        from orchid.viewer.model import summarize

        def old_endpoint(ws):
            ws.recv()
            ws.send(json.dumps({"type": "hello_ok", "v": PROTOCOL_VERSION - 1, "orchid_version": "old", "run_state": "idle"}))
            time.sleep(0.5)

        with ws_serve(old_endpoint, "127.0.0.1", 0) as server:
            port = server.socket.getsockname()[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            client = LiveClient(f"ws://127.0.0.1:{port}", token="x", retry_delay=0.05).start()
            try:
                assert client.wait(lambda c: c.error is not None and "different orchid version" in c.error, 5), client.error
                thread = client._thread
                thread.join(2)
                assert not thread.is_alive() and client.connection == "disconnected"      # it gave up: no retry loop
                assert summarize(client).state == "refused"
            finally:
                client.close()
                server.shutdown()
