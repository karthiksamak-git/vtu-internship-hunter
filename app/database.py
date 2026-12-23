"""SQLite state management, analytics, and CSV export for VTU Internship Hunter."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from app.models import ApplicationStatus, Internship
from app.utils.time_utils import utc_now_iso


class Database:
    """Lightweight SQLite persistence with safe auto-migration and reporting."""

    EXTRA_COLUMNS = {
        "stipend": "TEXT",
        "duration": "TEXT",
        "deadline": "TEXT",
        "is_job_offer": "INTEGER DEFAULT 0",
        "job_offer_package": "TEXT",
        "skills_json": "TEXT",
        "domain": "TEXT",
        "match_score": "INTEGER DEFAULT 0",
        "recruiter_message": "TEXT",
    }

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS internships (
                    listing_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    url TEXT NOT NULL,
                    category TEXT,
                    location TEXT,
                    work_mode TEXT,
                    payment_type TEXT,
                    stipend TEXT,
                    duration TEXT,
                    deadline TEXT,
                    is_job_offer INTEGER DEFAULT 0,
                    job_offer_package TEXT,
                    skills_json TEXT,
                    domain TEXT,
                    match_score INTEGER DEFAULT 0,
                    recruiter_message TEXT,
                    status TEXT NOT NULL,
                    reason TEXT,
                    discovered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    applied_at TEXT
                );

                CREATE TABLE IF NOT EXISTS monitor_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(internships)").fetchall()
            }
            for col_name, col_type in self.EXTRA_COLUMNS.items():
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE internships ADD COLUMN {col_name} {col_type}")

    def get_listing(self, listing_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM internships WHERE listing_id = ?", (listing_id,)
            ).fetchone()
            return dict(row) if row else None

    def upsert_listing(
        self,
        internship: Internship,
        status: ApplicationStatus,
        reason: str = "",
        applied_at: str | None = None,
        domain: str = "",
        match_score: int = 0,
        recruiter_message: str = "",
    ) -> None:
        now = utc_now_iso()
        skills_json = json.dumps(internship.skills or [], ensure_ascii=False)
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT discovered_at, applied_at, recruiter_message FROM internships WHERE listing_id = ?",
                (internship.listing_id,),
            ).fetchone()
            discovered_at = existing["discovered_at"] if existing else now
            final_applied_at = applied_at or (existing["applied_at"] if existing else None)
            final_message = recruiter_message or (existing["recruiter_message"] if existing else "")

            conn.execute(
                """
                INSERT INTO internships (
                    listing_id, title, company, url, category, location,
                    work_mode, payment_type, stipend, duration, deadline,
                    is_job_offer, job_offer_package, skills_json, domain,
                    match_score, recruiter_message, status, reason,
                    discovered_at, updated_at, applied_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(listing_id) DO UPDATE SET
                    title = excluded.title,
                    company = excluded.company,
                    url = excluded.url,
                    category = excluded.category,
                    location = excluded.location,
                    work_mode = excluded.work_mode,
                    payment_type = excluded.payment_type,
                    stipend = excluded.stipend,
                    duration = excluded.duration,
                    deadline = excluded.deadline,
                    is_job_offer = excluded.is_job_offer,
                    job_offer_package = excluded.job_offer_package,
                    skills_json = excluded.skills_json,
                    domain = CASE WHEN excluded.domain != '' THEN excluded.domain ELSE internships.domain END,
                    match_score = CASE WHEN excluded.match_score > 0 THEN excluded.match_score ELSE internships.match_score END,
                    recruiter_message = CASE WHEN excluded.recruiter_message != '' THEN excluded.recruiter_message ELSE internships.recruiter_message END,
                    status = excluded.status,
                    reason = excluded.reason,
                    updated_at = excluded.updated_at,
                    applied_at = COALESCE(excluded.applied_at, internships.applied_at)
                """,
                (
                    internship.listing_id,
                    internship.title,
                    internship.company,
                    internship.url,
                    internship.category,
                    internship.location,
                    internship.work_mode,
                    internship.payment_type,
                    internship.stipend,
                    internship.duration,
                    internship.deadline,
                    1 if internship.is_job_offer else 0,
                    internship.job_offer_package,
                    skills_json,
                    domain,
                    match_score,
                    final_message,
                    status.value,
                    reason,
                    discovered_at,
                    now,
                    final_applied_at,
                ),
            )

    def has_terminal_status(self, listing_id: str) -> bool:
        """Return True if listing was already applied, company-limited, or manual-required."""
        row = self.get_listing(listing_id)
        if not row:
            return False
        return row["status"] in {
            ApplicationStatus.APPLIED.value,
            ApplicationStatus.COMPANY_LIMIT.value,
            ApplicationStatus.MANUAL_REQUIRED.value,
        }

    def is_already_notified(self, listing_id: str) -> bool:
        """Return True if listing was already notified or has a terminal status."""
        row = self.get_listing(listing_id)
        if not row:
            return False
        return row["status"] in {
            ApplicationStatus.APPLIED.value,
            ApplicationStatus.COMPANY_LIMIT.value,
            ApplicationStatus.MANUAL_REQUIRED.value,
            ApplicationStatus.NOTIFIED.value,
        }

    def get_stats(self) -> dict[str, int]:
        """Return counts grouped by status plus total."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM internships GROUP BY status"
            ).fetchall()
        counts = {row["status"]: int(row["cnt"]) for row in rows}
        counts["total"] = sum(counts.values())
        return counts

    def list_listings(
        self, statuses: list[str] | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List stored internships ordered by match_score and recency."""
        with self._connect() as conn:
            if statuses:
                placeholders = ",".join("?" for _ in statuses)
                rows = conn.execute(
                    f"SELECT * FROM internships WHERE status IN ({placeholders}) "
                    f"ORDER BY match_score DESC, updated_at DESC LIMIT ?",
                    (*statuses, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM internships ORDER BY match_score DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def export_csv(self, output_path: Path, statuses: list[str] | None = None) -> int:
        """Export internships to CSV for review/tracking. Returns number of exported rows."""
        rows = self.list_listings(statuses=statuses, limit=10000)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "status",
            "domain",
            "match_score",
            "title",
            "company",
            "payment_type",
            "stipend",
            "work_mode",
            "location",
            "duration",
            "deadline",
            "is_job_offer",
            "job_offer_package",
            "url",
            "reason",
            "applied_at",
            "recruiter_message",
        ]
        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
        return len(rows)

    def set_state(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO monitor_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def get_state(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM monitor_state WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else default
