"""Manza Python SDK. Mirrors lib/manza.rb."""

from . import transfer_authorization, webhook, webhook_events
from ._version import __version__
from .client import Manza
from .errors import (
    ManzaArgumentError,
    ManzaAuthenticationError,
    ManzaConfigurationError,
    ManzaConflictError,
    ManzaConnectionError,
    ManzaEntityRestrictedError,
    ManzaError,
    ManzaForbiddenError,
    ManzaNotFoundError,
    ManzaPlanLimitReachedError,
    ManzaRateLimitError,
    ManzaServerError,
    ManzaValidationError,
)
from .page import MAX_PER_PAGE, Page
from .resources.accounts import Accounts
from .resources.beneficiaries import Beneficiaries
from .resources.checkout_sessions import CheckoutSessions
from .resources.customers import Customers
from .resources.entity import Entity
from .resources.invoices import Invoices
from .resources.payee_trust_requests import PayeeTrustRequests
from .resources.payment_links import PaymentLinks
from .resources.payments import Payments
from .resources.transfer_authorizer import TransferAuthorizer
from .resources.transfer_drafts import TransferDrafts
from .resources.webhook_deliveries import WebhookDeliveries
from .resources.webhook_endpoints import WebhookEndpoints
from .resources.webhook_listeners import WebhookListeners
from .response import ManzaResponse
from .webhook_events import Reversal
from .webhook_listener_stream import ListenerClosed, ListenerEvent, WebhookListenerStream

VERSION = __version__

__all__ = [
    "MAX_PER_PAGE",
    "VERSION",
    "Accounts",
    "Beneficiaries",
    "CheckoutSessions",
    "Customers",
    "Entity",
    "Invoices",
    "ListenerClosed",
    "ListenerEvent",
    "Manza",
    "ManzaArgumentError",
    "ManzaAuthenticationError",
    "ManzaConfigurationError",
    "ManzaConflictError",
    "ManzaConnectionError",
    "ManzaEntityRestrictedError",
    "ManzaError",
    "ManzaForbiddenError",
    "ManzaNotFoundError",
    "ManzaPlanLimitReachedError",
    "ManzaRateLimitError",
    "ManzaResponse",
    "ManzaServerError",
    "ManzaValidationError",
    "Page",
    "PayeeTrustRequests",
    "PaymentLinks",
    "Payments",
    "Reversal",
    "TransferAuthorizer",
    "TransferDrafts",
    "WebhookDeliveries",
    "WebhookEndpoints",
    "WebhookListenerStream",
    "WebhookListeners",
    "__version__",
    "transfer_authorization",
    "webhook",
    "webhook_events",
]
