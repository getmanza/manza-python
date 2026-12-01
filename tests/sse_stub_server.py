"""A local HTTP server for the listen stream tests. VCR cannot record a
server-sent event stream, and httpx.MockTransport hands over a buffered body,
so these tests talk to a real socket. Each connection runs the next script, a
callable that writes the response to the socket; the connection closes when the
script returns (a dropped stream). Requests are recorded as header dicts
(lowercase names) with "path". Mirrors manza-ruby's spec/support/sse_stub_server.rb."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
from collections.abc import Callable
from typing import Any

Script = Callable[[socket.socket], None]

STREAM_HEADER = (
    b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
)


def stream(*parts: str) -> Script:
    """A script that opens an event stream and writes each part, then drops
    the connection."""

    def script(sock: socket.socket) -> None:
        sock.sendall(STREAM_HEADER)
        for part in parts:
            sock.sendall(part.encode())

    return script


def status(code: int, *, body: Any = None, headers: dict[str, str] | None = None) -> Script:
    """A script that answers with a status and a JSON error body."""

    def script(sock: socket.socket) -> None:
        payload = b"" if body is None else json.dumps(body).encode()
        lines = [
            f"HTTP/1.1 {code} Status",
            "Content-Type: application/json",
            f"Content-Length: {len(payload)}",
            "Connection: close",
        ]
        lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + payload)

    return script


def frame(*, event: str, data: Any, id: str | None = None) -> str:
    lines = []
    if id is not None:
        lines.append(f"id: {id}")
    lines.append(f"event: {event}")
    lines.append(f"data: {data if isinstance(data, str) else json.dumps(data)}")
    return "\n".join(lines) + "\n\n"


# Answers a connection past the scripted ones, so a test that reconnects more
# than it should fails at once instead of hanging.
_EXHAUSTED = status(404, body={"error": {"message": "stub server: no script left"}})


class SseStubServer:
    def __init__(self, *scripts: Script) -> None:
        self._server = socket.create_server(("127.0.0.1", 0))
        self._scripts = list(scripts)
        self.requests: list[dict[str, str]] = []
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.getsockname()[1]}"

    def stop(self) -> None:
        self._stopped.set()
        # Wakes a blocked accept() on Linux, where close() alone does not.
        with contextlib.suppress(OSError):
            self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()
        self._thread.join(timeout=5)

    def _serve(self) -> None:
        while not self._stopped.is_set():
            try:
                sock, _ = self._server.accept()
            except OSError:
                return
            script = self._scripts.pop(0) if self._scripts else _EXHAUSTED
            with sock:
                try:
                    self.requests.append(_read_request(sock))
                    script(sock)
                except OSError:
                    pass


def _read_request(sock: socket.socket) -> dict[str, str]:
    # A file object keeps the socket open until it closes too: close it here,
    # so the script's return drops the connection.
    with sock.makefile("rb") as reader:
        _method, path, *_ = reader.readline().decode().split()
        request = {"path": path}
        while (line := reader.readline()) not in (b"\r\n", b"\n", b""):
            name, _, value = line.decode().partition(":")
            request[name.strip().lower()] = value.strip()
    return request
