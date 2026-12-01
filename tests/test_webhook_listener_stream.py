"""Mirror of spec/manza/webhook_listener_stream_spec.rb: the listen stream
against a real local socket (tests/sse_stub_server.py). VCR cannot record
server-sent events; only create and close have cassettes."""

from __future__ import annotations

import queue
import socket
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from manza import (
    ListenerClosed,
    ListenerEvent,
    Manza,
    ManzaArgumentError,
    ManzaConnectionError,
    ManzaError,
    ManzaForbiddenError,
    ManzaNotFoundError,
    ManzaServerError,
)
from manza import webhook_listener_stream as stream_module
from manza.webhook_listener_stream import WebhookListenerStream, _FrameParser

from . import sse_stub_server as sse
from .sse_stub_server import SseStubServer

TOKEN_PATH = "/api/webhook_listeners/stream/signed-token"
BODY_JSON = '{"event":"payment_link.paid","event_id":"evt_1","data":{"id":"pl_1"}}'
WEBHOOK_DATA = {
    "id": "dlv_1",
    "event_type": "payment_link.paid",
    "event_id": "evt_1",
    "body": BODY_JSON,
}
CLOSED_FRAME = sse.frame(event="listener_closed", data={"id": "whl_1", "reason": "closed"})


@pytest.fixture(autouse=True)
def short_read_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    # A stuck test fails in seconds instead of the production minute.
    monkeypatch.setattr(stream_module, "READ_TIMEOUT", 5.0)


@pytest.fixture
def serve() -> Iterator[Any]:
    servers: list[SseStubServer] = []
    clients: list[Manza] = []

    def _serve(*scripts: sse.Script) -> SseStubServer:
        server = SseStubServer(*scripts)
        servers.append(server)
        return server

    _serve.clients = clients  # type: ignore[attr-defined]
    yield _serve
    for client in clients:
        client.close()
    for server in servers:
        server.stop()


def client_for(serve: Any, server: SseStubServer, **options: Any) -> Manza:
    client = Manza(api_key="sk_test_stream", base_url=server.base_url, **options)
    serve.clients.append(client)
    return client


def stream_for(
    serve: Any,
    server: SseStubServer,
    url: str = TOKEN_PATH,
    waits: list[float] | None = None,
    **options: Any,
) -> WebhookListenerStream:
    stream = WebhookListenerStream(client_for(serve, server), url, **options)
    stream._sleep = (waits if waits is not None else []).append  # type: ignore[method-assign]
    return stream


def webhook_frame(stream_id: str, **overrides: Any) -> str:
    return sse.frame(event="webhook", id=stream_id, data={**WEBHOOK_DATA, **overrides})


def test_yields_webhook_frames_with_the_raw_body_skipping_heartbeats_and_other_events(serve):
    server = serve(
        sse.stream(
            ": heartbeat\n\n",
            sse.frame(event="pgbus:connected", data={"queue": "whl_x"}),
            webhook_frame("41"),
            CLOSED_FRAME,
        )
    )

    events = list(stream_for(serve, server))

    assert events == [
        ListenerEvent(
            id="dlv_1",
            event_type="payment_link.paid",
            event_id="evt_1",
            body=BODY_JSON,
            stream_id="41",
        ),
        ListenerClosed(id="whl_1", reason="closed"),
    ]


def test_sends_the_api_key_and_asks_for_an_event_stream_with_no_last_event_id_on_a_fresh_start(
    serve,
):
    server = serve(sse.stream(CLOSED_FRAME))
    client = client_for(serve, server, api_version="2026-11-13")

    list(WebhookListenerStream(client, TOKEN_PATH))

    request = server.requests[0]
    assert request["path"] == TOKEN_PATH
    assert request["authorization"] == "Bearer sk_test_stream"
    assert request["accept"] == "text/event-stream"
    assert request["manza-version"] == "2026-11-13"
    assert request["accept-encoding"] == "identity"
    assert "last-event-id" not in request


def test_resumes_after_a_given_last_event_id(serve):
    server = serve(sse.stream(CLOSED_FRAME))

    list(stream_for(serve, server, last_event_id="17"))

    assert server.requests[0]["last-event-id"] == "17"


def test_yields_each_frame_as_it_arrives_before_the_connection_ends_even_when_split(serve):
    gate: queue.Queue[str] = queue.Queue()
    frame = webhook_frame("1")

    def script(sock: socket.socket) -> None:
        sock.sendall(sse.STREAM_HEADER)
        sock.sendall(frame[:20].encode())
        time.sleep(0.05)
        sock.sendall(frame[20:].encode())
        gate.get(timeout=5)
        sock.sendall(CLOSED_FRAME.encode())

    server = serve(script)

    seen = []
    for event in stream_for(serve, server):
        seen.append(type(event))
        if isinstance(event, ListenerEvent):
            gate.put("go")

    assert seen == [ListenerEvent, ListenerClosed]


def test_ends_on_the_listener_closed_frame_and_does_not_reconnect(serve):
    server = serve(sse.stream(CLOSED_FRAME))

    events = list(stream_for(serve, server))

    assert events[-1] == ListenerClosed(id="whl_1", reason="closed")
    assert len(server.requests) == 1


def test_reconnects_after_a_drop_with_the_last_complete_frames_id_redelivering_a_cut_frame(
    serve,
):
    server = serve(
        sse.stream(webhook_frame("1"), 'id: 2\nevent: webhook\ndata: {"id":'),
        sse.stream(webhook_frame("2", id="dlv_2"), CLOSED_FRAME),
    )
    waits: list[float] = []

    ids = [
        e.stream_id for e in stream_for(serve, server, waits=waits) if isinstance(e, ListenerEvent)
    ]

    assert ids == ["1", "2"]
    assert [r.get("last-event-id") for r in server.requests] == [None, "1"]
    # The first connection delivered a webhook, so the backoff stays at its start.
    assert waits == [0.5]


def test_backs_off_doubling_through_drops_a_429_retry_after_and_a_5xx_once_opened(serve):
    server = serve(
        sse.stream(": heartbeat\n\n"),
        sse.stream(": heartbeat\n\n"),
        sse.status(
            429,
            body={"error": {"type": "rate_limit_error", "message": "Slow down"}},
            headers={"Retry-After": "3"},
        ),
        sse.status(503, body={"error": {"message": "Unavailable"}}),
        sse.stream(CLOSED_FRAME),
    )
    waits: list[float] = []

    list(stream_for(serve, server, waits=waits))

    # A connection that drops at once, with no webhook, does not reset it.
    assert waits == [0.5, 1.0, 3, 4.0]
    assert len(server.requests) == 5


def test_raises_the_mapped_error_when_the_first_connect_is_refused_without_retrying(serve):
    server = serve(
        sse.status(403, body={"error": {"type": "forbidden_error", "message": "Stream refused"}})
    )

    with pytest.raises(ManzaForbiddenError) as info:
        list(stream_for(serve, server))
    assert info.value.status == 403
    assert info.value.message == "Stream refused"
    assert len(server.requests) == 1


def test_raises_the_mapped_error_when_a_reconnect_is_refused(serve):
    server = serve(
        sse.stream(webhook_frame("1")),
        sse.status(404, body={"error": {"type": "not_found_error", "message": "Not found"}}),
    )

    with pytest.raises(ManzaNotFoundError):
        list(stream_for(serve, server))


def test_raises_connection_error_when_the_first_connect_fails():
    closed = socket.create_server(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    client = Manza(api_key="sk_test_stream", base_url=f"http://127.0.0.1:{port}")
    try:
        with pytest.raises(ManzaConnectionError):
            list(WebhookListenerStream(client, TOKEN_PATH))
    finally:
        client.close()


# The stream must never re-send the request on its own: a drop mid-body would
# re-send the GET without Last-Event-ID and repeat frames.
def test_never_lets_the_http_client_resend_the_request_on_its_own(serve):
    def hang_up(_sock: socket.socket) -> None:
        return None

    server = serve(hang_up, hang_up)

    with pytest.raises(ManzaConnectionError):
        list(stream_for(serve, server))
    assert len(server.requests) == 1


def test_refuses_a_2xx_that_is_not_an_event_stream_without_retrying(serve):
    server = serve(sse.status(200, body={"ok": True}))

    with pytest.raises(ManzaError, match="not text/event-stream") as info:
        list(stream_for(serve, server))
    assert not isinstance(info.value, ManzaConnectionError)
    assert len(server.requests) == 1


# Even on an http_client built to follow redirects: a redirect could carry the
# key elsewhere.
def test_never_follows_a_redirect(serve):
    elsewhere = serve(sse.stream(CLOSED_FRAME))
    server = serve(sse.status(302, headers={"Location": f"{elsewhere.base_url}{TOKEN_PATH}"}))
    with httpx.Client(follow_redirects=True) as http:
        client = client_for(serve, server, http_client=http)

        with pytest.raises(ManzaError) as info:
            list(WebhookListenerStream(client, TOKEN_PATH))
    assert info.value.status == 302
    assert len(server.requests) == 1
    assert elsewhere.requests == []


def test_raises_on_a_webhook_frame_without_a_body(serve):
    data = {k: v for k, v in WEBHOOK_DATA.items() if k != "body"}
    server = serve(sse.stream(sse.frame(event="webhook", id="9", data=data)))

    with pytest.raises(ManzaError, match="malformed webhook frame '9'"):
        list(stream_for(serve, server))


def test_accepts_an_absolute_stream_url_on_the_api_host(serve):
    server = serve(sse.stream(CLOSED_FRAME))

    list(stream_for(serve, server, url=f"{server.base_url}{TOKEN_PATH}"))

    assert server.requests[0]["path"] == TOKEN_PATH


def test_raises_on_a_webhook_frame_with_an_empty_body(serve):
    server = serve(
        sse.stream(sse.frame(event="webhook", id="9", data={**WEBHOOK_DATA, "body": ""}))
    )

    with pytest.raises(ManzaError, match="malformed webhook frame '9'"):
        list(stream_for(serve, server))


def test_raises_on_a_listener_closed_frame_whose_data_is_not_json(serve):
    server = serve(sse.stream(sse.frame(event="listener_closed", data="not json")))

    with pytest.raises(ManzaError, match="malformed frame"):
        list(stream_for(serve, server))


def test_refuses_a_stream_url_with_only_a_query(serve):
    server = serve()

    with pytest.raises(ManzaArgumentError):
        stream_for(serve, server, url="https://elsewhere.example?token=1")
    with pytest.raises(ManzaArgumentError):
        stream_for(serve, server, url="?token=1")
    assert server.requests == []


# An absolute stream_url on another host: the key goes only to the API host.
def test_reads_an_absolute_stream_urls_path_on_the_api_host_never_sending_the_key_to_its_host(
    serve,
):
    server = serve(sse.stream(CLOSED_FRAME))

    list(stream_for(serve, server, url=f"https://elsewhere.example{TOKEN_PATH}?resume=1"))

    assert server.requests[0]["path"] == f"{TOKEN_PATH}?resume=1"
    assert server.requests[0]["authorization"] == "Bearer sk_test_stream"
    assert server.requests[0]["host"] == server.base_url.removeprefix("http://")


def test_refuses_a_stream_url_without_a_path(serve):
    server = serve()

    with pytest.raises(ManzaArgumentError):
        stream_for(serve, server, url="https://elsewhere.example")
    with pytest.raises(ManzaArgumentError):
        stream_for(serve, server, url="")
    assert server.requests == []


def test_lets_an_exception_from_the_loop_body_propagate_as_it_is_without_reconnecting(serve):
    server = serve(sse.stream(webhook_frame("1")))

    with pytest.raises(OSError, match="local forward failed"):
        for _event in stream_for(serve, server):
            raise OSError("local forward failed")
    assert len(server.requests) == 1


def test_is_lazy_reading_frames_only_as_they_are_asked_for(serve):
    server = serve(sse.stream(webhook_frame("1"), CLOSED_FRAME))

    events = iter(stream_for(serve, server))

    assert server.requests == []
    assert next(events).id == "dlv_1"


# SSE allows CRLF, LF and a lone CR as line ends, and a stream may open with a
# UTF-8 byte order mark.
@pytest.mark.parametrize("eol", ["\r\n", "\r"])
def test_reads_frames_ended_by_crlf_or_a_lone_cr(serve, eol):
    server = serve(
        sse.stream(webhook_frame("1").replace("\n", eol), CLOSED_FRAME.replace("\n", eol))
    )

    events = list(stream_for(serve, server))

    assert [type(e) for e in events] == [ListenerEvent, ListenerClosed]
    assert events[0].stream_id == "1"
    assert events[0].body == BODY_JSON


def test_skips_a_leading_byte_order_mark_keeping_the_first_frames_id(serve):
    server = serve(sse.stream("﻿" + webhook_frame("7"), CLOSED_FRAME))

    events = list(stream_for(serve, server))

    assert events[0].stream_id == "7"


def test_reads_a_crlf_split_across_two_writes_as_one_line_end(serve):
    frame = webhook_frame("3").replace("\n", "\r\n")
    cut = frame.index("event: webhook\r") + len("event: webhook\r")  # between its CR and LF

    def script(sock: socket.socket) -> None:
        sock.sendall(sse.STREAM_HEADER + frame[:cut].encode())
        time.sleep(0.05)  # two reads, so the cut stays between CR and LF
        sock.sendall((frame[cut:] + CLOSED_FRAME).encode())

    server = serve(script)

    events = list(stream_for(serve, server))

    assert [type(e) for e in events] == [ListenerEvent, ListenerClosed]
    assert events[0].stream_id == "3"


# Fed straight to the parser, so the cut lands exactly between the CR and the LF
# that end the `event:` line: taking the LF for a blank line would dispatch a
# webhook frame with no data.
def test_parser_reads_a_crlf_cut_between_its_cr_and_lf_as_one_line_end():
    frame = webhook_frame("5").replace("\n", "\r\n").encode()
    cut = frame.index(b"event: webhook\r") + len(b"event: webhook\r")
    parser = _FrameParser(None)

    events = [*parser.feed(frame[:cut]), *parser.feed(frame[cut:])]

    assert [(e.stream_id, e.body) for e in events] == [("5", BODY_JSON)]


def test_backs_off_from_the_start_again_after_a_connection_that_delivered_a_webhook(serve):
    server = serve(
        sse.stream(": heartbeat\n\n"),
        sse.stream(webhook_frame("1")),
        sse.stream(CLOSED_FRAME),
    )
    waits: list[float] = []

    list(stream_for(serve, server, waits=waits))

    assert waits == [0.5, 0.5]


def test_a_second_iteration_raises_a_refused_first_connect_without_retrying(serve):
    server = serve(
        sse.stream(webhook_frame("1"), CLOSED_FRAME),
        sse.status(503, body={"error": {"message": "Unavailable"}}),
    )
    stream = stream_for(serve, server)
    list(stream)

    with pytest.raises(ManzaServerError):
        list(stream)
    assert len(server.requests) == 2


def test_reads_a_protocol_relative_stream_urls_path_on_the_api_host(serve):
    server = serve(sse.stream(CLOSED_FRAME))

    list(stream_for(serve, server, url=f"//elsewhere.example{TOKEN_PATH}?resume=1#frag"))

    assert server.requests[0]["path"] == f"{TOKEN_PATH}?resume=1"
    assert server.requests[0]["host"] == server.base_url.removeprefix("http://")


def test_refuses_a_stream_url_that_is_not_a_valid_url_path(serve):
    server = serve()

    with pytest.raises(ManzaArgumentError):
        stream_for(serve, server, url="/api/webhook_listeners/stream/a\x7fb")
    assert server.requests == []


def test_closes_the_connection_when_the_iterator_is_closed(serve):
    gate: queue.Queue[str] = queue.Queue()

    def script(sock: socket.socket) -> None:
        sock.sendall(sse.STREAM_HEADER + webhook_frame("1").encode())
        sock.settimeout(5)
        gate.put("eof" if sock.recv(1) == b"" else "data")

    server = serve(script)
    events = client_for(serve, server).webhook_listeners.stream(TOKEN_PATH)

    next(events)
    events.close()

    assert gate.get(timeout=5) == "eof"
