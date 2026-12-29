import os
from dotenv import load_dotenv

load_dotenv()

# --- Database ---

DATABASE_URL = os.getenv("DATABASE_URL")

# SQLAlchemy pool per process (api, publisher and worker each have one).
# Defaults equal SQLAlchemy's own; set explicitly to be visible and tunable.
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE") or 5)         # always open
# Max connections of a process = POOL_SIZE + MAX_OVERFLOW; the sum over all
# processes must stay below PostgreSQL's max_connections.
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW") or 10)  # opened under load

# --- RabbitMQ ---

RABBITMQ_URL = os.getenv("RABBITMQ_URL")

# Messages a worker process handles concurrently (unacked at once).
# Keep it <= DB_POOL_SIZE + DB_MAX_OVERFLOW, or handlers wait for a connection.
RABBITMQ_PREFETCH_COUNT = int(os.getenv("RABBITMQ_PREFETCH_COUNT") or 10)

# --- Webhooks ---

# Allow webhook_url to resolve to private addresses (localhost, Docker network).
# Off by default (SSRF protection); turn on only for local development.
IS_WEBHOOK_ALLOW_PRIVATE_URLS = os.getenv("IS_WEBHOOK_ALLOW_PRIVATE_URLS", "false").lower() == "true"

# Fernet key that encrypts clients' webhook secrets in the database.
WEBHOOK_SECRET_ENCRYPTION_KEY = os.getenv("WEBHOOK_SECRET_ENCRYPTION_KEY")
