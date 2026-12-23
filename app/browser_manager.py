
"""Manage Playwright connection to a persistent Chrome browser via CDP."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any

from app.utils.time_utils import local_now_str


def _find_chrome_executable() -> str | None:
    """Locate a locally installed Google Chrome / Chromium executable."""
    candidates = [
        os.getenv("CHROME_EXECUTABLE_PATH", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe"),
        shutil.which("chrome") or "",
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def _is_cdp_ready(cdp_url: str, timeout: float = 1.5) -> bool:
    """Return True if Chrome's DevTools HTTP endpoint responds."""
    try:
        with urllib.request.urlopen(f"{cdp_url.rstrip('/')}/json/version", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


class BrowserManager:
    def __init__(
        self,
        user_data_dir: Path,
        headless: bool = False,
        slow_mo_ms: int = 50,
        timeout_ms: int = 30000,
        navigation_timeout_ms: int = 45000,
        screenshots_dir: Path | None = None,
        logger: logging.Logger | None = None,
        cdp_port: int = 9222,
    ) -> None:
        self.user_data_dir = Path(user_data_dir)
        self.headless = headless
        self.slow_mo_ms = slow_mo_ms
        self.timeout_ms = timeout_ms
        self.navigation_timeout_ms = navigation_timeout_ms
        self.screenshots_dir = screenshots_dir
        self.logger = logger
        self.cdp_port = cdp_port
        self.cdp_url = f"http://127.0.0.1:{cdp_port}"
        self._pw: Any = None
        self._context: Any = None
        self._launched_persistent = False

    def _ensure_chrome_cdp(self) -> bool:
        """Ensure Chrome is listening on self.cdp_url, launching it if needed."""
        if _is_cdp_ready(self.cdp_url):
            return True

        chrome_exe = _find_chrome_executable()
        if not chrome_exe:
            return False

        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            chrome_exe,
            f"--remote-debugging-port={self.cdp_port}",
            f"--user-data-dir={self.user_data_dir.resolve()}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if self.headless:
            cmd.append("--headless=new")

        if self.logger:
            self.logger.info(
                "[BROWSER] Launching Chrome on CDP port %d (profile: %s).",
                self.cdp_port,
                self.user_data_dir,
            )

        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if _is_cdp_ready(self.cdp_url, timeout=1.0):
                return True
            time.sleep(0.5)

        return False

    def start(self) -> Any:
        if self._context is not None:
            return self._context

        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()

        if self._ensure_chrome_cdp():
            browser = self._pw.chromium.connect_over_cdp(self.cdp_url)
            if not browser.contexts:
                raise RuntimeError("Chrome has no available browser context.")
            self._context = browser.contexts[0]
            self._launched_persistent = False
            if self.logger:
                self.logger.info("[BROWSER] Connected to Chrome through CDP (%s).", self.cdp_url)
        else:
            if self.logger:
                self.logger.warning(
                    "[BROWSER] CDP not available on %s; falling back to Playwright persistent context.",
                    self.cdp_url,
                )
            self.user_data_dir.mkdir(parents=True, exist_ok=True)
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(self.user_data_dir.resolve()),
                headless=self.headless,
                slow_mo=self.slow_mo_ms,
            )
            self._launched_persistent = True

        self._context.set_default_timeout(self.timeout_ms)
        self._context.set_default_navigation_timeout(self.navigation_timeout_ms)
        return self._context

    def get_page(self) -> Any:
        ctx = self.start()
        return ctx.pages[0] if ctx.pages else ctx.new_page()

    def capture_screenshot(self, page: Any, prefix: str = "error") -> Path | None:
        if not self.screenshots_dir:
            return None

        try:
            self.screenshots_dir.mkdir(parents=True, exist_ok=True)
            ts = local_now_str().replace(":", "-").replace(" ", "_")
            path = self.screenshots_dir / f"{prefix}_{ts}.png"
            page.screenshot(path=str(path), full_page=True)
            return path
        except Exception as exc:
            if self.logger:
                self.logger.warning("Screenshot failed: %s", exc)
            return None

    def close(self) -> None:
        # Close persistent Playwright context if we launched it directly;
        # otherwise detach without closing the user's Chrome browser.
        if self._launched_persistent and self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
        self._context = None
        self._launched_persistent = False

        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
