from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, UniqueConstraint, func, true
from sqlalchemy.orm import Mapped, mapped_column

from src.database.models.base import Base


class Client(Base):
    """
    SQLAlchemy model representing an API client (e.g. a merchant backend).

    Only the hash of the API key is stored, and the webhook secret is
    encrypted, so a database leak does not expose working credentials.
    """

    __tablename__ = "clients"

    __table_args__ = (
        UniqueConstraint("name", name="uq_clients_name"),
        UniqueConstraint("api_key_hash", name="uq_clients_api_key_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    api_key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    webhook_secret_encrypted: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true(), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
