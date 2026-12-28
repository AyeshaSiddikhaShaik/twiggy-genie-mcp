from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4


PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROJECT_DATABASE = (PROJECT_ROOT / "twiggy.db").resolve()
TEST_DATABASE = (
    Path(tempfile.gettempdir()) / f"twiggy-pytest-{uuid4().hex}.db"
).resolve()
TEST_DATABASE_URL = f"sqlite:///{TEST_DATABASE.as_posix()}"

if TEST_DATABASE == PROJECT_DATABASE or TEST_DATABASE.exists():
    raise RuntimeError("Refusing to use a non-disposable pytest database path")
if "app.database" in sys.modules:
    raise RuntimeError("app.database loaded before pytest database isolation")

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_ENV"] = "test"
os.environ.pop("SMTP_HOST", None)


def pytest_collection_finish(session) -> None:
    database_module = sys.modules.get("app.database")
    if database_module is None or database_module.DATABASE_URL != TEST_DATABASE_URL:
        raise RuntimeError("Pytest database isolation was not applied before collection")
    if TEST_DATABASE == PROJECT_DATABASE:
        raise RuntimeError("Pytest database points to the project database")


def pytest_unconfigure(config) -> None:
    database_module = sys.modules.get("app.database")
    if database_module is not None:
        database_module.engine.dispose()
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(f"{TEST_DATABASE}{suffix}")
        if candidate.is_file():
            candidate.unlink()
