from pathlib import Path
from app.database import Database
from app.duplicate_checker import DuplicateChecker
from app.models import ApplicationStatus, Internship


def test_duplicate_prevention(tmp_path: Path):
    db = Database(tmp_path / "test.db")
    checker = DuplicateChecker(db)

    item = Internship("99", "Python Intern", "Acme", "https://vtu.internyet.in/internships/99")
    assert not checker.is_duplicate(item)[0]

    db.upsert_listing(item, ApplicationStatus.APPLIED, "Confirmed", applied_at="2026-12-23T10:00:00Z")
    is_dup, reason = checker.is_duplicate(item)
    assert is_dup
    assert "applied" in reason.lower()
