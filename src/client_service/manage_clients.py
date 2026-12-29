"""
Manage API clients and their keys:

    python -m src.client_service.manage_clients create <name>
    python -m src.client_service.manage_clients rotate-key <name>
    python -m src.client_service.manage_clients deactivate <name>
    python -m src.client_service.manage_clients activate <name>
"""
import argparse
import asyncio
import sys
from fastapi import HTTPException

from src.database.database import async_session_maker, engine
from src.client_service.services.client import ClientService

COMMANDS = ("create", "rotate-key", "rotate-webhook-secret", "deactivate", "activate")


async def run(command: str, name: str) -> str:
    """Execute the command in one transaction and return the text to print."""
    async with async_session_maker.begin() as session:
        service = ClientService(session)

        match command:
            case "create":
                credentials = await service.create(name)
                message = (
                    f"Client '{name}' created. Shown only once:\n"
                    f"API key: {credentials.api_key}\n"
                    f"Webhook secret: {credentials.webhook_secret}"
                )
            case "rotate-key":
                api_key = await service.rotate_key(name)
                message = f"New API key for '{name}' (shown only once): {api_key}"
            case "rotate-webhook-secret":
                secret = await service.rotate_webhook_secret(name)
                message = f"New webhook secret for '{name}' (shown only once): {secret}"
            case "deactivate":
                await service.deactivate(name)
                message = f"Client '{name}' deactivated"
            case "activate":
                await service.activate(name)
                message = f"Client '{name}' activated"

    # Reached only after a successful commit.
    return message


async def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Manage API clients and their keys")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("name", help="unique client name, e.g. shop-a")
    args = parser.parse_args(argv)

    # Keep the SQL log out of the command output.
    engine.echo = False

    try:
        print(await run(args.command, args.name))
    except HTTPException as exc:
        sys.exit(f"Error: {exc.detail}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
