"""Gmail ingester. Reads in:inbox + sent threads via the Gmail API.

Each Gmail thread becomes a Conversation; each message a Message. Senders
are recorded as Contacts keyed on email address. Common automated/marketing
senders are filtered (configurable below).
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime, timezone
from email.utils import getaddresses, parsedate_to_datetime
from typing import AsyncIterator

from meeple.auth.google import get_credentials, gmail_service
from meeple.ingest.base import (
    BaseIngester,
    ContactData,
    ConversationData,
    MessageData,
)

logger = logging.getLogger(__name__)

# Gmail query: human-ish stuff. Skip promotions/social/spam by default.
_DEFAULT_QUERY = "(in:inbox OR in:sent) -category:promotions -category:social -in:spam -in:trash"

# Don't ingest messages from these no-reply / automated addresses.
_NOREPLY_PATTERNS = [
    re.compile(r"no[-_]?reply", re.IGNORECASE),
    re.compile(r"do[-_]?not[-_]?reply", re.IGNORECASE),
    re.compile(r"notifications?@", re.IGNORECASE),
    re.compile(r"automated@", re.IGNORECASE),
    re.compile(r"alerts?@", re.IGNORECASE),
    re.compile(r"mailer-daemon@", re.IGNORECASE),
]


def _is_automated(addr: str) -> bool:
    return any(p.search(addr) for p in _NOREPLY_PATTERNS)


def _strip_html(html: str) -> str:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return re.sub(r"<[^>]+>", " ", html)
    return BeautifulSoup(html, "html.parser").get_text(separator=" ", strip=True)


def _decode_part(data: str) -> str:
    return base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")


def _extract_body(payload: dict) -> str:
    """Walk the MIME tree and return the best available text body."""
    if not payload:
        return ""
    mime = payload.get("mimeType", "")
    body = payload.get("body", {})
    parts = payload.get("parts", [])

    if mime.startswith("text/plain") and body.get("data"):
        return _decode_part(body["data"])
    if mime.startswith("text/html") and body.get("data"):
        return _strip_html(_decode_part(body["data"]))

    # Prefer plain text in multipart.
    for part in parts:
        if part.get("mimeType", "").startswith("text/plain"):
            text = _extract_body(part)
            if text:
                return text
    for part in parts:
        if part.get("mimeType", "").startswith("text/html"):
            text = _extract_body(part)
            if text:
                return text
    for part in parts:
        text = _extract_body(part)
        if text:
            return text
    return ""


def _header(headers: list[dict], name: str) -> str:
    name = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name:
            return h.get("value", "")
    return ""


class GmailIngester(BaseIngester):
    platform_name = "gmail"

    def __init__(
        self,
        account: str,
        *,
        query: str = _DEFAULT_QUERY,
        max_threads: int = 1000,
    ):
        self.account = account
        self.query = query
        self.max_threads = max_threads
        self._service = None
        self._threads: list[dict] = []
        self._contacts_by_email: dict[str, ContactData] = {}

    async def connect(self) -> None:
        creds = get_credentials(self.account, interactive=False)
        self._service = gmail_service(creds)
        logger.info("Gmail connected for %s", self.account)

    async def fetch_contacts(self) -> list[ContactData]:
        # Contacts are accumulated as we walk threads, so on first pass
        # there's nothing yet; the orchestrator will see them via resolve_contact.
        # We still pre-warm by listing thread headers.
        self._threads = self._list_threads()
        return list(self._contacts_by_email.values())

    async def fetch_conversations(self) -> list[ConversationData]:
        out = []
        for t in self._threads:
            subject = t.get("snippet_subject") or "(no subject)"
            out.append(
                ConversationData(
                    platform_conversation_id=t["id"],
                    name=subject[:200],
                    is_group=len(t.get("participants", set())) > 2,
                    extra={"participants": sorted(t.get("participants", set()))},
                )
            )
        return out

    async def fetch_messages(
        self, conversation_id: str, since: datetime | None = None
    ) -> AsyncIterator[MessageData]:
        assert self._service is not None
        try:
            thread = self._service.users().threads().get(
                userId="me", id=conversation_id, format="full"
            ).execute()
        except Exception as exc:
            logger.warning("Failed to fetch thread %s: %s", conversation_id, exc)
            return
        for msg in thread.get("messages", []):
            md = self._normalise_message(msg, conversation_id)
            if md is None:
                continue
            if since and md.timestamp <= since:
                continue
            yield md

    async def resolve_contact(self, platform_user_id: str) -> ContactData | None:
        return self._contacts_by_email.get(platform_user_id)

    async def close(self) -> None:
        self._service = None

    # ── helpers ────────────────────────────────────────────────────

    def _list_threads(self) -> list[dict]:
        assert self._service is not None
        threads_api = self._service.users().threads()
        out: list[dict] = []
        page_token = None
        while True:
            resp = threads_api.list(
                userId="me",
                q=self.query,
                maxResults=min(500, max(1, self.max_threads - len(out))),
                pageToken=page_token,
            ).execute()
            for stub in resp.get("threads", []):
                meta = self._fetch_thread_metadata(stub["id"])
                if meta is not None:
                    out.append(meta)
                if len(out) >= self.max_threads:
                    return out
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return out

    def _fetch_thread_metadata(self, thread_id: str) -> dict | None:
        assert self._service is not None
        try:
            thread = self._service.users().threads().get(
                userId="me",
                id=thread_id,
                format="metadata",
                metadataHeaders=["Subject", "From", "To", "Cc"],
            ).execute()
        except Exception as exc:
            logger.debug("metadata fetch failed for %s: %s", thread_id, exc)
            return None
        participants: set[str] = set()
        subject = ""
        for msg in thread.get("messages", []):
            headers = msg.get("payload", {}).get("headers", [])
            if not subject:
                subject = _header(headers, "Subject")
            for hname in ("From", "To", "Cc"):
                for _, addr in getaddresses([_header(headers, hname)]):
                    addr = addr.lower().strip()
                    if not addr or _is_automated(addr):
                        continue
                    participants.add(addr)
                    if addr not in self._contacts_by_email:
                        # Use the display name from the header if present.
                        display = next(
                            (n for n, a in getaddresses([_header(headers, hname)]) if a.lower() == addr),
                            "",
                        ) or addr
                        self._contacts_by_email[addr] = ContactData(
                            platform_user_id=addr,
                            display_name=display,
                            handle=addr,
                        )
        return {
            "id": thread_id,
            "snippet_subject": subject,
            "participants": participants,
        }

    def _normalise_message(self, msg: dict, thread_id: str) -> MessageData | None:
        headers = msg.get("payload", {}).get("headers", [])
        from_header = _header(headers, "From")
        addrs = getaddresses([from_header])
        if not addrs:
            return None
        sender_name, sender_email = addrs[0]
        sender_email = (sender_email or "").lower().strip()
        if not sender_email or _is_automated(sender_email):
            return None
        date_str = _header(headers, "Date")
        try:
            ts = parsedate_to_datetime(date_str).astimezone(timezone.utc) if date_str else datetime.now(timezone.utc)
        except Exception:
            ts = datetime.now(timezone.utc)
        body = _extract_body(msg.get("payload", {})).strip()
        snippet = msg.get("snippet", "") or ""
        content = body or snippet or None
        is_from_me = sender_email == self.account.lower()
        if sender_email not in self._contacts_by_email:
            self._contacts_by_email[sender_email] = ContactData(
                platform_user_id=sender_email,
                display_name=sender_name or sender_email,
                handle=sender_email,
            )
        return MessageData(
            platform_message_id=f"{self.account}:{msg['id']}",
            content=content,
            content_type="email",
            timestamp=ts,
            sender_platform_user_id=sender_email,
            platform_conversation_id=thread_id,
            is_from_me=is_from_me,
            extra={"subject": _header(headers, "Subject"), "account": self.account},
        )
