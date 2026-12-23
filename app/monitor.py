"""Continuous 24/7 monitoring loop with hybrid API scraping, smart enrichment, and safe caps."""

from __future__ import annotations

import logging
import threading
from typing import Any

from app.application_manager import ApplicationManager
from app.authentication import AuthenticationManager
from app.browser_manager import BrowserManager
from app.config import AppConfig
from app.database import Database
from app.duplicate_checker import DuplicateChecker
from app.eligibility import EligibilityChecker
from app.listing_extractor import ListingExtractor, RateLimitOrBlockError
from app.models import ApplicationStatus, EligibilityResult, Internship
from app.notifications.manager import NotificationManager
from app.response_handler import ResponseOutcome
from app.skill_matcher import SkillMatcher
from app.utils.time_utils import interruptible_sleep, utc_now_iso


class InternshipMonitor:
    """Runs continuous sequential monitoring cycles until manually stopped."""

    API_TYPE_MAP = {
        "stipend": "Stipend",
        "free": "Free",
    }

    def __init__(
        self,
        config: AppConfig,
        browser: BrowserManager,
        auth: AuthenticationManager,
        extractor: ListingExtractor,
        eligibility: EligibilityChecker,
        duplicate_checker: DuplicateChecker,
        app_manager: ApplicationManager,
        db: Database,
        notifier: NotificationManager,
        logger: logging.Logger,
        skill_matcher: SkillMatcher | None = None,
        api_only: bool = False,
        max_pages: int | None = None,
        max_apply: int | None = None,
    ) -> None:
        self.config = config
        self.browser = browser
        self.auth = auth
        self.extractor = extractor
        self.eligibility = eligibility
        self.duplicate_checker = duplicate_checker
        self.app_manager = app_manager
        self.db = db
        self.notifier = notifier
        self.logger = logger
        self.skill_matcher = skill_matcher or getattr(app_manager, "skill_matcher", None)
        self.api_only = api_only
        self.max_pages = max_pages
        self.max_apply = max_apply if max_apply is not None else config.max_apply_per_cycle
        self.stop_event = threading.Event()
        self._consecutive_rate_limits = 0
        self._in_interruption = False

    def stop(self) -> None:
        self.stop_event.set()

    def _api_filter_types(self) -> list[str]:
        """Map accepted_payment_types config to VTU API `internship_type` query values."""
        accepted = [
            str(p).strip().lower()
            for p in self.config.eligibility.get("accepted_payment_types", ["stipend", "free"])
        ]
        # Prefer Stipend first so high-value listings are discovered first even under --max-pages
        ordered_keys = [k for k in ("stipend", "free") if k in accepted]
        return [self.API_TYPE_MAP[k] for k in ordered_keys]

    def sync_applied_from_portal(self, page: Any) -> int:
        """Visit /applied-internships and record already-applied slugs into SQLite."""
        synced = 0
        try:
            page.goto(self.config.applied_url, wait_until="domcontentloaded")
            try:
                spinner = page.get_by_text("Loading...", exact=False).first
                if spinner.is_visible(timeout=1500):
                    spinner.wait_for(state="hidden", timeout=10000)
            except Exception:
                pass
            links = page.locator("a[href*='/internships/']")
            count = links.count()
            seen: set[str] = set()
            for idx in range(count):
                href = (links.nth(idx).get_attribute("href") or "").strip()
                if not href:
                    continue
                slug = href.rstrip("/").split("/")[-1]
                if not slug or slug in seen:
                    continue
                seen.add(slug)
                title = (links.nth(idx).inner_text(timeout=1000) or "Applied Internship").strip()
                url = href if href.startswith("http") else f"{self.config.base_url}{href}"
                item = Internship(
                    listing_id=slug,
                    title=title.splitlines()[0] if title else slug,
                    company="Synced from Portal",
                    url=url,
                    already_applied=True,
                )
                if not self.db.has_terminal_status(slug):
                    self.db.upsert_listing(
                        item, ApplicationStatus.APPLIED, "Synced from /applied-internships"
                    )
                    synced += 1
            if self.logger:
                self.logger.info("[SYNC] Synced %d previously applied internship(s).", synced)
        except Exception as exc:
            if self.logger:
                self.logger.warning("[SYNC] Applied-internships sync skipped: %s", exc)
        return synced

    def run_once(self) -> bool:
        """Execute one monitoring cycle. Return False if monitoring must pause/stop."""
        page = None
        if not self.api_only:
            page = self.browser.get_page()
            self.logger.info("[SCAN] Checking official VTU InternYet session & listings.")
            if not self.auth.ensure_authenticated(page, self.config.internships_url):
                self.logger.warning("[AUTH] Login session expired. Manual login required (--login).")
                self.notifier.notify_alert(
                    "Login Expired",
                    "VTU InternYet session expired. Run with --login to sign in manually.",
                )
                return False
        else:
            self.logger.info("[SCAN] Running fast API-only scan against VTU InternYet v2 API.")

        try:
            listings = self.extractor.extract_all(
                page,
                self.config.internships_url,
                internship_types=self._api_filter_types(),
                max_pages=self.max_pages,
                api_only=self.api_only,
            )
        except RateLimitOrBlockError as exc:
            if getattr(exc, "status_code", 429) == 429:
                raise
            self.logger.error("[STOP] Access restriction (HTTP %s) during scan: %s", getattr(exc, "status_code", 403), exc)
            if hasattr(self.notifier, "notify_alert_once"):
                self.notifier.notify_alert_once("hard_block", "Access Restriction (HTTP 403)", str(exc))
            else:
                self.notifier.notify_alert("Access Restriction / Rate Limit", str(exc))
            return False

        self.logger.info("[FOUND] %d listing(s) scanned.", len(listings))

        eligible_batch: list[tuple[Internship, EligibilityResult]] = []
        enriched_count = 0

        for item in listings:
            if self.stop_event.is_set():
                break

            is_dup, dup_reason = self.duplicate_checker.is_duplicate(item)
            if is_dup:
                self.logger.debug("[SKIP] %s (%s) - %s", item.title, item.company, dup_reason)
                continue

            # Cheap list-level prefilter avoids unnecessary detail API calls
            pass_pre, pre_reason, pre_manual = self.eligibility.passes_fast_prefilter(item)
            if not pass_pre:
                self.logger.debug("[SKIP] %s at %s - %s", item.title, item.company, pre_reason)
                status = (
                    ApplicationStatus.MANUAL_REQUIRED
                    if pre_manual
                    else ApplicationStatus.SKIPPED
                )
                self.db.upsert_listing(item, status, pre_reason)
                if pre_manual:
                    self.notifier.notify_manual_required(item, pre_reason)
                continue

            # Enrich candidate with full detail JSON (skills, categories, full description, city)
            if not item.detail_loaded and hasattr(self.extractor, "enrich_detail"):
                try:
                    self.extractor.enrich_detail(item, page=page)
                    enriched_count += 1
                except RateLimitOrBlockError as exc:
                    if getattr(exc, "status_code", 429) == 429:
                        raise
                    self.logger.error("[STOP] Access restriction during detail enrichment: %s", exc)
                    if hasattr(self.notifier, "notify_alert_once"):
                        self.notifier.notify_alert_once("hard_block", "Access Restriction (HTTP 403)", str(exc))
                    else:
                        self.notifier.notify_alert("Access Restriction / Rate Limit", str(exc))
                    return False

            skill_score = (
                self.skill_matcher.match(item).score if self.skill_matcher is not None else 0
            )
            res = self.eligibility.evaluate(item, skill_score=skill_score)
            if not res.eligible:
                self.logger.debug("[SKIP] %s at %s - %s", item.title, item.company, res.reason)
                status = (
                    ApplicationStatus.MANUAL_REQUIRED
                    if res.needs_manual_review
                    else ApplicationStatus.SKIPPED
                )
                self.db.upsert_listing(item, status, res.reason, match_score=skill_score)
                if res.needs_manual_review:
                    self.notifier.notify_manual_required(item, res.reason)
                continue

            self.logger.info(
                "[ELIGIBLE] %s | score=%d | %s at %s (%s, %s%s)",
                res.matched_domain,
                skill_score,
                item.title,
                item.company,
                item.payment_type,
                item.work_mode,
                f", stipend={item.stipend}" if item.stipend else "",
            )
            eligible_batch.append((item, res))

        self.logger.info(
            "[SUMMARY] Enriched %d candidates -> %d eligible internship(s).",
            enriched_count,
            len(eligible_batch),
        )

        ordered = self.eligibility.sort_fairly(eligible_batch)
        applied_this_cycle = 0

        enforce_cap = (not self.app_manager.dry_run) or bool(
            getattr(self.app_manager, "notify_matches", False)
        )
        for item, res in ordered:
            if self.stop_event.is_set():
                break
            if enforce_cap and self.max_apply > 0 and applied_this_cycle >= self.max_apply:
                self.logger.info(
                    "[CAP] Reached max_apply_per_cycle=%d. Remaining %d eligible listing(s) deferred to next cycle.",
                    self.max_apply,
                    len(ordered) - applied_this_cycle,
                )
                break

            self.logger.info("[APPLY] Preparing application: %s at %s", item.title, item.company)
            outcome = self.app_manager.apply(page, item, res)
            if outcome == ResponseOutcome.SUCCESS:
                applied_this_cycle += 1
            elif outcome == ResponseOutcome.CAPTCHA_OR_BLOCKED:
                self.logger.error("[STOP] CAPTCHA or rate-limit/access restriction detected.")
                self.notifier.notify_alert(
                    "Access Restriction / CAPTCHA",
                    "Website returned CAPTCHA, HTTP 403, or HTTP 429. Automation stopped.",
                )
                return False
            elif outcome == ResponseOutcome.LOGIN_EXPIRED:
                self.logger.warning("[AUTH] Session expired during application.")
                self.notifier.notify_alert(
                    "Login Expired",
                    "Session expired during application. Run with --login to sign in manually.",
                )
                return False

        self.db.set_state("last_successful_cycle", utc_now_iso())
        return True

    def _compute_rate_limit_cooldown(self, exc: RateLimitOrBlockError) -> int:
        """Compute progressive cooldown (seconds) respecting Retry-After."""
        base = min(3600, 300 * (2 ** max(0, self._consecutive_rate_limits - 1)))
        retry_after = getattr(exc, "retry_after", None) or 0
        return int(max(base, retry_after))

    def run_forever(self) -> None:
        """Run continuous 24/7 monitoring until stopped."""
        import time

        self.logger.info("[MONITOR] Continuous monitoring active (interval=%ds).", self.config.interval_seconds)
        interval = self.config.interval_seconds

        persisted_until = self.db.get_state("rate_limit_until")
        if persisted_until:
            try:
                remaining = float(persisted_until) - time.time()
                if remaining > 0:
                    self.logger.warning("[RATE_LIMIT] Active persisted cooldown: waiting %.0fs before scanning.", remaining)
                    if interruptible_sleep(remaining, self.stop_event):
                        self.logger.info("[MONITOR] Monitoring stopped.")
                        return
                self.db.set_state("rate_limit_until", "")
            except (TypeError, ValueError):
                self.db.set_state("rate_limit_until", "")

        while not self.stop_event.is_set():
            try:
                should_continue = self.run_once()
                if not should_continue:
                    break
                if self._in_interruption:
                    self._in_interruption = False
                    self._consecutive_rate_limits = 0
                    self.db.set_state("rate_limit_until", "")
                    if hasattr(self.notifier, "clear_alert"):
                        self.notifier.clear_alert("rate_limit_429")
                    self.notifier.notify_alert(
                        "Monitoring Resumed",
                        "VTU InternYet monitoring resumed normally after temporary interruption.",
                    )
            except RateLimitOrBlockError as exc:
                self._consecutive_rate_limits += 1
                self._in_interruption = True
                if self._consecutive_rate_limits > 5:
                    msg = f"Persistent HTTP 429 rate limiting ({self._consecutive_rate_limits}x). Stopping safely: {exc}"
                    self.logger.error("[STOP] %s", msg)
                    if hasattr(self.notifier, "notify_alert_once"):
                        self.notifier.notify_alert_once("rate_limit_stopped", "Monitoring Stopped (HTTP 429)", msg)
                    else:
                        self.notifier.notify_alert("Monitoring Stopped (HTTP 429)", msg)
                    break

                cooldown = self._compute_rate_limit_cooldown(exc)
                self.db.set_state("rate_limit_until", str(time.time() + cooldown))
                self.logger.warning(
                    "[RATE_LIMIT] HTTP 429 detected (%dx). Pausing for %ds before retry. (%s)",
                    self._consecutive_rate_limits,
                    cooldown,
                    exc,
                )
                if hasattr(self.notifier, "notify_alert_once"):
                    self.notifier.notify_alert_once(
                        "rate_limit_429",
                        "HTTP 429 Rate Limit Cooldown",
                        f"VTU API returned HTTP 429. Monitoring paused for {cooldown}s and will auto-resume.",
                    )
                if interruptible_sleep(cooldown, self.stop_event):
                    break
                continue
            except Exception as exc:
                self._in_interruption = True
                self.logger.exception("[ERROR] Recoverable error in monitoring cycle: %s", exc)
                self.db.set_state("last_error", str(exc))
                try:
                    self.browser.close()
                except Exception:
                    pass

            if self.stop_event.is_set():
                break
            self.logger.info("[WAIT] Next monitoring cycle in %d seconds.", interval)
            if interruptible_sleep(interval, self.stop_event):
                break

        self.logger.info("[MONITOR] Monitoring stopped.")
