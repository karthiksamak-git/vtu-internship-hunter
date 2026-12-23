from unittest.mock import MagicMock
from app.monitor import InternshipMonitor
from app.models import Internship
from app.eligibility import EligibilityChecker
from app.duplicate_checker import DuplicateChecker
from app.database import Database
from pathlib import Path
from app.config import load_config


def test_monitor_stops_on_login_expired(tmp_path: Path):
    cfg = load_config(Path(__file__).resolve().parent.parent)
    db = Database(tmp_path / "m.db")
    browser = MagicMock()
    auth = MagicMock()
    auth.ensure_authenticated.return_value = False
    notifier = MagicMock()
    logger = MagicMock()

    mon = InternshipMonitor(
        config=cfg,
        browser=browser,
        auth=auth,
        extractor=MagicMock(),
        eligibility=EligibilityChecker(cfg.eligibility),
        duplicate_checker=DuplicateChecker(db),
        app_manager=MagicMock(),
        db=db,
        notifier=notifier,
        logger=logger,
    )
    assert mon.run_once() is False
    notifier.notify_alert.assert_called_once()
