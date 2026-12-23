"""Cross-platform desktop toast notifications (Windows winotify + Linux notify-send)."""

import logging
import shutil
import subprocess
import sys


class WindowsNotifier:
    """Displays desktop notifications on Windows (winotify) or Linux (notify-send)."""

    def __init__(self, enabled: bool = True, logger: logging.Logger | None = None) -> None:
        self.is_windows = sys.platform == "win32"
        self.notify_send_bin = shutil.which("notify-send") if sys.platform.startswith("linux") else None
        self.enabled = enabled and (self.is_windows or bool(self.notify_send_bin))
        self.logger = logger

    def notify(self, title: str, message: str) -> bool:
        """Show a desktop notification. Returns True if shown."""
        if not self.enabled:
            return False
        if self.is_windows:
            try:
                from winotify import Notification

                toast = Notification(
                    app_id="VTU Internship Hunter",
                    title=title,
                    msg=message[:250],
                    duration="short",
                )
                toast.show()
                return True
            except Exception as exc:
                if self.logger:
                    self.logger.warning("Windows notification failed: %s", exc)
                return False

        if self.notify_send_bin:
            try:
                subprocess.run(
                    [self.notify_send_bin, f"VTU Hunter: {title}", message[:250]],
                    check=False,
                    timeout=5,
                )
                return True
            except Exception as exc:
                if self.logger:
                    self.logger.warning("Linux notification failed: %s", exc)
                return False
        return False
