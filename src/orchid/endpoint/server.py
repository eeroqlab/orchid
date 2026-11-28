"""The endpoint's WebSocket server, started with ``bench.serve()``.

Every connection must open with a ``hello`` carrying the token (see :func:`load_or_create_token`);
after that it gets one subscription to the bench's :class:`~orchid.endpoint.publisher.Publisher`.
A sender thread polls the subscription and writes what is new; a receiver thread reads the
viewer's commands (``stop``, ``resync``). The viewer's pace never touches the experiment: a slow
viewer simply finds, on its next poll, everything that changed meanwhile (it is a cursor into the
run's state, not a queue), and a stuck one only blocks its own thread.

The server listens on localhost only, and refuses connections from web pages (they send an
``Origin`` header; viewers and the panel do not).
"""

from __future__ import annotations

import errno
import hmac
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

from .protocol import PROTOCOL_VERSION, ProtocolError, decode, encode, encode_message
from .publisher import Publisher, Subscription

__all__ = [
    "DEFAULT_PORT", "EndpointError", "EndpointServer", "default_port", "load_or_create_token",
    "orchid_home", "read_token", "token_path",
]

DEFAULT_PORT = 8765
_PORT_IN_USE = {errno.EADDRINUSE, 10048, 10013}      # 10048/10013: Windows (in use / exclusive)


class EndpointError(RuntimeError):
    """The endpoint cannot start, or a client cannot find it."""


# ── where things live ─────────────────────────────────────────────────

def orchid_home() -> Path:
    """The folder for orchid's per-user files: ``$ORCHID_HOME`` or ``~/.orchid``."""
    return Path(os.environ.get("ORCHID_HOME") or Path.home() / ".orchid")


def token_path() -> Path:
    return orchid_home() / "token"


def load_or_create_token() -> str:
    """The token viewers must present. Created on first use and kept, readable by this user only."""
    path = token_path()
    try:
        token = path.read_text().strip()
    except FileNotFoundError:
        token = ""
    if token:
        return token
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as handle:
        handle.write(token + "\n")
    return token


def read_token() -> str:
    """The token of the endpoint on this machine, for a viewer."""
    try:
        token = token_path().read_text().strip()
    except FileNotFoundError:
        token = ""
    if not token:
        raise EndpointError(
            f"no token found at {token_path()}: start the endpoint with bench.serve() on this machine, "
            "or pass the token explicitly"
        )
    return token


def default_port() -> int:
    """``$ORCHID_PORT`` if set, else 8765."""
    raw = os.environ.get("ORCHID_PORT")
    if raw is None:
        return DEFAULT_PORT
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise EndpointError(f"ORCHID_PORT must be a port number from 1 to 65535, got {raw!r}")
    return port


def _listening_socket(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            # nobody else may share the port (the default on Windows lets programs share it)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)    # restart right after a close
        sock.bind((host, port))
        sock.listen(16)
    except OSError as exc:
        sock.close()
        if exc.errno in _PORT_IN_USE:
            raise EndpointError(
                f"port {port} is already in use: is another bench.serve() running on this machine? "
                "Stop it, or pass another port (bench.serve(port=...) or the ORCHID_PORT variable)."
            ) from None
        raise EndpointError(f"cannot listen on {host}:{port}: {exc}") from None
    return sock


# ── closing at exit ───────────────────────────────────────────────────

_ACTIVE: set["EndpointServer"] = set()
_exit_hook_registered = False


def _close_all() -> None:
    for server in list(_ACTIVE):
        server.close()


def _register_exit_hook() -> None:
    """Close servers before Python waits for threads at exit: connection threads are not daemons."""
    global _exit_hook_registered
    if _exit_hook_registered:
        return
    try:
        threading._register_atexit(_close_all)          # runs before threads are joined
    except (AttributeError, RuntimeError):
        import atexit
        atexit.register(_close_all)
    _exit_hook_registered = True


# ── the server ────────────────────────────────────────────────────────

class _Connection:
    """One authenticated viewer: its socket, a lock so two threads can send, and a closed flag."""

    def __init__(self, ws):
        self.ws = ws
        self.subscription: Subscription | None = None
        self.closed = threading.Event()
        self._lock = threading.Lock()
        self._flush_lock = threading.Lock()

    def send(self, frame) -> None:
        with self._lock:
            self.ws.send(frame)

    def flush(self) -> None:
        """Send everything this viewer has not been told yet (one thread at a time, so messages stay in order)."""
        subscription = self.subscription
        if subscription is None:
            return
        with self._flush_lock:
            for message in subscription.poll():
                self.send(encode_message(message))


class EndpointServer:
    """Serves one publisher on one port."""

    def __init__(
        self, publisher: Publisher, *, host: str = "127.0.0.1", port: int | None = None, token: str | None = None,
        batch_interval: float = 0.05, hello_timeout: float = 5.0, close_timeout: float = 2.0,
        max_size: int = 1 << 30,
    ):
        self.publisher = publisher
        self.host = host
        self.requested_port = default_port() if port is None else int(port)
        self.token = token if token is not None else load_or_create_token()
        self.batch_interval, self.hello_timeout = batch_interval, hello_timeout
        self.close_timeout, self.max_size = close_timeout, max_size
        self.port: int | None = None
        self._server = None
        self._thread: threading.Thread | None = None
        self._connections: set[_Connection] = set()
        self._connections_lock = threading.Lock()

    @property
    def url(self) -> str:
        return f"ws://{self.host}:{self.port}"

    @property
    def running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> "EndpointServer":
        sock = _listening_socket(self.host, self.requested_port)
        self.port = sock.getsockname()[1]
        self._server = serve(
            self._handle, sock=sock, origins=[None], compression=None, max_size=self.max_size,
            ping_interval=10, ping_timeout=10, close_timeout=self.close_timeout,
        )
        self._thread = threading.Thread(target=self._server.serve_forever, name="orchid-endpoint-server", daemon=True)
        self._thread.start()
        _ACTIVE.add(self)
        _register_exit_hook()
        return self

    def close(self, flush_timeout: float = 2.0) -> None:
        """Stop listening, disconnect every viewer and wait for the threads. Safe to call twice.

        First every viewer is sent what it has not been told yet (the end of a run that has just finished,
        for example), for at most ``flush_timeout`` seconds: a viewer that does not read cannot hold this up.
        """
        server, thread, self._server = self._server, self._thread, None
        _ACTIVE.discard(self)
        if server is None:
            return
        self._flush_all(flush_timeout)
        server.shutdown()
        if thread is not None:
            thread.join(5)

    def _flush_all(self, timeout: float) -> None:
        with self._connections_lock:
            connections = list(self._connections)

        def flush(connection: _Connection) -> None:
            try:
                connection.flush()
            except Exception:                  # closed, or stuck: nothing more to do for this viewer
                pass

        threads = [threading.Thread(target=flush, args=(c,), name="orchid-endpoint-flush", daemon=True) for c in connections]
        for t in threads:
            t.start()
        deadline = time.monotonic() + timeout
        for t in threads:
            t.join(max(deadline - time.monotonic(), 0))

    # ── one connection ────────────────────────────────────────────────

    def _handle(self, ws) -> None:
        connection = _Connection(ws)
        try:
            subscription = self._handshake(connection)
            if subscription is None:
                return
            connection.subscription = subscription
            with self._connections_lock:
                self._connections.add(connection)
            receiver = threading.Thread(
                target=self._receive, args=(connection, subscription), name="orchid-endpoint-recv", daemon=True,
            )
            receiver.start()
            self._send_updates(connection, subscription)
        except ConnectionClosed:
            pass
        finally:
            connection.closed.set()
            with self._connections_lock:
                self._connections.discard(connection)
            try:
                ws.close()
            except Exception:
                pass

    def _reject(self, connection: _Connection, code: str, message: str, close_code: int) -> None:
        try:
            connection.send(encode("error", code=code, message=message))
        except ConnectionClosed:
            pass
        connection.ws.close(close_code, message[:100])

    def _handshake(self, connection: _Connection) -> Subscription | None:
        try:
            frame = connection.ws.recv(timeout=self.hello_timeout)
        except TimeoutError:
            connection.ws.close(4408, "no hello received")
            return None
        try:
            message = decode(frame)
        except ProtocolError as exc:
            self._reject(connection, "bad_hello", f"the first message must be a valid hello: {exc}", 4400)
            return None
        if message.type != "hello":
            self._reject(connection, "bad_hello", "the first message must be a hello", 4400)
            return None
        if not hmac.compare_digest(str(message.fields["token"]).encode(), self.token.encode()):
            self._reject(connection, "bad_token", "wrong token", 4401)
            return None
        connection.send(encode("hello_ok", protocol=PROTOCOL_VERSION, **self.publisher.hello_info()))
        return self.publisher.subscribe()

    def _send_updates(self, connection: _Connection, subscription: Subscription) -> None:
        while not connection.closed.is_set():
            subscription.wait(0.25)
            if connection.closed.is_set():
                return
            time.sleep(self.batch_interval)       # let a burst of points gather into one batch
            connection.flush()

    def _receive(self, connection: _Connection, subscription: Subscription) -> None:
        try:
            for frame in connection.ws:
                try:
                    message = decode(frame)
                except ProtocolError as exc:
                    self._reject(connection, "bad_message", str(exc), 1002)
                    break
                if message.type == "stop":
                    self.publisher.request_stop()
                elif message.type == "resync":
                    subscription.resync()
                else:
                    connection.send(encode("error", code="unsupported", message=f"cannot handle {message.type!r}"))
        except ConnectionClosed:
            pass
        finally:
            connection.closed.set()
