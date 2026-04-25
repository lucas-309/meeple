"""Shared Google OAuth helper for Gmail + Calendar.

The user brings their own GCP project (so we don't ship secrets). They:
  1. Create an OAuth client of type "Desktop application" at
     https://console.cloud.google.com/apis/credentials
  2. Add `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` to .env
  3. Run `meeple google-auth <their_email>` once per account.

Tokens are persisted under `$MEEPLE_HOME/google/token_<email>.json` with mode 0600.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from meeple.config import settings

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]


def _import_google():
    """Lazy import — these are optional deps (`pip install meeple[google]`)."""
    try:
        from google.auth.transport.requests import Request  # noqa
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as e:
        raise RuntimeError(
            "Google libraries not installed. Run: pip install 'meeple[google]'"
        ) from e
    return Credentials, InstalledAppFlow, Request, build


def _token_path(account: str) -> Path:
    safe = account.replace("@", "_at_").replace(".", "_")
    return settings.google_token_dir / f"token_{safe}.json"


def _client_config():
    if not (settings.google_client_id and settings.google_client_secret):
        raise RuntimeError(
            "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET not set. See .env.example."
        )
    return {
        "installed": {
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }


def _save_token(path: Path, creds) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def get_credentials(account: str, *, interactive: bool = False):
    """Load (or refresh, or fetch) credentials for `account`."""
    Credentials, InstalledAppFlow, Request, _ = _import_google()
    token_file = _token_path(account)
    creds = None
    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save_token(token_file, creds)
        return creds
    if not interactive:
        raise RuntimeError(
            f"No valid Google token for {account}. Run: meeple google-auth {account}"
        )
    flow = InstalledAppFlow.from_client_config(_client_config(), SCOPES)
    creds = flow.run_local_server(port=0)
    _save_token(token_file, creds)
    logger.info("Saved token for %s", account)
    return creds


def gmail_service(creds):
    _, _, _, build = _import_google()
    return build("gmail", "v1", credentials=creds)


def calendar_service(creds):
    _, _, _, build = _import_google()
    return build("calendar", "v3", credentials=creds)
