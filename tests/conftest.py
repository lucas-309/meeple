"""Pytest fixtures — point meeple at a fresh temp DB / vault for each test run."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Set MEEPLE_HOME before any meeple import resolves the cached settings.
_TMP = tempfile.mkdtemp(prefix="meeple-test-")
os.environ["MEEPLE_HOME"] = _TMP


@pytest.fixture(scope="session", autouse=True)
def _meeple_home() -> Path:
    return Path(_TMP)


@pytest.fixture(autouse=True)
async def _fresh_db():
    """Wipe and re-init the DB before every test."""
    from meeple.config import settings
    from meeple.db.session import init_db, reset_engine_for_tests

    db_file = settings.db_path
    if db_file.exists():
        db_file.unlink()
    reset_engine_for_tests(f"sqlite+aiosqlite:///{db_file}")
    await init_db()
    yield
