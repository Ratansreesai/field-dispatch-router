"""SQLite connection helpers.

Each request gets its own connection (safe across threads). We manage
transactions ourselves (isolation_level=None) so routing can use
BEGIN IMMEDIATE, which takes the write lock up front.
"""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = ROOT / "sql"
DEFAULT_DB = ROOT / "dispatch.db"


def db_path() -> str:
    return os.environ.get("DISPATCH_DB", str(DEFAULT_DB))


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or db_path(), timeout=30, isolation_level=None,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db(path: str | None = None, reset: bool = False) -> None:
    """Create tables and load the 10 seed technicians."""
    p = path or db_path()
    if reset and p != ":memory:" and os.path.exists(p):
        os.remove(p)
    conn = connect(p)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
        if conn.execute("SELECT COUNT(*) FROM technicians").fetchone()[0] == 0:
            conn.executescript((SQL_DIR / "seed.sql").read_text(encoding="utf-8"))
    finally:
        conn.close()
