import logging

import pytest

from src import logging_config


@pytest.fixture
def app_logger(monkeypatch) -> logging.Logger:
    """The ``src`` logger, restored after the test."""
    logger = logging.getLogger(logging_config.APP_LOGGER)
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logging.NOTSET)
    return logger


def test_setup_logging_adds_formatted_handler(app_logger):
    logging_config.setup_logging()

    (handler,) = app_logger.handlers
    assert isinstance(handler, logging.StreamHandler)
    assert handler.formatter._fmt == logging_config.LOG_FORMAT
    assert app_logger.level == logging.INFO


def test_setup_logging_is_idempotent(app_logger):
    logging_config.setup_logging()
    logging_config.setup_logging()

    assert len(app_logger.handlers) == 1


def test_setup_logging_keeps_root_untouched_and_propagates(app_logger):
    """No root handler (no duplicated SQLAlchemy/FastStream lines); caplog still works."""
    root_handlers = list(logging.getLogger().handlers)

    logging_config.setup_logging()

    assert logging.getLogger().handlers == root_handlers
    assert app_logger.propagate is True
