"""macOS iMessage ingester — reads ~/Library/Messages/chat.db.

Requires Full Disk Access for the terminal you run from.
"""

from __future__ import annotations

import glob
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

from meeple.config import settings
from meeple.ingest.base import (
    BaseIngester,
    ContactData,
    ConversationData,
    MessageData,
)

logger = logging.getLogger(__name__)

# Apple CoreData epoch.
_APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
_NS = 1_000_000_000

_ITEM_TYPE_LABELS = {
    1: "[system message]",
    2: "[group renamed]",
    3: "[group photo changed]",
    4: "[group members changed]",
    5: "[group icon changed]",
    6: "[message effect]",
}

# attributedBody markers (NSKeyedArchiver, Apple internal).
_PRIMARY_MARKER = b"NSString\x01\x95\x84\x01+"
_FALLBACK_MARKER = b"NSString\x01\x94\x84\x01+"


def _apple_ts_to_datetime(ts: int | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    seconds = ts / _NS
    return datetime.fromtimestamp(_APPLE_EPOCH.timestamp() + seconds, tz=timezone.utc)


def _decode_attributed_body(blob: bytes | None) -> str | None:
    """Best-effort decoder for iMessage's NSKeyedArchiver text blob."""
    if not blob:
        return None
    start = blob.find(_PRIMARY_MARKER)
    if start != -1:
        start += len(_PRIMARY_MARKER)
    else:
        start = blob.find(_FALLBACK_MARKER)
        if start != -1:
            start += len(_FALLBACK_MARKER)
        else:
            ns = blob.rfind(b"NSString")
            if ns == -1:
                return None
            scan_end = min(ns + 40, len(blob))
            plus = blob.find(b"+", ns, scan_end)
            if plus == -1:
                return None
            start = plus + 1
    if start >= len(blob):
        return None
    first = blob[start]
    if first < 0x80:
        length, text_start = first, start + 1
    elif first == 0x81 and start + 3 <= len(blob):
        length = int.from_bytes(blob[start + 1 : start + 3], "little")
        text_start = start + 3
    elif first == 0x82 and start + 5 <= len(blob):
        length = int.from_bytes(blob[start + 1 : start + 5], "little")
        text_start = start + 5
    else:
        return None
    if length <= 0 or text_start + length > len(blob):
        return None
    text = blob[text_start : text_start + length].decode("utf-8", errors="replace")
    return text.rstrip("\x00") or None


def _load_addressbook() -> dict[str, str]:
    """Map normalized phone numbers → 'First Last' from macOS Contacts.app."""
    pattern = str(
        Path.home() / "Library/Application Support/AddressBook/Sources/*/AddressBook-v22.abcddb"
    )
    out: dict[str, str] = {}
    for path in glob.glob(pattern):
        try:
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT ZABCDPHONENUMBER.ZFULLNUMBER,
                       COALESCE(ZABCDRECORD.ZFIRSTNAME, '') AS first,
                       COALESCE(ZABCDRECORD.ZLASTNAME, '') AS last
                FROM ZABCDPHONENUMBER
                JOIN ZABCDRECORD ON ZABCDPHONENUMBER.ZOWNER = ZABCDRECORD.Z_PK
                WHERE ZABCDRECORD.ZFIRSTNAME IS NOT NULL OR ZABCDRECORD.ZLASTNAME IS NOT NULL
                """
            ).fetchall()
            for row in rows:
                digits = re.sub(r"\D", "", row["ZFULLNUMBER"] or "")
                if len(digits) == 10:
                    digits = "1" + digits
                if len(digits) < 10:
                    continue
                name = f"{row['first']} {row['last']}".strip()
                if name:
                    out[f"+{digits}"] = name
            conn.close()
        except sqlite3.DatabaseError as exc:
            logger.debug("Skipping AddressBook %s: %s", path, exc)
    if out:
        logger.info("Loaded %d names from macOS Contacts.app", len(out))
    return out


class IMessageIngester(BaseIngester):
    platform_name = "imessage"

    def __init__(self, db_path: str | None = None):
        self.db_path = str(Path(db_path or settings.imessage_db_resolved).expanduser())
        self.conn: sqlite3.Connection | None = None
        self._addressbook: dict[str, str] = {}

    async def connect(self) -> None:
        if not Path(self.db_path).exists():
            raise FileNotFoundError(
                f"iMessage DB not found at {self.db_path}. "
                "On macOS, grant Full Disk Access to your terminal."
            )
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._addressbook = _load_addressbook()
        logger.info("Connected to %s", self.db_path)

    def _resolve_name(self, handle: str) -> str | None:
        if not self._addressbook:
            return None
        digits = re.sub(r"\D", "", handle or "")
        if len(digits) == 10:
            digits = "1" + digits
        if len(digits) >= 10:
            return self._addressbook.get(f"+{digits}")
        return None

    async def fetch_contacts(self) -> list[ContactData]:
        assert self.conn is not None
        rows = self.conn.execute("SELECT ROWID, id, uncanonicalized_id FROM handle").fetchall()
        out = []
        for row in rows:
            handle = row["id"]
            raw = row["uncanonicalized_id"] or handle
            name = self._resolve_name(handle) or raw
            out.append(
                ContactData(
                    platform_user_id=str(row["ROWID"]),
                    display_name=name,
                    handle=handle,
                )
            )
        return out

    async def fetch_conversations(self) -> list[ConversationData]:
        assert self.conn is not None
        rows = self.conn.execute(
            "SELECT ROWID, chat_identifier, display_name, style FROM chat"
        ).fetchall()
        return [
            ConversationData(
                platform_conversation_id=str(row["ROWID"]),
                name=row["display_name"] or row["chat_identifier"],
                is_group=row["style"] == 43,
                extra={"chat_identifier": row["chat_identifier"]},
            )
            for row in rows
        ]

    async def fetch_messages(
        self, conversation_id: str, since: datetime | None = None
    ) -> AsyncIterator[MessageData]:
        assert self.conn is not None
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(message)")}
        ab = "m.attributedBody," if "attributedBody" in cols else "NULL AS attributedBody,"
        it = "m.item_type," if "item_type" in cols else "NULL AS item_type,"
        gt = "m.group_title," if "group_title" in cols else "NULL AS group_title,"

        query = f"""
            SELECT m.ROWID, m.guid, m.text, {ab} {it} {gt}
                   m.date, m.is_from_me, m.handle_id,
                   m.associated_message_type, m.cache_has_attachments
            FROM message m
            JOIN chat_message_join j ON j.message_id = m.ROWID
            WHERE j.chat_id = ?
        """
        params: list = [int(conversation_id)]
        if since:
            apple_ts = int((since.timestamp() - _APPLE_EPOCH.timestamp()) * _NS)
            query += " AND m.date > ?"
            params.append(apple_ts)
        query += " ORDER BY m.date ASC"
        rows = self.conn.execute(query, params).fetchall()

        for row in rows:
            content = row["text"]
            if not content:
                content = _decode_attributed_body(row["attributedBody"])
            if content:
                content = content.replace("￼", "").strip() or None

            content_type = "text"
            item_type = row["item_type"] if "item_type" in row.keys() else 0
            if row["associated_message_type"]:
                content_type = "reaction"
            elif item_type:
                content_type = "system"
                if not content:
                    label = _ITEM_TYPE_LABELS.get(int(item_type), f"[system {item_type}]")
                    gt_val = row["group_title"] if "group_title" in row.keys() else None
                    content = f"[group renamed to '{gt_val}']" if (item_type == 2 and gt_val) else label
            elif row["cache_has_attachments"]:
                content_type = "attachment"

            yield MessageData(
                platform_message_id=row["guid"],
                content=content,
                content_type=content_type,
                timestamp=_apple_ts_to_datetime(row["date"]),
                sender_platform_user_id="me" if row["is_from_me"] else str(row["handle_id"]),
                platform_conversation_id=conversation_id,
                is_from_me=bool(row["is_from_me"]),
                extra={"has_attachments": bool(row["cache_has_attachments"])},
            )

    async def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None
