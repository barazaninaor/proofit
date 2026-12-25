"""Login. Every API path except the public ones below needs a valid token."""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from collections import defaultdict, deque
from contextlib import closing
from typing import Any

import bcrypt
from fastapi import HTTPException, Request

from .cache import CacheStore, PostgresCache

SESSION_SECONDS = 12 * 60 * 60
RECHECK_SECONDS = 60  # a token seen a moment ago does not need another database query
MAX_FAILURES, WINDOW_SECONDS = 5, 15 * 60
MAX_FAILURES_ANY_ADDRESS = 50  # the client address can be forged, so the username has its own limit
PUBLIC_PATHS = {"/api/health", "/api/ideas/status", "/auth/login"}
_DUMMY_HASH = bcrypt.hashpw(b"unused", bcrypt.gensalt()).decode()

TABLES = (
    """
    CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_sessions (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL REFERENCES users (username) ON DELETE CASCADE,
        expires_at DOUBLE PRECISION NOT NULL
    )
    """,
)


def hash_password(password: str) -> str:
    if not 9 <= len(password.encode()) <= 72:
        raise ValueError("The password must be 9 to 72 bytes long.")
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    """Users and sessions in the same database as the cache. Only hashes are stored."""

    def __init__(self, cache: CacheStore) -> None:
        self.cache = cache
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._checked: dict[str, float] = {}
        for table in TABLES:
            self._run(table)

    def _run(self, query: str, values: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        """Runs one statement and returns its first row, if it has rows."""
        if isinstance(self.cache, PostgresCache):
            query = query.replace("?", "%s")
        with closing(self.cache._connect()) as connection, connection:
            cursor = connection.execute(query, values)
            return cursor.fetchone() if cursor.description else None

    def set_user(self, username: str, password_hash: str) -> None:
        """Adds a user or replaces the password. A new password ends the open sessions."""
        name = username.strip().lower()
        self._run(
            "INSERT INTO users (username, password_hash) VALUES (?, ?) "
            "ON CONFLICT (username) DO UPDATE SET password_hash = excluded.password_hash",
            (name, password_hash),
        )
        self._run("DELETE FROM user_sessions WHERE username = ?", (name,))
        self._checked.clear()

    def login(self, client: str, username: str, password: str) -> str:
        name = username.strip().lower()
        now = time.monotonic()
        recent, everywhere = self._failures[f"{client}|{name}"], self._failures[name]
        for failures in (recent, everywhere):
            while failures and now - failures[0] > WINDOW_SECONDS:
                failures.popleft()
        if len(recent) >= MAX_FAILURES or len(everywhere) >= MAX_FAILURES_ANY_ADDRESS:
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        row = self._run("SELECT password_hash FROM users WHERE username = ?", (name,))
        # Always check a hash, so that timing does not reveal which usernames exist.
        valid = bcrypt.checkpw(password.encode()[:72], (row[0] if row else _DUMMY_HASH).encode())
        if row is None or not valid:
            recent.append(now)
            everywhere.append(now)
            raise HTTPException(401, "Wrong username or password.")
        recent.clear()
        everywhere.clear()
        token = secrets.token_urlsafe(32)
        self._run("DELETE FROM user_sessions WHERE expires_at <= ?", (time.time(),))
        self._run(
            "INSERT INTO user_sessions (token_hash, username, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), name, time.time() + SESSION_SECONDS),
        )
        return token

    def logout(self, token: str) -> None:
        self._checked.pop(_token_hash(token), None)
        self._run("DELETE FROM user_sessions WHERE token_hash = ?", (_token_hash(token),))

    def is_valid(self, token: str) -> bool:
        key, now = _token_hash(token), time.time()
        if self._checked.get(key, 0) > now:
            return True
        row = self._run("SELECT expires_at FROM user_sessions WHERE token_hash = ?", (key,))
        if row is None or row[0] <= now:
            self._checked.pop(key, None)
            return False
        self._checked[key] = min(now + RECHECK_SECONDS, row[0])
        return True

    def require_user(self, request: Request) -> None:
        if request.url.path not in PUBLIC_PATHS and not self.is_valid(bearer_token(request)):
            raise HTTPException(401, "Please log in.")


def bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def client_address(request: Request) -> str:
    """Render puts the visitor's address in a header, because its own proxy makes the connection."""
    forwarded = request.headers.get("X-Forwarded-For", "") if os.getenv("RENDER") else ""
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
