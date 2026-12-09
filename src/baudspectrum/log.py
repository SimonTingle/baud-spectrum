"""Logging setup: rotating file handler for the ``baudspectrum`` logger."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "baudspectrum"
_MAX_BYTES = 1_000_000
_BACKUP_COUNT = 3


def setup(path: Path, verbose: bool = False) -> logging.Logger:
    """Configure the package logger to write to ``path`` (1 MB x 3 rotation).

    Calling this again replaces the previously installed handlers, so it is safe
    to call more than once.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    handler = RotatingFileHandler(
        path, maxBytes=_MAX_BYTES, backupCount=_BACKUP_COUNT, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    return logger
