import pytest


@pytest.fixture(autouse=True)
def _no_real_webhooks(webhook_send):
    """Worker tests must never send real HTTP requests."""
