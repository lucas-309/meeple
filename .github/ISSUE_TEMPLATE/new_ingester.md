---
name: New ingester proposal
about: Propose support for a new data source (Discord, Slack, WhatsApp, etc.)
title: '[ingester] '
labels: enhancement, ingester
---

**Platform**

What's the data source? Discord, Slack, WhatsApp, Notion, Linear, etc.

**How does the data get out?**

Does the platform offer:

- [ ] A user-facing data export (e.g., Discord's "Request your data")
- [ ] An official API (with what auth model?)
- [ ] Local files we can read directly (like iMessage's `chat.db`)
- [ ] Other (describe)

**What's the smallest useful slice?**

What records would the v0 ingester cover? Direct messages? Group chats? All of it?

**What's the schema?**

Rough mapping to meeple's `Contact` / `Conversation` / `Message` model. Anything that doesn't map cleanly is worth flagging — we'd rather know up front than refactor later.

**Are you up for implementing it?**

If yes, awesome. See `meeple/ingest/imessage.py` for a template and `CONTRIBUTING.md` for the workflow. If not, that's fine — this issue still helps prioritise.
