"""Fast 24/7 new-opening monitor for searchcreators.org VTU CSE Bengaluru Urban internships."""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import re
import sqlite3
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from app.notifications.webhook import DiscordNotifier, NtfyNotifier, SmtpEmailNotifier, TelegramNotifier
from app.utils.time_utils import utc_now_iso

STIPEND_URL = (
    "https://searchcreators.org/vtu-internship/internships/stipend/"
    "?q=&branch=CSE&mode=&city=Bengaluru+Urban&sort="
)
FREE_URL = (
    "https://searchcreators.org/vtu-internship/internships/free/"
    "?q=&branch=CSE&mode=&city=Bengaluru+Urban&sort="
)
SEATS_URL = "https://searchcreators.org/vtu-internship/seats.json"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ARTICLE_RE = re.compile(r"<article\b([^>]*)>(.*?)</article>", re.S | re.I)
_ATTR_RE = re.compile(r'([\w-]+)="([^"]*)"')
_VTU_LINK_RE = re.compile(r'href="(https://vtu\.internyet\.in/internships/[^"]+)"', re.I)
_AMT_RE = re.compile(r'<span\s+class="amt"[^>]*>(.*?)</span>', re.S | re.I)
_FACTS_RE = re.compile(r'<div\s+class="job-facts"[^>]*>(.*?)</div>', re.S | re.I)
_SPAN_RE = re.compile(r"<span[^>]*>(.*?)</span>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_BADGE_STIPEND_RE = re.compile(
    r'/internships/stipend/\?branch=CSE"[^>]*>\s*<span\s+class="num">(\d+)</span>', re.I
)
_BADGE_FREE_RE = re.compile(
    r'/internships/free/\?branch=CSE"[^>]*>\s*<span\s+class="num">(\d+)</span>', re.I
)


@dataclass
class SearchCreatorsOpening:
    job_id: str
    title: str
    company: str
    url: str
    payment_type: str  # "Stipend" | "Free"
    stipend: str = ""
    facts: str = ""
    is_passed: bool = False


def parse_searchcreators_html(
    html_text: str, default_payment: str, fallback_url: str
) -> tuple[list[SearchCreatorsOpening], dict[str, int]]:
    """Parse all job cards and header badge totals from a searchcreators.org HTML page."""
    openings: list[SearchCreatorsOpening] = []
    seen: set[str] = set()

    for attrs_str, inner in _ARTICLE_RE.findall(html_text):
        attrs = dict(_ATTR_RE.findall(attrs_str))
        job_id = attrs.get("data-job", "").strip()
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)

        classes = set(attrs.get("class", "").split())
        is_passed = "passed" in classes or "is-full" in classes

        title = html.unescape(attrs.get("data-title", "")).strip() or f"Internship #{job_id}"
        company = html.unescape(attrs.get("data-co", "")).strip() or "Unknown Company"

        link_m = _VTU_LINK_RE.search(inner)
        url = html.unescape(link_m.group(1)).strip() if link_m else fallback_url

        amt_m = _AMT_RE.search(inner)
        stipend = html.unescape(_TAG_RE.sub("", amt_m.group(1))).strip() if amt_m else ""
        payment_type = "Stipend" if stipend or default_payment == "Stipend" else "Free"

        facts_m = _FACTS_RE.search(inner)
        facts_list = (
            [
                html.unescape(_TAG_RE.sub("", s)).strip()
                for s in _SPAN_RE.findall(facts_m.group(1))
                if _TAG_RE.sub("", s).strip()
            ]
            if facts_m
            else []
        )

        openings.append(
            SearchCreatorsOpening(
                job_id=job_id,
                title=title,
                company=company,
                url=url,
                payment_type=payment_type,
                stipend=stipend,
                facts=" | ".join(facts_list),
                is_passed=is_passed,
            )
        )

    totals: dict[str, int] = {}
    m_stip = _BADGE_STIPEND_RE.search(html_text)
    if m_stip:
        totals["site_stipend"] = int(m_stip.group(1))
    m_free = _BADGE_FREE_RE.search(html_text)
    if m_free:
        totals["site_free"] = int(m_free.group(1))

    return openings, totals


def fetch_html(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_seats(seats_url: str = SEATS_URL, timeout: int = 15) -> dict[str, list]:
    """Fetch live student-reported seat statuses (full / some / open) from seats.json."""
    try:
        raw = fetch_html(seats_url, timeout=timeout)
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def is_limit_reached(job_id: str, seats: dict[str, list]) -> bool:
    """Return True if students reported this company reached its application limit ('full')."""
    entry = seats.get(str(job_id))
    return isinstance(entry, list) and len(entry) > 0 and str(entry[0]).lower() == "full"


def fetch_all_openings(
    stipend_url: str = STIPEND_URL,
    free_url: str = FREE_URL,
    seats_url: str = SEATS_URL,
) -> tuple[list[SearchCreatorsOpening], dict[str, int]]:
    """Fetch Stipend + Free pages + seats.json and return ONLY available (non-full, non-expired) openings."""
    stipend_html = fetch_html(stipend_url)
    free_html = fetch_html(free_url)
    seats = fetch_seats(seats_url)

    stipend_items, totals = parse_searchcreators_html(stipend_html, "Stipend", stipend_url)
    free_items, free_totals = parse_searchcreators_html(free_html, "Free", free_url)
    totals.update(free_totals)

    merged: dict[str, SearchCreatorsOpening] = {}
    for item in stipend_items:
        merged[item.job_id] = item
    for item in free_items:
        if item.job_id not in merged:
            merged[item.job_id] = item

    available_items: list[SearchCreatorsOpening] = []
    skipped_full = 0
    for item in merged.values():
        if item.is_passed or is_limit_reached(item.job_id, seats):
            skipped_full += 1
            continue
        available_items.append(item)

    totals["bengaluru_stipend"] = sum(1 for x in available_items if x.payment_type == "Stipend")
    totals["bengaluru_free_only"] = sum(1 for x in available_items if x.payment_type == "Free")
    totals["bengaluru_total"] = len(available_items)
    totals["skipped_full_or_passed"] = skipped_full
    return available_items, totals


class SeenStore:
    """Lightweight SQLite store tracking seen searchcreators.org job IDs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_openings (
                    job_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    url TEXT NOT NULL,
                    payment_type TEXT NOT NULL,
                    stipend TEXT,
                    first_seen_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM seen_openings").fetchone()
            return int(row[0]) if row else 0

    def get_seen_ids(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT job_id FROM seen_openings").fetchall()
            return {str(r[0]) for r in rows}

    def remove_unseen(self, active_ids: set[str]) -> None:
        """Remove job IDs that are no longer available (e.g. became full) so reopening triggers an alert."""
        existing = self.get_seen_ids()
        to_remove = existing - active_ids
        if not to_remove:
            return
        with self._connect() as conn:
            conn.executemany(
                "DELETE FROM seen_openings WHERE job_id = ?",
                [(jid,) for jid in to_remove],
            )

    def mark_seen(self, items: list[SearchCreatorsOpening]) -> None:
        if not items:
            return
        now = utc_now_iso()
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO seen_openings
                    (job_id, title, company, url, payment_type, stipend, first_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (it.job_id, it.title, it.company, it.url, it.payment_type, it.stipend, now)
                    for it in items
                ],
            )


def run_check(
    db_path: Path,
    ntfy: NtfyNotifier | None = None,
    telegram: TelegramNotifier | None = None,
    discord: DiscordNotifier | None = None,
    smtp: SmtpEmailNotifier | None = None,
    fetcher=fetch_all_openings,
    logger: logging.Logger | None = None,
    notify_on_empty_db: bool = False,
) -> tuple[int, bool]:
    """Run one check cycle. Returns (new_count, seeded_baseline)."""
    store = SeenStore(db_path)
    items, totals = fetcher()
    existing_ids = store.get_seen_ids()
    active_ids = {it.job_id for it in items}

    # Drop previously-seen items that went full/expired so if they reopen later, we alert again
    if existing_ids:
        store.remove_unseen(active_ids)
        existing_ids = store.get_seen_ids()

    # First run: seed baseline without spamming unless notify_on_empty_db=True
    if not existing_ids and not notify_on_empty_db:
        store.mark_seen(items)
        summary = (
            f"Baseline saved: {totals.get('bengaluru_stipend', 0)} Stipend + "
            f"{totals.get('bengaluru_free_only', 0)} Free-only "
            f"({totals.get('bengaluru_total', len(items))} available in Bengaluru Urban CSE; "
            f"site CSE totals: {totals.get('site_stipend', '?')} Stipend / "
            f"{totals.get('site_free', '?')} Free). "
            f"You will only be alerted immediately when NEW or REOPENED openings appear!"
        )
        if logger:
            logger.info("[BASELINE] %s", summary)
        if ntfy:
            ntfy.send(
                message=summary,
                title="VTU Monitor Armed (CSE - Bengaluru Urban)",
                click_url=FREE_URL,
                priority="default",
                tags="white_check_mark",
            )
        return 0, True

    new_items = [it for it in items if it.job_id not in existing_ids]
    if not new_items:
        if logger:
            logger.info(
                "[OK] No new openings (Bengaluru Urban CSE: %d Stipend, %d Free-only | Site CSE: %s Stipend, %s Free).",
                totals.get("bengaluru_stipend", 0),
                totals.get("bengaluru_free_only", 0),
                totals.get("site_stipend", "?"),
                totals.get("site_free", "?"),
            )
        return 0, False

    for item in new_items:
        is_stipend = item.payment_type == "Stipend"
        stipend_label = f" ({item.stipend})" if item.stipend else ""
        title = f"NEW {item.payment_type}{stipend_label}: {item.title} @ {item.company}"
        body = (
            f"{item.title}\n"
            f"Company: {item.company}\n"
            f"Type: {item.payment_type}{stipend_label}\n"
            f"{item.facts}\n"
            f"Apply: {item.url}\n"
            f"(Bengaluru CSE: {totals.get('bengaluru_stipend', 0)} Stipend / "
            f"{totals.get('bengaluru_free_only', 0)} Free)"
        )
        if logger:
            logger.info("[NEW] %s -> %s", title, item.url)
        if ntfy:
            ntfy.send(
                message=body,
                title=title,
                click_url=item.url,
                priority="high" if is_stipend else "default",
                tags="rotating_light,moneybag" if is_stipend else "rotating_light,briefcase",
            )
        if telegram:
            telegram.send(f"{title}\n{body}")
        if discord:
            discord.send(f"**{title}**\n{body}")
        if smtp:
            smtp.send_email(f"[VTU InternYet] {title}", body)

    store.mark_seen(new_items)
    return len(new_items), False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check searchcreators.org for NEW VTU CSE Bengaluru Urban internships"
    )
    parser.add_argument(
        "--db",
        type=str,
        default="data/searchcreators.db",
        help="Path to SQLite seen-openings database",
    )
    parser.add_argument(
        "--notify-initial",
        action="store_true",
        help="Notify all currently available openings even if DB is empty",
    )
    args = parser.parse_args()

    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logger = logging.getLogger("searchcreators")

    ntfy = NtfyNotifier(
        topic=os.getenv("NTFY_TOPIC", ""),
        server_url=os.getenv("NTFY_SERVER", "https://ntfy.sh"),
        token=os.getenv("NTFY_TOKEN", ""),
        logger=logger,
    )
    telegram = TelegramNotifier(
        bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        logger=logger,
    )
    discord = DiscordNotifier(
        webhook_url=os.getenv("DISCORD_WEBHOOK_URL", ""),
        logger=logger,
    )
    smtp = SmtpEmailNotifier(
        smtp_email=os.getenv("SMTP_EMAIL", ""),
        smtp_password=os.getenv("SMTP_APP_PASSWORD", ""),
        recipients=os.getenv("SMTP_TO_EMAIL", ""),
        logger=logger,
    )

    try:
        new_count, seeded = run_check(
            db_path=Path(args.db),
            ntfy=ntfy,
            telegram=telegram,
            discord=discord,
            smtp=smtp,
            logger=logger,
            notify_on_empty_db=args.notify_initial,
        )
        if seeded:
            logger.info("[DONE] Initial baseline seeded cleanly.")
        else:
            logger.info("[DONE] Check complete (%d new opening(s) notified).", new_count)
        return 0
    except Exception as exc:
        logger.error("[ERROR] searchcreators check failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
