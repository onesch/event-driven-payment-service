from typing import Annotated
from fastapi import Depends, Security
from sqlalchemy.ext.asyncio import AsyncSession

from src.database.database import get_db
from src.exceptions import UnauthorizedException
from src.client_service.models.client import Client
from src.client_service.security import api_key_header
from src.client_service.services.client import ClientService


async def get_current_client(
    api_key: Annotated[str | None, Security(api_key_header)],
    session: Annotated[AsyncSession, Depends(get_db)],
) -> Client:
    """Return the client that owns ``X-API-Key`` or respond with 401."""
    client = await ClientService(session).authenticate(api_key) if api_key else None

    if client is None:
        raise UnauthorizedException(detail="Invalid or missing API key")

    return client


CurrentClient = Annotated[Client, Depends(get_current_client)]
