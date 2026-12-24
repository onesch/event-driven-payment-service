from sqlalchemy.ext.asyncio import AsyncSession

from src.exceptions import ConflictException, NotFoundException
from src.payment_service.models.payment import Payment
from src.payment_service.schemas.payment import PaymentCreate
from src.payment_service.repositories.payment import PaymentRepository
from src.outbox_service.repositories.outbox import OutboxRepository


class PaymentService:
    def __init__(self, session: AsyncSession):
        self.repository = PaymentRepository(session)
        self.outbox_repository = OutboxRepository(session)

    async def get(
        self, payment_id: int, client_id: int,
    ) -> Payment:
        """Another client's payment is reported as not found, like a missing one."""
        payment = await self.repository.get_by_id(
            payment_id=payment_id, client_id=client_id,
        )

        if payment is None:
            raise NotFoundException(detail="Payment not found")

        return payment

    async def create(
        self,
        payment: PaymentCreate,
        idempotency_key: str,
        client_id: int,
    ) -> Payment:
        existing_payment = await self.repository.get_by_idempotency_key(
            client_id=client_id, idempotency_key=idempotency_key,
        )

        if existing_payment is not None:
            if (
                existing_payment.amount != payment.amount
                or existing_payment.description != payment.description
                or existing_payment.webhook_url != str(payment.webhook_url)
            ):
                raise ConflictException(
                    detail=(
                        "Idempotency-Key already used with different payment data"
                    )
                )
            return existing_payment

        new_payment = await self.repository.create(
            client_id=client_id,
            idempotency_key=idempotency_key,
            amount=payment.amount,
            description=payment.description,
            webhook_url=str(payment.webhook_url),
        )

        await self.outbox_repository.create(
            event_type="payment.created",
            payload={
                "payment_id": new_payment.id,
            },
        )
        return new_payment
