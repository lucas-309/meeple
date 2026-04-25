"""Universal manual-import ingester.

Reads a JSONL file where each line is one of:

    {"type": "contact",      "platform_user_id": "alice", "display_name": "Alice", "handle": "alice@x.com"}
    {"type": "conversation", "platform_conversation_id": "thread-1", "name": "Trip planning", "is_group": true}
    {"type": "message",      "platform_message_id": "m1", "content": "hi", "timestamp": "2026-01-01T12:00:00Z",
                              "sender_platform_user_id": "alice", "platform_conversation_id": "thread-1",
                              "is_from_me": false}

This is the escape hatch — if you have data from Slack export, WhatsApp
backup, etc., write a small adapter to JSONL and meeple ingests it.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

from meeple.ingest.base import (
    BaseIngester,
    ContactData,
    ConversationData,
    MessageData,
)


def _parse_ts(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(timezone.utc)
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts


class JsonlIngester(BaseIngester):
    platform_name = "jsonl"

    def __init__(self, path: str | Path, *, platform_label: str = "jsonl"):
        self.platform_name = platform_label
        self.path = Path(path).expanduser()
        self._contacts: list[ContactData] = []
        self._conversations: list[ConversationData] = []
        self._messages_by_conv: dict[str, list[MessageData]] = {}

    async def connect(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(f"JSONL file not found: {self.path}")
        with self.path.open("r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as e:
                    raise ValueError(f"{self.path}:{line_no}: {e}") from None
                kind = obj.pop("type", None)
                if kind == "contact":
                    self._contacts.append(ContactData(**obj))
                elif kind == "conversation":
                    self._conversations.append(ConversationData(**obj))
                elif kind == "message":
                    obj["timestamp"] = _parse_ts(obj.get("timestamp"))
                    md = MessageData(**obj)
                    self._messages_by_conv.setdefault(
                        md.platform_conversation_id or "_unassigned", []
                    ).append(md)
                else:
                    raise ValueError(
                        f"{self.path}:{line_no}: missing or unknown 'type' "
                        f"(got {kind!r}; want 'contact'|'conversation'|'message')"
                    )

    async def fetch_contacts(self) -> list[ContactData]:
        return self._contacts

    async def fetch_conversations(self) -> list[ConversationData]:
        return self._conversations

    async def fetch_messages(
        self, conversation_id: str, since: datetime | None = None
    ) -> AsyncIterator[MessageData]:
        for msg in self._messages_by_conv.get(conversation_id, []):
            if since and msg.timestamp <= since:
                continue
            yield msg

    async def close(self) -> None:
        self._contacts.clear()
        self._conversations.clear()
        self._messages_by_conv.clear()
