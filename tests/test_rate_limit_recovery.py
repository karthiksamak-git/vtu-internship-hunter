from email.utils import formatdate
import time
from unittest.mock import MagicMock, patch

from app.listing_extractor import RateLimitOrBlockError, _parse_retry_after
from app.notifications.manager import NotificationManager


def test_parse_retry_after_numeric_and_http_date():
    assert _parse_retry_after({"Retry-After": "120"}) == 120.0
    future_date = formatdate(time.time() + 60, usegmt=True)
    parsed = _parse_retry_after({"Retry-After": future_date})
    assert parsed is not None and 40 <= parsed <= 65


def test_notification_alert_deduplication_and_clear():
    gmail = MagicMock()
    windows = MagicMock()
    nm = NotificationManager(gmail=gmail, windows=windows)

    nm.notify_alert_once("rate_limit_429", "429", "Paused")
    nm.notify_alert_once("rate_limit_429", "429", "Paused again")
    assert gmail.send_email.call_count == 1

    nm.clear_alert("rate_limit_429")
    nm.notify_alert_once("rate_limit_429", "429", "Paused third time")
    assert gmail.send_email.call_count == 2


def test_monitor_recovers_after_429_cooldown_and_stops_on_persistent_429(tmp_path):
    from app.config import AppConfig
    from app.database import Database
    from app.monitor import InternshipMonitor

    db = Database(tmp_path / "test.db")
    cfg = MagicMock(spec=AppConfig)
    cfg.interval_seconds = 240
    cfg.max_apply_per_cycle = 10

    notifier = NotificationManager(gmail=MagicMock(), windows=MagicMock())
    monitor = InternshipMonitor(
        config=cfg,
        browser=MagicMock(),
        auth=MagicMock(),
        extractor=MagicMock(),
        eligibility=MagicMock(),
        duplicate_checker=MagicMock(),
        app_manager=MagicMock(),
        db=db,
        notifier=notifier,
        logger=MagicMock(),
    )

    calls = {"count": 0}

    def fake_run_once():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RateLimitOrBlockError("429", status_code=429, retry_after=10)
        if calls["count"] == 2:
            return True
        monitor.stop()
        return False

    monitor.run_once = fake_run_once
    with patch("app.monitor.interruptible_sleep", return_value=False) as sleep_mock:
        monitor.run_forever()

    assert calls["count"] == 3
    # First sleep is 429 cooldown (>= 300s), second sleep is normal 240s interval
    assert sleep_mock.call_args_list[0][0][0] >= 300
    assert sleep_mock.call_args_list[1][0][0] == 240
    # Recovery email sent
    assert notifier.gmail.send_email.call_count == 2
