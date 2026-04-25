"""Ingester contract + normalised data types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import AsyncIterator


@dataclass
class ContactData:
    platform_user_id: str
    display_name: str | None = None
    handle: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class ConversationData:
    platform_conversation_id: str
    name: str | None = None
    is_group: bool = False
    extra: dict = field(default_factory=dict)


@dataclass
class MessageData:
    platform_message_id: str
    content: str | None = None
    content_type: str = "text"
    timestamp: datetime = field(default_factory=datetime.now)
    sender_platform_user_id: str | None = None
    platform_conversation_id: str | None = None
    is_from_me: bool | None = None
    extra: dict = field(default_factory=dict)


class BaseIngester(ABC):
    """Contract every ingester implements."""

    platform_name: str

    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def fetch_contacts(self) -> list[ContactData]: ...

    @abstractmethod
    async def fetch_conversations(self) -> list[ConversationData]: ...

    @abstractmethod
    def fetch_messages(
        self, conversation_id: str, since: datetime | None = None
    ) -> AsyncIterator[MessageData]: ...

    @abstractmethod
    async def close(self) -> None: ...

    async def resolve_contact(self, platform_user_id: str) -> ContactData | None:
        """Optionally resolve a sender that wasn't in fetch_contacts()."""
        return None
