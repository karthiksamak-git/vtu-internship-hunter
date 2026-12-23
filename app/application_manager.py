"""Handles opening an internship, validating form fields, and submitting safely."""

from __future__ import annotations

import logging
from typing import Any

from app.browser_manager import BrowserManager
from app.database import Database
from app.message_generator import MessageGenerator
from app.models import ApplicationStatus, EligibilityResult, Internship
from app.response_handler import ResponseHandler, ResponseOutcome
from app.skill_matcher import SkillMatcher
from app.utils.time_utils import local_now_str, utc_now_iso


class ApplicationManager:
    """Executes safe, verified internship applications on VTU InternYet."""

    def __init__(
        self,
        browser: BrowserManager,
        db: Database,
        skill_matcher: SkillMatcher,
        message_gen: MessageGenerator,
        response_handler: ResponseHandler,
        notifier,
        dry_run: bool = False,
        notify_matches: bool = False,
        supervised_first_apply: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        self.browser = browser
        self.db = db
        self.skill_matcher = skill_matcher
        self.message_gen = message_gen
        self.response_handler = response_handler
        self.notifier = notifier
        self.dry_run = dry_run
        self.notify_matches = notify_matches
        self.supervised_first_apply = supervised_first_apply
        self.logger = logger
        self._first_live_done = False

    def _wait_for_detail_ready(self, page: Any, timeout_ms: int = 12000) -> None:
        try:
            spinner = page.get_by_text("Loading...", exact=False).first
            if spinner.is_visible(timeout=1500):
                spinner.wait_for(state="hidden", timeout=timeout_ms)
        except Exception:
            pass
        try:
            page.locator("h2, button[aria-label='Apply Now']").first.wait_for(
                state="visible", timeout=timeout_ms
            )
        except Exception:
            pass

    def _find_apply_trigger(self, page: Any):
        primary = page.locator("button[aria-label='Apply Now']")
        if primary.count() > 0:
            return primary.first
        fallback = page.get_by_role("button", name="Apply Now").or_(
            page.get_by_role("button", name="Apply")
        )
        if fallback.count() > 0:
            return fallback.first
        return None

    def apply(self, page: Any, internship: Internship, elig: EligibilityResult) -> ResponseOutcome:
        """Apply to a single eligible internship and return the verified outcome."""
        match = self.skill_matcher.match(internship)
        recruiter_msg = self.message_gen.generate(internship, match)

        if self.dry_run:
            status = ApplicationStatus.NOTIFIED if self.notify_matches else ApplicationStatus.DRY_RUN
            tag = "[NOTIFY]" if self.notify_matches else "[DRY-RUN]"
            if self.logger:
                self.logger.info(
                    "%s Match=%d | %s | %s at %s (%s, %s%s)",
                    tag,
                    match.score,
                    elig.matched_domain,
                    internship.title,
                    internship.company,
                    internship.payment_type,
                    internship.work_mode,
                    f", stipend={internship.stipend}" if internship.stipend else "",
                )
            self.db.upsert_listing(
                internship,
                status,
                elig.reason,
                domain=elig.matched_domain,
                match_score=match.score,
                recruiter_message=recruiter_msg,
            )
            if self.notify_matches and hasattr(self.notifier, "notify_match"):
                self.notifier.notify_match(
                    internship, elig.matched_domain, match.score, recruiter_msg
                )
            return ResponseOutcome.SUCCESS

        if self.supervised_first_apply and not self._first_live_done:
            if self.logger:
                self.logger.info(
                    "[SUPERVISED] Ready for first live application: %s at %s (%s)\nMessage preview:\n%s",
                    internship.title,
                    internship.company,
                    internship.url,
                    recruiter_msg,
                )
            ans = input("Proceed with first live application? [y/N]: ").strip().lower()
            if ans != "y":
                if self.logger:
                    self.logger.info("[SUPERVISED] Skipped by user.")
                return ResponseOutcome.UNKNOWN_ERROR
            self._first_live_done = True

        resp = page.goto(internship.url, wait_until="domcontentloaded")
        http_status = resp.status if resp else None
        self._wait_for_detail_ready(page)

        body_text = page.inner_text("body")
        pre_check = self.response_handler.classify(body_text, http_status, current_url=page.url)
        if pre_check in (
            ResponseOutcome.CAPTCHA_OR_BLOCKED,
            ResponseOutcome.LOGIN_EXPIRED,
            ResponseOutcome.ALREADY_APPLIED,
            ResponseOutcome.COMPANY_LIMIT,
            ResponseOutcome.CLOSED_OR_EXPIRED,
        ):
            self._record_non_success(internship, pre_check, elig, match.score)
            return pre_check

        apply_btn = self._find_apply_trigger(page)
        if apply_btn is None:
            self.db.upsert_listing(
                internship,
                ApplicationStatus.MANUAL_REQUIRED,
                "Apply button not found on detail page",
                domain=elig.matched_domain,
                match_score=match.score,
            )
            return ResponseOutcome.UNKNOWN_ERROR

        # Check if button already says Applied or is disabled
        try:
            btn_text = apply_btn.inner_text(timeout=1500).strip().lower()
            if "applied" in btn_text:
                self._record_non_success(internship, ResponseOutcome.ALREADY_APPLIED, elig, match.score)
                return ResponseOutcome.ALREADY_APPLIED
            if not apply_btn.is_enabled(timeout=1500):
                self._record_non_success(internship, ResponseOutcome.CLOSED_OR_EXPIRED, elig, match.score)
                return ResponseOutcome.CLOSED_OR_EXPIRED
        except Exception:
            pass

        apply_btn.click()
        page.wait_for_timeout(1200)

        # Clicking Apply Now when session expired redirects client-side to /sign-in
        post_click_text = page.inner_text("body")
        post_click_check = self.response_handler.classify(post_click_text, current_url=page.url)
        if post_click_check in (
            ResponseOutcome.LOGIN_EXPIRED,
            ResponseOutcome.CAPTCHA_OR_BLOCKED,
            ResponseOutcome.COMPANY_LIMIT,
            ResponseOutcome.ALREADY_APPLIED,
        ):
            self._record_non_success(internship, post_click_check, elig, match.score)
            return post_click_check

        # Scope form interactions to the open application modal/dialog if present
        dialog = page.locator("[role='dialog'], [data-slot='dialog-content'], .modal")
        scope = dialog.last if dialog.count() > 0 else page

        # Auto-select single Bengaluru/Head Office location if a location select exists and is unambiguous
        self._handle_optional_location_select(scope)

        # Detect unexpected mandatory inputs (excluding hidden inputs and already-filled selects)
        required_inputs = scope.locator(
            "input[required]:not([type='hidden']):not([type='checkbox']), select[required]"
        )
        unfilled_required = 0
        for idx in range(required_inputs.count()):
            field = required_inputs.nth(idx)
            try:
                val = (field.input_value(timeout=1000) or "").strip()
                if not val:
                    unfilled_required += 1
            except Exception:
                unfilled_required += 1

        if unfilled_required > 0:
            msg = (
                f"Additional mandatory form fields ({unfilled_required}) detected for "
                f"{internship.title} at {internship.company}. Manual completion required."
            )
            if self.logger:
                self.logger.warning("[MANUAL] %s", msg)
            self.db.upsert_listing(
                internship,
                ApplicationStatus.MANUAL_REQUIRED,
                msg,
                domain=elig.matched_domain,
                match_score=match.score,
                recruiter_message=recruiter_msg,
            )
            self.notifier.notify_manual_required(internship, msg)
            return ResponseOutcome.UNKNOWN_ERROR

        # Fill recruiter message textarea inside modal/form
        textarea = scope.locator("textarea").first
        if textarea.count() == 0:
            self.db.upsert_listing(
                internship,
                ApplicationStatus.MANUAL_REQUIRED,
                "Recruiter message textarea not found",
                domain=elig.matched_domain,
                match_score=match.score,
                recruiter_message=recruiter_msg,
            )
            return ResponseOutcome.UNKNOWN_ERROR

        textarea.fill(recruiter_msg)

        submit_btn = scope.get_by_role("button", name="Submit Application").or_(
            scope.get_by_role("button", name="Submit")
        ).or_(scope.get_by_role("button", name="Apply Now")).or_(
            scope.get_by_role("button", name="Apply")
        )
        if submit_btn.count() == 0:
            self.db.upsert_listing(
                internship,
                ApplicationStatus.MANUAL_REQUIRED,
                "Modal submit button not found",
                domain=elig.matched_domain,
                match_score=match.score,
                recruiter_message=recruiter_msg,
            )
            return ResponseOutcome.UNKNOWN_ERROR

        submit_btn.last.click()
        page.wait_for_timeout(2500)

        result_text = page.inner_text("body")
        outcome = self.response_handler.classify(result_text, current_url=page.url)

        if outcome == ResponseOutcome.SUCCESS:
            self.db.upsert_listing(
                internship,
                ApplicationStatus.APPLIED,
                "Confirmed on website",
                applied_at=utc_now_iso(),
                domain=elig.matched_domain,
                match_score=match.score,
                recruiter_message=recruiter_msg,
            )
            if self.logger:
                self.logger.info(
                    "[SUCCESS] Application confirmed: %s at %s",
                    internship.title,
                    internship.company,
                )
            self.notifier.notify_success(internship, elig.matched_domain, local_now_str())
        else:
            self.browser.capture_screenshot(page, prefix=f"apply_{outcome.value}")
            self._record_non_success(internship, outcome, elig, match.score, recruiter_msg)

        return outcome

    @staticmethod
    def _handle_optional_location_select(scope: Any) -> None:
        """If a location <select> has exactly one non-empty option (e.g. Head Office), select it."""
        try:
            selects = scope.locator("select")
            if selects.count() != 1:
                return
            sel = selects.first
            if (sel.input_value(timeout=800) or "").strip():
                return
            options = sel.locator("option")
            valid_values = []
            for i in range(options.count()):
                val = (options.nth(i).get_attribute("value") or "").strip()
                if val:
                    valid_values.append(val)
            if len(valid_values) == 1:
                sel.select_option(valid_values[0])
        except Exception:
            pass

    def _record_non_success(
        self,
        internship: Internship,
        outcome: ResponseOutcome,
        elig: EligibilityResult,
        match_score: int = 0,
        recruiter_msg: str = "",
    ) -> None:
        status_map = {
            ResponseOutcome.COMPANY_LIMIT: ApplicationStatus.COMPANY_LIMIT,
            ResponseOutcome.ALREADY_APPLIED: ApplicationStatus.APPLIED,
            ResponseOutcome.CLOSED_OR_EXPIRED: ApplicationStatus.SKIPPED,
            ResponseOutcome.CAPTCHA_OR_BLOCKED: ApplicationStatus.FAILED,
            ResponseOutcome.LOGIN_EXPIRED: ApplicationStatus.MANUAL_REQUIRED,
            ResponseOutcome.UNKNOWN_ERROR: ApplicationStatus.FAILED,
        }
        status = status_map.get(outcome, ApplicationStatus.FAILED)
        self.db.upsert_listing(
            internship,
            status,
            outcome.value,
            domain=elig.matched_domain,
            match_score=match_score,
            recruiter_message=recruiter_msg,
        )
