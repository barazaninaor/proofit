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
        self._checked: dict[str, tuple[float, str]] = {}  # until when, and who
        for table in TABLES:
            self.run(table)

    def run_many(self, statements: list[tuple[str, list[tuple[Any, ...]]]]) -> list[tuple[Any, ...]]:
        """Runs each statement once for each group of values, all or nothing. Returns the last rows."""
        rows: list[tuple[Any, ...]] = []
        with closing(self.cache._connect()) as connection, connection:
            for query, groups in statements:
                if isinstance(self.cache, PostgresCache):
                    query = query.replace("?", "%s")
                for values in groups:
                    cursor = connection.execute(query, values)
                    rows = cursor.fetchall() if cursor.description else []
        return rows

    def run(self, query: str, values: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self.run_many([(query, [values])])

    def set_user(self, username: str, password_hash: str) -> None:
        """Adds a user or replaces the password. A new password ends the open sessions."""
        name = username.strip().lower()
        self.run(
            "INSERT INTO users (username, password_hash) VALUES (?, ?) "
            "ON CONFLICT (username) DO UPDATE SET password_hash = excluded.password_hash",
            (name, password_hash),
        )
        self.run("DELETE FROM user_sessions WHERE username = ?", (name,))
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
        rows = self.run("SELECT password_hash FROM users WHERE username = ?", (name,))
        # Always check a hash, so that timing does not reveal which usernames exist.
        valid = bcrypt.checkpw(password.encode()[:72], (rows[0][0] if rows else _DUMMY_HASH).encode())
        if not rows or not valid:
            recent.append(now)
            everywhere.append(now)
            raise HTTPException(401, "Wrong username or password.")
        recent.clear()
        everywhere.clear()
        token = secrets.token_urlsafe(32)
        self.run("DELETE FROM user_sessions WHERE expires_at <= ?", (time.time(),))
        self.run(
            "INSERT INTO user_sessions (token_hash, username, expires_at) VALUES (?, ?, ?)",
            (_token_hash(token), name, time.time() + SESSION_SECONDS),
        )
        return token

    def logout(self, token: str) -> None:
        self._checked.pop(_token_hash(token), None)
        self.run("DELETE FROM user_sessions WHERE token_hash = ?", (_token_hash(token),))

    def user_of(self, token: str) -> str | None:
        key, now = _token_hash(token), time.time()
        until, username = self._checked.get(key, (0.0, ""))
        if until > now:
            return username
        rows = self.run("SELECT expires_at, username FROM user_sessions WHERE token_hash = ?", (key,))
        if not rows or rows[0][0] <= now:
            self._checked.pop(key, None)
            return None
        expires_at, username = rows[0]
        self._checked[key] = (min(now + RECHECK_SECONDS, expires_at), username)
        return username

    def require_user(self, request: Request) -> None:
        if request.url.path in PUBLIC_PATHS:
            return
        request.state.username = self.user_of(bearer_token(request))
        if request.state.username is None:
            raise HTTPException(401, "Please log in.")


def bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def client_address(request: Request) -> str:
    """Render puts the visitor's address in a header, because its own proxy makes the connection."""
    forwarded = request.headers.get("X-Forwarded-For", "") if os.getenv("RENDER") else ""
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
