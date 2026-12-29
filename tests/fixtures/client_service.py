import pytest
from unittest.mock import AsyncMock
from sqlalchemy.ext.asyncio import AsyncSession
from cryptography.fernet import Fernet

from src.client_service.repositories.client import ClientRepository
from src.client_service.services.client import ClientService


@pytest.fixture
def client_repository() -> ClientRepository:
    """ClientRepository with a mocked database session."""
    return ClientRepository(AsyncMock(spec=AsyncSession))


@pytest.fixture
def client_service(monkeypatch: pytest.MonkeyPatch) -> ClientService:
    """ClientService with a mocked repository and its own encryption key."""
    monkeypatch.setattr(
        "src.client_service.security.WEBHOOK_SECRET_ENCRYPTION_KEY",
        Fernet.generate_key().decode(),
    )
    service = ClientService(AsyncMock(spec=AsyncSession))
    service.repository = AsyncMock(spec=ClientRepository)
    return service
