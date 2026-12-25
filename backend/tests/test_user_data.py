from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from backend.app.auth import Auth
from backend.app.cache import SQLiteCache
from backend.app.user_data import MAX_ITEM_CHARACTERS, UserData


@pytest.fixture
def data(tmp_path: Path) -> UserData:
    auth = Auth(SQLiteCache(tmp_path / "test.sqlite3"))
    for name in ("one@example.test", "two@example.test"):
        auth.set_user(name, "unused")
    return UserData(auth)


def test_each_user_has_separate_items(data: UserData) -> None:
    data.save("one@example.test", {"watchlist": ["PLTR"], "plan:BRK.B": {"stop": "1"}, "portfolio-size": "5000"})
    data.save("two@example.test", {"watchlist": ["MU"]})
    assert data.read("one@example.test") == {"watchlist": ["PLTR"], "plan:BRK.B": {"stop": "1"}, "portfolio-size": "5000"}
    assert data.read("two@example.test") == {"watchlist": ["MU"]}


def test_saving_one_item_keeps_the_others_and_null_deletes(data: UserData) -> None:
    data.save("one@example.test", {"plan:PLTR": {"stop": "1"}, "estimate:MU": {"percent": 5}})
    data.save("one@example.test", {"plan:PLTR": {"stop": "2"}, "estimate:MU": None})
    assert data.read("one@example.test") == {"plan:PLTR": {"stop": "2"}}


def test_changing_the_password_keeps_the_items(data: UserData) -> None:
    data.save("one@example.test", {"recent": ["PLTR"]})
    data.auth.set_user("one@example.test", "another")
    assert data.read("one@example.test") == {"recent": ["PLTR"]}


@pytest.mark.parametrize("items", [{"other": 1}, {"plan:": 1}, {"plan:pltr": 1}, {"recent": "x" * MAX_ITEM_CHARACTERS}])
def test_bad_items_are_refused_and_nothing_is_saved(data: UserData, items: dict) -> None:
    with pytest.raises(HTTPException) as error:
        data.save("one@example.test", {"watchlist": ["PLTR"], **items})
    assert error.value.status_code == 422
    assert data.read("one@example.test") == {}
