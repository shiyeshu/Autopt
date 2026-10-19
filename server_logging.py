"""Keep provider and task payload logs out of the server console."""
import logging


def configure_server_logging():
    for name in ("httpx", "httpcore", "openai", "autopt.task"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
    logging.getLogger("autopt.task.tools").handlers.clear()
    logging.getLogger("autopt.task.tools").propagate = True
