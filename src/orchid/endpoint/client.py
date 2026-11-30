"""The viewer side of the endpoint: follows a bench's runs over a WebSocket.

``LiveClient`` connects in a background thread, keeps the current run in a
:class:`~orchid.endpoint.state.LiveRun` (``client.run``), and reconnects by itself. The last run
stays in ``client.run`` while disconnected and until the next run starts. Read the run under
``client.run.lock`` if you need a consistent view of arrays that are still being filled.
"""

from __future__ import annotations

import threading
import time

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from .protocol import ProtocolError, decode, encode
from .server import EndpointError, default_port, read_token
from .state import LiveRun, StateError

__all__ = ["LiveClient"]


class _Refused(Exception):
    """The server understood us and said no (for example a wrong token): retrying will not help."""


class LiveClient:
    """A viewer's (or the panel's) connection to an endpoint.

    Attributes
    ----------
    run : the current :class:`LiveRun`, or None before the first run.
    connection : "connecting", "connected" or "disconnected".
    info : the server's ``hello_ok`` fields (orchid version, run state).
    error : the last problem worth showing, or None.
    """

    def __init__(
        self, url: str | None = None, *, token: str | None = None, role: str = "viewer", reconnect: bool = True,
        retry_delay: float = 0.5, max_retry_delay: float = 5.0,
    ):
        self.url = url or f"ws://127.0.0.1:{default_port()}"
        self.role, self.reconnect = role, reconnect
        self.retry_delay, self.max_retry_delay = retry_delay, max_retry_delay
        self._token = token
        self.run: LiveRun | None = None
        self.connection = "disconnected"
        self.info: dict = {}
        self.error: str | None = None
        self.version = 0
        self.last_update: float | None = None     # when something last arrived
        self._out_of_sync = False
        self.changed = threading.Condition()
        self._stop = threading.Event()
        self._ws = None
        self._thread: threading.Thread | None = None

    # ── use ───────────────────────────────────────────────────────────

    def start(self) -> "LiveClient":
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="orchid-client", daemon=True)
            self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(5)
            self._thread = None

    def __enter__(self) -> "LiveClient":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    def send_stop(self) -> bool:
        """Ask the experiment to stop; False if not connected."""
        return self._send(encode("stop"))

    def wait(self, predicate, timeout: float | None = 10.0) -> bool:
        """Block until ``predicate(client)`` is true (checked after every change); False on timeout."""
        with self.changed:
            return self.changed.wait_for(lambda: predicate(self), timeout)

    # ── the connection thread ─────────────────────────────────────────

    def _set(self, **values) -> None:
        with self.changed:
            for name, value in values.items():
                setattr(self, name, value)
            self.version += 1
            self.changed.notify_all()

    def _send(self, frame) -> bool:
        ws = self._ws
        if ws is None or self.connection != "connected":
            return False
        try:
            ws.send(frame)
        except ConnectionClosed:
            return False
        return True

    def _loop(self) -> None:
        delay = self.retry_delay
        while not self._stop.is_set():
            self._set(connection="connecting")
            try:
                if self._session():
                    delay = self.retry_delay       # it connected: start the back-off again
            except _Refused as exc:
                self._set(connection="disconnected", error=f"the server refused the connection: {exc}")
                return
            except EndpointError as exc:           # no token file yet: the server may not have started
                self._set(error=str(exc))
            except ProtocolError as exc:
                if "protocol version" in str(exc):  # the other side runs another orchid: retrying will not help
                    self._set(connection="disconnected", error=(
                        f"the server refused the connection: the endpoint runs a different orchid version ({exc}); "
                        "use the same orchid on both sides"))
                    return
            except (OSError, TimeoutError, ConnectionClosed):
                pass
            self._ws = None
            self._set(connection="disconnected")
            if not self.reconnect or self._stop.is_set():
                return
            self._stop.wait(delay)
            delay = min(delay * 2, self.max_retry_delay)

    def _session(self) -> bool:
        """One connection, from handshake to disconnect. True once it was connected."""
        token = self._token or read_token()
        with connect(
            self.url, open_timeout=3, compression=None, max_size=1 << 30, ping_interval=10, ping_timeout=10,
            close_timeout=2,
        ) as ws:
            self._ws = ws
            ws.send(encode("hello", token=token, role=self.role))
            reply = decode(ws.recv(timeout=5))
            if reply.type == "error":
                raise _Refused(reply.fields["message"])
            if reply.type != "hello_ok":
                raise ProtocolError(f"expected hello_ok, got {reply.type!r}")
            self._set(connection="connected", info=reply.fields, error=None)
            resync_sent = False
            for frame in ws:
                try:
                    message = decode(frame)
                    self._handle(message)
                except (ProtocolError, StateError):
                    self._out_of_sync = True
                self.last_update = time.time()
                lost = self._out_of_sync_now()
                if lost and not resync_sent:
                    resync_sent = self._send(encode("resync"))
                elif not lost:
                    resync_sent = False
                self._set()
        return True

    def _out_of_sync_now(self) -> bool:
        return self._out_of_sync or (self.run is not None and self.run.out_of_sync)

    def _handle(self, message) -> None:
        if message.type == "run_started":
            self.run = LiveRun.from_started(message)
            self._out_of_sync = False
        elif message.type == "error":
            self.error = message.fields["message"]
        elif self.run is None:
            self._out_of_sync = True          # data for a run we never saw the start of
        else:
            self.run.apply(message)
            if message.type == "snapshot":
                self._out_of_sync = False
