"""Unified notification manager combining Gmail, Desktop, Telegram, and Discord."""

from __future__ import annotations

from app.models import Internship
from app.notifications.gmail import GmailNotifier
from app.notifications.webhook import (
    DiscordNotifier,
    NtfyNotifier,
    SmtpEmailNotifier,
    TelegramNotifier,
)
from app.notifications.windows import WindowsNotifier


class NotificationManager:
    """Dispatches notifications across all enabled channels."""

    def __init__(
        self,
        gmail: GmailNotifier,
        windows: WindowsNotifier,
        telegram: TelegramNotifier | None = None,
        discord: DiscordNotifier | None = None,
        smtp: SmtpEmailNotifier | None = None,
        ntfy: NtfyNotifier | None = None,
    ) -> None:
        self.gmail = gmail
        self.windows = windows
        self.telegram = telegram
        self.discord = discord
        self.smtp = smtp
        self.ntfy = ntfy
        self._active_alerts: set[str] = set()

    def _send_chat(self, text: str) -> None:
        if self.telegram:
            self.telegram.send(text)
        if self.discord:
            self.discord.send(text)

    def _send_email(self, subject: str, body: str) -> None:
        self.gmail.send_email(subject, body)
        if self.smtp:
            self.smtp.send_email(subject, body)

    def notify_match(
        self,
        internship: Internship,
        domain: str,
        match_score: int,
        recruiter_message: str = "",
    ) -> None:
        """Notify about a newly discovered eligible internship (used by cloud/API monitor)."""
        subject = f"[VTU InternYet] New Match ({match_score}): {internship.title} @ {internship.company}"
        stipend_line = f"Stipend: {internship.stipend}\n" if internship.stipend else ""
        ppo_line = f"PPO: {internship.job_offer_package}\n" if internship.is_job_offer else ""
        msg_section = f"\nSuggested Message:\n{recruiter_message}\n" if recruiter_message else ""
        body = (
            f"New Eligible Internship Match!\n\n"
            f"Title: {internship.title}\n"
            f"Company: {internship.company}\n"
            f"Domain: {domain} (Match Score: {match_score})\n"
            f"Payment: {internship.payment_type or 'N/A'}\n"
            f"{stipend_line}"
            f"{ppo_line}"
            f"Work Mode: {internship.work_mode or 'N/A'}\n"
            f"Location: {internship.location or 'Remote'}\n"
            f"Deadline: {internship.deadline or 'N/A'}\n"
            f"Apply Link: {internship.url}\n"
            f"{msg_section}"
        )
        self._send_email(subject, body)
        self.windows.notify("New Internship Match", f"{internship.title} @ {internship.company}")
        stipend_tag = f" | Stipend: {internship.stipend}" if internship.stipend else ""
        ppo_tag = f" | PPO: {internship.job_offer_package}" if internship.is_job_offer else ""
        chat_text = (
            f"New VTU Match (score={match_score} | {domain})\n"
            f"{internship.title} @ {internship.company}\n"
            f"{internship.payment_type or 'N/A'} / {internship.work_mode or 'N/A'} / "
            f"{internship.location or 'Remote'}{stipend_tag}{ppo_tag}\n"
            f"Deadline: {internship.deadline or 'N/A'}\n"
            f"{internship.url}"
        )
        self._send_chat(chat_text)
        if self.ntfy:
            is_stipend = "stipend" in (internship.payment_type or "").lower()
            self.ntfy.send(
                message=chat_text,
                title=f"New VTU Match: {internship.title} @ {internship.company}",
                click_url=internship.url,
                priority="high" if (is_stipend or internship.is_job_offer) else "default",
                tags="briefcase,moneybag" if is_stipend else "briefcase",
            )

    def notify_success(self, internship: Internship, domain: str, applied_at: str) -> None:
        subject = f"[VTU InternYet] Applied: {internship.title} at {internship.company}"
        stipend_line = f"Stipend: {internship.stipend}\n" if internship.stipend else ""
        body = (
            f"Application Confirmed!\n\n"
            f"Title: {internship.title}\n"
            f"Company: {internship.company}\n"
            f"Category: {domain}\n"
            f"Payment Type: {internship.payment_type or 'N/A'}\n"
            f"{stipend_line}"
            f"Work Mode: {internship.work_mode or 'N/A'}\n"
            f"Location: {internship.location or 'N/A'}\n"
            f"Deadline: {internship.deadline or 'N/A'}\n"
            f"Date & Time: {applied_at}\n"
            f"Result: Confirmed\n"
            f"Link: {internship.url}\n"
        )
        self._send_email(subject, body)
        self.windows.notify("Application Confirmed", f"{internship.title} at {internship.company}")
        self._send_chat(f"Applied: {internship.title} @ {internship.company} ({internship.payment_type}/{internship.work_mode})\n{internship.url}")
        if self.ntfy:
            self.ntfy.send(
                message=f"Applied: {internship.title} @ {internship.company} ({internship.payment_type}/{internship.work_mode})\n{internship.url}",
                title=f"Applied: {internship.title} @ {internship.company}",
                click_url=internship.url,
                priority="default",
                tags="white_check_mark",
            )

    def notify_manual_required(self, internship: Internship, reason: str) -> None:
        subject = f"[VTU InternYet] Manual Action Required: {internship.title}"
        body = (
            f"Manual completion required for:\n"
            f"Title: {internship.title}\n"
            f"Company: {internship.company}\n"
            f"Link: {internship.url}\n\n"
            f"Reason: {reason}\n"
        )
        self._send_email(subject, body)
        self.windows.notify("Manual Action Required", f"{internship.title} at {internship.company}")
        self._send_chat(f"Manual Action Required: {internship.title} @ {internship.company}\nReason: {reason}\n{internship.url}")
        if self.ntfy:
            self.ntfy.send(
                message=f"Reason: {reason}\n{internship.url}",
                title=f"Manual Action: {internship.title} @ {internship.company}",
                click_url=internship.url,
                priority="high",
                tags="warning",
            )

    def notify_alert(self, title: str, message: str) -> None:
        self._send_email(f"[VTU InternYet] Alert: {title}", message)
        self.windows.notify(title, message)
        self._send_chat(f"VTU Hunter Alert - {title}\n{message}")
        if self.ntfy:
            self.ntfy.send(
                message=message,
                title=f"VTU Hunter Alert: {title}",
                priority="default",
                tags="bell",
            )

    def notify_alert_once(self, key: str, title: str, message: str) -> None:
        """Send alert only once per active incident key until cleared."""
        if key in self._active_alerts:
            return
        self._active_alerts.add(key)
        self.notify_alert(title, message)

    def clear_alert(self, key: str) -> None:
        """Clear an active alert key after recovery."""
        self._active_alerts.discard(key)
