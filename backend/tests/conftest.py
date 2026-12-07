"""Shared fixtures for tests that call the API, which requires a signed-in user.

In a test module's own `client` fixture: `return login_team(test_client)`. The client is then
signed in as "alice" (all roles) and `client.dev` as "bob" (dev only), the second person a
contract needs before it locks.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import accounts, auth  # noqa: E402
from app import repository as repo  # noqa: E402
from app.db import connect  # noqa: E402

PASSWORD = "mat-khau-thu-1"
ALL_ROLES = ("admin", "tester", "dev")


@pytest.fixture(autouse=True)
def cheap_passwords(monkeypatch):
    """Real hashing takes half a second by design; tests use a trivial cost."""
    monkeypatch.setattr(auth, "SCRYPT_N", 2**4)
    monkeypatch.setattr(auth, "SCRYPT_P", 1)
    auth.throttle.clear()


@pytest.fixture
def make_user():
    """`make_user(name, roles)`: the account, created if missing. The database must exist."""
    def make(username: str, roles=ALL_ROLES, password: str = PASSWORD):
        with connect() as conn:
            found = repo.find_login(conn, username)
        if found:
            return found[0]
        return accounts.create_user(username, username.title(), list(roles), password)

    return make


@pytest.fixture
def login(make_user):
    """`login(client, name, roles)` signs `client` in and returns it."""
    def sign_in(client, username: str = "alice", roles=ALL_ROLES):
        make_user(username, roles)
        response = client.post("/api/auth/login",
                               json={"username": username, "password": PASSWORD})
        assert response.status_code == 200, response.text
        return client

    return sign_in


@pytest.fixture
def login_team(login):
    def team(client):
        login(client)
        client.dev = login(TestClient(client.app), "bob", ("dev",))
        return client

    return team
