"""Explicit response and restriction detection for VTU InternYet."""

from enum import Enum


class ResponseOutcome(str, Enum):
    SUCCESS = "success"
    COMPANY_LIMIT = "company_limit"
    ALREADY_APPLIED = "already_applied"
    LOGIN_EXPIRED = "login_expired"
    CAPTCHA_OR_BLOCKED = "captcha_or_blocked"
    CLOSED_OR_EXPIRED = "closed_or_expired"
    UNKNOWN_ERROR = "unknown_error"


class ResponseHandler:
    """Classifies page text, final URL, and HTTP status into explicit outcomes."""

    COMPANY_LIMIT_PHRASES = (
        "this company has reached its maximum limit for accepting applications",
        "maximum limit for accepting applications",
        "application limit reached",
    )
    SUCCESS_PHRASES = (
        "application submitted",
        "successfully applied",
        "applied successfully",
        "thank you for applying",
        "application received",
    )
    ALREADY_APPLIED_PHRASES = (
        "already applied",
        "you have already applied",
    )
    CLOSED_PHRASES = (
        "internship is closed",
        "applications are closed",
        "deadline has passed",
        "no longer accepting applications",
    )
    LOGIN_PHRASES = (
        "session expired",
        "please log in",
        "please sign in",
        "sign in to continue",
        "sign in to your account",
    )
    RESTRICTION_PHRASES = (
        "captcha",
        "verify you are human",
        "turnstile",
        "too many requests",
        "rate limit",
        "access denied",
        "attention required! | cloudflare",
    )

    def classify(
        self,
        body_text: str,
        http_status: int | None = None,
        current_url: str = "",
    ) -> ResponseOutcome:
        """Classify response based on HTTP status, final URL, and visible page text."""
        if http_status in (403, 429):
            return ResponseOutcome.CAPTCHA_OR_BLOCKED

        url_lower = (current_url or "").lower()
        if any(frag in url_lower for frag in ("/sign-in", "/login", "/signin")):
            return ResponseOutcome.LOGIN_EXPIRED

        text = (body_text or "").lower()

        if any(p in text for p in self.RESTRICTION_PHRASES):
            return ResponseOutcome.CAPTCHA_OR_BLOCKED
        if any(p in text for p in self.COMPANY_LIMIT_PHRASES):
            return ResponseOutcome.COMPANY_LIMIT
        if any(p in text for p in self.ALREADY_APPLIED_PHRASES):
            return ResponseOutcome.ALREADY_APPLIED
        if any(p in text for p in self.CLOSED_PHRASES):
            return ResponseOutcome.CLOSED_OR_EXPIRED
        if any(p in text for p in self.LOGIN_PHRASES):
            return ResponseOutcome.LOGIN_EXPIRED
        if any(p in text for p in self.SUCCESS_PHRASES):
            return ResponseOutcome.SUCCESS

        return ResponseOutcome.UNKNOWN_ERROR
