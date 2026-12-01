"""Mirrors lib/manza/webhook_listener_stream.rb: reads a listen session's
server-sent event stream (beta) over the client's httpx connection. Built by
``webhook_listeners.stream``; see there for the contract."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Generator, Iterator
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx

from .errors import (
    ManzaArgumentError,
    ManzaConnectionError,
    ManzaError,
    ManzaRateLimitError,
    ManzaServerError,
)

if TYPE_CHECKING:
    from .client import Manza

# Reconnect backoff: doubles from BACKOFF_INITIAL up to BACKOFF_MAX (seconds),
# and resets after a connection delivered a webhook or stayed up for BACKOFF_MAX.
BACKOFF_INITIAL = 0.5
BACKOFF_MAX = 10.0
# The server sends a heartbeat comment every 15 seconds: a connection silent for
# this long is dead, and is reopened with Last-Event-ID.
READ_TIMEOUT = 60.0


@dataclass(frozen=True)
class ListenerEvent:
    """One ``webhook`` frame of a listen session's stream (beta). ``id`` is the
    delivery id, ``body`` the exact JSON text to forward (never re-serialize it:
    a signature covers these bytes), and ``stream_id`` the frame's SSE id, which
    ``last_event_id`` resumes after."""

    id: str
    event_type: str
    event_id: str
    body: str
    stream_id: str | None


@dataclass(frozen=True)
class ListenerClosed:
    """The ``listener_closed`` frame that ends a listen session's stream (beta).
    ``reason`` is an open string: ``closed``, ``revoked`` or ``key_changed``
    today."""

    id: str | None
    reason: str | None


ListenerFrame = ListenerEvent | ListenerClosed

_LINE_END = re.compile(rb"\r\n|\r|\n")
_BOM = b"\xef\xbb\xbf"


class _FrameParser:
    """Parses server-sent events from the chunks of one connection. ``last_id``
    advances only once a frame is complete, so a drop mid-frame re-delivers it."""

    def __init__(self, last_id: str | None) -> None:
        self.last_id = last_id
        self._buffer = b""
        self._started = False
        self._skip_lf = False
        self._reset()

    def feed(self, chunk: bytes) -> Iterator[ListenerFrame]:
        """Yields a ListenerEvent per webhook frame and a ListenerClosed for
        listener_closed; skips comments (heartbeats) and any other event. Lines
        end in CRLF, LF or a lone CR; a leading byte order mark is skipped."""
        self._buffer += chunk
        if not self._started:
            if _BOM.startswith(self._buffer):
                return  # too short to tell yet
            self._buffer = self._buffer.removeprefix(_BOM)
            self._started = True
        # A CR that ended the last chunk may have been the first half of a CRLF.
        if self._skip_lf and self._buffer:
            self._buffer = self._buffer.removeprefix(b"\n")
            self._skip_lf = False
        while (end := _LINE_END.search(self._buffer)) is not None:
            self._skip_lf = end.group() == b"\r" and end.end() == len(self._buffer)
            raw, self._buffer = self._buffer[: end.start()], self._buffer[end.end() :]
            try:
                line = raw.decode("utf-8")
            except UnicodeDecodeError as err:
                raise ManzaError(f"malformed frame: {err}") from err
            if line:
                self._field(line)
            elif (frame := self._dispatch()) is not None:
                yield frame

    def _reset(self) -> None:
        self._event: str | None = None
        self._data: list[str] = []
        self._id: str | None = None

    def _field(self, line: str) -> None:
        if line.startswith(":"):
            return
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            self._event = value
        elif name == "data":
            self._data.append(value)
        elif name == "id" and "\0" not in value:
            self._id = value

    def _dispatch(self) -> ListenerFrame | None:
        # A frame without its own id line carries the last one (the SSE
        # last-event-ID rule).
        stream_id = self._id if self._id is not None else self.last_id
        frame: ListenerFrame | None = None
        if self._event == "webhook":
            frame = self._webhook_event(stream_id)
        elif self._event == "listener_closed":
            frame = self._listener_closed()
        self.last_id = stream_id
        self._reset()
        return frame

    def _webhook_event(self, stream_id: str | None) -> ListenerEvent:
        frame = self._parse_data()
        fields = [frame.get(key) for key in ("id", "event_type", "event_id", "body")]
        # A frame without a body would be forwarded as an empty POST.
        if not all(isinstance(value, str) and value for value in fields):
            raise ManzaError(
                f"malformed webhook frame {stream_id!r}: "
                "missing id, event_type, event_id or body"
            )
        id_, event_type, event_id, body = (str(value) for value in fields)
        return ListenerEvent(
            id=id_, event_type=event_type, event_id=event_id, body=body, stream_id=stream_id
        )

    def _listener_closed(self) -> ListenerClosed:
        frame = self._parse_data()
        id_, reason = frame.get("id"), frame.get("reason")
        return ListenerClosed(
            id=id_ if isinstance(id_, str) else None,
            reason=reason if isinstance(reason, str) else None,
        )

    def _parse_data(self) -> dict[str, Any]:
        try:
            parsed = json.loads("\n".join(self._data))
        except json.JSONDecodeError as err:
            raise ManzaError(f"malformed frame: {err}") from err
        if not isinstance(parsed, dict):
            raise ManzaError("malformed frame: data is not a JSON object")
        return parsed


class WebhookListenerStream:
    """Iterates a listen session's stream: ListenerEvent values, then the
    ListenerClosed that ends it. Lazy: nothing is requested until iteration
    starts. A blank ``stream_url``, or one without a path, raises
    ``ManzaArgumentError`` at construction."""

    def __init__(
        self, client: Manza, stream_url: str | None, *, last_event_id: str | None = None
    ) -> None:
        self._client = client
        self._url = self._target_url(client.base_url, stream_url)
        try:
            httpx.URL(self._url)
        except httpx.InvalidURL as err:
            raise ManzaArgumentError("webhook listener stream_url is not a URL") from err
        self._last_id = last_event_id
        self._opened = False
        self._connected_at = 0.0

    def __iter__(self) -> Generator[ListenerFrame, None, ListenerClosed]:
        # Each iteration is a fresh run: a refused first connect raises.
        self._opened = False
        backoff = BACKOFF_INITIAL
        while True:
            wait = backoff
            delivered = False
            try:
                with closing(self._read_connection()) as connection:
                    for frame in connection:
                        if isinstance(frame, ListenerClosed):
                            yield frame
                            return frame
                        delivered = True
                        yield frame
                # Only a healthy connection resets the backoff: one that opens
                # and drops at once is retried more slowly each time.
                if delivered or time.monotonic() - self._connected_at >= BACKOFF_MAX:
                    backoff = wait = BACKOFF_INITIAL
            except (ManzaConnectionError, ManzaRateLimitError, ManzaServerError) as err:
                if not self._opened:
                    raise
                if isinstance(err, ManzaRateLimitError) and err.retry_after:
                    wait = max(wait, err.retry_after)
            self._sleep(wait)
            backoff = min(backoff * 2, BACKOFF_MAX)

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def _read_connection(self) -> Generator[ListenerFrame, None, None]:
        """One connection: yields its frames, and ends when it drops. Raises a
        ManzaError for a refused connect and ManzaConnectionError when it never
        opened."""
        streaming = False
        parser = _FrameParser(self._last_id)
        try:
            # A redirect is never followed (it could carry the key elsewhere):
            # a 3xx raises like any other refusal.
            with self._client._http.stream(
                "GET",
                self._url,
                headers=self._headers(),
                timeout=httpx.Timeout(READ_TIMEOUT, connect=min(self._client.timeout, 10.0)),
                follow_redirects=False,
            ) as response:
                self._raise_unless_stream(response)
                streaming = True
                self._opened = True
                self._connected_at = time.monotonic()
                for chunk in response.iter_bytes():
                    yield from parser.feed(chunk)
        except httpx.HTTPError as err:
            if not streaming:
                raise ManzaConnectionError(f"Stream connection failed: {err}") from err
        finally:
            self._last_id = parser.last_id

    def _headers(self) -> dict[str, str]:
        headers = self._client._default_headers("text/event-stream")
        headers["Cache-Control"] = "no-cache"
        # A compressed stream would be buffered by the decoder.
        headers["Accept-Encoding"] = "identity"
        if self._last_id:
            headers["Last-Event-ID"] = self._last_id
        return headers

    def _raise_unless_stream(self, response: httpx.Response) -> None:
        if not 200 <= response.status_code < 300:
            response.read()
            raise self._client._error_for(response)
        content_type = response.headers.get("content-type", "")
        if content_type.split(";")[0].strip().lower() != "text/event-stream":
            # Not a ManzaConnectionError: a misrouted answer is not retried.
            raise ManzaError(
                f"Stream answered {response.status_code} with Content-Type "
                f"{content_type!r}, not text/event-stream",
                status=response.status_code,
            )

    @staticmethod
    def _target_url(base_url: str, stream_url: str | None) -> str:
        """The stream_url's path and query on the client's base URL. An absolute
        stream_url's own scheme and host are ignored, so the API key never leaves
        the API host: staging answers with a legacy host (staging.zazu.ma) while
        clients talk to ma.manza.dev, the same app."""
        if not stream_url:
            raise ManzaArgumentError("webhook listener has no stream_url")
        try:
            ref = urlsplit(stream_url)
        except ValueError as err:
            raise ManzaArgumentError("webhook listener stream_url is not a URL") from err
        path = ref.path.lstrip("/")
        if not path:
            raise ManzaArgumentError("webhook listener stream_url has no path")
        if ref.query:
            path = f"{path}?{ref.query}"
        return f"{base_url}/{path}"
