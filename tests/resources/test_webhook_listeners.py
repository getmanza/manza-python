"""Mirror of spec/manza/resources/webhook_listeners_spec.rb.

Listen sessions (beta). There is no list endpoint, so teardown cannot find a
session: every example that opens one closes it in the same cassette (an entity
holds at most 10 open sessions, each for 12 hours). The stream itself is tested
against a local socket in tests/test_webhook_listener_stream.py."""

from __future__ import annotations

import re

import httpx

from manza import ListenerClosed, Manza, ManzaResponse, WebhookListeners
from tests import sse_stub_server as sse
from tests.sse_stub_server import SseStubServer


def test_create_opens_a_listen_session_with_a_stream_url_and_the_keys_listen_secret(
    make_client,
):
    manza = make_client(["webhook_listeners/create"], body_match="exact")
    response = manza.webhook_listeners.create(events=["payment_link.paid"], authorizer=False)

    assert response.status == 201
    body = response.body
    assert isinstance(body["id"], str)
    assert body["events"] == ["payment_link.paid"]
    assert body["authorizer"] is False
    assert isinstance(body["expires_at"], str)
    # Recording sees the real secret and token; the cassette holds placeholders.
    assert isinstance(body["signing_secret"], str)
    assert re.search(r"/api/webhook_listeners/stream/.+\Z", body["stream_url"])

    assert manza.webhook_listeners.close(body["id"]).status == 204


def test_close_closes_the_session(make_client):
    manza = make_client(["webhook_listeners/close"], body_match="exact")
    listener_id = manza.webhook_listeners.create().body["id"]

    closed = manza.webhook_listeners.close(listener_id)

    assert closed.status == 204


def test_create_sends_an_empty_events_list_every_event_and_authorizer_false_by_default():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, headers={"content-type": "application/json"}, content=b"{}")

    client = Manza(
        api_key="k",
        base_url="https://staging.manza.example",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    try:
        client.webhook_listeners.create()
    finally:
        client.close()

    assert [(r.method, str(r.url), r.content) for r in seen] == [
        (
            "POST",
            "https://staging.manza.example/api/webhook_listeners",
            b'{"events":[],"authorizer":false}',
        )
    ]


def test_scope_names_the_api_key_scope_every_listen_call_needs():
    assert WebhookListeners.SCOPE == "webhook_listeners:write"


def test_stream_reads_the_stream_url_of_the_create_response_a_dict_a_response_or_the_url():
    closed_frame = sse.frame(event="listener_closed", data={"id": "whl_1", "reason": "revoked"})
    server = SseStubServer(*[sse.stream(closed_frame) for _ in range(3)])
    client = Manza(api_key="sk_test_stream", base_url=server.base_url)
    path = "/api/webhook_listeners/stream/signed-token"
    response = ManzaResponse(httpx.Response(201), {"stream_url": path})
    try:
        results = [
            list(client.webhook_listeners.stream(listener))
            for listener in ({"stream_url": path}, response, path)
        ]
    finally:
        client.close()
        server.stop()

    assert results == [[ListenerClosed(id="whl_1", reason="revoked")]] * 3
    assert [r["path"] for r in server.requests] == [path] * 3
