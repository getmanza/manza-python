"""Mirror of spec/manza/resources/webhook_deliveries_spec.rb.

The seed sends a test ping to MANZA_FIXTURE_WEBHOOK_ID (an example.com URL) and
keeps its delivery id. A delivery fails only after its last retry, about 28h
later, so at record time it is pending or succeeded: the retry cassette records
the refusal, not the 202."""

from __future__ import annotations

import json

import httpx
import pytest

from manza import Manza, ManzaValidationError, Page
from tests.fixture_ids import FIXTURE_IDS


def test_list_returns_a_page_of_the_endpoints_deliveries(make_client):
    manza = make_client(["webhook_deliveries/list"])
    page = manza.webhook_deliveries.list(FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_ID"], limit=10)

    assert isinstance(page, Page)
    delivery = next(
        d for d in page.data if d["id"] == FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_DELIVERY_ID"]
    )
    assert delivery["endpoint_id"] == FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_ID"]
    assert isinstance(delivery["event_type"], str)
    assert isinstance(delivery["status"], str)
    assert isinstance(delivery["attempts"], int)
    assert isinstance(delivery["max_attempts"], int)
    assert "payload" not in delivery


def test_list_with_an_unknown_status_raises_validation_error_with_param_status(make_client):
    manza = make_client(["webhook_deliveries/list_invalid_status"])
    with pytest.raises(ManzaValidationError) as info:
        manza.webhook_deliveries.list(FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_ID"], status="bounced")
    assert info.value.status == 400
    assert info.value.param == "status"


def test_get_returns_the_delivery_with_its_payload_and_response_body(make_client):
    manza = make_client(["webhook_deliveries/get"])
    response = manza.webhook_deliveries.get(FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_DELIVERY_ID"])

    assert response.body["id"] == FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_DELIVERY_ID"]
    assert isinstance(response.body["payload"], dict)
    assert "response_body" in response.body


def test_retry_on_a_delivery_that_has_not_failed_raises_validation_error_state_error(
    make_client,
):
    manza = make_client(["webhook_deliveries/retry_not_failed"])
    with pytest.raises(ManzaValidationError) as info:
        manza.webhook_deliveries.retry(FIXTURE_IDS["MANZA_FIXTURE_WEBHOOK_DELIVERY_ID"])
    assert info.value.status == 422
    assert info.value.type == "state_error"
    assert info.value.message == "Only failed deliveries can be retried"


# A failed delivery cannot be recorded (see above); the request shape and the
# 202 body follow getmanza/app spec/requests/api/webhook_deliveries_spec.rb.
def test_retry_posts_to_the_deliverys_retry_path_and_returns_the_queued_answer():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            202,
            headers={"content-type": "application/json"},
            content=json.dumps({"delivery_id": "dlv 1", "status": "queued"}).encode(),
        )

    client = Manza(
        api_key="k",
        base_url="https://staging.manza.example",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    try:
        response = client.webhook_deliveries.retry("dlv 1")
    finally:
        client.close()

    assert [(r.method, str(r.url)) for r in seen] == [
        ("POST", "https://staging.manza.example/api/webhook_deliveries/dlv%201/retry")
    ]
    assert response.status == 202
    assert response.body == {"delivery_id": "dlv 1", "status": "queued"}
