from decimal import Decimal
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.payment_service.models.payment import Payment


class PaymentRepository:
    """
    Repository for managing Payment entities in the database.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_id(
        self,
        payment_id: int,
        client_id: int,
    ) -> Payment | None:
        result = await self.session.execute(
            select(Payment).where(
                Payment.id == payment_id,
                Payment.client_id == client_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_idempotency_key(
        self,
        client_id: int,
        idempotency_key: str,
    ) -> Payment | None:
        result = await self.session.execute(
            select(Payment).where(
                Payment.client_id == client_id,
                Payment.idempotency_key == idempotency_key,
            )
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        client_id: int,
        idempotency_key: str,
        amount: Decimal,
        description: str | None,
        webhook_url: str,
    ) -> Payment:
        payment = Payment(
            client_id=client_id,
            idempotency_key=idempotency_key,
            amount=amount,
            description=description,
            webhook_url=webhook_url,
        )
        self.session.add(payment)
        await self.session.flush()
        await self.session.refresh(payment)

        return payment
