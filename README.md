# meeple

> Your digital life, in a markdown wiki you can talk to.

**meeple** ingests messages, emails, and calendar events from your own accounts into a local SQLite database, builds a [Karpathy-style](https://karpathy.bearblog.dev/the-anti-second-brain/) markdown vault (one note per person, plus index files), and lets you query it with an LLM.

It runs entirely on your machine. No data leaves your laptop unless you call a hosted LLM, and even then meeple only sends the slice of context needed to answer your current question.

```
ingest → SQLite → resolve identities → markdown wiki → talk to it
```

## Why

I had a working version of this glued together for myself, but it was hardcoded to my data and dependencies. **meeple** is the same idea, packaged so anyone can run it in five minutes against their own accounts.

The key insight from Karpathy's "anti-second-brain" essay: humans don't curate knowledge bases — LLMs do. You collect raw signal (messages, events), and an LLM turns that signal into a structured wiki you can navigate, query, and incrementally refine. meeple is one implementation of that loop.

## What's in v0.1

- **iMessage** ingester (macOS, local — no API keys)
- **Gmail** ingester (Google OAuth, you bring your own GCP project)
- **Google Calendar** ingester
- **JSONL** ingester (universal escape hatch for anything else)
- **Identity resolution** — auto-merge contacts across platforms by email/phone/fuzzy-name
- **Obsidian-compatible vault** — `people/`, `edges/`, `groups/`, `reference/` markdown
- **CLI chat REPL** with three brain backends: `codex` CLI / Anthropic / OpenAI
- **Full-text search** + vault linter

Roadmap (not in v0.1): Discord, Slack, semantic vector search, Photos, Discord-bot mode.

## Setup (5 minutes)

```bash
git clone https://github.com/lucas-309/meeple.git
cd meeple
python3 -m venv .venv && source .venv/bin/activate

# Minimal install (iMessage + JSONL + chat):
pip install -e .

# Or with everything:
pip install -e ".[all]"

cp .env.example .env
# edit .env — see "Brain backends" and "Ingesters" below
```

Verify:

```bash
meeple status
```

You should see your storage paths and which brain backends are available.

## Brain backends

meeple needs an LLM to power `meeple chat`. Pick one or more — meeple uses the first available in this order:

| Backend | How to enable | Cost |
|---|---|---|
| `codex` CLI | `brew install openai-codex` (or [from source](https://github.com/openai/codex)) and sign in | Free with ChatGPT Plus/Pro |
| `anthropic` | `ANTHROPIC_API_KEY=sk-ant-...` in `.env` + `pip install 'meeple[anthropic]'` | Metered |
| `openai` | `OPENAI_API_KEY=sk-...` in `.env` + `pip install 'meeple[openai]'` | Metered |

Force a specific backend with `meeple chat --backend openai`.

## Ingesters

### iMessage (macOS only)

```bash
# Grant your terminal "Full Disk Access" first:
#   System Settings → Privacy & Security → Full Disk Access → add Terminal/iTerm/etc.
meeple ingest imessage
```

This reads `~/Library/Messages/chat.db` directly. Nothing leaves your machine. Names are pulled from Contacts.app.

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

Then ingest:

```bash
GMAIL_ACCOUNTS=you@gmail.com,work@example.com meeple ingest gmail
GCAL_ACCOUNTS=you@gmail.com  meeple ingest gcal
```

(or set the same vars in `.env` and just run the ingest commands).

### JSONL (anything else)

Got data from Slack export, WhatsApp, Discord backup, etc.? Convert it to JSONL with this schema:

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

## The Karpathy loop

Once you've ingested some data:

```bash
meeple resolve-identities    # merge cross-platform contacts into Persons
meeple export                # render the Obsidian vault
meeple lint-vault            # verify no dead wikilinks / orphans
meeple chat                  # ask your memory anything
```

The vault lives at `$MEEPLE_HOME/vault/` (default `~/.meeple/vault/`). Open it in [Obsidian](https://obsidian.md/) — graph view, Dataview queries, all the usual stuff works out of the box.

`meeple chat` examples:

```
you › who did I talk to most this week
you › what did Alice say about the trip
you › when's my next meeting with Bob
you › summarize my conversations with the trip-planning group
```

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

The brain CLI does retrieval up-front (top-k full-text hits + recent activity + your scratchpads) and stuffs that into a system prompt before generating. v0.1 is single-turn-with-history; tool-use is on the roadmap.

## Privacy

- **Local-first.** SQLite on disk; vault on disk. No cloud calls during ingest.
- **Brain calls are scoped.** When you `chat`, only the relevant context block (≤ 6 KB by default) plus your message goes to the brain backend you chose.
- **Tokens.** Google OAuth tokens live at `$MEEPLE_HOME/google/` mode `0600`.
- **Don't commit your data.** `.gitignore` excludes `.meeple/`, `vault/`, `*.db`, `.env` by default.

If you fork meeple, **never** commit your `~/.meeple/` directory or your `.env` to a public repo.

## Development

```bash
pip install -e ".[dev,all]"
pytest                       # 9 tests in v0.1
meeple --verbose status      # debug logging
```

## License

MIT.

## Credits

- Inspired by Andrej Karpathy's ["The Anti-Second-Brain"](https://karpathy.bearblog.dev/the-anti-second-brain/).
- The iMessage `attributedBody` decoder learned from a lot of hex-dumping.
- Identity resolution uses [rapidfuzz](https://github.com/rapidfuzz/RapidFuzz) for fuzzy name matches.
