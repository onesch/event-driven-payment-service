import logging

APP_LOGGER = "src"
LOG_FORMAT = "%(asctime)s %(levelname)-8s - %(name)s | %(message)s"


def setup_logging(level: int = logging.INFO) -> None:
    """
    Print the application's own log records (loggers under ``src``).

    """
    logger = logging.getLogger(APP_LOGGER)

    if logger.handlers:
        return

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(LOG_FORMAT))

    logger.addHandler(handler)
    logger.setLevel(level)
