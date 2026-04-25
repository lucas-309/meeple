"""Cross-platform identity resolution.

Walks every Contact, normalises identifiers (email lowercased; phone reduced
to digits + leading country code), and merges contacts that share an email
or phone into a single Person. Names are used as a soft signal via fuzzy
matching when no hard identifier matches.

Idempotent: re-running cleans orphan PersonAccounts and merges newly
overlapping persons.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy import select

from meeple.db import Contact, Person, PersonAccount, Platform, get_session, init_db

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_FUZZY_NAME_THRESHOLD = 92  # 0..100 — high bar for cross-platform name merges


def _normalise_phone(raw: str | None) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return None
    if len(digits) == 10:
        digits = "1" + digits
    if len(digits) < 10:
        return None
    return "+" + digits


def _normalise_email(raw: str | None) -> str | None:
    if not raw:
        return None
    raw = raw.strip().lower()
    return raw if _EMAIL_RE.match(raw) else None


def _normalise_name(raw: str | None) -> str | None:
    if not raw:
        return None
    return re.sub(r"\s+", " ", raw.strip().lower()) or None


@dataclass
class _ContactView:
    contact_id: str
    platform: str
    platform_user_id: str
    display_name: str | None
    handle: str | None
    email: str | None
    phone: str | None
    normalised_name: str | None


async def _gather_contact_views() -> list[_ContactView]:
    out = []
    async with get_session() as session:
        result = await session.execute(
            select(
                Contact.id,
                Platform.name.label("platform"),
                Contact.platform_user_id,
                Contact.display_name,
                Contact.handle,
            ).join(Platform, Platform.id == Contact.platform_id)
        )
        for row in result.all():
            handle = row.handle or ""
            email = _normalise_email(handle)
            phone = _normalise_phone(handle)
            # iMessage handles often look like phone numbers in `id`; emails
            # come through with `@`. We use the handle for both.
            out.append(
                _ContactView(
                    contact_id=row.id,
                    platform=row.platform,
                    platform_user_id=row.platform_user_id,
                    display_name=row.display_name,
                    handle=row.handle,
                    email=email,
                    phone=phone,
                    normalised_name=_normalise_name(row.display_name),
                )
            )
    return out


class _UnionFind:
    def __init__(self, items: list[str]):
        self.parent = {i: i for i in items}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


async def resolve_identities() -> dict:
    """Re-build the Person graph from current Contact rows. Returns stats."""
    await init_db()
    views = await _gather_contact_views()
    if not views:
        return {"contacts": 0, "persons": 0, "merges": 0}

    uf = _UnionFind([v.contact_id for v in views])

    by_email: dict[str, list[_ContactView]] = defaultdict(list)
    by_phone: dict[str, list[_ContactView]] = defaultdict(list)
    by_platform_pair: dict[str, list[_ContactView]] = defaultdict(list)
    for v in views:
        if v.email:
            by_email[v.email].append(v)
        if v.phone:
            by_phone[v.phone].append(v)
        # Same handle on the same platform should never appear twice, but
        # cross-platform identical handles (e.g. discord username + IG handle)
        # are not merged automatically — too noisy.
        by_platform_pair[f"{v.platform}::{v.handle or ''}"].append(v)

    merges = 0
    for bucket in (*by_email.values(), *by_phone.values()):
        if len(bucket) < 2:
            continue
        anchor = bucket[0].contact_id
        for v in bucket[1:]:
            uf.union(anchor, v.contact_id)
            merges += 1

    # Soft fuzzy-name merge within the same platform when nothing else matched.
    by_platform = defaultdict(list)
    for v in views:
        if v.normalised_name:
            by_platform[v.platform].append(v)
    for platform, bucket in by_platform.items():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1 :]:
                if uf.find(a.contact_id) == uf.find(b.contact_id):
                    continue
                if not a.normalised_name or not b.normalised_name:
                    continue
                score = fuzz.token_sort_ratio(a.normalised_name, b.normalised_name)
                if score >= _FUZZY_NAME_THRESHOLD and len(a.normalised_name) >= 5:
                    uf.union(a.contact_id, b.contact_id)
                    merges += 1

    # Build groups → write Persons + PersonAccounts.
    groups: dict[str, list[_ContactView]] = defaultdict(list)
    for v in views:
        groups[uf.find(v.contact_id)].append(v)

    async with get_session() as session:
        # Wipe old PersonAccounts/Persons and rebuild — small dataset, simple.
        await session.execute(PersonAccount.__table__.delete())
        await session.execute(Person.__table__.delete())
        await session.flush()

        for members in groups.values():
            best_name = next(
                (m.display_name for m in members if m.display_name and "@" not in m.display_name),
                None,
            ) or members[0].display_name or members[0].handle or "Unknown"
            primary_email = next((m.email for m in members if m.email), None)
            primary_phone = next((m.phone for m in members if m.phone), None)
            person = Person(
                canonical_name=best_name,
                normalized_name=_normalise_name(best_name),
                primary_email=primary_email,
                primary_phone=primary_phone,
                extra={
                    "platforms": sorted({m.platform for m in members}),
                    "contact_count": len(members),
                },
            )
            session.add(person)
            await session.flush()
            for m in members:
                session.add(
                    PersonAccount(
                        person_id=person.id,
                        platform=m.platform,
                        contact_id=m.contact_id,
                        platform_user_id=m.platform_user_id,
                        display_name=m.display_name,
                        handle=m.handle,
                        email=m.email,
                        phone=m.phone,
                        confidence=1.0 if (m.email or m.phone) else 0.85,
                        source="auto",
                    )
                )
        await session.commit()

    return {
        "contacts": len(views),
        "persons": len(groups),
        "merges": merges,
    }
