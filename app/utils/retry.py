"""Controlled retry helper for recoverable errors."""

import logging
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def retry_call(
    func: Callable[[], T],
    max_retries: int = 3,
    backoff_seconds: float = 5.0,
    recoverable_exceptions: tuple[type[Exception], ...] = (Exception,),
    logger: logging.Logger | None = None,
    operation_name: str = "operation",
) -> T:
    """Execute func with exponential backoff on recoverable exceptions."""
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            return func()
        except recoverable_exceptions as exc:
            last_exc = exc
            if attempt == max_retries:
                break
            wait = backoff_seconds * attempt
            if logger:
                logger.warning(
                    "[RETRY] %s failed (attempt %d/%d): %s. Retrying in %.1fs.",
                    operation_name,
                    attempt,
                    max_retries,
                    exc,
                    wait,
                )
            time.sleep(wait)
    assert last_exc is not None
    raise last_exc
