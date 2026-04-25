"""Drives an ingester, writes normalised rows to SQLite, dedups by (platform, id)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from meeple.db import Contact, Conversation, Message, Platform, get_session, init_db
from meeple.ingest.base import (
    BaseIngester,
    ContactData,
    ConversationData,
    MessageData,
)

logger = logging.getLogger(__name__)


class Orchestrator:
    def __init__(self, ingester: BaseIngester, *, checkpoint_every: int = 500):
        self.ingester = ingester
        self.checkpoint_every = max(1, checkpoint_every)

    async def run(self, since: datetime | None = None) -> dict:
        await init_db()
        stats = {
            "platform": self.ingester.platform_name,
            "contacts": 0,
            "conversations": 0,
            "messages": 0,
            "skipped": 0,
        }
        await self.ingester.connect()
        try:
            async with get_session() as session:
                platform = await self._ensure_platform(session)
                await session.commit()

                contact_map: dict[str, str] = {}
                contacts = await self.ingester.fetch_contacts()
                for c in contacts:
                    cid = await self._upsert_contact(session, platform.id, c)
                    contact_map[c.platform_user_id] = cid
                stats["contacts"] = len(contacts)
                await session.commit()
                logger.info(
                    "[%s] %d contacts upserted", self.ingester.platform_name, len(contacts)
                )

                convs = await self.ingester.fetch_conversations()
                conv_map: dict[str, str] = {}
                for cv in convs:
                    conv_id = await self._upsert_conversation(session, platform.id, cv)
                    conv_map[cv.platform_conversation_id] = conv_id
                stats["conversations"] = len(convs)
                await session.commit()
                logger.info(
                    "[%s] %d conversations upserted", self.ingester.platform_name, len(convs)
                )

                for i, cv in enumerate(convs, 1):
                    conv_id = conv_map[cv.platform_conversation_id]
                    eff_since = await self._resume_since(
                        session, platform.id, conv_id, since
                    )
                    pending = 0
                    inserted = 0
                    async for msg in self.ingester.fetch_messages(
                        cv.platform_conversation_id, since=eff_since
                    ):
                        is_new = await self._upsert_message(
                            session, platform.id, conv_id, contact_map, msg
                        )
                        if is_new:
                            stats["messages"] += 1
                            inserted += 1
                        else:
                            stats["skipped"] += 1
                        pending += 1
                        if pending >= self.checkpoint_every:
                            await session.commit()
                            pending = 0
                    if pending:
                        await session.commit()
                    logger.info(
                        "[%s] %d/%d %s — %d new",
                        self.ingester.platform_name,
                        i,
                        len(convs),
                        cv.name or cv.platform_conversation_id,
                        inserted,
                    )
        finally:
            await self.ingester.close()
        return stats

    async def _ensure_platform(self, session: AsyncSession) -> Platform:
        result = await session.execute(
            select(Platform).where(Platform.name == self.ingester.platform_name)
        )
        platform = result.scalar_one_or_none()
        if platform is None:
            platform = Platform(name=self.ingester.platform_name)
            session.add(platform)
            await session.flush()
        return platform

    async def _upsert_contact(
        self, session: AsyncSession, platform_id: int, data: ContactData
    ) -> str:
        stmt = (
            sqlite_insert(Contact)
            .values(
                platform_id=platform_id,
                platform_user_id=data.platform_user_id,
                display_name=data.display_name,
                handle=data.handle,
                extra=data.extra or {},
            )
            .on_conflict_do_update(
                index_elements=["platform_id", "platform_user_id"],
                set_={"display_name": data.display_name, "handle": data.handle},
            )
        )
        await session.execute(stmt)
        result = await session.execute(
            select(Contact.id).where(
                Contact.platform_id == platform_id,
                Contact.platform_user_id == data.platform_user_id,
            )
        )
        return result.scalar_one()

    async def _upsert_conversation(
        self, session: AsyncSession, platform_id: int, data: ConversationData
    ) -> str:
        stmt = (
            sqlite_insert(Conversation)
            .values(
                platform_id=platform_id,
                platform_conversation_id=data.platform_conversation_id,
                name=data.name,
                is_group=data.is_group,
                extra=data.extra or {},
            )
            .on_conflict_do_update(
                index_elements=["platform_id", "platform_conversation_id"],
                set_={"name": data.name, "is_group": data.is_group},
            )
        )
        await session.execute(stmt)
        result = await session.execute(
            select(Conversation.id).where(
                Conversation.platform_id == platform_id,
                Conversation.platform_conversation_id == data.platform_conversation_id,
            )
        )
        return result.scalar_one()

    async def _upsert_message(
        self,
        session: AsyncSession,
        platform_id: int,
        conversation_id: str,
        contact_map: dict[str, str],
        data: MessageData,
    ) -> bool:
        sender_pid = data.sender_platform_user_id
        if sender_pid and sender_pid not in contact_map:
            resolved = await self.ingester.resolve_contact(sender_pid)
            if resolved is not None:
                contact_map[resolved.platform_user_id] = await self._upsert_contact(
                    session, platform_id, resolved
                )
        sender_id = contact_map.get(sender_pid) if sender_pid else None

        existing = await session.execute(
            select(Message).where(
                Message.platform_id == platform_id,
                Message.platform_message_id == data.platform_message_id,
            )
        )
        existing_msg = existing.scalar_one_or_none()
        if existing_msg is not None:
            existing_msg.conversation_id = conversation_id
            existing_msg.sender_id = sender_id
            existing_msg.content = data.content
            existing_msg.content_type = data.content_type
            existing_msg.timestamp = data.timestamp
            existing_msg.is_from_me = data.is_from_me
            existing_msg.extra = data.extra
            return False

        session.add(
            Message(
                platform_id=platform_id,
                conversation_id=conversation_id,
                sender_id=sender_id,
                platform_message_id=data.platform_message_id,
                content=data.content,
                content_type=data.content_type,
                timestamp=data.timestamp,
                is_from_me=data.is_from_me,
                extra=data.extra or {},
            )
        )
        return True

    async def _resume_since(
        self,
        session: AsyncSession,
        platform_id: int,
        conversation_id: str,
        requested: datetime | None,
    ) -> datetime | None:
        result = await session.execute(
            select(func.max(Message.timestamp)).where(
                Message.platform_id == platform_id,
                Message.conversation_id == conversation_id,
            )
        )
        latest = result.scalar_one_or_none()
        if latest and latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        if latest is None:
            return requested
        if requested is None:
            return latest
        return max(requested, latest)
