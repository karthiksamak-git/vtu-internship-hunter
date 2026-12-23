"""Gmail OAuth2 email notification sender."""

import base64
import logging
from email.message import EmailMessage
from pathlib import Path
from typing import Any

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]


class GmailNotifier:
    """Sends email notifications using Gmail OAuth2."""

    def __init__(
        self,
        credentials_path: Path,
        token_path: Path,
        recipient_email: str,
        enabled: bool = True,
        logger: logging.Logger | None = None,
    ) -> None:
        self.credentials_path = credentials_path
        self.token_path = token_path
        self.recipient_email = recipient_email
        self.enabled = enabled and bool(recipient_email)
        self.logger = logger

    def _get_credentials(self) -> Any | None:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if self.token_path.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
            return creds
        if creds and creds.valid:
            return creds
        if not self.credentials_path.exists():
            if self.logger:
                self.logger.warning("Gmail credentials file missing: %s", self.credentials_path)
            return None
        flow = InstalledAppFlow.from_client_secrets_file(str(self.credentials_path), SCOPES)
        creds = flow.run_local_server(port=0)
        self.token_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def send_email(self, subject: str, body: str) -> bool:
        """Send an email via Gmail API. Returns True on success."""
        if not self.enabled:
            return False
        try:
            creds = self._get_credentials()
            if not creds:
                return False
            from googleapiclient.discovery import build

            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            msg = EmailMessage()
            msg.set_content(body)
            msg["To"] = self.recipient_email
            msg["From"] = "me"
            msg["Subject"] = subject

            raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
            service.users().messages().send(userId="me", body={"raw": raw}).execute()
            if self.logger:
                self.logger.info("[EMAIL] Gmail notification sent: %s", subject)
            return True
        except Exception as exc:
            if self.logger:
                self.logger.error("Failed to send Gmail notification: %s", exc)
            return False
