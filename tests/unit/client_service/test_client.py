import hashlib
import pytest
from unittest.mock import AsyncMock, MagicMock
from cryptography.fernet import Fernet, InvalidToken

from src.exceptions import ConflictException, NotFoundException
from src.client_service import manage_clients
from src.client_service.models.client import Client
from src.client_service.security import (
    decrypt_webhook_secret,
    encrypt_webhook_secret,
    hash_api_key,
)
from src.client_service.services.client import ClientCredentials, ClientService

ENCRYPTION_KEY_SETTING = "src.client_service.security.WEBHOOK_SECRET_ENCRYPTION_KEY"


@pytest.fixture
def stored_client() -> Client:
    return Client(
        id=7,
        name="shop-a",
        api_key_hash=hash_api_key("old-key"),
        webhook_secret_encrypted="old-encrypted-secret",
        is_active=True,
    )


# Test cases for webhook secret encryption


def test_webhook_secret_needs_the_same_key(monkeypatch):
    monkeypatch.setattr(ENCRYPTION_KEY_SETTING, Fernet.generate_key().decode())
    encrypted = encrypt_webhook_secret("whsec_test")
    assert decrypt_webhook_secret(encrypted) == "whsec_test"

    monkeypatch.setattr(ENCRYPTION_KEY_SETTING, Fernet.generate_key().decode())
    with pytest.raises(InvalidToken):
        decrypt_webhook_secret(encrypted)


def test_encryption_key_is_required(monkeypatch):
    monkeypatch.setattr(ENCRYPTION_KEY_SETTING, None)

    with pytest.raises(RuntimeError, match="WEBHOOK_SECRET_ENCRYPTION_KEY"):
        encrypt_webhook_secret("whsec_test")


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


async def test_get_by_id(client_repository, stored_client):
    client_repository.session.get.return_value = stored_client

    assert await client_repository.get_by_id(7) is stored_client

    client_repository.session.get.assert_awaited_once_with(Client, 7)


async def test_create_client_row(client_repository):
    client_repository.session.add = MagicMock()

    result = await client_repository.create(
        name="shop-a",
        api_key_hash="some-hash",
        webhook_secret_encrypted="encrypted-secret",
    )

    assert (result.name, result.api_key_hash) == ("shop-a", "some-hash")
    assert result.webhook_secret_encrypted == "encrypted-secret"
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


async def test_create_stores_no_plain_credentials(client_service):
    client_service.repository.get_by_name.return_value = None

    credentials = await client_service.create("shop-a")

    client_service.repository.create.assert_awaited_once()
    stored = client_service.repository.create.await_args.kwargs
    assert stored["name"] == "shop-a"
    assert len(credentials.api_key) >= 43  # 256 bits in base64
    assert stored["api_key_hash"] == hash_api_key(credentials.api_key)
    assert credentials.webhook_secret.startswith("whsec_")
    assert stored["webhook_secret_encrypted"] != credentials.webhook_secret
    assert decrypt_webhook_secret(stored["webhook_secret_encrypted"]) == credentials.webhook_secret


async def test_create_gives_each_client_its_own_credentials(client_service):
    client_service.repository.get_by_name.return_value = None

    first = await client_service.create("shop-a")
    second = await client_service.create("shop-b")

    assert first.api_key != second.api_key
    assert first.webhook_secret != second.webhook_secret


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
    assert stored_client.webhook_secret_encrypted == "old-encrypted-secret"


async def test_rotate_webhook_secret_keeps_the_api_key(client_service, stored_client):
    client_service.repository.get_by_name.return_value = stored_client

    secret = await client_service.rotate_webhook_secret("shop-a")

    assert decrypt_webhook_secret(stored_client.webhook_secret_encrypted) == secret
    assert stored_client.api_key_hash == hash_api_key("old-key")


async def test_get_webhook_secret_returns_the_original(client_service, stored_client):
    stored_client.webhook_secret_encrypted = encrypt_webhook_secret("whsec_original")
    client_service.repository.get_by_id.return_value = stored_client

    assert await client_service.get_webhook_secret(7) == "whsec_original"

    client_service.repository.get_by_id.assert_awaited_once_with(7)


async def test_get_webhook_secret_unknown_client(client_service):
    client_service.repository.get_by_id.return_value = None

    with pytest.raises(NotFoundException):
        await client_service.get_webhook_secret(404)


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
        await client_service.rotate_webhook_secret("missing")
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


async def test_create_command_prints_both_credentials(cli_service, capsys):
    cli_service.create.return_value = ClientCredentials(
        api_key="new-key", webhook_secret="whsec_new",
    )

    await manage_clients.main(["create", "shop-a"])

    cli_service.create.assert_awaited_once_with("shop-a")
    output = capsys.readouterr().out
    assert "API key: new-key\n" in output
    assert "Webhook secret: whsec_new\n" in output


@pytest.mark.parametrize(
    "command, method",
    [("rotate-key", "rotate_key"), ("rotate-webhook-secret", "rotate_webhook_secret")],
)
async def test_rotate_command_prints_the_new_value(cli_service, capsys, command, method):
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
