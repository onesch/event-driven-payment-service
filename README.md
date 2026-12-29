![Coverage](https://img.shields.io/badge/Coverage-98%25-brightgreen)
![python](https://img.shields.io/badge/Python-v3.12.0-blue)

## Guide

#### 1. PostgreSQL

1.1 Connect to PostgreSQL as an administrator:
```sql
psql -U postgres
```

1.2 Create a database user and database:
```sql
-- Create a database user with a password
CREATE USER <user_name> WITH PASSWORD '<password>';

-- Create a database owned by the new user
CREATE DATABASE <db_name> OWNER <user_name>;

-- Connect to the newly created database
\c <db_name>;

-- Grant privileges on the public schema, existing tables and sequences
GRANT ALL PRIVILEGES ON SCHEMA public TO <user_name>;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO <user_name>;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO <user_name>;
```

1.3 Connect to the database using the newly created user:
```sql
psql -U <user_name> -d <db_name>
```

#### 2. Configure environment variables

2.1 Create a `.env` file and configure the required environment variables from `.env.example`.

2.2 Generate `WEBHOOK_SECRET_ENCRYPTION_KEY`, the key that encrypts clients' webhook secrets in the database:
```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
> ⚠️ Note: Keep this key outside the database and back it up. If it is lost or changed, the stored secrets cannot be decrypted and every client needs a new one (`rotate-webhook-secret`).

#### 3. Alembic

3.1 Apply all pending migrations:
```bash
uv run alembic upgrade head
```
> Note: Use `alembic revision --autogenerate` to create migrations if needed.

3.2 Check migrations:
```bash
uv run alembic check
```

#### 4. API clients

4.1 Create a client and get its API key and webhook secret:
```bash
uv run python -m src.client_service.manage_clients create shop-a
# >>> Client 'shop-a' created. Shown only once:
# >>> API key: ****
# >>> Webhook secret: whsec_****

# in Docker
docker compose exec payment-api uv run python -m src.client_service.manage_clients create shop-a
```
Both values are shown only once, so save them right away:
- **API key** authenticates the client's requests to `/api/v1`: send it in the `X-API-Key` header, over HTTPS in production. The database stores only its SHA-256 hash.
- **Webhook secret** is issued to each client for webhook signing. The database stores it encrypted, not hashed, because signing needs the original value.

4.2 Manage existing clients:

| Command | Effect |
|---|---|
| `rotate-key <name>` | issue a new key, the old one stops working immediately |
| `rotate-webhook-secret <name>` | issue a new webhook secret, the old one is no longer used |
| `deactivate <name>` | reject the client's key, keep its payments |
| `activate <name>` | accept the client's key again |

#### 5. RabbitMQ

5.1 Access RabbitMQ Management UI:

http://localhost:15672/

> Note: Log in using the credentials configured in `.env`.

5.2 Open the _**Queues and Streams**_ tab to inspect queues, messages, consumers and message processing status.

5.3 Topology changes and `PRECONDITION_FAILED`

The RabbitMQ topology is declared on startup by both `outbox-publisher` and `payment-worker` (`src/rabbitmq/topology.py`). RabbitMQ does not allow changing the arguments of an existing queue. If a queue already exists with different arguments, the declaration fails and the service keeps restarting with an error like:

```
PRECONDITION_FAILED - inequivalent arg 'x-dead-letter-exchange' for queue 'payments.new'
```

This happens when:
- `payments.new` was created by an older version without the DLX arguments;
- the `RetryPolicy` in `src/rabbitmq/routes.py` is changed (the `x-message-ttl` of the `payments.new.retry.N` queues changes).

To fix it, delete the outdated queues and restart the services so they declare the topology again:
```bash
docker compose exec rabbitmq rabbitmqctl delete_queue payments.new
docker compose exec rabbitmq rabbitmqctl delete_queue payments.new.retry.1
docker compose exec rabbitmq rabbitmqctl delete_queue payments.new.retry.2
docker compose restart outbox-publisher payment-worker
```
> ⚠️ Note: Deleting a queue also deletes the messages in it. Make sure the queue is empty first (`rabbitmqctl list_queues name messages`). Unpublished events stay safe in the Outbox table, but events that are already in the queue are lost.

#### 6. Docker Compose

6.1 Build images and start all services:
```bash
docker compose up --build -d
```

6.2 Running migrations inside Docker:
```bash
docker compose exec payment-api uv run alembic upgrade head
```

> Useful Docker commands:
```bash
docker compose up -d            # Starting already-built services
docker compose down             # Stopping services without deleting data
docker compose ps               # Viewing running containers
docker compose logs -f          # Viewing logs for all services

# Connecting to PostgreSQL inside Docker
docker compose exec postgres psql -U <user_name> -d <db_name>
```
> ⚠️ Note: `docker compose down -v` removes volumes, including PostgreSQL data. Use this command only when you truly intend to delete the database data.

#### 7. Webhooks

7.1 Signature

Webhooks are signed with the client's webhook secret according to [Standard Webhooks](https://www.standardwebhooks.com/) (`webhook-id`, `webhook-timestamp` and `webhook-signature` headers). The receiver must verify the signature itself, using the raw request body:
```python
from standardwebhooks import Webhook

event = Webhook("whsec_****").verify(raw_body, headers)  # raises WebhookVerificationError
```
The same event may be delivered more than once, so the receiver should skip a `webhook-id` it has already processed and still respond with `2xx`.

7.2 Private addresses

`webhook_url` comes from the client, so the worker only sends webhooks to public addresses (SSRF protection): the host is resolved before every attempt, and if any of its addresses is loopback, private, link-local (cloud metadata), CGNAT, multicast or reserved, the delivery fails without a retry and the message goes to the DLQ.

For local testing, set `IS_WEBHOOK_ALLOW_PRIVATE_URLS=true` to allow URLs such as `http://payment-api:9000/health` or `http://127.0.0.1:9000/health`. Docker Compose sets it to `true` by default; keep it `false` in production.

> ⚠️ Note: The address is checked before the request, and httpx resolves the host again when it connects, so a DNS server that changes its answer in between (DNS rebinding) can still slip through. In production, route webhooks through an egress proxy (e.g. Smokescreen) or restrict the worker's outbound traffic at the network level.

## Testing

1. Create a payment

```bash
curl -X POST http://localhost:9000/api/v1/payments/ \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <API_KEY>" \
  -H "Idempotency-Key: ik-123-abc" \
  -d '{
    "amount": "1.00",
    "description": "text",
    "webhook_url": "http://payment-api:9000/health"
  }'
```

2. Check docker logs

```bash
docker compose logs -f
```

3. RabbitMQ Monitoring

```bash
http://127.0.0.1:15672/
```
> Note: Log in using the credentials configured in `.env`.

4. Run tests

```
uv run pytest

uv run pytest --cov --cov-report=term-missing --cov-config=.coveragerc
```
