"""Time formatting and interruptible sleep helpers."""

import threading
from datetime import datetime, timezone


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_now_str() -> str:
    """Return current local timestamp formatted for notifications."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def interruptible_sleep(seconds: float, stop_event: threading.Event) -> bool:
    """Sleep up to `seconds`, returning True if interrupted by stop_event."""
    return stop_event.wait(timeout=max(0.0, seconds))
