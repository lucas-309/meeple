# meeple

> Your digital life, in a markdown wiki you can talk to.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange.svg)](#roadmap)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

**meeple** ingests messages, emails, and calendar events from your own accounts into a local SQLite database, builds a [Karpathy-style](https://karpathy.bearblog.dev/the-anti-second-brain/) markdown vault (one note per person, plus index files), and lets you query it with an LLM.

It runs entirely on your machine. No data leaves your laptop unless you call a hosted LLM, and even then meeple only sends the slice of context needed to answer your current question.

```
ingest → SQLite → resolve identities → markdown wiki → talk to it
```

```
$ meeple chat
you › who did I talk to most this week
meeple › Top 3 by message volume in the last 7 days:
         1. Alice Smith — 142 messages (iMessage, group chats)
         2. Bob Lee     — 38 messages  (Gmail thread re: trip planning)
         3. Carol Wu    — 27 messages  (iMessage)

         Active threads: "Trip planning" (Bob, Carol), "Project Atlas" (Alice).

you › what did Bob say about the trip
meeple › Bob's last 3 messages on "Trip planning" (May 12–14):
         - "Let's lock in the Wednesday flight before prices jump"
         - "I emailed the hotel; they confirmed the late check-in"
         - "Can we move dinner to 8pm? I have a call at 6:30"
```

---

## Table of contents

- [What's in it](#whats-in-it)
- [Why](#why)
- [Quick start](#quick-start) — zero to first chat in 5 minutes
- [Setup in detail](#setup-in-detail)
- [Brain backends](#brain-backends)
- [Ingesters](#ingesters)
- [Daily use](#daily-use)
- [How it works](#how-it-works)
- [Privacy](#privacy)
- [FAQ](#faq)
- [Roadmap](#roadmap)
- [Comparisons](#comparisons)
- [Contributing](#contributing)
- [Development](#development)

---

## What's in it

**Ingest from your own accounts** — no SaaS in the middle:

- 📱 **iMessage** — reads `chat.db` directly on macOS, no API keys
- 📧 **Gmail** — multi-account, OAuth, server-side label / sender filters
- 📅 **Google Calendar** — multi-account, configurable lookback window
- 📂 **JSONL** — universal escape hatch for Slack exports, WhatsApp dumps, Discord backups, anything you can convert to JSONL ([format spec](docs/jsonl.md))

**Process locally:**

- 🧬 **Cross-platform identity resolution** — auto-merges contacts that share an email, phone number, or fuzzy-matched name into unified `Person` rows
- 📝 **Obsidian-compatible vault** — auto-rebuilt on every export. `people/`, `edges/`, `groups/`, `reference/` folders with YAML frontmatter, wikilinks, and a clean graph view
- 🔍 **Full-text search** across every ingested message — try `meeple search "lunch tomorrow"`
- 🧹 **Vault linter** — finds dead wikilinks, orphan edge files, empty notes

**Talk to your memory:**

- 💬 **Chat REPL** with three pluggable brain backends
- 🆓 **Free with ChatGPT Plus/Pro** via the [Codex CLI](https://github.com/openai/codex) — no API spend
- 🔌 Or bring your own `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`

**Boring-but-important:**

- ✅ **Idempotent re-ingest** — every run resumes from a per-conversation watermark, dedups by `(platform, message_id)`, and won't double-insert
- ✅ **Single-file SQLite** — inspect with `sqlite3` or any GUI; export anywhere
- ✅ **One config file** (`.env`) — no global state, no daemon, no surprise

## Why

I had a working version of this glued together for myself, but it was hardcoded to my data and dependencies. **meeple** is the same idea, packaged so anyone can run it in five minutes against their own accounts.

The key insight from Karpathy's "anti-second-brain" essay: humans don't curate knowledge bases — LLMs do. You collect raw signal (messages, events), and an LLM turns that signal into a structured wiki you can navigate, query, and incrementally refine. meeple is one implementation of that loop.

## Quick start

The fastest path to a working install assumes you have **macOS** (for iMessage) and a **ChatGPT Plus/Pro subscription** (for the free Codex CLI brain). If neither applies, see [Setup in detail](#setup-in-detail) for alternatives.

```bash
# 1. Install meeple
git clone https://github.com/lucas-309/meeple.git
cd meeple
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

# 2. Install a brain (free with ChatGPT subscription)
brew install openai-codex   # then `codex` once to sign in
# … or skip and use ANTHROPIC_API_KEY / OPENAI_API_KEY in step 3

# 3. Configure
cp .env.example .env        # the defaults work for iMessage-only

# 4. Grant Full Disk Access to your terminal
#    System Settings → Privacy & Security → Full Disk Access → add Terminal/iTerm

# 5. Pull your messages → vault → chat
meeple ingest imessage
meeple resolve-identities
meeple export
meeple chat
```

That's it. You should now have a chat REPL that knows your iMessage history.

To add Gmail / Calendar, see [Ingesters](#ingesters) below.

## Setup in detail

```bash
git clone https://github.com/lucas-309/meeple.git
cd meeple
python3 -m venv .venv && source .venv/bin/activate

# Minimal install (iMessage + JSONL + chat — no extra deps):
pip install -e .

# Or with Gmail/GCal + both API brains pulled in:
pip install -e ".[all]"

cp .env.example .env
# edit .env if you need Gmail/GCal or want a hosted LLM backend
```

Verify:

```bash
meeple status
```

You should see your storage paths and which brain backends are available:

```
meeple v0.1.0
home:  /Users/you/.meeple
db:    /Users/you/.meeple/meeple.db
vault: /Users/you/.meeple/vault
brains: codex, anthropic
```

## Brain backends

meeple needs an LLM to power `meeple chat`. Pick one or more — meeple uses the first available in this order:

| Backend     | How to enable                                                                                                                  | Cost                              |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------ | --------------------------------- |
| `codex` CLI | `brew install openai-codex` (or [from source](https://github.com/openai/codex)), then run `codex` once to sign in              | Free with ChatGPT Plus/Pro        |
| `anthropic` | `ANTHROPIC_API_KEY=sk-ant-...` in `.env` + `pip install 'meeple[anthropic]'`                                                   | Metered (Claude Sonnet by default) |
| `openai`    | `OPENAI_API_KEY=sk-...` in `.env` + `pip install 'meeple[openai]'`                                                             | Metered (GPT-4o by default)       |

Force a specific backend with `meeple chat --backend openai`. See current selection with `meeple status`.

## Ingesters

### iMessage (macOS only)

```bash
# Grant your terminal "Full Disk Access" first:
#   System Settings → Privacy & Security → Full Disk Access → add Terminal/iTerm/etc.
meeple ingest imessage
```

This reads `~/Library/Messages/chat.db` directly. Nothing leaves your machine. Names are pulled from Contacts.app where possible. Re-runs only ingest new rows since the last watermark.

### Gmail + Google Calendar

You need your own Google Cloud OAuth client (so meeple isn't bottlenecked through someone else's keys):

1. Go to [console.cloud.google.com](https://console.cloud.google.com), create a project.
2. Enable **Gmail API** and **Google Calendar API**.
3. **Credentials → Create Credentials → OAuth client ID → Desktop app**.
4. Copy the client ID and secret into `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.
5. Add yourself as a test user (OAuth consent screen → Test users).
6. Authenticate each account once:

```bash
meeple google-auth you@gmail.com
meeple google-auth work@example.com
```

Configure which accounts to ingest in `.env`:

```dotenv
GMAIL_ACCOUNTS=you@gmail.com,work@example.com
GCAL_ACCOUNTS=you@gmail.com
GCAL_LOOKBACK_DAYS=180
```

Then ingest:

```bash
meeple ingest gmail              # ingests every account in GMAIL_ACCOUNTS
meeple ingest gmail -a you@gmail.com  # or single-account
meeple ingest gcal
meeple ingest gcal --lookback-days 365
```

Gmail ingest skips noisy categories (`CATEGORY_PROMOTIONS`, `CATEGORY_SOCIAL`) and senders matching common notification patterns. Tune in `.env` if you want to keep them.

### JSONL — anything else

Got data from a Slack export, WhatsApp, Discord backup, etc.? Convert it to JSONL with the schema in [docs/jsonl.md](docs/jsonl.md):

```jsonl
{"type": "contact",      "platform_user_id": "alice", "display_name": "Alice", "handle": "alice@example.com"}
{"type": "conversation", "platform_conversation_id": "thread-1", "name": "Trip planning", "is_group": true}
{"type": "message",      "platform_message_id": "m1", "content": "hi all",
                         "timestamp": "2026-01-01T12:00:00Z",
                         "sender_platform_user_id": "alice", "platform_conversation_id": "thread-1",
                         "is_from_me": false}
```

Then:

```bash
meeple ingest jsonl ./my-data.jsonl --label whatsapp
```

`--label` shows up as the platform name in the vault and search results. Re-runs are idempotent — meeple dedups by `(label, platform_message_id)`.

## Daily use

A typical post-ingest loop:

```bash
meeple ingest imessage          # pull what's new
meeple resolve-identities       # merge cross-platform contacts into Persons
meeple export                   # rebuild the Obsidian vault
meeple lint-vault               # verify no dead wikilinks / orphans
meeple chat                     # ask your memory anything
```

The vault lives at `$MEEPLE_HOME/vault/` (default `~/.meeple/vault/`). Open it in [Obsidian](https://obsidian.md/) — graph view, Dataview queries, all the usual stuff works out of the box.

### `meeple search`

Full-text search across every ingested message. No LLM needed.

```bash
$ meeple search "trip planning" -n 5
when         who          platform   content
2024-05-12   Alice        imessage   Anyone want to do a long weekend in May for trip planning?
2024-05-13   Bob          gmail      RE: Trip planning — flights are confirmed for the 24th
2024-05-13   Carol        imessage   ok I'm in. trip planning doc is here: https://...
...
```

### `meeple chat` examples

```
you › who did I talk to most this week
you › what did Alice say about the trip
you › when's my next meeting with Bob
you › summarize my conversations with the trip-planning group
you › find that link Carol sent about the airbnb
```

The chat REPL keeps short turn-history within a session. v0.1 is single-turn-with-history; tool-use is on the [roadmap](#roadmap).

## How it works

```
┌─────────────────┐  ┌──────────────┐  ┌────────────────────┐  ┌───────────┐
│  ingesters      │→ │  SQLite      │→ │  identity resolver │→ │  vault    │
│  (imessage,     │  │  (messages,  │  │  (cross-platform   │  │  (people/ │
│  gmail, gcal,   │  │  contacts,   │  │   merging)         │  │  edges/   │
│  jsonl)         │  │  convs)      │  │                    │  │  groups/  │
└─────────────────┘  └──────────────┘  └────────────────────┘  └───────────┘
                                                                     │
                                                                     ▼
                                                      ┌──────────────────────────┐
                                                      │  brain (codex/claude/    │
                                                      │  gpt) reads vault context│
                                                      │  + DB hits, answers      │
                                                      └──────────────────────────┘
```

Each ingester normalises platform-specific data into `Contact / Conversation / Message` rows. The orchestrator dedups by `(platform, platform_message_id)` so re-imports are idempotent. Identity resolution unions contacts that share an email or phone — re-runnable safely. The exporter rebuilds the markdown vault each run, deleting stale files.

The brain CLI does retrieval up-front (top-k full-text hits + recent activity + your scratchpads) and stuffs that into a system prompt before generating.

## Privacy

- **Local-first.** SQLite on disk; vault on disk. No cloud calls during ingest.
- **Brain calls are scoped.** When you `chat`, only the relevant context block (≤ 6 KB by default) plus your message goes to the brain backend you chose.
- **Tokens.** Google OAuth tokens live at `$MEEPLE_HOME/google/` mode `0600`.
- **Don't commit your data.** `.gitignore` excludes `.meeple/`, `vault/`, `*.db`, `.env` by default.
- **Easy uninstall.** Everything meeple writes lives under `$MEEPLE_HOME` (default `~/.meeple`). Delete the directory and it's gone.

If you fork meeple, **never** commit your `~/.meeple/` directory or your `.env` to a public repo.

## FAQ

**Is this safe to run on my phone's iMessage history?**
Yes — meeple opens `~/Library/Messages/chat.db` in read-only mode and never writes back. To be extra cautious, copy the file somewhere else and point `IMESSAGE_DB_PATH` at the copy.

**Does it work on Linux / Windows?**
Gmail, Google Calendar, and JSONL ingesters work anywhere Python runs. The iMessage ingester is macOS-only because Apple's `chat.db` only exists on macOS. Vault export and chat work on any OS.

**Will it delete or modify my messages?**
No. Every ingester opens its source read-only. meeple only writes to its own `$MEEPLE_HOME` directory.

**How big does the SQLite DB get?**
For most personal accounts, well under 1 GB even with ~10 years of history. iMessage and Gmail both compress well. Photos and attachments are not stored — only message text + metadata.

**Can I delete one platform's data without losing the rest?**
Not in v0.1 directly. The escape hatch: `sqlite3 ~/.meeple/meeple.db 'DELETE FROM messages WHERE platform_id = (SELECT id FROM platforms WHERE name = "gmail")'`, then re-run `meeple resolve-identities && meeple export`. A `meeple drop <platform>` command is on the roadmap.

**What if I only want to use the chat without ingesting anything?**
You can — but it won't have anything to talk about. The chat reads from the vault and the SQLite DB. With nothing ingested, it'll only have your scratchpad notes (if you've written any).

**Can I run multiple meeple instances?**
Yes — set `MEEPLE_HOME` to different paths. Useful for separating personal/work, or for testing.

**My Gmail OAuth flow says "this app isn't verified".**
Expected — your OAuth client is in test mode. Click "Advanced → Continue" on the warning. Adding yourself to the OAuth consent screen's "Test users" list (step 5 in [Gmail setup](#gmail--google-calendar)) is what allows this.

## Roadmap

v0.1 is a working slice. Next:

**v0.2 — more ingesters**

- [ ] Discord (data-package import + optional self-bot live ingest)
- [ ] Slack (workspace export + optional bot token)
- [ ] Apple Notes / native Journal
- [ ] WhatsApp export (built-in conversion to JSONL)

**v0.3 — better brain**

- [ ] Tool-use chat (the brain calls `search`, reads specific person dossiers, etc., instead of pre-stuffed context)
- [ ] Semantic vector search alongside FTS
- [ ] Multi-turn conversation memory across sessions

**v0.4 — quality of life**

- [ ] `meeple drop <platform>` and `meeple drop-account <email>`
- [ ] Web UI alongside the CLI
- [ ] Watch mode: auto-ingest as new messages arrive
- [ ] Discord-bot mode (so meeple can answer @mentions in your own server)

Want to help? Check the [issues](https://github.com/lucas-309/meeple/issues) tab — anything tagged `good-first-issue` is a self-contained starting point.

## Comparisons

| Tool                     | Local? | Multi-platform ingest | LLM-aware vault | Talk-to-it |
| ------------------------ | ------ | --------------------- | --------------- | ---------- |
| **meeple**               | ✅     | ✅ iMessage, Gmail, GCal, JSONL | ✅ Obsidian-native | ✅ |
| ChatGPT memory           | ❌     | ❌                    | ❌              | ✅         |
| NotebookLM               | ❌     | ❌ (file uploads only)| ❌              | ✅         |
| Reflect / Mem.ai         | ❌     | ⚠️ via integrations   | ❌              | ⚠️         |
| Obsidian + plugins       | ✅     | ⚠️ varies             | ⚠️ hand-curated | ⚠️         |

The big differences:
- **meeple is local-first**, which means your message history isn't subject to a vendor's retention policy or training-data terms.
- **meeple writes a real markdown wiki** you can edit, version-control, or open in any markdown tool — not a proprietary store.
- **meeple talks to your existing accounts** (iMessage, Gmail) directly, no integration platform in the middle.

If you mostly want a chat that remembers your preferences across sessions, ChatGPT memory is fine. If you want a queryable archive of your actual communications, that's where meeple is aiming.

## Contributing

Issues, PRs, and discussions all welcome. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the practical details.

Some good first contributions:

- A new ingester (use `meeple/ingest/imessage.py` as the template — implement `connect`, `fetch_contacts`, `fetch_conversations`, `fetch_messages`, `close`)
- Improving identity resolution heuristics
- Tests for the JSONL adapter against real-world export formats (Slack, Discord, WhatsApp)
- Documentation fixes — anything that confused you here is fair game

If you're filing a bug, please include `meeple --version` (or your commit SHA) and the relevant `meeple --verbose <command>` output.

## Development

```bash
pip install -e ".[dev,all]"
pytest                       # 9 tests in v0.1
meeple --verbose status      # debug logging
ruff check meeple tests      # lint
```

The codebase is intentionally small (~3k lines) and broken into roughly: `meeple/ingest/`, `meeple/identity/`, `meeple/export/`, `meeple/search/`, `meeple/brain/`, `meeple/cli.py`. Read order: `cli.py → ingest/orchestrator.py → identity/resolver.py → export/obsidian.py → brain/chat.py`.

## License

[MIT](LICENSE).

## Credits

- Inspired by Andrej Karpathy's ["The Anti-Second-Brain"](https://karpathy.bearblog.dev/the-anti-second-brain/).
- The iMessage `attributedBody` decoder learned from a lot of hex-dumping.
- Identity resolution uses [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz) for fuzzy name matches.
- Codex CLI integration via the [openai/codex](https://github.com/openai/codex) project.
