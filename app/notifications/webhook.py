"""Optional Telegram Bot and Discord Webhook notifications."""

from __future__ import annotations

import json
import logging
import smtplib
import urllib.request
from email.message import EmailMessage


class TelegramNotifier:
    """Sends concise mobile alerts via Telegram Bot API."""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.bot_token = bot_token.strip()
        self.chat_id = chat_id.strip()
        self.enabled = enabled and bool(self.bot_token and self.chat_id)
        self.logger = logger

    def send(self, text: str) -> bool:
        if not self.enabled:
            return False
        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
            payload = json.dumps(
                {
                    "chat_id": self.chat_id,
                    "text": text[:4000],
                    "disable_web_page_preview": True,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                url, data=payload, headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=10):
                return True
        except Exception as exc:
            if self.logger:
                self.logger.warning("Telegram notification failed: %s", exc)
            return False


class DiscordNotifier:
    """Sends alerts to a Discord channel via webhook URL."""

    def __init__(
        self,
        webhook_url: str,
        enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.webhook_url = webhook_url.strip()
        self.enabled = enabled and bool(self.webhook_url)
        self.logger = logger

    def send(self, text: str) -> bool:
        if not self.enabled:
            return False
        try:
            payload = json.dumps({"content": text[:1900]}).encode("utf-8")
            req = urllib.request.Request(
                self.webhook_url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "VTU-Internship-Hunter/2.0",
                },
            )
            with urllib.request.urlopen(req, timeout=10):
                return True
        except Exception as exc:
            if self.logger:
                self.logger.warning("Discord notification failed: %s", exc)
            return False


class SmtpEmailNotifier:
    """Sends email alerts via SMTP (e.g. Gmail App Password) to one or more recipients."""

    def __init__(
        self,
        smtp_email: str,
        smtp_password: str,
        recipients: str,
        smtp_host: str = "smtp.gmail.com",
        smtp_port: int = 587,
        enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.smtp_email = smtp_email.strip()
        self.smtp_password = smtp_password.strip()
        self.recipients = [r.strip() for r in recipients.split(",") if r.strip()]
        self.smtp_host = smtp_host.strip() or "smtp.gmail.com"
        self.smtp_port = smtp_port
        self.enabled = enabled and bool(self.smtp_email and self.smtp_password and self.recipients)
        self.logger = logger

    def send_email(self, subject: str, body: str) -> bool:
        if not self.enabled:
            return False
        try:
            msg = EmailMessage()
            msg["From"] = self.smtp_email
            msg["To"] = ", ".join(self.recipients)
            msg["Subject"] = subject
            msg.set_content(body)
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=15) as server:
                server.starttls()
                server.login(self.smtp_email, self.smtp_password)
                server.send_message(msg)
            return True
        except Exception as exc:
            if self.logger:
                self.logger.warning("SMTP email notification failed: %s", exc)
            return False


class NtfyNotifier:
    """Sends instant push notifications via ntfy.sh (or self-hosted ntfy) with direct click link."""

    def __init__(
        self,
        topic: str,
        server_url: str = "https://ntfy.sh",
        token: str = "",
        enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        raw_topic = topic.strip()
        if raw_topic.startswith(("http://", "https://")):
            self.endpoint = raw_topic.rstrip("/")
        elif raw_topic:
            base = (server_url.strip() or "https://ntfy.sh").rstrip("/")
            self.endpoint = f"{base}/{raw_topic.lstrip('/')}"
        else:
            self.endpoint = ""
        self.token = token.strip()
        self.enabled = enabled and bool(self.endpoint)
        self.logger = logger

    @staticmethod
    def _ascii_header(value: str, max_len: int = 180) -> str:
        cleaned = value.replace("₹", "Rs.").replace("\r", " ").replace("\n", " ")
        return cleaned.encode("ascii", errors="ignore").decode("ascii").strip()[:max_len]

    def send(
        self,
        message: str,
        title: str = "VTU Internship Hunter",
        click_url: str = "",
        priority: str = "default",
        tags: str = "briefcase",
    ) -> bool:
        if not self.enabled:
            return False
        try:
            headers: dict[str, str] = {
                "Title": self._ascii_header(title) or "VTU Internship Hunter",
                "Priority": priority,
                "Tags": tags,
                "Content-Type": "text/plain; charset=utf-8",
            }
            if click_url:
                headers["Click"] = click_url
                headers["Actions"] = f"view, Open & Apply, {click_url}"
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"

            req = urllib.request.Request(
                self.endpoint,
                data=message[:3900].encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10):
                return True
        except Exception as exc:
            if self.logger:
                self.logger.warning("ntfy notification failed: %s", exc)
            return False
