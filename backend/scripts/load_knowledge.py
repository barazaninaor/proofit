"""Load the course content of the Knowledge page into the database of DATABASE_URL (local SQLite when empty).

It reads backend/data/knowledge (course.md and .webp pictures), which is private and not in the repository.
Usage: python backend/scripts/load_knowledge.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.auth import Auth  # noqa: E402
from backend.app.cache import PostgresCache, SQLiteCache  # noqa: E402
from backend.app.knowledge import Knowledge  # noqa: E402

if __name__ == "__main__":
    load_dotenv(ROOT / ".env", override=False)
    url = os.getenv("DATABASE_URL", "").strip()
    store = PostgresCache(url) if url else SQLiteCache(ROOT / "backend" / "data" / "market_cache.sqlite3")
    topics, pictures = Knowledge(Auth(store)).load(ROOT / "backend" / "data" / "knowledge")
    print(f"Saved {topics} topics and {pictures} pictures in the {'online' if url else 'local'} database.")
