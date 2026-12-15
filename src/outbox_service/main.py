import asyncio

from faststream.rabbit import RabbitBroker

from src.logging_config import setup_logging
from src.outbox_service.services.publisher import OutboxPublisher
from src.rabbitmq.topology import declare_topology
from src.settings import RABBITMQ_URL


async def main() -> None:
    """Initialize RabbitMQ topology and start the publisher."""

    broker = RabbitBroker(url=RABBITMQ_URL)

    async with broker:
        await declare_topology(broker)

        publisher = OutboxPublisher(broker)
        await publisher.run()


if __name__ == "__main__":
    setup_logging()
    asyncio.run(main())
