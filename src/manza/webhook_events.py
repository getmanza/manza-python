"""Mirrors lib/manza/webhook_events.rb.

Webhook event type names, for ``webhook_endpoints.create(events=...)``,
``webhook_listeners.create(events=...)`` and matching a delivery's
``event_type`` (the ``event`` of its payload). The API adds events over time:
treat ``event_type`` as an open string and ignore names you do not handle.
"""

from __future__ import annotations

from typing import Final

# A payment link's card payment was refunded, charged back, or (South Africa
# only) disputed. ``data`` carries ``payment_link``, ``card_topup_id`` and
# ``reversal`` (see ``Reversal``). Sent only to an endpoint subscribed to the
# event by name.
PAYMENT_LINK_REFUNDED: Final = "payment_link.refunded"
PAYMENT_LINK_CHARGED_BACK: Final = "payment_link.charged_back"
PAYMENT_LINK_DISPUTE_OPENED: Final = "payment_link.dispute_opened"

# The same for a checkout session: ``data`` carries ``checkout_session``,
# ``card_topup_id`` and ``reversal``.
CHECKOUT_SESSION_REFUNDED: Final = "checkout_session.refunded"
CHECKOUT_SESSION_CHARGED_BACK: Final = "checkout_session.charged_back"
CHECKOUT_SESSION_DISPUTE_OPENED: Final = "checkout_session.dispute_opened"


class Reversal:
    """A refund or chargeback on a card payment: the ``reversal`` of a reversal
    webhook and each entry of a checkout session's ``transaction.reversals``.
    Fields: ``id``, ``kind``, ``status``, ``amount`` (a decimal string),
    ``currency_code``, ``occurred_at``, ``completed_at`` (None while pending) and
    ``resolution`` (None until resolved). ``kind``, ``status`` and ``resolution``
    are open strings: the constants name the values known today, and the API
    may send others."""

    KIND_REFUND: Final = "refund"
    KIND_CHARGEBACK: Final = "chargeback"

    STATUS_PENDING: Final = "pending"
    STATUS_COMPLETED: Final = "completed"
    STATUS_CANCELLED: Final = "cancelled"

    #: A chargeback the merchant won (its status is cancelled).
    RESOLUTION_WON: Final = "won"


__all__ = [
    "CHECKOUT_SESSION_CHARGED_BACK",
    "CHECKOUT_SESSION_DISPUTE_OPENED",
    "CHECKOUT_SESSION_REFUNDED",
    "PAYMENT_LINK_CHARGED_BACK",
    "PAYMENT_LINK_DISPUTE_OPENED",
    "PAYMENT_LINK_REFUNDED",
    "Reversal",
]
