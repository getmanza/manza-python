"""Mirrors lib/manza/resources/webhook_listeners.rb."""

from __future__ import annotations

from collections.abc import Generator, Mapping, Sequence
from typing import Any

from ..response import ManzaResponse
from ..webhook_listener_stream import ListenerClosed, ListenerFrame, WebhookListenerStream
from .base import ResourceBase


class WebhookListeners(ResourceBase):
    """Listen sessions (beta): a copy of the entity's webhook events (and, with
    ``authorizer=True``, its transfer-authorization challenges) streamed to a
    local tool over server-sent events, with no public endpoint. The server
    sends bodies unsigned: sign each one when you forward it, with the session's
    ``signing_secret`` (``manza.webhook.sign``).

        listener = manza.webhook_listeners.create(events=["payment_link.paid"]).body
        for event in manza.webhook_listeners.stream(listener):
            if isinstance(event, ListenerEvent):
                ...  # POST event.body to the local server, signed with listener["signing_secret"]
        manza.webhook_listeners.close(listener["id"])

    Needs the ``webhook_listeners:write`` scope. Beta: the API may change this
    surface in a minor release.
    """

    #: The API key scope every listen call needs.
    SCOPE = "webhook_listeners:write"

    def create(
        self, *, events: Sequence[str] | None = None, authorizer: bool = False
    ) -> ManzaResponse:
        """POST /api/webhook_listeners

        ``events``: event names to receive; empty (the default) means every
        subscribable event. ``authorizer=True`` also mirrors each
        ``payment.authorization_requested`` challenge and needs
        ``transfers:authorize`` on the same key.

        201 ``{id, events, authorizer, expires_at, stream_url, signing_secret}``.
        The session lasts 12 hours; ``signing_secret`` is the key's listen
        secret, the same on every session of that key. An unknown event or a
        tenth open session raises ``ManzaValidationError`` (``param`` "events"),
        more than 10 creates a minute ``ManzaRateLimitError``, and a missing
        scope ``ManzaForbiddenError`` (``insufficient_scope``).
        """
        names = [events] if isinstance(events, str) else list(events or [])
        return self.http_post(
            "api/webhook_listeners", body={"events": names, "authorizer": authorizer}
        )

    def close(self, id: str) -> ManzaResponse:
        """DELETE /api/webhook_listeners/:id

        Closes the session (204); an open stream gets a final
        ``listener_closed`` frame. Another key's session raises
        ``ManzaNotFoundError``.
        """
        return self.http_delete(self.encode_path("api/webhook_listeners", id))

    def stream(
        self,
        listener: ManzaResponse | Mapping[str, Any] | str,
        *,
        last_event_id: str | None = None,
    ) -> Generator[ListenerFrame, None, ListenerClosed]:
        """GET {stream_url}: iterates the session's server-sent event stream,
        yielding a ``ListenerEvent`` per webhook (its ``body`` the exact JSON text
        to forward), then a ``ListenerClosed`` when the session is closed,
        revoked or its key changed, which ends the iteration. Lazy: the stream
        opens on the first ``next()``.

        ``listener``: the create response (``ManzaResponse`` or its body), or its
        ``stream_url``. ``last_event_id``: resume after a
        ``ListenerEvent.stream_id`` seen earlier (the server keeps about 5
        minutes of frames).

        A dropped connection is reopened with ``Last-Event-ID``, backing off
        from 0.5s to 10s (at least a 429's ``Retry-After``), so no frame the
        server still keeps is lost or repeated. Raises, ending the stream:

        - the ``ManzaError`` subclass for the status of a refused connect:
          ``ManzaForbiddenError`` for a 403 (how the API refuses a connect, a
          reconnect to an expired or closed session included: create a new
          one), ``ManzaNotFoundError`` for a 404, ``ManzaAuthenticationError``
          for a 401, and on the first connect also ``ManzaRateLimitError`` (429)
          or ``ManzaServerError`` (5xx); a 3xx (never followed) raises a plain
          ``ManzaError``;
        - ``ManzaConnectionError`` when the first connect fails;
        - ``ManzaError`` for a 2xx that is not ``text/event-stream``, a webhook
          frame without a non-empty ``id``, ``event_type``, ``event_id`` and
          ``body``, or a ``listener_closed`` frame whose data is not a JSON
          object;
        - ``ManzaArgumentError``, at once, when ``stream_url`` is blank or has
          no path.

        The stream is always read on the client's base URL: an absolute
        ``stream_url`` gives only its path and query, so the API key never
        leaves the API host (staging answers with a legacy host). A 429, a 5xx
        or a transport error after the stream first opened is retried. An
        exception raised in the loop body propagates as it is. The connection
        closes with the generator: call its ``close()`` to stop early while
        still holding it.
        """
        stream = WebhookListenerStream(
            self._client, _stream_url_of(listener), last_event_id=last_event_id
        )
        return iter(stream)


def _stream_url_of(listener: ManzaResponse | Mapping[str, Any] | str) -> str | None:
    if isinstance(listener, ManzaResponse):
        listener = listener.body if isinstance(listener.body, Mapping) else {}
    if isinstance(listener, Mapping):
        url = listener.get("stream_url")
        return url if isinstance(url, str) else None
    return listener
