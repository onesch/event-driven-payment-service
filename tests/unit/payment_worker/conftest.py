import pytest


@pytest.fixture(autouse=True)
def _no_real_webhooks(webhook_send, webhook_secret):
    """Worker tests must never send real HTTP requests or read real secrets."""
