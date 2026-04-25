"""Vault lint — dead wikilinks, orphan edges, empty files."""

from __future__ import annotations

import re
from pathlib import Path

from meeple.config import settings

# Match [[target]] and [[target|alias]]. Targets allow letters, digits,
# spaces, hyphens, underscores, slashes, and dots — but stop at the first
# `|`, `#`, or `]`. The leading `\` (markdown-table-escaped pipe) is also
# treated as a stop char so `[[slug\|alias]]` extracts `slug`.
_WIKILINK_RE = re.compile(r"\[\[([^\]\|#\\]+)")


def lint_vault() -> dict:
    vault = settings.vault_path
    if not vault.exists():
        return {"error": f"vault does not exist at {vault}"}

    md_files = list(vault.rglob("*.md"))
    by_basename = {p.stem: p for p in md_files}

    dead_links: list[tuple[Path, str]] = []
    empty_files: list[Path] = []
    orphan_edges: list[Path] = []

    for f in md_files:
        text = f.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            empty_files.append(f)
            continue
        for m in _WIKILINK_RE.finditer(text):
            target = m.group(1).strip()
            if target not in by_basename:
                dead_links.append((f, target))

    edges_dir = vault / "edges"
    people_dir = vault / "people"
    if edges_dir.exists():
        for ef in edges_dir.glob("*.md"):
            try:
                _, person_slug = ef.stem.split("--", 1)
            except ValueError:
                orphan_edges.append(ef)
                continue
            if not (people_dir / f"{person_slug}.md").exists():
                orphan_edges.append(ef)

    return {
        "files_scanned": len(md_files),
        "dead_links": [(str(p.relative_to(vault)), t) for p, t in dead_links],
        "empty_files": [str(p.relative_to(vault)) for p in empty_files],
        "orphan_edges": [str(p.relative_to(vault)) for p in orphan_edges],
    }
