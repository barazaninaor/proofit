"""What a user saved: watchlist, trade plans, portfolio size, growth estimates and recent symbols."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from fastapi import HTTPException

from .auth import Auth

ITEM_NAME = re.compile(r"(watchlist|recent|portfolio-size|(plan|estimate):[A-Z0-9.^=-]{1,20})")
MAX_ITEM_CHARACTERS = 50_000

TABLE = """
CREATE TABLE IF NOT EXISTS user_data (
    username TEXT NOT NULL REFERENCES users (username) ON DELETE CASCADE,
    item TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (username, item)
)
"""


class UserData:
    """One row for each item, so two devices that change different stocks do not overwrite each other."""

    def __init__(self, auth: Auth) -> None:
        self.auth = auth
        auth.run(TABLE)

    def read(self, username: str) -> dict[str, Any]:
        rows = self.auth.run("SELECT item, value FROM user_data WHERE username = ?", (username,))
        return {item: json.loads(value) for item, value in rows}

    def save(self, username: str, items: dict[str, Any]) -> None:
        """Saves all items or none. A null value deletes the item."""
        rows, deleted = [], []
        for name, value in items.items():
            if not ITEM_NAME.fullmatch(name):
                raise HTTPException(422, "This item cannot be saved.")
            if value is None:
                deleted.append((username, name))
                continue
            text = json.dumps(value)
            if len(text) > MAX_ITEM_CHARACTERS:
                raise HTTPException(422, "The text is too long to save.")
            rows.append((username, name, text, time.time()))
        self.auth.run_many(
            [
                (
                    "INSERT INTO user_data (username, item, value, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (username, item) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    rows,
                ),
                ("DELETE FROM user_data WHERE username = ? AND item = ?", deleted),
            ]
        )
