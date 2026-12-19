"""Application logging defaults used by the API and background workers."""

import logging
import os


def configure_logging() -> None:
    """Configure concise, timestamped logs without exposing credentials."""

    level = os.getenv("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
        force=False,
    )
