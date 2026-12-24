import json

import pytest

from src.payment_service.models.payment import PaymentStatus
from src.payment_worker.schemas.webhook import build_payment_event
from tests.fixtures.payment_worker import make_payment


@pytest.mark.parametrize("status", [PaymentStatus.SUCCEEDED, PaymentStatus.FAILED])
def test_build_payment_event_id_and_type(status):
    event = build_payment_event(make_payment(status, payment_id=7))

    assert event.id == f"payment-7-{status.value}"
    assert event.type == f"payment.{status.value}"


def test_build_payment_event_data():
    payment = make_payment(PaymentStatus.FAILED, payment_id=7)

    data = build_payment_event(payment).data

    assert data.payment_id == 7
    assert data.status is PaymentStatus.FAILED
    assert data.amount == payment.amount
    assert data.description == payment.description
    assert data.created_at == payment.created_at
    assert data.processed_at == payment.processed_at


def test_build_payment_event_created_at_is_processing_time():
    payment = make_payment(PaymentStatus.SUCCEEDED)

    assert build_payment_event(payment).created_at == payment.processed_at


def test_build_payment_event_created_at_falls_back_to_payment_creation():
    payment = make_payment(PaymentStatus.PENDING)

    assert build_payment_event(payment).created_at == payment.created_at


def test_build_payment_event_is_the_same_on_every_retry():
    payment = make_payment(PaymentStatus.SUCCEEDED)

    assert build_payment_event(payment) == build_payment_event(payment)


def test_payment_event_json_body():
    body = json.loads(build_payment_event(make_payment(PaymentStatus.SUCCEEDED)).model_dump_json())

    assert body == {
        "id": "payment-42-succeeded",
        "type": "payment.succeeded",
        "created_at": "2026-11-26T12:00:03Z",
        "data": {
            "payment_id": 42,
            "status": "succeeded",
            "amount": "100.00",
            "description": "Test payment",
            "created_at": "2026-11-26T12:00:00Z",
            "processed_at": "2026-11-26T12:00:03Z",
        },
    }
