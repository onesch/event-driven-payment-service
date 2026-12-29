from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.client_service.models.client import Client


class ClientRepository:
    """
    Repository for managing Client entities in the database.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_active_by_api_key_hash(self, api_key_hash: str) -> Client | None:
        result = await self.session.execute(
            select(Client).where(
                Client.api_key_hash == api_key_hash,
                Client.is_active.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, client_id: int) -> Client | None:
        return await self.session.get(Client, client_id)

    async def get_by_name(self, name: str) -> Client | None:
        result = await self.session.execute(
            select(Client).where(Client.name == name)
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        name: str,
        api_key_hash: str,
        webhook_secret_encrypted: str,
    ) -> Client:
        client = Client(
            name=name,
            api_key_hash=api_key_hash,
            webhook_secret_encrypted=webhook_secret_encrypted,
        )
        self.session.add(client)
        await self.session.flush()
        await self.session.refresh(client)

        return client
