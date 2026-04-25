"""Brain backend dispatcher.

Three backends, picked by precedence at runtime:

    1. codex CLI  (free if you have a ChatGPT subscription)
    2. anthropic  (env: ANTHROPIC_API_KEY)
    3. openai     (env: OPENAI_API_KEY)

The user can force one with `--backend codex|anthropic|openai`. Each backend
takes a system prompt + chat history and returns the assistant's reply text.
We do not implement tool-use here for v0.1 — keeps the dependency surface
small. The CLI REPL does retrieval up-front and stuffs results into the
system prompt, which is good enough for "ask my memory" workflows.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum

from meeple.config import settings

logger = logging.getLogger(__name__)


class Backend(str, Enum):
    CODEX = "codex"
    ANTHROPIC = "anthropic"
    OPENAI = "openai"


@dataclass
class ChatTurn:
    role: str  # "user" or "assistant"
    content: str


def available_backends() -> list[Backend]:
    out: list[Backend] = []
    if shutil.which("codex"):
        out.append(Backend.CODEX)
    if settings.anthropic_api_key:
        out.append(Backend.ANTHROPIC)
    if settings.openai_api_key:
        out.append(Backend.OPENAI)
    return out


def pick_backend(forced: str | None = None) -> Backend:
    if forced:
        b = Backend(forced)
        if b not in available_backends():
            raise RuntimeError(
                f"Backend '{forced}' is not available. "
                f"Available: {[x.value for x in available_backends()]}"
            )
        return b
    avail = available_backends()
    if not avail:
        raise RuntimeError(
            "No brain backend available. Install codex CLI, or set "
            "ANTHROPIC_API_KEY or OPENAI_API_KEY in your .env."
        )
    return avail[0]


# ── individual backends ───────────────────────────────────────────


async def _generate_codex(system: str, history: list[ChatTurn]) -> str:
    """Shell out to `codex exec` for a non-interactive single-turn reply."""
    prompt_lines = [system, ""]
    for turn in history:
        prompt_lines.append(f"### {turn.role.upper()}\n{turn.content}")
    prompt = "\n\n".join(prompt_lines)
    proc = await asyncio.create_subprocess_exec(
        "codex", "exec", "--",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate(prompt.encode("utf-8"))
    if proc.returncode != 0:
        raise RuntimeError(f"codex exec failed: {stderr.decode('utf-8', errors='replace')}")
    return stdout.decode("utf-8", errors="replace").strip()


async def _generate_anthropic(system: str, history: list[ChatTurn]) -> str:
    try:
        import anthropic
    except ImportError as e:
        raise RuntimeError("Run: pip install 'meeple[anthropic]'") from e
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    msgs = [{"role": t.role, "content": t.content} for t in history]
    resp = await client.messages.create(
        model="claude-sonnet-4-5",
        system=system,
        messages=msgs,
        max_tokens=4096,
    )
    parts = []
    for block in resp.content:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
    return "".join(parts).strip()


async def _generate_openai(system: str, history: list[ChatTurn]) -> str:
    try:
        from openai import AsyncOpenAI
    except ImportError as e:
        raise RuntimeError("Run: pip install 'meeple[openai]'") from e
    client = AsyncOpenAI(api_key=settings.openai_api_key)
    msgs = [{"role": "system", "content": system}]
    msgs.extend({"role": t.role, "content": t.content} for t in history)
    resp = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=msgs,
        max_tokens=4096,
    )
    return (resp.choices[0].message.content or "").strip()


async def generate(
    system: str,
    history: list[ChatTurn],
    *,
    backend: Backend | None = None,
) -> tuple[str, Backend]:
    """Return (reply_text, backend_used)."""
    chosen = backend or pick_backend()
    if chosen is Backend.CODEX:
        return await _generate_codex(system, history), chosen
    if chosen is Backend.ANTHROPIC:
        return await _generate_anthropic(system, history), chosen
    if chosen is Backend.OPENAI:
        return await _generate_openai(system, history), chosen
    raise RuntimeError(f"unknown backend: {chosen}")
