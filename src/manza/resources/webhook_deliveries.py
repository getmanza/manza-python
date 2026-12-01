"""Mirrors lib/manza/resources/webhook_deliveries.rb."""

from __future__ import annotations

from typing import Any

from ..page import MAX_PER_PAGE, Page
from ..response import ManzaResponse
from .base import ResourceBase


class WebhookDeliveries(ResourceBase):
    """The deliveries of webhooks to an endpoint, and their retries. A row
    carries ``id``, ``endpoint_id``, ``event_type``, ``event_id`` (None when the
    payload has none), ``status``, ``attempts``, ``max_attempts``,
    ``response_code``, ``response_time_ms``, ``next_attempt_at`` (pending only),
    ``last_attempted_at``, ``completed_at`` and ``created_at``."""

    #: Delivery ``status`` values.
    STATUSES = ("pending", "succeeded", "failed")

    def list(
        self,
        endpoint_id: str,
        *,
        status: str | None = None,
        limit: int = MAX_PER_PAGE,
        cursor: str | None = None,
    ) -> Page[Any]:
        """GET /api/webhook_endpoints/:endpoint_id/deliveries

        ``status``: failed, pending or succeeded; any other raises
        ``ManzaValidationError`` (400, ``param`` "status"). A deleted endpoint
        raises ``ManzaNotFoundError``. Needs ``webhook_endpoints:read``.
        """
        return self.list_page(
            self.encode_path("api/webhook_endpoints", endpoint_id, "deliveries"),
            {"status": status},
            limit=limit,
            cursor=cursor,
        )

    def get(self, id: str) -> ManzaResponse:
        """GET /api/webhook_deliveries/:id

        The row plus ``payload`` (the JSON sent; None for a
        ``payment.authorization_requested`` delivery unless the key holds
        ``transfers:authorize``) and ``response_body``.
        """
        return self.http_get(self.encode_path("api/webhook_deliveries", id))

    def retry(self, id: str) -> ManzaResponse:
        """POST /api/webhook_deliveries/:id/retry

        Queues one more attempt of a failed delivery: 202
        ``{delivery_id, status: "queued"}``. A delivery that is not failed,
        whose endpoint is disabled, or whose transfer-authorization challenge
        can no longer be answered raises ``ManzaValidationError`` with ``type``
        "state_error", the reason in its message. Needs
        ``webhook_endpoints:write``.
        """
        return self.http_post(self.encode_path("api/webhook_deliveries", id, "retry"))
