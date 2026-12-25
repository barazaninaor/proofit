"""Add a login or change its password, in the database of DATABASE_URL (local SQLite when empty).

Usage: python backend/scripts/set_login.py <email>
"""
from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.auth import Auth, hash_password  # noqa: E402
from backend.app.cache import PostgresCache, SQLiteCache  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    load_dotenv(ROOT / ".env", override=False)
    url = os.getenv("DATABASE_URL", "").strip()
    password = getpass.getpass("Password (at least 9 characters): ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords do not match.")
    try:
        hashed = hash_password(password)
    except ValueError as error:
        sys.exit(str(error))
    store = PostgresCache(url) if url else SQLiteCache(ROOT / "backend" / "data" / "market_cache.sqlite3")
    Auth(store).set_user(sys.argv[1], hashed)
    print("Saved in the", "online" if url else "local", "database.")
