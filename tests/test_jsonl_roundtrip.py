"""End-to-end: ingest a JSONL file, verify rows landed in the DB."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from meeple.db import Contact, Conversation, Message, Platform, get_session
from meeple.ingest.jsonl import JsonlIngester
from meeple.ingest.orchestrator import Orchestrator


@pytest.mark.asyncio
async def test_jsonl_roundtrip(tmp_path: Path) -> None:
    fixture = tmp_path / "fixture.jsonl"
    rows = [
        {"type": "contact", "platform_user_id": "alice", "display_name": "Alice", "handle": "alice@example.com"},
        {"type": "contact", "platform_user_id": "bob", "display_name": "Bob", "handle": "bob@example.com"},
        {"type": "conversation", "platform_conversation_id": "t1", "name": "Trip", "is_group": True},
        {"type": "message", "platform_message_id": "m1", "content": "Hi all",
         "timestamp": "2026-01-01T12:00:00Z",
         "sender_platform_user_id": "alice", "platform_conversation_id": "t1", "is_from_me": False},
        {"type": "message", "platform_message_id": "m2", "content": "Hi back",
         "timestamp": "2026-01-01T12:05:00Z",
         "sender_platform_user_id": "bob", "platform_conversation_id": "t1", "is_from_me": False},
    ]
    fixture.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    stats = await Orchestrator(JsonlIngester(fixture, platform_label="test")).run()
    assert stats["contacts"] == 2
    assert stats["conversations"] == 1
    assert stats["messages"] == 2
    assert stats["skipped"] == 0

    async with get_session() as session:
        platforms = (await session.execute(select(Platform))).scalars().all()
        assert {p.name for p in platforms} == {"test"}
        contacts = (await session.execute(select(Contact))).scalars().all()
        assert {c.display_name for c in contacts} == {"Alice", "Bob"}
        msgs = (await session.execute(select(Message))).scalars().all()
        assert {m.content for m in msgs} == {"Hi all", "Hi back"}


@pytest.mark.asyncio
async def test_jsonl_idempotent(tmp_path: Path) -> None:
    """Running the same import twice should not duplicate messages."""
    fixture = tmp_path / "f.jsonl"
    fixture.write_text(
        json.dumps({"type": "contact", "platform_user_id": "x", "display_name": "X"}) + "\n"
        + json.dumps({"type": "conversation", "platform_conversation_id": "c", "name": "C"}) + "\n"
        + json.dumps({"type": "message", "platform_message_id": "only", "content": "hi",
                      "timestamp": "2026-01-01T00:00:00Z",
                      "sender_platform_user_id": "x", "platform_conversation_id": "c"}) + "\n",
        encoding="utf-8",
    )
    s1 = await Orchestrator(JsonlIngester(fixture, platform_label="t2")).run()
    s2 = await Orchestrator(JsonlIngester(fixture, platform_label="t2")).run()
    assert s1["messages"] == 1
    # Second run inserts no new messages — either via since-filter or dedup.
    assert s2["messages"] == 0
    async with get_session() as session:
        n = (await session.execute(select(Message))).scalars().all()
        assert len(n) == 1
