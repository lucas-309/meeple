"""Top-level CLI — `meeple`."""

from __future__ import annotations

import asyncio
import json
import logging
import sys

import click
from rich.console import Console
from rich.table import Table

from meeple import __version__
from meeple.config import settings

console = Console()


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


@click.group()
@click.version_option(__version__)
@click.option("-v", "--verbose", is_flag=True, help="Verbose logging.")
def cli(verbose: bool) -> None:
    """meeple — your digital life, in a markdown wiki you can talk to."""
    _setup_logging(verbose)


# ── ingest ──────────────────────────────────────────────────────


@cli.group()
def ingest() -> None:
    """Pull data from a platform into the local DB."""


@ingest.command("imessage")
def ingest_imessage() -> None:
    """Ingest macOS iMessage history (chat.db)."""
    from meeple.ingest.imessage import IMessageIngester
    from meeple.ingest.orchestrator import Orchestrator

    async def go() -> None:
        stats = await Orchestrator(IMessageIngester()).run()
        _print_stats(stats)

    asyncio.run(go())


@ingest.command("gmail")
@click.option("--account", "-a", help="Single account; if omitted, ingests all in GMAIL_ACCOUNTS.")
@click.option("--max-threads", default=1000, show_default=True)
def ingest_gmail(account: str | None, max_threads: int) -> None:
    """Ingest Gmail threads via the Google API."""
    from meeple.ingest.gmail import GmailIngester
    from meeple.ingest.orchestrator import Orchestrator

    accounts = [account] if account else settings.gmail_account_list
    if not accounts:
        raise click.UsageError("No accounts configured. Set GMAIL_ACCOUNTS or pass --account.")

    async def go() -> None:
        for acct in accounts:
            console.print(f"[cyan]→ Gmail: {acct}[/cyan]")
            stats = await Orchestrator(GmailIngester(acct, max_threads=max_threads)).run()
            _print_stats(stats)

    asyncio.run(go())


@ingest.command("gcal")
@click.option("--account", "-a", help="Single account; if omitted, ingests all in GCAL_ACCOUNTS.")
@click.option("--lookback-days", default=None, type=int)
def ingest_gcal(account: str | None, lookback_days: int | None) -> None:
    """Ingest Google Calendar events."""
    from meeple.ingest.gcal import GCalIngester
    from meeple.ingest.orchestrator import Orchestrator

    accounts = [account] if account else settings.gcal_account_list
    if not accounts:
        raise click.UsageError("No accounts configured. Set GCAL_ACCOUNTS or pass --account.")

    async def go() -> None:
        for acct in accounts:
            console.print(f"[cyan]→ GCal: {acct}[/cyan]")
            stats = await Orchestrator(
                GCalIngester(acct, lookback_days=lookback_days)
            ).run()
            _print_stats(stats)

    asyncio.run(go())


@ingest.command("jsonl")
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--label", default="jsonl", help="Platform label for these rows.")
def ingest_jsonl(path: str, label: str) -> None:
    """Ingest a JSONL file (custom adapter format — see docs/jsonl.md)."""
    from meeple.ingest.jsonl import JsonlIngester
    from meeple.ingest.orchestrator import Orchestrator

    async def go() -> None:
        stats = await Orchestrator(JsonlIngester(path, platform_label=label)).run()
        _print_stats(stats)

    asyncio.run(go())


# ── identity / export / search / lint ───────────────────────────


@cli.command("resolve-identities")
def resolve_identities_cmd() -> None:
    """Build the cross-platform Person graph from current Contacts."""
    from meeple.identity import resolve_identities

    stats = asyncio.run(resolve_identities())
    _print_stats(stats)


@cli.command("export")
def export_cmd() -> None:
    """Render the Obsidian vault from the DB."""
    from meeple.export import export_vault

    stats = asyncio.run(export_vault())
    _print_stats(stats)
    console.print(f"[dim]vault → {settings.vault_path}[/dim]")


@cli.command("search")
@click.argument("query", nargs=-1)
@click.option("--limit", "-n", default=20, show_default=True)
def search_cmd(query: tuple[str, ...], limit: int) -> None:
    """Full-text search across ingested messages."""
    from meeple.search.search import search_messages

    if not query:
        raise click.UsageError("Provide a query.")
    text = " ".join(query)
    hits = asyncio.run(search_messages(text, limit=limit))
    if not hits:
        console.print("[dim]no hits[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("when")
    table.add_column("who")
    table.add_column("platform")
    table.add_column("content", overflow="fold")
    for h in hits:
        table.add_row(
            h.timestamp.strftime("%Y-%m-%d") if h.timestamp else "",
            (h.sender_name or "")[:30],
            h.platform,
            (h.content or "")[:300],
        )
    console.print(table)


@cli.command("lint-vault")
def lint_vault_cmd() -> None:
    """Check the vault for dead wikilinks, orphan edges, empty files."""
    from meeple.lint import lint_vault

    report = lint_vault()
    if "error" in report:
        console.print(f"[red]{report['error']}[/red]")
        sys.exit(1)
    console.print(f"[bold]scanned[/bold] {report['files_scanned']} files")
    if report["dead_links"]:
        console.print(f"[yellow]dead wikilinks: {len(report['dead_links'])}[/yellow]")
        for src, tgt in report["dead_links"][:20]:
            console.print(f"  - {src} → [[{tgt}]]")
    if report["empty_files"]:
        console.print(f"[yellow]empty files: {len(report['empty_files'])}[/yellow]")
    if report["orphan_edges"]:
        console.print(f"[yellow]orphan edges: {len(report['orphan_edges'])}[/yellow]")
    if not (report["dead_links"] or report["empty_files"] or report["orphan_edges"]):
        console.print("[green]vault clean[/green]")


# ── auth ────────────────────────────────────────────────────────


@cli.command("google-auth")
@click.argument("account")
def google_auth(account: str) -> None:
    """Run the Google OAuth browser flow for ACCOUNT."""
    from meeple.auth.google import get_credentials

    creds = get_credentials(account, interactive=True)
    console.print(f"[green]✓ authenticated[/green] {account}")
    console.print(f"[dim]token: {settings.google_token_dir}[/dim]")
    _ = creds


# ── chat ────────────────────────────────────────────────────────


@cli.command("chat")
@click.option("--backend", "-b", type=click.Choice(["codex", "anthropic", "openai"]), default=None)
def chat_cmd(backend: str | None) -> None:
    """Open the chat REPL against your memory."""
    from meeple.brain.chat import main

    main(backend_name=backend)


# ── status ──────────────────────────────────────────────────────


@cli.command("status")
def status_cmd() -> None:
    """Print storage paths + available backends."""
    from meeple.brain.runtime import available_backends

    console.print(f"[bold]meeple[/bold] v{__version__}")
    console.print(f"home:  {settings.meeple_home}")
    console.print(f"db:    {settings.db_path}")
    console.print(f"vault: {settings.vault_path}")
    backends = [b.value for b in available_backends()]
    console.print(f"brains: {', '.join(backends) if backends else '[none configured]'}")


# ── helpers ─────────────────────────────────────────────────────


def _print_stats(stats: dict) -> None:
    console.print(json.dumps(stats, indent=2, default=str))


if __name__ == "__main__":
    cli()
