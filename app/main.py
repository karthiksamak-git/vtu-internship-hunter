"""CLI entry point for VTU Internship Hunter v2.0."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import signal
import sys
from pathlib import Path

from app.application_manager import ApplicationManager
from app.authentication import AuthenticationManager
from app.browser_manager import BrowserManager
from app.config import load_config
from app.database import Database
from app.duplicate_checker import DuplicateChecker
from app.eligibility import EligibilityChecker
from app.listing_extractor import ListingExtractor, RateLimitOrBlockError
from app.message_generator import MessageGenerator
from app.monitor import InternshipMonitor
from app.notifications.gmail import GmailNotifier
from app.notifications.manager import NotificationManager
from app.notifications.webhook import (
    DiscordNotifier,
    NtfyNotifier,
    SmtpEmailNotifier,
    TelegramNotifier,
)
from app.notifications.windows import WindowsNotifier
from app.response_handler import ResponseHandler
from app.skill_matcher import SkillMatcher
from app.utils.logger import setup_logger


def _print_stats(db: Database, top_n: int = 15) -> None:
    stats = db.get_stats()
    print("\n=== VTU Internship Hunter Dashboard ===")
    print(f"Total tracked : {stats.get('total', 0)}")
    for key in ("applied", "notified", "dry_run", "manual_required", "company_limit", "skipped", "failed"):
        if stats.get(key, 0):
            print(f"  {key:<16}: {stats[key]}")
    last_cycle = db.get_state("last_successful_cycle", "never")
    print(f"Last cycle    : {last_cycle}")

    interesting = db.list_listings(statuses=["applied", "notified", "dry_run", "manual_required"], limit=top_n)
    if interesting:
        print(f"\nTop {len(interesting)} Matched / Applied Internships:")
        for idx, row in enumerate(interesting, 1):
            stipend_tag = f" | Stipend: {row['stipend']}" if row.get("stipend") else ""
            ppo_tag = f" | PPO: {row['job_offer_package']}" if row.get("is_job_offer") else ""
            print(
                f"  {idx:>2}. [{row['status'].upper()}] (score={row.get('match_score', 0)}) "
                f"{row['title']} @ {row['company']} — {row.get('payment_type', '')} / "
                f"{row.get('work_mode', '')} / {row.get('location') or 'Remote'}"
                f"{stipend_tag}{ppo_tag}"
            )
            print(f"      {row['url']}")
    print("")


def main() -> int:
    parser = argparse.ArgumentParser(description="VTU Internship Hunter v2.0")
    parser.add_argument("--login", action="store_true", help="Open visible browser to sign in manually and save session")
    parser.add_argument("--once", action="store_true", help="Run a single scan cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate and generate messages without submitting")
    parser.add_argument("--api-only", action="store_true", help="Fast headless scan via VTU v2 REST API (implies --dry-run --once)")
    parser.add_argument(
        "--notify-matches",
        action="store_true",
        help="Send instant notifications (Telegram/Discord/Email) for newly discovered matches in --api-only / --dry-run mode and avoid duplicate alerts",
    )
    parser.add_argument("--sync-applied", action="store_true", help="Sync already-applied internships from portal into SQLite")
    parser.add_argument("--max-pages", type=int, default=None, help="Cap API pages fetched per payment type")
    parser.add_argument("--max-apply", type=int, default=None, help="Cap live applications submitted per cycle")
    parser.add_argument("--stats", action="store_true", help="Show local database summary and top matches")
    parser.add_argument("--export", type=str, default=None, help="Export tracked internships to CSV path")
    parser.add_argument(
        "--account",
        type=str,
        default=None,
        help="Optional account label (e.g. 1jt23cs015) to isolate Chrome profile, SQLite DB, log, and CDP port",
    )
    parser.add_argument(
        "--cdp-port",
        type=int,
        default=None,
        help="Chrome DevTools Protocol port (default: 9222, or deterministic port per --account)",
    )
    args = parser.parse_args()

    cfg = load_config()
    account_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (args.account or "").strip()).strip("_").lower()
    if account_slug:
        db_path = cfg.base_dir / "data" / f"internships_{account_slug}.db"
        user_data_dir = cfg.base_dir / "data" / "profiles" / account_slug
        default_log_file = str(cfg.base_dir / "data" / f"hunter_{account_slug}.log")
        default_cdp_port = 9223 + (int(hashlib.sha256(account_slug.encode()).hexdigest()[:4], 16) % 70)
    else:
        db_path = cfg.db_path
        user_data_dir = cfg.user_data_dir
        default_log_file = str(cfg.base_dir / cfg.settings.get("logging", {}).get("file", "data/hunter.log"))
        default_cdp_port = 9222

    cdp_port = args.cdp_port if args.cdp_port is not None else default_cdp_port
    db = Database(db_path)

    if args.stats and not (args.once or args.login or args.api_only or args.sync_applied):
        _print_stats(db)
        if args.export:
            written = db.export_csv(Path(args.export))
            print(f"Exported {written} rows to {args.export}")
        return 0

    if args.export and not (args.once or args.login or args.api_only or args.sync_applied):
        written = db.export_csv(Path(args.export))
        print(f"Exported {written} rows to {args.export}")
        return 0

    log_cfg = cfg.settings.get("logging", {})
    logger = setup_logger(
        level=log_cfg.get("level", "INFO"),
        log_file=default_log_file,
        max_bytes=int(log_cfg.get("max_bytes", 5242880)),
        backup_count=int(log_cfg.get("backup_count", 5)),
    )

    browser_cfg = cfg.settings.get("browser", {})
    mon_cfg = cfg.settings.get("monitoring", {})
    notif_cfg = cfg.settings.get("notifications", {})

    # --login must always open a visible browser window for manual sign-in + Turnstile
    headless = False if args.login else cfg.headless

    browser = BrowserManager(
        user_data_dir=user_data_dir,
        headless=headless,
        slow_mo_ms=int(browser_cfg.get("slow_mo_ms", 50)),
        timeout_ms=int(mon_cfg.get("page_timeout_ms", 30000)),
        navigation_timeout_ms=int(mon_cfg.get("navigation_timeout_ms", 45000)),
        screenshots_dir=cfg.screenshots_dir,
        logger=logger,
        cdp_port=cdp_port,
    )

    auth = AuthenticationManager(cfg.login_url, logger=logger)

    if args.login:
        try:
            page = browser.get_page()
            ok = auth.wait_for_manual_login(page, cfg.internships_url, timeout_seconds=300)
            if ok:
                logger.info("[AUTH] Session saved in %s.", cfg.user_data_dir)
                return 0
            return 1
        finally:
            browser.close()

    gmail = GmailNotifier(
        credentials_path=cfg.gmail_credentials_path,
        token_path=cfg.gmail_token_path,
        recipient_email=cfg.gmail_recipient,
        enabled=notif_cfg.get("gmail", {}).get("enabled", True),
        logger=logger,
    )
    windows = WindowsNotifier(
        enabled=notif_cfg.get("windows", {}).get("enabled", True),
        logger=logger,
    )
    telegram = TelegramNotifier(
        bot_token=cfg.telegram_bot_token,
        chat_id=cfg.telegram_chat_id,
        enabled=notif_cfg.get("telegram", {}).get("enabled", True),
        logger=logger,
    )
    discord = DiscordNotifier(
        webhook_url=cfg.discord_webhook_url,
        enabled=notif_cfg.get("discord", {}).get("enabled", True),
        logger=logger,
    )
    smtp = SmtpEmailNotifier(
        smtp_email=os.getenv("SMTP_EMAIL", ""),
        smtp_password=os.getenv("SMTP_APP_PASSWORD", ""),
        recipients=os.getenv("SMTP_TO_EMAIL", ""),
        smtp_host=os.getenv("SMTP_HOST", "smtp.gmail.com"),
        smtp_port=int(os.getenv("SMTP_PORT", "587")),
        enabled=True,
        logger=logger,
    )
    ntfy = NtfyNotifier(
        topic=cfg.ntfy_topic,
        server_url=cfg.ntfy_server,
        token=cfg.ntfy_token,
        enabled=notif_cfg.get("ntfy", {}).get("enabled", True),
        logger=logger,
    )
    notifier = NotificationManager(
        gmail=gmail, windows=windows, telegram=telegram, discord=discord, smtp=smtp, ntfy=ntfy
    )

    resume_cfg = cfg.eligibility.get("resume", {})
    skill_matcher = SkillMatcher(resume_cfg)
    message_gen = MessageGenerator(
        resume_cfg=resume_cfg,
        provider=cfg.ai_provider,
        max_length=int(cfg.settings.get("ai_message", {}).get("max_length", 1000)),
        model=cfg.ai_model,
    )
    response_handler = ResponseHandler()

    effective_dry_run = args.dry_run or args.api_only or cfg.dry_run
    app_manager = ApplicationManager(
        browser=browser,
        db=db,
        skill_matcher=skill_matcher,
        message_gen=message_gen,
        response_handler=response_handler,
        notifier=notifier,
        dry_run=effective_dry_run,
        notify_matches=args.notify_matches,
        supervised_first_apply=cfg.supervised_first_apply,
        logger=logger,
    )

    extractor = ListingExtractor(
        base_url=cfg.base_url,
        api_base_url=cfg.api_base_url,
        page_delay_seconds=cfg.api_page_delay_seconds,
        max_pages_per_type=cfg.max_pages_per_type,
        logger=logger,
    )

    monitor = InternshipMonitor(
        config=cfg,
        browser=browser,
        auth=auth,
        extractor=extractor,
        eligibility=EligibilityChecker(cfg.eligibility),
        duplicate_checker=DuplicateChecker(db, skip_notified=args.notify_matches),
        app_manager=app_manager,
        db=db,
        notifier=notifier,
        logger=logger,
        skill_matcher=skill_matcher,
        api_only=args.api_only,
        max_pages=args.max_pages,
        max_apply=args.max_apply,
    )

    def _handle_sig(_signum, _frame):
        logger.info("[SIGNAL] Shutdown requested.")
        monitor.stop()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        if args.sync_applied:
            page = browser.get_page()
            if auth.ensure_authenticated(page, cfg.internships_url):
                monitor.sync_applied_from_portal(page)
            else:
                logger.warning("[AUTH] Not logged in. Run --login first.")
                return 1
            if not args.once:
                return 0

        if args.once or args.api_only:
            try:
                monitor.run_once()
            except RateLimitOrBlockError as exc:
                logger.error("[RATE_LIMIT] Scan paused due to HTTP %s: %s", exc.status_code, exc)
                return 2
        else:
            monitor.run_forever()
    finally:
        if not args.api_only:
            browser.close()

    if args.stats:
        _print_stats(db)
    if args.export:
        written = db.export_csv(Path(args.export))
        print(f"Exported {written} rows to {args.export}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
