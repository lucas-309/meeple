"""SQLAlchemy models — SQLite-only, no Postgres assumptions."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship as orm_relationship
from sqlalchemy.types import JSON


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Platform(Base):
    """A source platform (imessage, gmail, gcal, jsonl, ...)."""

    __tablename__ = "platforms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)

    conversations: Mapped[list["Conversation"]] = orm_relationship(back_populates="platform")
    contacts: Mapped[list["Contact"]] = orm_relationship(back_populates="platform")
    messages: Mapped[list["Message"]] = orm_relationship(back_populates="platform")


class Contact(Base):
    """A platform-scoped sender. Multiple Contacts can resolve to one Person."""

    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("platform_id", "platform_user_id", name="uq_contact_platform"),
    )

    id: Mapped[str] = mapped_column(String(36), default=_uuid, primary_key=True)
    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id"), nullable=False)
    platform_user_id: Mapped[str] = mapped_column(String(500), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(500))
    handle: Mapped[str | None] = mapped_column(String(500))
    extra: Mapped[dict | None] = mapped_column(JSON, default=dict)

    platform: Mapped[Platform] = orm_relationship(back_populates="contacts")
    messages: Mapped[list["Message"]] = orm_relationship(back_populates="sender")


class Conversation(Base):
    """A platform-scoped conversation (thread, chat, channel)."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("platform_id", "platform_conversation_id", name="uq_conv_platform"),
    )

    id: Mapped[str] = mapped_column(String(36), default=_uuid, primary_key=True)
    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id"), nullable=False)
    platform_conversation_id: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str | None] = mapped_column(String(500))
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    extra: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    platform: Mapped[Platform] = orm_relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = orm_relationship(back_populates="conversation")


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("platform_id", "platform_message_id", name="uq_msg_platform"),
        Index("ix_msg_platform_ts", "platform_id", "timestamp"),
        Index("ix_msg_conversation", "conversation_id"),
        Index("ix_msg_is_from_me", "is_from_me"),
    )

    id: Mapped[str] = mapped_column(String(36), default=_uuid, primary_key=True)
    platform_id: Mapped[int] = mapped_column(ForeignKey("platforms.id"), nullable=False)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), nullable=False)
    sender_id: Mapped[str | None] = mapped_column(ForeignKey("contacts.id"))
    platform_message_id: Mapped[str] = mapped_column(String(500), nullable=False)
    content: Mapped[str | None] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(String(50), default="text")
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_from_me: Mapped[bool | None] = mapped_column(Boolean)
    extra: Mapped[dict | None] = mapped_column(JSON, default=dict)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    platform: Mapped[Platform] = orm_relationship(back_populates="messages")
    conversation: Mapped[Conversation] = orm_relationship(back_populates="messages")
    sender: Mapped[Contact | None] = orm_relationship(back_populates="messages")


class Person(Base):
    """A unified person aggregating contacts across platforms."""

    __tablename__ = "persons"

    id: Mapped[str] = mapped_column(String(36), default=_uuid, primary_key=True)
    canonical_name: Mapped[str | None] = mapped_column(String(500))
    normalized_name: Mapped[str | None] = mapped_column(String(500), index=True)
    primary_phone: Mapped[str | None] = mapped_column(String(100))
    primary_email: Mapped[str | None] = mapped_column(String(320))
    extra: Mapped[dict | None] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    accounts: Mapped[list["PersonAccount"]] = orm_relationship(
        back_populates="person", cascade="all, delete-orphan"
    )


class PersonAccount(Base):
    """Bridge: links a Contact (and/or 1:1 Conversation) to a Person."""

    __tablename__ = "person_accounts"
    __table_args__ = (
        UniqueConstraint("contact_id", name="uq_pa_contact"),
        Index("ix_pa_person_platform", "person_id", "platform"),
    )

    id: Mapped[str] = mapped_column(String(36), default=_uuid, primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("persons.id"), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    contact_id: Mapped[str | None] = mapped_column(ForeignKey("contacts.id"))
    platform_user_id: Mapped[str | None] = mapped_column(String(500))
    display_name: Mapped[str | None] = mapped_column(String(500))
    handle: Mapped[str | None] = mapped_column(String(500))
    phone: Mapped[str | None] = mapped_column(String(100))
    email: Mapped[str | None] = mapped_column(String(320))
    confidence: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(50), default="auto")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    person: Mapped[Person] = orm_relationship(back_populates="accounts")
    contact: Mapped[Contact | None] = orm_relationship()
