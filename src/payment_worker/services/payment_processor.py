import asyncio
import random

from sqlalchemy import func, update

from src.payment_service.models.payment import Payment, PaymentStatus
from src.database.database import async_session_maker

SUCCESS_RATE = 0.9


class PaymentNotFoundError(LookupError):
    """The payment referenced by an event does not exist."""


class PaymentProcessor:
    @staticmethod
    async def process(payment_id: int) -> Payment:
        """
        Bring the payment to a final status and return it.

        Idempotent: a payment that already has a final status (a redelivery,
        or a retry after a failed webhook) is returned as is, without
        simulating the processing again, so its result never changes.
        """
        async with async_session_maker() as session:
            payment = await session.get(Payment, payment_id)

        if payment is None:
            raise PaymentNotFoundError(f"Payment {payment_id} not found")

        if payment.status != PaymentStatus.PENDING:
            return payment

        # Simulate payment processing (2-5 seconds).
        # No database session is held while waiting.
        await asyncio.sleep(random.uniform(2, 5))

        # Simulate payment result (90% success, 10% failure).
        status = (
            PaymentStatus.SUCCEEDED
            if random.random() < SUCCESS_RATE
            else PaymentStatus.FAILED
        )

        async with async_session_maker() as session:
            result = await session.execute(
                update(Payment)
                .where(
                    Payment.id == payment_id,
                    Payment.status == PaymentStatus.PENDING,
                )
                .values(status=status, processed_at=func.now())
                .returning(Payment)
            )
            processed = result.scalar_one_or_none()

            if processed is None:
                # A concurrent delivery of the same event finished first;
                # its result is the one that counts.
                processed = await session.get(Payment, payment_id)

            await session.commit()

        return processed
