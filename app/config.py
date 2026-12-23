"""Configuration loader merging YAML files and environment variables."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


def _env_bool(name: str, default: bool) -> bool:
    env_val = os.getenv(name)
    if env_val is not None and env_val.strip() != "":
        return env_val.strip().lower() in {"1", "true", "yes", "on"}
    return default


@dataclass
class AppConfig:
    """Typed application configuration."""

    base_dir: Path
    settings: dict[str, Any] = field(default_factory=dict)
    eligibility: dict[str, Any] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        return self.settings["website"].get("base_url", "https://vtu.internyet.in").rstrip("/")

    @property
    def api_base_url(self) -> str:
        return self.settings["website"].get(
            "api_base_url", "https://vtuapi.internyet.in/api/v2"
        ).rstrip("/")

    @property
    def internships_url(self) -> str:
        return self.settings["website"]["internships_url"]

    @property
    def applied_url(self) -> str:
        return self.settings["website"].get(
            "applied_url", "https://vtu.internyet.in/applied-internships"
        )

    @property
    def login_url(self) -> str:
        return self.settings["website"].get(
            "login_url", "https://vtu.internyet.in/sign-in"
        )

    @property
    def interval_seconds(self) -> int:
        return int(
            os.getenv(
                "MONITOR_INTERVAL_SECONDS",
                self.settings["monitoring"].get("interval_seconds", 240),
            )
        )

    @property
    def max_apply_per_cycle(self) -> int:
        return int(
            os.getenv(
                "MAX_APPLY_PER_CYCLE",
                self.settings["monitoring"].get("max_apply_per_cycle", 10),
            )
        )

    @property
    def max_pages_per_type(self) -> int:
        return int(
            os.getenv(
                "MAX_PAGES_PER_TYPE",
                self.settings["monitoring"].get("max_pages_per_type", 50),
            )
        )

    @property
    def api_page_delay_seconds(self) -> float:
        return float(
            os.getenv(
                "API_PAGE_DELAY_SECONDS",
                self.settings["monitoring"].get("api_page_delay_seconds", 0.35),
            )
        )

    @property
    def dry_run(self) -> bool:
        return _env_bool("DRY_RUN", bool(self.settings["monitoring"].get("dry_run", False)))

    @property
    def supervised_first_apply(self) -> bool:
        return _env_bool(
            "SUPERVISED_FIRST_APPLY",
            bool(self.settings["monitoring"].get("supervised_first_apply", False)),
        )

    @property
    def headless(self) -> bool:
        return _env_bool("HEADLESS", bool(self.settings["browser"].get("headless", False)))

    @property
    def db_path(self) -> Path:
        return self.base_dir / self.settings["database"]["path"]

    @property
    def user_data_dir(self) -> Path:
        return self.base_dir / self.settings["browser"]["user_data_dir"]

    @property
    def screenshots_dir(self) -> Path:
        return self.base_dir / self.settings["browser"]["screenshots_dir"]

    @property
    def gmail_recipient(self) -> str:
        return os.getenv(
            "GMAIL_RECIPIENT_EMAIL",
            self.settings.get("notifications", {}).get("gmail", {}).get("recipient_email", ""),
        )

    @property
    def gmail_credentials_path(self) -> Path:
        raw = os.getenv(
            "GMAIL_CREDENTIALS_PATH",
            self.settings.get("notifications", {})
            .get("gmail", {})
            .get("credentials_path", "config/gmail_credentials.json"),
        )
        return self.base_dir / raw

    @property
    def gmail_token_path(self) -> Path:
        raw = os.getenv(
            "GMAIL_TOKEN_PATH",
            self.settings.get("notifications", {})
            .get("gmail", {})
            .get("token_path", "data/gmail_token.json"),
        )
        return self.base_dir / raw

    @property
    def telegram_bot_token(self) -> str:
        return os.getenv(
            "TELEGRAM_BOT_TOKEN",
            self.settings.get("notifications", {}).get("telegram", {}).get("bot_token", ""),
        )

    @property
    def telegram_chat_id(self) -> str:
        return os.getenv(
            "TELEGRAM_CHAT_ID",
            self.settings.get("notifications", {}).get("telegram", {}).get("chat_id", ""),
        )

    @property
    def discord_webhook_url(self) -> str:
        return os.getenv(
            "DISCORD_WEBHOOK_URL",
            self.settings.get("notifications", {}).get("discord", {}).get("webhook_url", ""),
        )

    @property
    def ntfy_topic(self) -> str:
        return os.getenv(
            "NTFY_TOPIC",
            self.settings.get("notifications", {}).get("ntfy", {}).get("topic", ""),
        )

    @property
    def ntfy_server(self) -> str:
        return os.getenv(
            "NTFY_SERVER",
            self.settings.get("notifications", {}).get("ntfy", {}).get("server", "https://ntfy.sh"),
        )

    @property
    def ntfy_token(self) -> str:
        return os.getenv(
            "NTFY_TOKEN",
            self.settings.get("notifications", {}).get("ntfy", {}).get("token", ""),
        )

    @property
    def ai_provider(self) -> str:
        return os.getenv(
            "AI_PROVIDER",
            self.settings.get("ai_message", {}).get("provider", "template"),
        ).lower()

    @property
    def ai_model(self) -> str:
        return os.getenv(
            "AI_MODEL",
            self.settings.get("ai_message", {}).get("model", ""),
        )


def load_config(base_dir: Path | None = None) -> AppConfig:
    """Load .env, settings.yaml (or settings.example.yaml), and eligibility.yaml."""
    root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
    load_dotenv(root / ".env")

    settings_path = root / "config" / "settings.yaml"
    if not settings_path.exists():
        settings_path = root / "config" / "settings.example.yaml"

    eligibility_path = root / "config" / "eligibility.yaml"

    with settings_path.open("r", encoding="utf-8") as f:
        settings = yaml.safe_load(f) or {}

    with eligibility_path.open("r", encoding="utf-8") as f:
        eligibility = yaml.safe_load(f) or {}

    return AppConfig(base_dir=root, settings=settings, eligibility=eligibility)
