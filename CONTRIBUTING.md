# Contributing to meeple

Thanks for thinking about contributing. meeple is small (~3k lines, single maintainer) so contributions of any size are welcome.

## Before you start

Open an [issue](https://github.com/lucas-309/meeple/issues) before working on anything non-trivial. A 30-second "I'm thinking about X — does that sound right?" saves both of us time vs. a 500-line PR that's going in a direction we don't want to go. Bug fixes don't need an issue first.

## Setup

```bash
git clone https://github.com/lucas-309/meeple.git
cd meeple
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,all]"

# verify
pytest
meeple status
```

## What kind of contributions are welcome

**Yes please:**

- New ingesters (Discord export, Slack export, WhatsApp, etc.) — see "Adding an ingester" below.
- Identity-resolution improvements (better fuzzy matching, more heuristics).
- Bug fixes with a regression test.
- Documentation improvements — typos, clearer setup instructions, anything you found confusing.
- Test coverage for existing modules.
- Minor CLI ergonomics (better error messages, useful flags).

**Probably not — open an issue first:**

- Major architectural changes (new storage backend, swapping out SQLite, etc.).
- New brain backends. Three is already a lot of code paths to keep working.
- Anything that requires running a long-lived daemon or background process.
- Features that pull data out of meeple toward another platform (newsletter integrations, "share my vault online", etc.). meeple is a local-first archive, not a sync hub.

## Adding an ingester

Use `meeple/ingest/imessage.py` as the template. The minimum viable ingester:

```python
class MyPlatformIngester(BaseIngester):
    platform_name = "my_platform"

    async def connect(self) -> None: ...
    async def fetch_contacts(self) -> list[ContactData]: ...
    async def fetch_conversations(self) -> list[ConversationData]: ...
    async def fetch_messages(
        self, conversation_id: str, since: datetime | None = None,
    ) -> AsyncIterator[MessageData]: ...
    async def close(self) -> None: ...
```

Then:

1. Register it in `meeple/cli.py` under the `ingest` group.
2. Add config to `meeple/config.py` if you need new env vars.
3. Add tests under `tests/` — at minimum, a fixture-based test that asserts the ingester yields the right `ContactData` / `ConversationData` / `MessageData` shape from a sample input.

The orchestrator handles all DB writes, dedup, and resumption — your ingester just yields data.

## Code style

- We use `ruff` (config in `pyproject.toml`). `ruff check meeple tests` should pass.
- 100-char line limit, but `E501` is non-fatal — readable beats short.
- Type-hint new code. We don't enforce strict mypy, but new code should be hint-able.
- Don't add comments that just say what the code says. Add comments where the **why** isn't obvious from the code (a workaround, a constraint, an invariant).

## Tests

```bash
pytest                # full suite
pytest tests/test_identity.py -v   # one file
pytest -k "imessage"  # by name
```

New features should land with at least one test. New ingesters should land with both a unit test of the parser/normaliser and an end-to-end test through the orchestrator. Bug fixes should land with a regression test that fails before the fix.

## Privacy / personal data

This is the most important rule:

**Never commit personal data.**

That includes: real emails, real phone numbers, real names of people you know, your own message contents, your `~/.meeple/` directory, your `.env`, OAuth tokens, API keys.

The repo's `.gitignore` covers the obvious cases. If you're adding tests with sample data, use synthetic fixtures (`alice@example.com`, `Bob Lee`, etc.).

If you accidentally commit real data: rewrite history, force-push, then **rotate any credentials that were exposed**. Open a thread on the PR if you need help.

## Pull request checklist

- [ ] Tests pass: `pytest`
- [ ] Lint passes: `ruff check meeple tests`
- [ ] No personal data in tests, examples, or commit messages
- [ ] If you added an env var, documented it in `.env.example`
- [ ] If you added a CLI command, documented it in `README.md`
- [ ] PR description explains the **why**, not just the **what**

## License

By contributing, you agree your contributions are licensed under the same [MIT license](LICENSE) as the project.
