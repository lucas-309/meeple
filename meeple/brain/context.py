"""Build the system context the brain sees on every turn.

We assemble a few high-signal slices of the vault + DB:
  - the people-index (who exists)
  - last 7 days of activity (most-recent contacts)
  - the user's open `scratchpads/stream.md`, `scratchpads/pinned.md`, and
    today's day file if they exist (Karpathy-style hot context).

Truncated to a hard char budget so prompts stay snappy.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from meeple.config import settings
from meeple.db import Contact, Message, Platform, Person, PersonAccount, get_session

DEFAULT_BUDGET = 6000


async def _recent_activity(limit: int = 15) -> list[dict]:
    async with get_session() as session:
        result = await session.execute(
            select(
                Person.canonical_name,
                func.max(Message.timestamp).label("last_ts"),
                func.count(Message.id).label("count"),
                Platform.name.label("platform"),
            )
            .join(PersonAccount, PersonAccount.person_id == Person.id)
            .join(Contact, Contact.id == PersonAccount.contact_id)
            .join(Message, Message.sender_id == Contact.id)
            .join(Platform, Platform.id == Message.platform_id)
            .where(Message.is_from_me.is_(False))
            .group_by(Person.id)
            .order_by(func.max(Message.timestamp).desc())
            .limit(limit)
        )
        return [
            {
                "name": row.canonical_name,
                "last": row.last_ts,
                "count": row.count,
                "platform": row.platform,
            }
            for row in result.all()
        ]


def _read_scratchpad(name: str) -> str | None:
    path = settings.vault_path / "scratchpads" / name
    if path.exists():
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
    return None


async def build_context(*, budget: int = DEFAULT_BUDGET) -> str:
    """Return a compact context block for the brain prompt."""
    parts: list[str] = []

    pinned = _read_scratchpad("pinned.md")
    if pinned:
        parts.append("## Pinned\n" + pinned)

    today = datetime.now().date().isoformat()
    day = _read_scratchpad(f"day/{today}.md")
    if day:
        parts.append(f"## Today ({today})\n" + day)

    stream = _read_scratchpad("stream.md")
    if stream:
        # Keep only the last ~25 lines of stream.
        tail = "\n".join(stream.splitlines()[-25:])
        parts.append("## Recent stream\n" + tail)

    recent = await _recent_activity()
    if recent:
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        rows = ["## Recent contacts (last 7 days)", "| Person | Platform | Last | Count |", "|---|---|---|---|"]
        for r in recent:
            last = r["last"]
            if last and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last and last < cutoff:
                continue
            rows.append(
                f"| {r['name']} | {r['platform']} | {last.date().isoformat() if last else '—'} | {r['count']} |"
            )
        if len(rows) > 3:
            parts.append("\n".join(rows))

    blob = "\n\n".join(parts).strip()
    if len(blob) > budget:
        blob = blob[:budget] + "\n\n[truncated]"
    return blob


def ensure_scratchpads() -> None:
    base = settings.vault_path / "scratchpads"
    (base / "day").mkdir(parents=True, exist_ok=True)
    for fname in ("pinned.md", "stream.md"):
        f = base / fname
        if not f.exists():
            f.write_text(f"# {fname.replace('.md', '').title()}\n\n", encoding="utf-8")
    today = datetime.now().date().isoformat()
    today_f = base / "day" / f"{today}.md"
    if not today_f.exists():
        today_f.write_text(f"# {today}\n\n", encoding="utf-8")
