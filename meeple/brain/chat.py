"""Interactive chat REPL — `meeple chat`.

Builds a system prompt with the current vault context and pipes turns to
the brain backend. Slash commands inside the REPL:

    /backend [codex|anthropic|openai]   switch backend
    /context                            print current context block
    /reset                              clear chat history
    /exit                               quit
"""

from __future__ import annotations

import asyncio

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

from meeple.brain.context import build_context, ensure_scratchpads
from meeple.brain.runtime import Backend, ChatTurn, available_backends, generate, pick_backend
from meeple.search.search import search_messages

_SYSTEM_HEAD = """You are meeple — the user's personal memory assistant.

You have access to a Karpathy-style markdown wiki of the user's relationships,
conversations, and recent activity, materialised from their iMessage/Gmail/
Calendar/etc. Use it to answer questions about their digital life: who they
talked to, what was discussed, when an event was, who someone is.

Style: concise, factual, no preamble. Cite sources as `[[wikilink]]` when
referring to a person or group. If you don't have enough information in the
provided context, say so plainly rather than guessing.
"""


async def _build_system(query: str) -> str:
    ensure_scratchpads()
    ctx = await build_context()
    hits = await search_messages(query, limit=8) if query else []
    parts = [_SYSTEM_HEAD]
    if ctx:
        parts.append("# Vault context\n\n" + ctx)
    if hits:
        parts.append("# Search hits for current query\n\n" + _format_hits(hits))
    return "\n\n".join(parts)


def _format_hits(hits) -> str:
    rows = []
    for h in hits[:8]:
        ts = h.timestamp.date().isoformat() if h.timestamp else ""
        snippet = (h.content or "").replace("\n", " ")[:240]
        who = h.sender_name or "?"
        rows.append(f"- *{ts}* {who} ({h.platform}): {snippet}")
    return "\n".join(rows)


async def run_repl(*, backend_name: str | None = None) -> None:
    console = Console()
    backend = pick_backend(backend_name)
    history: list[ChatTurn] = []

    avail = ", ".join(b.value for b in available_backends())
    console.print(
        Panel.fit(
            f"meeple chat — backend: [bold cyan]{backend.value}[/bold cyan]   "
            f"available: {avail}\n"
            "type /exit to quit, /backend <name> to switch, /reset to clear",
            title="meeple",
            border_style="cyan",
        )
    )
    while True:
        try:
            user = console.input("[bold green]you[/] › ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            return
        if not user:
            continue
        if user in ("/exit", "/quit", "/q"):
            return
        if user == "/reset":
            history = []
            console.print("[dim]history cleared[/dim]")
            continue
        if user.startswith("/backend"):
            parts = user.split(maxsplit=1)
            try:
                backend = pick_backend(parts[1] if len(parts) > 1 else None)
                console.print(f"[dim]backend → {backend.value}[/dim]")
            except RuntimeError as exc:
                console.print(f"[red]{exc}[/red]")
            continue
        if user == "/context":
            ctx = await build_context()
            console.print(Panel(ctx or "(empty)", title="context", border_style="dim"))
            continue

        history.append(ChatTurn(role="user", content=user))
        system = await _build_system(user)
        try:
            with console.status("[dim]thinking…[/dim]", spinner="dots"):
                reply, used = await generate(system, history, backend=backend)
        except Exception as exc:
            console.print(f"[red]error from {backend.value}: {exc}[/red]")
            history.pop()
            continue
        history.append(ChatTurn(role="assistant", content=reply))
        console.print(Panel(Markdown(reply), title=f"meeple [{used.value}]", border_style="cyan"))


def main(backend_name: str | None = None) -> None:
    asyncio.run(run_repl(backend_name=backend_name))
