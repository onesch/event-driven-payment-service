from dataclasses import dataclass
from sqlalchemy.ext.asyncio import AsyncSession

from src.exceptions import ConflictException, NotFoundException
from src.client_service.models.client import Client
from src.client_service.repositories.client import ClientRepository
from src.client_service.security import (
    encrypt_webhook_secret,
    decrypt_webhook_secret,
    generate_api_key,
    generate_webhook_secret,
    hash_api_key,
)


@dataclass(frozen=True)
class ClientCredentials:
    """What a new client receives; neither value is shown again later."""

    api_key: str
    webhook_secret: str

class ClientService:
    """Issue API keys to clients and recognize clients by their key."""

    def __init__(self, session: AsyncSession):
        self.repository = ClientRepository(session)

    async def authenticate(self, api_key: str) -> Client | None:
        """Return the active client that owns the key, if any."""
        return await self.repository.get_active_by_api_key_hash(
            hash_api_key(api_key)
        )

    async def create(self, name: str) -> ClientCredentials:
        """Create a client and return its API key and webhook secret."""
        if await self.repository.get_by_name(name) is not None:
            raise ConflictException(detail=f"Client '{name}' already exists")

        api_key = generate_api_key()
        webhook_secret = generate_webhook_secret()
        await self.repository.create(
            name=name,
            api_key_hash=hash_api_key(api_key),
            webhook_secret_encrypted=encrypt_webhook_secret(webhook_secret),
        )
        return ClientCredentials(api_key=api_key, webhook_secret=webhook_secret)

    async def rotate_key(self, name: str) -> str:
        """
        Replace the client's key;
        the previous one stops working at once.
        """
        client = await self._get(name)

        api_key = generate_api_key()
        client.api_key_hash = hash_api_key(api_key)
        return api_key

    async def get_webhook_secret(self, client_id: int) -> str:
        """Return the decrypted secret that signs the client's webhooks."""
        client = await self.repository.get_by_id(client_id)

        if client is None:
            raise NotFoundException(detail=f"Client {client_id} not found")

        return decrypt_webhook_secret(client.webhook_secret_encrypted)

    async def rotate_webhook_secret(self, name: str) -> str:
        """
        Replace the client's webhook secret;
        the previous one is no longer used.
        """
        client = await self._get(name)

        webhook_secret = generate_webhook_secret()
        client.webhook_secret_encrypted = encrypt_webhook_secret(webhook_secret)
        return webhook_secret

    async def deactivate(self, name: str) -> None:
        """Block the client's key without deleting the client."""
        client = await self._get(name)
        client.is_active = False

    async def activate(self, name: str) -> None:
        """Accept the client's key again after deactivate()."""
        client = await self._get(name)
        client.is_active = True

    async def _get(self, name: str) -> Client:
        client = await self.repository.get_by_name(name)

        if client is None:
            raise NotFoundException(detail=f"Client '{name}' not found")

        return client
