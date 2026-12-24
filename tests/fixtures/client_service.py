import pytest
from unittest.mock import AsyncMock
from sqlalchemy.ext.asyncio import AsyncSession

from src.client_service.repositories.client import ClientRepository
from src.client_service.services.client import ClientService


@pytest.fixture
def client_repository() -> ClientRepository:
    """ClientRepository with a mocked database session."""
    return ClientRepository(AsyncMock(spec=AsyncSession))


@pytest.fixture
def client_service() -> ClientService:
    """ClientService with a mocked repository."""
    service = ClientService(AsyncMock(spec=AsyncSession))
    service.repository = AsyncMock(spec=ClientRepository)
    return service
