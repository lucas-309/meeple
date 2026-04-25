"""SQLite full-text search over messages.

We don't add an FTS5 virtual table for v0.1 — keeps schema simple. Instead
we use LIKE with an index hint on platform/timestamp, which is plenty fast
for personal-scale corpora (≤ a few hundred thousand messages).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import or_, select

from meeple.db import Contact, Conversation, Message, Platform, get_session


@dataclass
class SearchHit:
    timestamp: datetime
    platform: str
    sender_name: str | None
    conversation_name: str | None
    content: str | None


async def search_messages(query: str, *, limit: int = 50) -> list[SearchHit]:
    if not query.strip():
        return []
    needles = [n for n in query.split() if len(n) >= 2]
    if not needles:
        return []
    async with get_session() as session:
        stmt = (
            select(
                Message.timestamp,
                Message.content,
                Platform.name.label("platform"),
                Contact.display_name.label("sender_name"),
                Conversation.name.label("conv_name"),
            )
            .join(Platform, Platform.id == Message.platform_id)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .outerjoin(Contact, Contact.id == Message.sender_id)
            .where(Message.content.is_not(None))
        )
        for n in needles:
            stmt = stmt.where(Message.content.ilike(f"%{n}%"))
        stmt = stmt.order_by(Message.timestamp.desc()).limit(limit)
        result = await session.execute(stmt)
        return [
            SearchHit(
                timestamp=row.timestamp,
                platform=row.platform,
                sender_name=row.sender_name,
                conversation_name=row.conv_name,
                content=row.content,
            )
            for row in result.all()
        ]
