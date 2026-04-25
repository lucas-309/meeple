"""Centralised settings loaded from environment / .env."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_home() -> Path:
    return Path(os.environ.get("MEEPLE_HOME", "~/.meeple")).expanduser()


class Settings(BaseSettings):
    """All runtime configuration. Pulled from env vars + .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ── storage ──
    meeple_home: Path = Field(default_factory=_default_home)

    # ── brain backends ──
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    # Codex CLI is auto-detected from $PATH.

    # ── iMessage ──
    imessage_db_path: str = "~/Library/Messages/chat.db"

    # ── Google ──
    google_client_id: str | None = None
    google_client_secret: str | None = None
    gmail_accounts: str = ""
    gcal_accounts: str = ""
    gcal_lookback_days: int = 180

    @property
    def db_path(self) -> Path:
        self.meeple_home.mkdir(parents=True, exist_ok=True)
        return self.meeple_home / "meeple.db"

    @property
    def vault_path(self) -> Path:
        path = self.meeple_home / "vault"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def google_token_dir(self) -> Path:
        path = self.meeple_home / "google"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def imessage_db_resolved(self) -> Path:
        return Path(self.imessage_db_path).expanduser()

    @property
    def gmail_account_list(self) -> list[str]:
        return [a.strip() for a in self.gmail_accounts.split(",") if a.strip()]

    @property
    def gcal_account_list(self) -> list[str]:
        return [a.strip() for a in self.gcal_accounts.split(",") if a.strip()]


settings = Settings()
