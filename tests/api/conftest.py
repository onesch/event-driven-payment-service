from unittest.mock import AsyncMock, Mock
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from src.database.database import get_db
from src.client_service.dependencies import auth as auth_module
from src.payment_service.main import app
from src.client_service.models.client import Client
from src.client_service.services.client import ClientService

API_KEY = "test-api-key"
CLIENT_ID = 7


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """The only key ``ClientService.authenticate`` recognizes in API tests."""
    clients = {API_KEY: Client(id=CLIENT_ID, name="shop-a")}
    service = AsyncMock(spec=ClientService)
    service.authenticate.side_effect = clients.get

    monkeypatch.setattr(auth_module, "ClientService", Mock(return_value=service))
    return API_KEY


@pytest_asyncio.fixture
async def client(api_key: str):
    """
    HTTP client bound to the FastAPI app.
    Sends a valid API key by default.
    Overrides the ``get_db`` dependency to yield a mocked session.
    """
    async def override_get_db():
        yield AsyncMock()

    app.dependency_overrides[get_db] = override_get_db

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-API-Key": api_key},
        ) as http_client:
            yield http_client
    finally:
        app.dependency_overrides.pop(get_db, None)
