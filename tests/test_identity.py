"""Identity resolution merges contacts that share email or phone."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from meeple.db import Person, PersonAccount, get_session
from meeple.identity import resolve_identities
from meeple.ingest.jsonl import JsonlIngester
from meeple.ingest.orchestrator import Orchestrator


def _write(fixture: Path, rows: list[dict]) -> None:
    fixture.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


@pytest.mark.asyncio
async def test_email_match_merges_contacts(tmp_path: Path) -> None:
    """Same email seen on two platforms → one Person, two PersonAccounts."""
    f1 = tmp_path / "p1.jsonl"
    _write(f1, [
        {"type": "contact", "platform_user_id": "alice_v1", "display_name": "Alice", "handle": "alice@example.com"},
        {"type": "conversation", "platform_conversation_id": "c1", "name": "C1"},
    ])
    await Orchestrator(JsonlIngester(f1, platform_label="platA")).run()

    f2 = tmp_path / "p2.jsonl"
    _write(f2, [
        {"type": "contact", "platform_user_id": "alice_v2", "display_name": "Alice S", "handle": "alice@example.com"},
        {"type": "conversation", "platform_conversation_id": "c2", "name": "C2"},
    ])
    await Orchestrator(JsonlIngester(f2, platform_label="platB")).run()

    stats = await resolve_identities()
    assert stats["contacts"] == 2
    assert stats["persons"] == 1

    async with get_session() as session:
        persons = (await session.execute(select(Person))).scalars().all()
        accounts = (await session.execute(select(PersonAccount))).scalars().all()
        assert len(persons) == 1
        assert {a.platform for a in accounts} == {"platA", "platB"}
        assert persons[0].primary_email == "alice@example.com"


@pytest.mark.asyncio
async def test_distinct_handles_stay_separate(tmp_path: Path) -> None:
    f = tmp_path / "p.jsonl"
    _write(f, [
        {"type": "contact", "platform_user_id": "u1", "display_name": "X", "handle": "x@example.com"},
        {"type": "contact", "platform_user_id": "u2", "display_name": "Y", "handle": "y@example.com"},
        {"type": "conversation", "platform_conversation_id": "c", "name": "C"},
    ])
    await Orchestrator(JsonlIngester(f, platform_label="p")).run()
    stats = await resolve_identities()
    assert stats["persons"] == 2
