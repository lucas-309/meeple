"""Render the SQLite DB to a Karpathy-style Obsidian vault.

Layout under `$MEEPLE_HOME/vault/`:

    people/<slug>.md           one file per real human (frontmatter + dossier)
    edges/<owner>--<slug>.md   bilateral interactions with the vault owner
    groups/<slug>.md           real group conversations (>= MIN_GROUP_MSGS)
    reference/people-index.md  master lookup table
    reference/timeline.md      first/last contact chronology
    reference/groups.md        group-conversation index

Idempotent: stale files are deleted before writing.

The "vault owner" is whoever is `is_from_me=true` in the messages — that is,
the person who runs meeple on their own data. We label them `you` by default;
override via `MEEPLE_OWNER_NAME` if you want a different slug.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

from meeple.config import settings
from meeple.db import (
    Contact,
    Conversation,
    Message,
    Person,
    PersonAccount,
    Platform,
    get_session,
    init_db,
)

logger = logging.getLogger(__name__)

MIN_GROUP_MSGS = 10
SAMPLE_MESSAGES = 5

# Heuristics for non-person filtering — don't render dossiers for orgs/services.
_KNOWN_SERVICES = {
    "github", "stripe", "google", "apple", "linkedin", "amazon", "twitter",
    "x", "instagram", "facebook", "meta", "openai", "anthropic", "discord",
    "slack", "notion", "zoom", "uber", "lyft", "doordash", "venmo", "paypal",
    "spotify", "netflix", "youtube", "reddit", "medium", "substack",
    "mailchimp", "intercom", "sendgrid", "twilio", "vercel", "render", "fly",
    "cloudflare", "aws", "azure",
}
_ORG_KEYWORDS = (
    "support", "team", "info", "hello", "contact", "noreply", "no-reply",
    "billing", "newsletter", "marketing", "press", "careers", "hr",
    "admissions", "registrar", "alumni",
)
_OWNER_NAME = os.environ.get("MEEPLE_OWNER_NAME", "you")


def _slug(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"[\s_]+", "-", s).strip("-")
    return s or "unknown"


def _is_non_person(name: str | None, email: str | None) -> bool:
    if not name and not email:
        return True
    haystack = f"{name or ''} {email or ''}".lower()
    if any(kw in haystack for kw in _ORG_KEYWORDS):
        return True
    if email:
        domain = email.split("@", 1)[-1].split(".")[0].lower()
        if domain in _KNOWN_SERVICES:
            return True
        local = email.split("@", 1)[0].lower()
        if local in _ORG_KEYWORDS:
            return True
    return False


def _yaml_block(d: dict) -> str:
    lines = ["---"]
    for k, v in d.items():
        if v is None or v == "":
            continue
        if isinstance(v, list):
            if not v:
                continue
            lines.append(f"{k}:")
            for item in v:
                lines.append(f"  - {item}")
        elif isinstance(v, datetime):
            lines.append(f"{k}: {v.isoformat()}")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines)


def _clean_dir(path: Path) -> None:
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        return
    for p in path.iterdir():
        if p.is_file() and p.suffix == ".md":
            p.unlink()


async def export_vault() -> dict:
    """Render the vault. Returns counts."""
    await init_db()
    vault = settings.vault_path
    people_dir = vault / "people"
    edges_dir = vault / "edges"
    groups_dir = vault / "groups"
    ref_dir = vault / "reference"
    for d in (people_dir, edges_dir, groups_dir, ref_dir):
        _clean_dir(d)

    async with get_session() as session:
        persons = (await session.execute(select(Person))).scalars().all()
        accounts_by_person: dict[str, list[PersonAccount]] = defaultdict(list)
        for pa in (await session.execute(select(PersonAccount))).scalars().all():
            accounts_by_person[pa.person_id].append(pa)

        # Stats per person — total / from-me / to-me / first / last / sample contents.
        per_person_stats: dict[str, dict] = {}
        for person in persons:
            contact_ids = [
                pa.contact_id for pa in accounts_by_person.get(person.id, []) if pa.contact_id
            ]
            if not contact_ids:
                per_person_stats[person.id] = {
                    "total": 0, "from_me": 0, "to_me": 0,
                    "first": None, "last": None, "sample": [],
                }
                continue
            total = (await session.execute(
                select(func.count()).select_from(Message).where(Message.sender_id.in_(contact_ids))
            )).scalar_one()
            to_me = (await session.execute(
                select(func.count()).select_from(Message).where(
                    Message.sender_id.in_(contact_ids),
                    Message.is_from_me.is_(False),
                )
            )).scalar_one()
            first = (await session.execute(
                select(func.min(Message.timestamp)).where(Message.sender_id.in_(contact_ids))
            )).scalar_one()
            last = (await session.execute(
                select(func.max(Message.timestamp)).where(Message.sender_id.in_(contact_ids))
            )).scalar_one()
            samples = (await session.execute(
                select(Message.content, Message.timestamp).where(
                    Message.sender_id.in_(contact_ids),
                    Message.content.is_not(None),
                    Message.is_from_me.is_(False),
                ).order_by(Message.timestamp.desc()).limit(SAMPLE_MESSAGES)
            )).all()
            per_person_stats[person.id] = {
                "total": int(total or 0),
                "from_me": int((total or 0) - (to_me or 0)),
                "to_me": int(to_me or 0),
                "first": first,
                "last": last,
                "sample": [(s.timestamp, s.content) for s in samples],
            }

        # Group conversations.
        convs_with_counts = (await session.execute(
            select(
                Conversation.id,
                Conversation.name,
                Conversation.is_group,
                Platform.name.label("platform"),
                func.count(Message.id).label("msg_count"),
                func.min(Message.timestamp).label("first_ts"),
                func.max(Message.timestamp).label("last_ts"),
            )
            .join(Platform, Platform.id == Conversation.platform_id)
            .outerjoin(Message, Message.conversation_id == Conversation.id)
            .group_by(Conversation.id)
        )).all()

        person_count = 0
        skipped_non_person = 0
        edge_count = 0
        people_index_rows: list[dict] = []
        for person in persons:
            stats = per_person_stats.get(person.id, {})
            if _is_non_person(person.canonical_name, person.primary_email):
                skipped_non_person += 1
                continue
            if stats.get("total", 0) == 0:
                skipped_non_person += 1
                continue
            slug = _slug(person.canonical_name or person.id)
            accounts = accounts_by_person.get(person.id, [])
            platforms = sorted({pa.platform for pa in accounts})
            front = {
                "type": "person",
                "name": person.canonical_name,
                "person_id": person.id,
                "platforms": platforms,
                "primary_email": person.primary_email,
                "primary_phone": person.primary_phone,
                "total_messages": stats["total"],
                "first_contact": stats["first"].isoformat() if stats["first"] else None,
                "last_contact": stats["last"].isoformat() if stats["last"] else None,
            }
            md = [_yaml_block(front), "", f"# {person.canonical_name}", ""]
            md.append("## Identity")
            md.append("")
            md.append("| Platform | Handle | Display name |")
            md.append("|---|---|---|")
            for pa in accounts:
                md.append(f"| {pa.platform} | `{pa.handle or pa.platform_user_id}` | {pa.display_name or ''} |")
            md.append("")
            md.append("## Activity")
            md.append("")
            md.append(f"- Total messages: **{stats['total']}**")
            md.append(f"- From them → you: {stats['to_me']}")
            md.append(f"- From you → them: {stats['from_me']}")
            if stats["first"]:
                md.append(f"- First contact: {stats['first'].date().isoformat()}")
            if stats["last"]:
                md.append(f"- Last contact: {stats['last'].date().isoformat()}")
            md.append("")
            if stats["sample"]:
                md.append("## Recent samples")
                md.append("")
                for ts, content in stats["sample"]:
                    snippet = (content or "").replace("\n", " ")[:240]
                    md.append(f"- *{ts.date().isoformat()}* — {snippet}")
                md.append("")
            md.append(f"## Edges\n\n- [[{_OWNER_NAME}--{slug}]]\n")
            (people_dir / f"{slug}.md").write_text("\n".join(md), encoding="utf-8")
            person_count += 1
            people_index_rows.append({
                "name": person.canonical_name,
                "slug": slug,
                "total": stats["total"],
                "last": stats["last"],
                "platforms": ",".join(platforms),
            })

            # Edge file.
            if stats["total"] > 0:
                edge_md = [
                    _yaml_block({
                        "type": "edge",
                        "owner": _OWNER_NAME,
                        "person": person.canonical_name,
                        "person_slug": slug,
                        "total_messages": stats["total"],
                        "messages_from_them": stats["to_me"],
                        "messages_to_them": stats["from_me"],
                    }),
                    "",
                    f"# {_OWNER_NAME} ↔ {person.canonical_name}",
                    "",
                    f"- Person: [[{slug}]]",
                    f"- Total: {stats['total']} messages",
                    f"- Direction: {stats['from_me']} sent / {stats['to_me']} received",
                    "",
                ]
                (edges_dir / f"{_OWNER_NAME}--{slug}.md").write_text(
                    "\n".join(edge_md), encoding="utf-8"
                )
                edge_count += 1

        # Groups
        group_count = 0
        for cv in convs_with_counts:
            if not cv.is_group:
                continue
            if (cv.msg_count or 0) < MIN_GROUP_MSGS:
                continue
            name = cv.name or "(untitled)"
            slug = _slug(f"{cv.platform}-{name}")
            front = {
                "type": "group",
                "name": name,
                "platform": cv.platform,
                "total_messages": int(cv.msg_count or 0),
                "first_message": cv.first_ts.isoformat() if cv.first_ts else None,
                "last_message": cv.last_ts.isoformat() if cv.last_ts else None,
            }
            md = [
                _yaml_block(front),
                "",
                f"# {name}",
                "",
                f"- Platform: `{cv.platform}`",
                f"- Messages: **{cv.msg_count}**",
            ]
            (groups_dir / f"{slug}.md").write_text("\n".join(md), encoding="utf-8")
            group_count += 1

        # Reference indexes
        people_index_rows.sort(key=lambda r: r["total"], reverse=True)
        idx = ["# People index", "", "| Person | Messages | Last contact | Platforms |", "|---|---|---|---|"]
        for r in people_index_rows:
            last = r["last"].date().isoformat() if r["last"] else "—"
            idx.append(f"| [[{r['slug']}\\|{r['name']}]] | {r['total']} | {last} | {r['platforms']} |")
        (ref_dir / "people-index.md").write_text("\n".join(idx), encoding="utf-8")

        timeline_rows = sorted(people_index_rows, key=lambda r: r["last"] or datetime.min, reverse=True)
        tl = ["# Contact timeline", "", "| Last contact | Person | Messages |", "|---|---|---|"]
        for r in timeline_rows:
            last = r["last"].date().isoformat() if r["last"] else "—"
            tl.append(f"| {last} | [[{r['slug']}\\|{r['name']}]] | {r['total']} |")
        (ref_dir / "timeline.md").write_text("\n".join(tl), encoding="utf-8")

        # Vault log (Karpathy lint pattern).
        log_path = vault / "log.md"
        log_line = (
            f"- {datetime.now().isoformat(timespec='seconds')}: exported "
            f"{person_count} people, {edge_count} edges, {group_count} groups "
            f"(skipped {skipped_non_person} non-persons)\n"
        )
        if log_path.exists():
            log_path.write_text(log_path.read_text() + log_line, encoding="utf-8")
        else:
            log_path.write_text("# Vault log\n\n" + log_line, encoding="utf-8")

    return {
        "people": person_count,
        "edges": edge_count,
        "groups": group_count,
        "skipped_non_person": skipped_non_person,
    }
