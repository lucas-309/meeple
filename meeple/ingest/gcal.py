"""Google Calendar ingester.

Each calendar becomes a Conversation. Each event becomes a Message keyed by
event id. Attendees are recorded as Contacts. Shared events that appear in
multiple calendars are deduplicated by event id.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from meeple.auth.google import calendar_service, get_credentials
from meeple.config import settings
from meeple.ingest.base import (
    BaseIngester,
    ContactData,
    ConversationData,
    MessageData,
)

logger = logging.getLogger(__name__)


class GCalIngester(BaseIngester):
    platform_name = "gcal"

    def __init__(self, account: str, *, lookback_days: int | None = None):
        self.account = account
        self.lookback_days = lookback_days or settings.gcal_lookback_days
        self._service = None
        self._calendars: list[dict] = []
        self._contacts_by_email: dict[str, ContactData] = {}
        self._events_by_calendar: dict[str, list[dict]] = {}
        self._seen_event_ids: set[str] = set()

    async def connect(self) -> None:
        creds = get_credentials(self.account, interactive=False)
        self._service = calendar_service(creds)
        logger.info("GCal connected for %s", self.account)

    async def fetch_contacts(self) -> list[ContactData]:
        # Pull events first; that populates contacts via attendees.
        self._calendars = self._list_calendars()
        for cal in self._calendars:
            self._events_by_calendar[cal["id"]] = self._list_events(cal["id"])
        return list(self._contacts_by_email.values())

    async def fetch_conversations(self) -> list[ConversationData]:
        out = []
        for cal in self._calendars:
            out.append(
                ConversationData(
                    platform_conversation_id=cal["id"],
                    name=cal.get("summary") or cal["id"],
                    is_group=True,
                    extra={"timezone": cal.get("timeZone"), "account": self.account},
                )
            )
        return out

    async def fetch_messages(
        self, conversation_id: str, since: datetime | None = None
    ) -> AsyncIterator[MessageData]:
        events = self._events_by_calendar.get(conversation_id, [])
        for ev in events:
            md = self._normalise_event(ev, conversation_id)
            if md is None:
                continue
            if md.platform_message_id in self._seen_event_ids:
                continue
            self._seen_event_ids.add(md.platform_message_id)
            if since and md.timestamp <= since:
                continue
            yield md

    async def resolve_contact(self, platform_user_id: str) -> ContactData | None:
        return self._contacts_by_email.get(platform_user_id)

    async def close(self) -> None:
        self._service = None

    # ── helpers ────────────────────────────────────────────────────

    def _list_calendars(self) -> list[dict]:
        assert self._service is not None
        out = []
        page_token = None
        while True:
            resp = self._service.calendarList().list(pageToken=page_token).execute()
            out.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return out

    def _list_events(self, calendar_id: str) -> list[dict]:
        assert self._service is not None
        time_min = (datetime.now(timezone.utc) - timedelta(days=self.lookback_days)).isoformat()
        out = []
        page_token = None
        while True:
            try:
                resp = self._service.events().list(
                    calendarId=calendar_id,
                    timeMin=time_min,
                    singleEvents=True,
                    orderBy="startTime",
                    maxResults=2500,
                    pageToken=page_token,
                ).execute()
            except Exception as exc:
                logger.warning("events.list failed for %s: %s", calendar_id, exc)
                return out
            out.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return out

    def _normalise_event(self, ev: dict, calendar_id: str) -> MessageData | None:
        if ev.get("status") == "cancelled":
            return None
        event_id = ev.get("id")
        if not event_id:
            return None
        start = ev.get("start", {})
        ts_str = start.get("dateTime") or start.get("date")
        if not ts_str:
            return None
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except ValueError:
            return None
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        else:
            ts = ts.astimezone(timezone.utc)
        attendees = ev.get("attendees", []) or []
        for a in attendees:
            email = (a.get("email") or "").lower()
            if not email:
                continue
            if email not in self._contacts_by_email:
                self._contacts_by_email[email] = ContactData(
                    platform_user_id=email,
                    display_name=a.get("displayName") or email,
                    handle=email,
                )
        organizer = (ev.get("organizer") or {}).get("email", "").lower()
        if organizer and organizer not in self._contacts_by_email:
            self._contacts_by_email[organizer] = ContactData(
                platform_user_id=organizer,
                display_name=(ev.get("organizer") or {}).get("displayName") or organizer,
                handle=organizer,
            )
        title = ev.get("summary") or "(untitled event)"
        desc = (ev.get("description") or "").strip()
        location = (ev.get("location") or "").strip()
        body_parts = [title]
        if location:
            body_parts.append(f"Location: {location}")
        if desc:
            body_parts.append(desc)
        return MessageData(
            platform_message_id=event_id,
            content="\n".join(body_parts),
            content_type="event",
            timestamp=ts,
            sender_platform_user_id=organizer or None,
            platform_conversation_id=calendar_id,
            is_from_me=organizer == self.account.lower(),
            extra={
                "title": title,
                "location": location,
                "attendees": [a.get("email") for a in attendees if a.get("email")],
                "calendar": calendar_id,
                "account": self.account,
            },
        )
