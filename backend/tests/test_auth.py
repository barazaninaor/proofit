from __future__ import annotations

from pathlib import Path

import bcrypt
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.app import auth as auth_module
from backend.app.auth import Auth, hash_password
from backend.app.cache import SQLiteCache

NAME, PASSWORD = "user@example.test", "a test password"


@pytest.fixture
def auth(tmp_path: Path) -> Auth:
    store = Auth(SQLiteCache(tmp_path / "test.sqlite3"))
    store.set_user(NAME, bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode())
    return store


def test_login_gives_a_token_that_logout_ends(auth: Auth) -> None:
    token = auth.login("home", NAME.upper(), PASSWORD)
    assert auth.user_of(token) == NAME
    assert token not in str(auth.run("SELECT * FROM user_sessions"))
    auth.logout(token)
    assert not auth.user_of(token)
    assert not auth.user_of("")


def test_session_expires_and_new_password_ends_it(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    token = auth.login("home", NAME, PASSWORD)
    auth.set_user(NAME, hash_password("another password"))
    assert not auth.user_of(token)
    token = auth.login("home", NAME, "another password")
    assert auth.user_of(token) == NAME
    later = auth_module.time.time() + auth_module.SESSION_SECONDS + 1
    monkeypatch.setattr(auth_module.time, "time", lambda: later)
    assert not auth.user_of(token)


def test_wrong_passwords_are_refused_and_then_blocked(auth: Auth) -> None:
    codes = []
    for name in [NAME] * 5:
        with pytest.raises(HTTPException) as error:
            auth.login("home", name, "wrong")
        codes.append(error.value.status_code)
    with pytest.raises(HTTPException) as error:
        auth.login("home", NAME, PASSWORD)
    assert codes == [401] * 5 and error.value.status_code == 429
    assert auth.login("another address", NAME, PASSWORD)
    with pytest.raises(HTTPException) as error:
        auth.login("home", "nobody@example.test", PASSWORD)
    assert error.value.status_code == 401


def test_short_password_is_refused() -> None:
    with pytest.raises(ValueError):
        hash_password("short")


def test_paths_need_a_token(auth: Auth) -> None:
    app = FastAPI(dependencies=[Depends(auth.require_user)])
    app.get("/api/health")(lambda: "ok")
    app.get("/api/ideas")(lambda: "ideas")
    client = TestClient(app)
    token = auth.login("home", NAME, PASSWORD)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/ideas").status_code == 401
    assert client.get("/api/ideas", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/api/ideas", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_every_real_path_is_protected() -> None:
    from backend.app.main import app

    client = TestClient(app)  # without "with", so the scan and sync loops do not start
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith(("/api", "/auth")) and path not in auth_module.PUBLIC_PATHS:
            method = next(iter(route.methods))
            assert client.request(method, path.replace("{symbol}", "PLTR")).status_code == 401, path
