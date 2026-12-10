"""
Durable Storage Layer — Persistent PostgreSQL (Production) + SQLite WAL (Local Dev)
-----------------------------------------------------------------------------------
- When DATABASE_URL is set (PostgreSQL on Neon / Supabase / Render Postgres):
  All data is stored in durable cloud PostgreSQL with ACID transactions and survives
  every container restart, sleep, or redeploy.
- When DATABASE_URL is unset:
  Falls back to local SQLite WAL mode for zero-setup offline testing.
"""

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Optional

DEFAULT_DB_PATH = os.environ.get("MONKTRACK_DB_PATH", "monktrack.db")


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, hex_dk = stored.split("$", 1)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return hmac.compare_digest(dk.hex(), hex_dk)


class _PgCompatConn:
    """Thin adapter so standard `?` parameterized queries run cleanly on psycopg v3."""

    def __init__(self, pg_conn):
        self._conn = pg_conn

    def execute(self, sql: str, params: tuple = ()):
        pg_sql = sql.replace("?", "%s")
        return self._conn.execute(pg_sql, params)


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        avatar_url TEXT DEFAULT '',
        auth_provider TEXT NOT NULL DEFAULT 'local',
        google_sub TEXT UNIQUE,
        password_hash TEXT DEFAULT '',
        token_version INTEGER NOT NULL DEFAULT 1,
        created_at BIGINT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS goals (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        why TEXT DEFAULT '',
        target_date TEXT DEFAULT '',
        color TEXT NOT NULL DEFAULT '#A94D28',
        created_at BIGINT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_goals_user ON goals(user_id)",
    """
    CREATE TABLE IF NOT EXISTS activities (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        goal_id TEXT NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('TIME', 'COUNT')),
        unit_label TEXT NOT NULL DEFAULT 'min',
        daily_target DOUBLE PRECISION NOT NULL DEFAULT 30,
        total_target DOUBLE PRECISION NOT NULL DEFAULT 0,
        created_at BIGINT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_activities_goal ON activities(goal_id)",
    """
    CREATE TABLE IF NOT EXISTS daily_logs (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        goal_id TEXT NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
        activity_id TEXT NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        log_date TEXT NOT NULL,
        value DOUBLE PRECISION NOT NULL,
        note TEXT DEFAULT '',
        created_at BIGINT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_logs_user_date ON daily_logs(user_id, log_date DESC)",
    "CREATE INDEX IF NOT EXISTS idx_logs_activity ON daily_logs(activity_id, log_date DESC)",
]


class Database:
    def __init__(self, path: Optional[str] = None, database_url: Optional[str] = None):
        raw_url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
        # Normalize postgres:// -> postgresql:// for psycopg
        if raw_url.startswith("postgres://"):
            raw_url = "postgresql://" + raw_url[len("postgres://"):]
        self.database_url = raw_url
        self.is_postgres = bool(self.database_url)
        self.path = path or os.environ.get("MONKTRACK_DB_PATH", DEFAULT_DB_PATH)
        self.init_schema()

    @contextmanager
    def connect(self):
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            conn = psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=10)
            try:
                yield _PgCompatConn(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        else:
            conn = sqlite3.connect(self.path, timeout=15.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_schema(self):
        with self.connect() as conn:
            for stmt in SCHEMA_STATEMENTS:
                conn.execute(stmt)

    @staticmethod
    def now_ms() -> int:
        return int(time.time() * 1000)

    def get_user(self, user_id: str) -> Optional[dict]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, email, name, avatar_url, auth_provider, token_version, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            return dict(row) if row else None
