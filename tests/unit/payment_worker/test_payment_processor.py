import asyncio
from unittest.mock import call, Mock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from src.payment_service.models.payment import Payment, PaymentStatus
from src.payment_worker.services.payment_processor import (
    PaymentNotFoundError,
    PaymentProcessor,
)
from tests.fixtures.payment_worker import make_payment


def _executed_statement(session) -> str:
    """Compile the UPDATE statement passed to ``session.execute()``."""
    session.execute.assert_awaited_once()

    statement = session.execute.await_args.args[0]

    return str(statement.compile(compile_kwargs={"literal_binds": True}))


# Test cases for loading the payment


@pytest.mark.asyncio
async def test_process_loads_requested_payment(
    processor_session,
    processor_sleep,
    processing_delay,
):
    await PaymentProcessor.process(payment_id=7)

    assert processor_session.get.await_args_list[0] == call(Payment, 7)


@pytest.mark.asyncio
async def test_process_missing_payment_raises_not_found(
    processor_session,
    processor_sleep,
):
    processor_session.get.return_value = None

    with pytest.raises(PaymentNotFoundError, match="Payment 42 not found"):
        await PaymentProcessor.process(payment_id=42)

    processor_sleep.assert_not_awaited()
    processor_session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [PaymentStatus.SUCCEEDED, PaymentStatus.FAILED],
    ids=["succeeded", "failed"],
)
async def test_process_already_processed_payment_is_returned_as_is(
    processor_session,
    processor_session_maker,
    processor_sleep,
    payment_outcome,
    status,
):
    """A retry must reuse the stored result, not roll a new one."""
    payment = make_payment(status)
    processor_session.get.return_value = payment

    result = await PaymentProcessor.process(payment_id=42)

    assert result is payment
    processor_sleep.assert_not_awaited()
    payment_outcome.assert_not_called()
    processor_session.execute.assert_not_awaited()
    processor_session.commit.assert_not_awaited()
    processor_session_maker.assert_called_once_with()


# Test cases for the simulated processing delay


@pytest.mark.asyncio
async def test_process_simulates_processing_delay(
    processor_sleep,
    processing_delay,
    processor_session,
):
    await PaymentProcessor.process(payment_id=42)

    processing_delay.assert_called_once_with(2, 5)
    processor_sleep.assert_awaited_once_with(3.0)


@pytest.mark.asyncio
async def test_process_holds_no_session_while_waiting(
    processor_sleep,
    processing_delay,
    processor_session_maker,
    processor_session,
):
    """The payment is read and updated in two short sessions around the delay."""
    manager = Mock()
    manager.attach_mock(processor_sleep, "sleep")
    manager.attach_mock(processor_session_maker, "session_maker")
    manager.attach_mock(processor_session.__aexit__, "session_exit")

    await PaymentProcessor.process(payment_id=42)

    calls = [name for name, *_ in manager.mock_calls]
    assert calls == [
        "session_maker",
        "session_exit",
        "sleep",
        "session_maker",
        "session_exit",
    ]


# Test cases for selecting the payment result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("roll", "expected_status"),
    [
        (0.0, PaymentStatus.SUCCEEDED),
        (0.5, PaymentStatus.SUCCEEDED),
        (0.8999, PaymentStatus.SUCCEEDED),
        (0.9, PaymentStatus.FAILED),
        (0.95, PaymentStatus.FAILED),
        (0.999, PaymentStatus.FAILED),
    ],
    ids=[
        "zero_roll",
        "middle_roll",
        "just_below_threshold",
        "exact_threshold",
        "high_roll",
        "almost_one",
    ],
)
async def test_process_marks_payment_with_resulting_status(
    processor_session,
    processor_sleep,
    processing_delay,
    payment_outcome,
    roll,
    expected_status,
):
    payment_outcome.return_value = roll

    await PaymentProcessor.process(payment_id=42)

    compiled = _executed_statement(processor_session)

    assert f"SET status='{expected_status.value}'" in compiled


# Test cases for the UPDATE statement built by the processor


@pytest.mark.asyncio
async def test_process_updates_only_requested_payment(
    processor_session,
    processor_sleep,
    processing_delay,
):
    await PaymentProcessor.process(payment_id=7)

    compiled = _executed_statement(processor_session)

    assert "UPDATE payments" in compiled
    assert "WHERE payments.id = 7" in compiled


@pytest.mark.asyncio
async def test_process_does_not_overwrite_processed_payment(
    processor_session,
    processor_sleep,
    processing_delay,
):
    """Only pending payments may transition to a final status."""
    await PaymentProcessor.process(payment_id=42)

    compiled = _executed_statement(processor_session)

    assert "payments.status = 'pending'" in compiled


@pytest.mark.asyncio
async def test_process_sets_processed_at(
    processor_session,
    processor_sleep,
    processing_delay,
):
    await PaymentProcessor.process(payment_id=42)

    compiled = _executed_statement(processor_session)

    assert "processed_at=now()" in compiled


@pytest.mark.asyncio
async def test_process_returns_updated_payment(
    processor_session,
    processor_sleep,
    processing_delay,
    processed_payment,
):
    result = await PaymentProcessor.process(payment_id=42)

    compiled = _executed_statement(processor_session)

    assert "RETURNING" in compiled
    assert result is processed_payment


@pytest.mark.asyncio
async def test_process_concurrent_delivery_returns_stored_result(
    processor_session,
    processor_sleep,
    processing_delay,
    pending_payment,
):
    """If another delivery updated the payment first, its result is returned."""
    stored = make_payment(PaymentStatus.FAILED)
    processor_session.get.side_effect = [pending_payment, stored]
    processor_session.execute.return_value.scalar_one_or_none.return_value = None

    result = await PaymentProcessor.process(payment_id=42)

    assert result is stored
    assert processor_session.get.await_args_list == [
        call(Payment, 42),
        call(Payment, 42),
    ]
    processor_session.commit.assert_awaited_once_with()


# Test cases for the database transaction


@pytest.mark.asyncio
async def test_process_commits_payment_update(
    processor_session,
    processor_sleep,
    processing_delay,
):
    await PaymentProcessor.process(payment_id=42)

    processor_session.execute.assert_awaited_once()
    processor_session.commit.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_process_releases_database_sessions(
    processor_session,
    processor_sleep,
    processing_delay,
):
    await PaymentProcessor.process(payment_id=42)

    assert processor_session.__aenter__.await_count == 2
    assert processor_session.__aexit__.await_args_list == [
        call(None, None, None),
        call(None, None, None),
    ]


@pytest.mark.asyncio
async def test_process_database_error_skips_commit_and_propagates(
    processor_session,
    processor_sleep,
    processing_delay,
):
    processor_session.execute.side_effect = SQLAlchemyError("connection lost")

    with pytest.raises(SQLAlchemyError):
        await PaymentProcessor.process(payment_id=42)

    processor_session.commit.assert_not_awaited()
    # The session must still be released when the UPDATE fails.
    exc_type, *_ = processor_session.__aexit__.await_args.args
    assert exc_type is SQLAlchemyError


@pytest.mark.asyncio
async def test_process_commit_error_propagates(
    processor_session,
    processor_sleep,
    processing_delay,
):
    processor_session.commit.side_effect = SQLAlchemyError("commit failed")

    with pytest.raises(SQLAlchemyError):
        await PaymentProcessor.process(payment_id=42)

    processor_session.execute.assert_awaited_once()
    exc_type, *_ = processor_session.__aexit__.await_args.args
    assert exc_type is SQLAlchemyError


@pytest.mark.asyncio
async def test_process_cancelled_during_delay_skips_update(
    processor_session,
    processor_session_maker,
    processor_sleep,
    processing_delay,
):
    processor_sleep.side_effect = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await PaymentProcessor.process(payment_id=42)

    # Only the initial read happened.
    processor_session_maker.assert_called_once_with()
    processor_session.execute.assert_not_awaited()
