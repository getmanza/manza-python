# manza

Python SDK for the [Manza API](https://ma.manza.finance).

## Install

```bash
pip install manza
```

Requires Python 3.11+.

## Quick start

```python
from manza import Manza

client = Manza(api_key="sk_live_...")

client.entity.get()
client.accounts.list(currency_code="MAD")
client.customers.list(q="Acme")
client.customers.create(
    customer_type="business",
    company_name="Acme Corp",
    email="billing@acme.com",
)

client.invoices.list()
client.invoices.create(
    customer_id=customer_id,
    account_id=account_id,  # required: the account the invoice is paid into
    issue_date="2026-11-14",
    due_date="2026-12-14",
    generate_payment_link=True,  # a card payment link, made when approved (payment_links:write)
    items=[{"description": "Consulting", "quantity": 10, "unit_price": "150.00"}],
)
client.payment_links.cancel(payment_link_id)
client.webhook_endpoints.list()

client.checkout_sessions.create(
    account_id=account_id,
    amount="100.00",
    success_url="https://example.com/ok",
    cancel_url="https://example.com/cancel",
)
client.checkout_sessions.get(session_id)
```

The client picks up `MANZA_API_KEY`, `MANZA_BASE_URL`, `MANZA_API_VERSION`, and
`MANZA_TIMEOUT` from the environment if you don't pass them. The old `ZAZU_*`
names still work in 1.x and 2.0 and emit a one-time `FutureWarning`.

### Hosts

The default base URL is `https://ma.manza.finance` (Morocco). For South Africa:

```python
client = Manza(api_key="sk_live_...", base_url="https://za.manza.finance")
```

The replay tests run against the staging host `https://ma.manza.dev`.

## Webhook endpoints and deliveries

```python
client.webhook_endpoints.retry_failed("01a0...")  # 202 {status: "queued", count}: failed deliveries of the last 7 days

client.webhook_deliveries.list("01a0...", status="failed")  # an endpoint's deliveries
client.webhook_deliveries.get("01a5...")                     # adds payload and response_body
client.webhook_deliveries.retry("01a5...")                   # 202; one that has not failed raises ManzaValidationError (state_error)
```

`event_type` is an open string. `manza.webhook_events` names the reversal events
(`PAYMENT_LINK_REFUNDED`, `CHECKOUT_SESSION_CHARGED_BACK`, …; the `*_DISPUTE_OPENED`
ones are South Africa only, and every one is sent only to an endpoint that subscribes
to it by name). Their `data.reversal`, and each entry of a checkout session's
`transaction.reversals` (once paid; an unpaid session's `transaction` is None), carries
open-string `kind`, `status` and `resolution`, with the values known today in
`manza.Reversal`. Payment links and checkout sessions carry `reversed_amount`.

## Listen sessions (beta)

A copy of the entity's webhook events streamed to a local tool, with no public endpoint
(what `manza listen` uses). Needs the `webhook_listeners:write` scope;
`authorizer=True` also mirrors transfer-authorization challenges and needs
`transfers:authorize`. Beta: this surface may change in a minor release.

```python
import time

from manza import ListenerClosed, ListenerEvent, webhook

listener = client.webhook_listeners.create(events=["payment_link.paid"]).body  # [] = every event; 12h session

for event in client.webhook_listeners.stream(listener):
    if isinstance(event, ListenerEvent):  # id (delivery), event_type, event_id, body (the exact JSON text), stream_id
        timestamp = int(time.time())
        signature = webhook.sign(payload=event.body, timestamp=timestamp, secret=listener["signing_secret"])
        # POST event.body to the local server with X-Manza-Signature / X-Manza-Timestamp
    elif isinstance(event, ListenerClosed):  # reason: closed, revoked or key_changed; the stream ends here
        print("listen session", event.reason)

client.webhook_listeners.close(listener["id"])
```

The stream reconnects a dropped connection with `Last-Event-ID` (0.5s to 10s backoff,
honouring a 429's `Retry-After`), so no frame the server still keeps (about 5 minutes)
is lost or repeated; pass `last_event_id=` to resume after a `stream_id` from an earlier
run. It raises, ending the stream, on a refused connect with the class for its status
(`ManzaForbiddenError` for the API's 403, which also answers a reconnect to an expired
session, `ManzaAuthenticationError` for a 401, and on the first connect
`ManzaRateLimitError` or `ManzaServerError` too), on a first connect that fails
(`ManzaConnectionError`), and on a malformed frame. The stream is read on the
client's base URL (an absolute `stream_url` gives only its path), so the key never leaves
the API host. The iterator is lazy: the connection opens on the first `next()`.

## Beneficiaries and trusted payees

```python
beneficiary = client.beneficiaries.create(
    beneficiary_type="business",  # "individual" | "business"
    company_name="Acme Corp",
    email="ap@acme.com",
).body

account = client.beneficiaries.create_external_account(
    beneficiary["id"], account_number="..."  # bank_identifier is required in ZA only
).body
client.beneficiaries.list_external_accounts(beneficiary["id"])  # Page
client.beneficiaries.get_external_account(beneficiary["id"], account["id"])

# Ask for the account to be trusted; a member approves it in the app.
request = client.payee_trust_requests.create([account["id"]]).body
client.payee_trust_requests.get(request["id"])
```

## Transfers and machine authorization

```python
draft = client.payments.create(
    account_id=account_id,
    beneficiary_id=beneficiary_id,
    amount="250.00",
    client_reference="po_1",  # unique per entity, at most 128 characters
    transfer_method="standard",  # optional rail: eft/rtc (ZA), standard/instant (MA)
).body
client.payments.get(draft["id"])  # authorization: status, refusal_reason

client.transfer_authorizer.get()  # status, suspension_reason, limits, daily_authorized_total,
                                  # trust_new_payees, new_payee_limit
```

A duplicate `client_reference` raises `ManzaConflictError` with `payment_id`
naming the existing draft. `transfer_authorizer.get()` raises
`ManzaNotFoundError` when no authorizer is enrolled. `client.transfer_drafts` is
a deprecated alias of `client.payments` (same methods, `/api/payments`); it
emits a `DeprecationWarning`.

A draft inside your entity's authorization envelope (trusted payee, or a new one
when you allow it, within limits) is sent to your enrolled authorizer endpoint
as a `payment.authorization_requested` webhook carrying an `authorization.id`
and a one-time `nonce`. Your system checks it against its own ledger, signs it
and authorizes it with a **different API key** from the one that created it.
[`examples/transfer_authorizer/`](examples/transfer_authorizer/) runs the whole
flow. The [transfer authorization docs](https://ma.manza.finance/docs/api/transfer-authorization)
cover every step below.

### Setup, step by step

1. **Feature flags.** Ask support to enable API transfers and transfer authorization (`release_api_webhook_authorization`) on your workspace.
2. **Two API keys.** Key A creates drafts (`transfers:write`; `beneficiaries:request_trust` for step 6; `entity:read`, `accounts:read`, `webhook_endpoints:read` and `beneficiaries:read` for the preflight in step 7). Key B answers the challenges (`transfers:authorize`). The creating key is always refused with 403 `same_key_forbidden`, so keep key B and the signing secret on the system that holds your ledger. Bind key B to an IP allowlist: authorizing from a key without one is refused with 403 `unrestricted_api_key`. Bind key A to one too if you allow new payees (step 6): a draft to a new payee from a key without an allowlist goes to your approvers (`unrestricted_api_key`).
3. **A stable public URL.** Your authorizer needs an HTTPS URL that never changes: an enrolled endpoint's URL is locked. Use a reserved ngrok domain (`ngrok http --url=your-name.ngrok.app 4599`) or a named Cloudflare tunnel. Never a free ngrok URL: it changes on every restart.
4. **Create the webhook endpoint** at that URL:

   ```python
   client.webhook_endpoints.create(url="https://your-name.ngrok.app/", events=["transfer.executed"])
   ```

   The challenge, `payment.authorization_requested`, needs no subscription: once the endpoint is enrolled (step 5), it is delivered there directly, and it cannot be listed in `events`.

5. **Enrol it in the app**: Settings → Developer → Transfer approval. Pick the endpoint, the currency and both limits, confirm with your two-factor code, and copy the signing secret: it is shown once.
6. **Allow new payees, or trust each payee.** Turn on *Approve transfers to new payees* at enrolment (or later, same page, with your two-factor code) and set the *Limit per transfer to a new payee*. Your authorizer may then approve a transfer to bank details your workspace never trusted, up to that limit, and its signature trusts them: the webhook's `payment.payee_trusted` is `false` for such a transfer. Bank details whose trust was revoked, or that were edited after trusting, still go to your approvers. Without the option, an approver marks the beneficiary's bank account as trusted from the Beneficiaries list, or you ask them to:

   ```python
   client.payee_trust_requests.create(["01a1..."])
   ```

   `trusted` on `client.beneficiaries.get_external_account(...)` says which it is; `trust_new_payees` on `client.transfer_authorizer.get()` says whether the option is on.
7. **Run the preflight, then the example** (from `examples/transfer_authorizer/`, after installing `manza` and filling in `.env`): `python preflight.py` checks what the API shows of steps 1–6 and prints a fix for each that fails. What it cannot see, check by hand: that key B is bound to an IP allowlist, and, for a payee not trusted yet, that *Approve transfers to new payees* is on and key A is bound to an IP allowlist too (it warns, it does not fail). Then `python authorizer.py` in one terminal, `python create_transfer.py` in another.
8. **Troubleshooting**: a draft that goes to your approvers instead has an `authorization` with status `refused` and a `refusal_reason` (`create_transfer.py` prints it in words); `client.transfer_authorizer.get()` shows a suspension and its `suspension_reason`. An authorize answered 409 `authorization_busy` (a bank-detail edit, trust or trust revocation on the same payee was in flight) is safe to retry. The reasons, and an API error's `type`, are in the [transfer authorization docs](https://ma.manza.finance/docs/api/transfer-authorization).

### Verifying the webhook

Pass the **raw request body** (bytes or str), never re-serialized JSON.
`webhook.construct_event` reads `X-Manza-Signature` and `X-Manza-Timestamp`
(any case, the WSGI `HTTP_X_MANZA_*` form, or the legacy `X-Zazu-*` names) from
any headers object with `items()` (a dict, Flask's or Starlette's headers,
`http.server`'s `self.headers`) or ASGI's raw `scope["headers"]` byte pairs, checks the signature in constant time and the
timestamp within 5 minutes, and returns the parsed event (a dict). It raises
`ManzaArgumentError` otherwise:

```python
from manza import ManzaArgumentError, webhook

try:
    event = webhook.construct_event(
        payload=request.get_data(), headers=request.headers, secret=signing_secret
    )
except ManzaArgumentError as err:
    return str(err), 401
```

`webhook.verify(payload=..., signature=..., timestamp=..., secret=...)` returns
a bool instead. Both accept `tolerance=None` to skip the timestamp check. Use it
only to replay a captured delivery in a local tool or test, never on a live
endpoint: without the check, anyone holding a captured delivery can replay it.

### Signing the challenge

Sign the draft from **your own record** of it with the endpoint's signing
secret, using `manza.transfer_authorization`. The SDK builds the v2 input
(`manza.transfer-authorization.v2`), which ends with the payment's
`transfer_method` (an empty segment when it is `None`); compare it with the
webhook's `signature_input_v2`. The webhook's `signature_input` is the v1
string, verified only for clients pinned to `Manza-Version: 2026-03-27`: those
stay on manza 1.x.

```python
import os

from manza import Manza, transfer_authorization as ta

signature_input = ta.signature_input(
    payment_id=draft["id"],
    nonce=event["data"]["authorization"]["nonce"],
    amount=draft["amount"],  # the API's decimal string, verbatim, e.g. "2500.0"
    currency_code=draft["currency_code"],
    account_id=draft["account_id"],
    payee=ta.payee_for(external_account_id=draft["external_account_id"]),
    client_reference=draft["client_reference"],
    transfer_method=draft["transfer_method"],  # required; None signs as ""
)
signature = ta.sign(signing_secret, signature_input)  # lowercase hex HMAC-SHA256

authorizer = Manza(api_key=os.environ["MANZA_AUTHORIZER_API_KEY"])
authorizer.payments.authorize(draft["id"], event["data"]["authorization"]["id"], signature)
# or: authorizer.payments.decline(draft["id"], event["data"]["authorization"]["id"], "reason")
```

`payee_for` takes exactly one of `external_account_id` / `destination_account_id`.
A blank signature raises `ManzaArgumentError` before any request is made. A
wrong signature raises `ManzaValidationError` (`type` `invalid_signature`). Five
on one challenge send the draft to your in-app approvers; five in a row suspend
the authorizer.

## Pagination

List endpoints return a `Page`. Iterate one page or chase cursors:

```python
page = client.invoices.list(limit=25)
for invoice in page:
    ...

# All items, automatic cursor chasing:
for invoice in client.invoices.list().auto_paging_iter():
    ...
```

## Errors

Twelve concrete subclasses; discriminate with `isinstance`. `ManzaValidationError`
covers 400 and 422; its subclass `ManzaPlanLimitReachedError` covers a 422
whose `type` is `plan_limit_reached` (exposing `kind`, `current` and `max`; do
not retry it). `ManzaForbiddenError` covers 403; its subclass
`ManzaEntityRestrictedError` covers `type` `entity_restricted`, sent on every
endpoint while staff keep the entity read-only. `ManzaConflictError` covers 409
and exposes `payment_id`:

```python
from manza import (
    ManzaValidationError,
    ManzaRateLimitError,
    ManzaNotFoundError,
)

try:
    client.invoices.get("nope")
except ManzaNotFoundError as err:
    print(err.status, err.request_id, err.body)
except ManzaRateLimitError as err:
    print("retry after", err.retry_after, "seconds")
```

## Cross-SDK contract

`manza` is one of several Manza SDKs that all replay cassettes recorded by
the canonical [`manza-ruby`](https://github.com/getmanza/manza-ruby) SDK against
staging (`ma.manza.dev`). The wire format is snake_case JSON; request and response shapes match
across every Manza SDK.

## The SDK family

| SDK | Repository | Install |
|---|---|---|
| Ruby (reference implementation, records the cassettes) | [getmanza/manza-ruby](https://github.com/getmanza/manza-ruby) | `gem "manza"` |
| TypeScript / JavaScript | [getmanza/manza-ts](https://github.com/getmanza/manza-ts) | `npm install @getmanza/sdk` |
| Python | [getmanza/manza-python](https://github.com/getmanza/manza-python) (this repo) | `pip install manza` |
| Go | [getmanza/manza-go](https://github.com/getmanza/manza-go) | `go get github.com/getmanza/manza-go` |
| PHP | [getmanza/manza-php](https://github.com/getmanza/manza-php) | `composer require manza/manza-php` |
| Rust | [getmanza/manza-rust](https://github.com/getmanza/manza-rust) | `cargo add manza` |
| Crystal | [getmanza/manza-crystal](https://github.com/getmanza/manza-crystal) | shard `manza` (`github: getmanza/manza-crystal`) |
| Elixir | [getmanza/manza-elixir](https://github.com/getmanza/manza-elixir) | `{:manza, "~> 1.0"}` |
| CLI | [getmanza/cli](https://github.com/getmanza/cli) | `npm install -g @getzazu/cli` or `brew install getmanza/tap/zazu` |

## License

MIT.
