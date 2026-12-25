"""The course content of the Knowledge page.

The text and the pictures come from the user's private course file. They are kept in the database,
behind the login, and never in the public repository. backend/scripts/load_knowledge.py loads them.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

from .auth import Auth

TABLES = (
    "CREATE TABLE IF NOT EXISTS knowledge (id INTEGER PRIMARY KEY, content TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS knowledge_pictures (name TEXT PRIMARY KEY, webp_base64 TEXT NOT NULL)",
)
PICTURE = re.compile(r"!\[([\w-]+) (\d+)x(\d+)\] (.+)")


def parse(text: str) -> list[dict[str, Any]]:
    """Reads the course file. '# ' starts a group and '## id | title | lessons' starts a topic.

    Inside a topic: the first line is the summary, '- ' a list item, '### ' a heading, '= ' a formula,
    '![name WxH] caption' a picture and '> text | link' a link to a page of the site.
    """
    groups: list[dict[str, Any]] = []
    topic: dict[str, Any] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            parts = [part.strip() for part in line[3:].split("|")]
            if len(parts) != 3 or not groups:
                raise ValueError(f"Line {number}: a topic needs 'id | title | lessons' inside a group.")
            topic = {"id": parts[0], "title": parts[1], "lessons": parts[2], "summary": "", "blocks": [], "links": []}
            groups[-1]["topics"].append(topic)
        elif line.startswith("# "):
            groups.append({"title": line[2:], "topics": []})
            topic = {}
        elif not topic:
            raise ValueError(f"Line {number}: text outside a topic.")
        elif not topic["summary"]:
            topic["summary"] = line
        elif line.startswith("- "):
            if not topic["blocks"] or topic["blocks"][-1]["type"] != "list":
                topic["blocks"].append({"type": "list", "items": []})
            topic["blocks"][-1]["items"].append(line[2:])
        elif line.startswith("> "):
            label, separator, target = line[2:].rpartition(" | ")
            if not separator or not target.startswith("#"):
                raise ValueError(f"Line {number}: a link needs 'text | #page'.")
            topic["links"].append({"text": label, "href": target})
        elif line.startswith("!["):
            found = PICTURE.fullmatch(line)
            if not found:
                raise ValueError(f"Line {number}: a picture needs '![name WxH] caption'.")
            name, width, height, caption = found.groups()
            topic["blocks"].append({"type": "picture", "name": name, "width": int(width), "height": int(height), "text": caption})
        else:
            kind = {"### ": "heading", "= ": "formula"}
            prefix = next((mark for mark in kind if line.startswith(mark)), "")
            topic["blocks"].append({"type": kind.get(prefix, "text"), "text": line[len(prefix):]})
    ids = [item["id"] for group in groups for item in group["topics"]]
    if len(ids) != len(set(ids)):
        raise ValueError("Two topics have the same id.")
    return groups


def picture_names(groups: list[dict[str, Any]]) -> list[str]:
    return [block["name"] for group in groups for topic in group["topics"] for block in topic["blocks"] if block["type"] == "picture"]


class Knowledge:
    def __init__(self, auth: Auth) -> None:
        self.auth = auth
        for table in TABLES:
            auth.run(table)

    def load(self, folder: Path) -> tuple[int, int]:
        """Replaces the saved course with course.md and the .webp pictures of a folder, all or nothing."""
        groups = parse((folder / "course.md").read_text(encoding="utf-8"))
        pictures = [(name, base64.b64encode((folder / f"{name}.webp").read_bytes()).decode()) for name in dict.fromkeys(picture_names(groups))]
        self.auth.run_many([
            ("DELETE FROM knowledge", [()]),
            ("DELETE FROM knowledge_pictures", [()]),
            ("INSERT INTO knowledge (id, content) VALUES (?, ?)", [(1, json.dumps(groups, ensure_ascii=False))]),
            ("INSERT INTO knowledge_pictures (name, webp_base64) VALUES (?, ?)", pictures),
        ])
        return sum(len(group["topics"]) for group in groups), len(pictures)

    def groups(self) -> list[dict[str, Any]]:
        rows = self.auth.run("SELECT content FROM knowledge WHERE id = 1")
        return json.loads(rows[0][0]) if rows else []

    def picture(self, name: str) -> bytes | None:
        rows = self.auth.run("SELECT webp_base64 FROM knowledge_pictures WHERE name = ?", (name,))
        return base64.b64decode(rows[0][0]) if rows else None
