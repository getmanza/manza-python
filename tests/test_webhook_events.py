"""The webhook event names and reversal values the API sends (getmanza/app
docs/module-memory/webhook-listeners.md and the reversal webhooks)."""

from __future__ import annotations

from manza import Reversal, webhook_events


def test_names_the_six_reversal_events():
    assert [
        webhook_events.PAYMENT_LINK_REFUNDED,
        webhook_events.PAYMENT_LINK_CHARGED_BACK,
        webhook_events.PAYMENT_LINK_DISPUTE_OPENED,
        webhook_events.CHECKOUT_SESSION_REFUNDED,
        webhook_events.CHECKOUT_SESSION_CHARGED_BACK,
        webhook_events.CHECKOUT_SESSION_DISPUTE_OPENED,
    ] == [
        "payment_link.refunded",
        "payment_link.charged_back",
        "payment_link.dispute_opened",
        "checkout_session.refunded",
        "checkout_session.charged_back",
        "checkout_session.dispute_opened",
    ]


def test_names_the_known_reversal_kind_status_and_resolution_values():
    assert (Reversal.KIND_REFUND, Reversal.KIND_CHARGEBACK) == ("refund", "chargeback")
    assert (Reversal.STATUS_PENDING, Reversal.STATUS_COMPLETED, Reversal.STATUS_CANCELLED) == (
        "pending",
        "completed",
        "cancelled",
    )
    assert Reversal.RESOLUTION_WON == "won"
