import hashlib
import pytest
from unittest.mock import AsyncMock, MagicMock

from src.exceptions import ConflictException, NotFoundException
from src.client_service import manage_clients
from src.client_service.models.client import Client
from src.client_service.security import hash_api_key
from src.client_service.services.client import ClientService


@pytest.fixture
def stored_client() -> Client:
    return Client(id=7, name="shop-a", api_key_hash=hash_api_key("old-key"), is_active=True)


# Test cases for ClientRepository


async def test_get_active_by_api_key_hash(client_repository, stored_client):
    client_repository.session.execute.return_value = MagicMock(
        scalar_one_or_none=MagicMock(return_value=stored_client),
    )

    result = await client_repository.get_active_by_api_key_hash("some-hash")

    assert result is stored_client

    statement = client_repository.session.execute.await_args.args[0]
    compiled = str(statement.compile(compile_kwargs={"literal_binds": True}))
    assert "clients.api_key_hash = 'some-hash'" in compiled
    assert "clients.is_active IS true" in compiled


async def test_create_client_row(client_repository):
    client_repository.session.add = MagicMock()

    result = await client_repository.create(name="shop-a", api_key_hash="some-hash")

    assert (result.name, result.api_key_hash) == ("shop-a", "some-hash")
    client_repository.session.add.assert_called_once_with(result)
    client_repository.session.flush.assert_awaited_once_with()


# Test cases for ClientService


@pytest.mark.parametrize("api_key", ["test-key", "ключ"], ids=["ascii", "non_ascii"])
async def test_authenticate_looks_up_the_hash(client_service, stored_client, api_key):
    client_service.repository.get_active_by_api_key_hash.return_value = stored_client

    assert await client_service.authenticate(api_key) is stored_client

    client_service.repository.get_active_by_api_key_hash.assert_awaited_once_with(
        hashlib.sha256(api_key.encode()).hexdigest(),
    )


async def test_create_stores_only_the_hash(client_service):
    client_service.repository.get_by_name.return_value = None

    api_key = await client_service.create("shop-a")

    assert len(api_key) >= 43  # 256 bits in base64
    client_service.repository.create.assert_awaited_once_with(
        name="shop-a", api_key_hash=hash_api_key(api_key),
    )


async def test_create_gives_each_client_its_own_key(client_service):
    client_service.repository.get_by_name.return_value = None

    assert await client_service.create("shop-a") != await client_service.create("shop-b")


async def test_create_duplicate_name(client_service, stored_client):
    client_service.repository.get_by_name.return_value = stored_client

    with pytest.raises(ConflictException):
        await client_service.create("shop-a")

    client_service.repository.create.assert_not_awaited()


async def test_rotate_key_replaces_the_hash(client_service, stored_client):
    client_service.repository.get_by_name.return_value = stored_client

    api_key = await client_service.rotate_key("shop-a")

    assert api_key != "old-key"
    assert stored_client.api_key_hash == hash_api_key(api_key)


async def test_deactivate(client_service, stored_client):
    client_service.repository.get_by_name.return_value = stored_client

    await client_service.deactivate("shop-a")

    assert stored_client.is_active is False


async def test_activate(client_service, stored_client):
    stored_client.is_active = False
    client_service.repository.get_by_name.return_value = stored_client

    await client_service.activate("shop-a")

    assert stored_client.is_active is True


async def test_unknown_client(client_service):
    client_service.repository.get_by_name.return_value = None

    with pytest.raises(NotFoundException):
        await client_service.rotate_key("missing")
    with pytest.raises(NotFoundException):
        await client_service.deactivate("missing")
    with pytest.raises(NotFoundException):
        await client_service.activate("missing")


# Test cases for the manage_clients command


@pytest.fixture
def cli_service(monkeypatch) -> AsyncMock:
    """Mock the service, the session factory and the engine used by the command."""
    service = AsyncMock(spec=ClientService)
    monkeypatch.setattr(manage_clients, "ClientService", MagicMock(return_value=service))
    monkeypatch.setattr(manage_clients, "async_session_maker", MagicMock())
    manage_clients.async_session_maker.begin.return_value.__aexit__.return_value = False
    monkeypatch.setattr(manage_clients, "engine", AsyncMock())
    return service


@pytest.mark.parametrize("command, method", [("create", "create"), ("rotate-key", "rotate_key")])
async def test_command_prints_the_key(cli_service, capsys, command, method):
    getattr(cli_service, method).return_value = "new-key"

    await manage_clients.main([command, "shop-a"])

    getattr(cli_service, method).assert_awaited_once_with("shop-a")
    assert capsys.readouterr().out.strip().endswith("new-key")


@pytest.mark.parametrize("command", ["activate", "deactivate"])
async def test_command_changes_access(cli_service, capsys, command):
    await manage_clients.main([command, "shop-a"])

    getattr(cli_service, command).assert_awaited_once_with("shop-a")
    assert capsys.readouterr().out == f"Client 'shop-a' {command}d\n"


async def test_command_reports_errors(cli_service):
    cli_service.create.side_effect = ConflictException(detail="already exists")

    with pytest.raises(SystemExit) as exc:
        await manage_clients.main(["create", "shop-a"])

    assert exc.value.code == "Error: already exists"
