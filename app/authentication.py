"""Authentication and session validation for VTU InternYet."""

from __future__ import annotations

import logging
import time
from typing import Any


class AuthenticationManager:
    """Verifies and manages persistent browser authentication for VTU InternYet."""

    LOGIN_URL_FRAGMENTS = ("/sign-in", "/login", "/signin")

    def __init__(self, login_url: str, logger: logging.Logger | None = None) -> None:
        self.login_url = login_url
        self.logger = logger

    def is_login_url(self, url: str) -> bool:
        """Return True if the URL points to a VTU login/sign-in page."""
        lower = (url or "").lower()
        return any(frag in lower for frag in self.LOGIN_URL_FRAGMENTS)

    def _wait_for_app_ready(self, page: Any, timeout_ms: int = 12000) -> None:
        """Wait for the React SPA loading screen to finish."""
        try:
            spinner = page.get_by_text("Loading...", exact=False).first
            if spinner.is_visible(timeout=1500):
                spinner.wait_for(state="hidden", timeout=timeout_ms)
        except Exception:
            pass

    def is_logged_in(self, page: Any) -> bool:
        """Return True if the current page reflects an authenticated VTU student session."""
        if self.is_login_url(getattr(page, "url", "")):
            return False

        # On VTU InternYet, logged-out header displays a Sign In link (/sign-in)
        # and Register links. Checking both link and button roles handles SPA updates.
        login_indicators = [
            page.locator("a[href='/sign-in'], a[href*='/sign-in']"),
            page.get_by_role("link", name="Sign In"),
            page.get_by_role("button", name="Sign In"),
            page.get_by_role("button", name="Log In"),
            page.get_by_role("link", name="Login"),
        ]
        for loc in login_indicators:
            try:
                if loc.count() > 0 and loc.first.is_visible(timeout=800):
                    return False
            except Exception:
                continue
        return True

    def ensure_authenticated(self, page: Any, internships_url: str) -> bool:
        """Navigate to internships_url and verify an active session; return False if logged out."""
        page.goto(internships_url, wait_until="domcontentloaded")
        self._wait_for_app_ready(page)
        return self.is_logged_in(page)

    def wait_for_manual_login(
        self, page: Any, internships_url: str, timeout_seconds: int = 300
    ) -> bool:
        """Open the VTU sign-in page for manual login (including Cloudflare Turnstile).

        Polls cleanly until the user completes sign-in and leaves /sign-in with an
        authenticated session, or until timeout_seconds elapses.
        """
        if self.logger:
            self.logger.info(
                "[AUTH] Opening %s — please complete manual login in the browser window.",
                self.login_url,
            )
        page.goto(self.login_url, wait_until="domcontentloaded")
        self._wait_for_app_ready(page)

        deadline = time.monotonic() + max(10, timeout_seconds)
        while time.monotonic() < deadline:
            if not self.is_login_url(page.url) and self.is_logged_in(page):
                if self.logger:
                    self.logger.info("[AUTH] Manual login verified! Navigating to internships...")
                page.goto(internships_url, wait_until="domcontentloaded")
                self._wait_for_app_ready(page)
                if self.is_logged_in(page):
                    return True
            time.sleep(2.0)

        if self.logger:
            self.logger.warning("[AUTH] Timed out waiting for manual login.")
        return False
