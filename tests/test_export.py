"""Smoke-test the Obsidian exporter end-to-end."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from meeple.config import settings
from meeple.export import export_vault
from meeple.export.obsidian import _is_non_person
from meeple.identity import resolve_identities
from meeple.ingest.jsonl import JsonlIngester
from meeple.ingest.orchestrator import Orchestrator


def test_non_person_classifier() -> None:
    assert _is_non_person("GitHub", "noreply@github.com")
    assert _is_non_person("Stripe Support", "support@stripe.com")
    assert _is_non_person(None, None)
    assert not _is_non_person("Alice Smith", "alice@example.com")
    assert not _is_non_person("Bob", None)


@pytest.mark.asyncio
async def test_export_renders_people(tmp_path: Path) -> None:
    f = tmp_path / "p.jsonl"
    f.write_text(
        "\n".join(json.dumps(r) for r in [
            {"type": "contact", "platform_user_id": "alice", "display_name": "Alice Smith", "handle": "alice@example.com"},
            {"type": "contact", "platform_user_id": "github_bot", "display_name": "GitHub", "handle": "noreply@github.com"},
            {"type": "conversation", "platform_conversation_id": "c", "name": "Direct", "is_group": False},
            {"type": "message", "platform_message_id": "m1", "content": "hello there",
             "timestamp": "2026-04-01T10:00:00Z",
             "sender_platform_user_id": "alice", "platform_conversation_id": "c", "is_from_me": False},
            {"type": "message", "platform_message_id": "m2", "content": "your build failed",
             "timestamp": "2026-04-02T10:00:00Z",
             "sender_platform_user_id": "github_bot", "platform_conversation_id": "c", "is_from_me": False},
        ]),
        encoding="utf-8",
    )
    await Orchestrator(JsonlIngester(f, platform_label="t")).run()
    await resolve_identities()
    stats = await export_vault()

    assert stats["people"] >= 1
    assert stats["skipped_non_person"] >= 1

    people_dir = settings.vault_path / "people"
    files = sorted(p.name for p in people_dir.glob("*.md"))
    assert any("alice" in f for f in files)
    assert not any("github" in f for f in files)

    idx = (settings.vault_path / "reference" / "people-index.md").read_text()
    assert "Alice Smith" in idx
