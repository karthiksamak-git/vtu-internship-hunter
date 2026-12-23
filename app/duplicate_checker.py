"""Duplicate prevention combining local SQLite state and live website status."""

from app.database import Database
from app.models import Internship


class DuplicateChecker:
    """Prevents duplicate applications across restarts and live sessions."""

    def __init__(self, db: Database, skip_notified: bool = False) -> None:
        self.db = db
        self.skip_notified = skip_notified

    def is_duplicate(self, internship: Internship) -> tuple[bool, str]:
        """Return (is_duplicate, reason)."""
        if internship.already_applied:
            return True, "Already applied on website"
        already_seen = (
            self.db.is_already_notified(internship.listing_id)
            if self.skip_notified
            else self.db.has_terminal_status(internship.listing_id)
        )
        if already_seen:
            row = self.db.get_listing(internship.listing_id)
            status = row["status"] if row else "processed"
            return True, f"Already recorded in local DB ({status})"
        return False, ""
