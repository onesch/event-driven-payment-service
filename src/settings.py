import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
RABBITMQ_URL = os.getenv("RABBITMQ_URL")

# SQLAlchemy connection pool, per process (api, outbox publisher and worker
# each have their own). The defaults equal SQLAlchemy's own and are set here
# explicitly to make the limit visible and tunable without code changes.
# Connections held open permanently:
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE") or 5)
# Extra connections opened under load and closed when no longer needed:
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW") or 10)
# The sum is the max connections of one process. Across all processes and
# replicas it must stay below PostgreSQL's max_connections.

# Max unacknowledged messages a consumer process holds at once. Each one is
# handled concurrently, so this is also the per-process concurrency limit;
# keep it within DB_POOL_SIZE + DB_MAX_OVERFLOW so handlers do not queue
# for a database connection.
RABBITMQ_PREFETCH_COUNT = int(os.getenv("RABBITMQ_PREFETCH_COUNT") or 10)
