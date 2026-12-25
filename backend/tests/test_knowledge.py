from pathlib import Path

import pytest

from backend.app.auth import Auth
from backend.app.cache import SQLiteCache
from backend.app.knowledge import Knowledge, parse

TEXT = """# Gaps
## gap | What a Gap Is | Lesson 12
A short summary.
- One
- Two
### More
= a ÷ b
Plain text.
![1 20x10] A caption.
> Gap and Go | #screener?preset=gap
"""


def test_every_kind_of_line_is_read() -> None:
    topic = parse(TEXT)[0]["topics"][0]
    assert (topic["id"], topic["title"], topic["lessons"], topic["summary"]) == ("gap", "What a Gap Is", "Lesson 12", "A short summary.")
    assert [block["type"] for block in topic["blocks"]] == ["list", "heading", "formula", "text", "picture"]
    assert topic["blocks"][0]["items"] == ["One", "Two"]
    assert topic["blocks"][2]["text"] == "a ÷ b"
    assert topic["links"] == [{"text": "Gap and Go", "href": "#screener?preset=gap"}]


@pytest.mark.parametrize("line", ["![1] No size.", "> Elsewhere | https://example.com", "## only-an-id"])
def test_a_wrong_line_is_reported(line: str) -> None:
    with pytest.raises(ValueError, match="Line"):
        parse(TEXT + line)


def test_load_replaces_everything_or_nothing(tmp_path: Path) -> None:
    knowledge = Knowledge(Auth(SQLiteCache(tmp_path / "test.sqlite3")))
    assert knowledge.groups() == [] and knowledge.picture("1") is None
    (tmp_path / "course.md").write_text(TEXT, encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        knowledge.load(tmp_path)
    assert knowledge.groups() == []
    (tmp_path / "1.webp").write_bytes(b"picture")
    assert knowledge.load(tmp_path) == knowledge.load(tmp_path) == (1, 1)
    assert knowledge.groups() == parse(TEXT)
    assert knowledge.picture("1") == b"picture"
