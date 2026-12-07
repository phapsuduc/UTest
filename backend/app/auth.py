"""Passwords, sessions, login throttling and the permission dependencies.

Standard library only. Passwords and session tokens are never logged.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable, Hashable, Optional

from fastapi import Depends, HTTPException, Request, Response

from app import repository as repo
from app.db import connect
from app.models import ROLES, User

NOT_SIGNED_IN = "Bạn chưa đăng nhập hoặc phiên đã hết hạn"
WRONG_LOGIN = "Sai tên đăng nhập hoặc mật khẩu"
ROLE_NAMES = dict(zip(ROLES, ("Quản trị", "Tester", "Dev")))

SESSION_LIFETIME = timedelta(days=7)   # absolute: reading never has to write
PASSWORD_MAX_LENGTH = 128

# scrypt: an OWASP-listed setting (about 0.45 s on the target machine) that needs 16 MiB,
# below OpenSSL's default memory limit. The values are stored with each hash, so they can be
# raised later without invalidating passwords.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 5
_KEY_LENGTH = 32


# ------------------------------------------------------------------------ passwords

def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    # surrogatepass: a malformed login attempt must be rejected, not crash the server.
    return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt,
                          n=n, r=r, p=p, dklen=length)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, _KEY_LENGTH)
    encoded = (base64.b64encode(part).decode("ascii") for part in (salt, key))
    return "$".join(("scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P), *encoded))


def verify_password(password: str, stored: str) -> bool:
    """False for a wrong password and for a stored value that cannot be read."""
    try:
        scheme, n, r, p, salt, expected = stored.split("$")
        if scheme != "scrypt":
            return False
        salt_bytes = base64.b64decode(salt, validate=True)
        expected_bytes = base64.b64decode(expected, validate=True)
        if not expected_bytes:
            return False
        actual = _scrypt(password, salt_bytes, int(n), int(r), int(p), len(expected_bytes))
    except (ValueError, TypeError, OverflowError, MemoryError, binascii.Error):
        return False
    return hmac.compare_digest(actual, expected_bytes)


@lru_cache(maxsize=4)
def _dummy_hash(n: int, r: int, p: int) -> str:
    return hash_password(secrets.token_urlsafe(16))


def check_login(password: str, found: Optional[tuple[User, str]]) -> bool:
    """Takes the same time whether the account exists, is disabled, or neither."""
    usable = (found is not None and not found[0].disabled
              and len(password) <= PASSWORD_MAX_LENGTH)
    stored = found[1] if usable else _dummy_hash(SCRYPT_N, SCRYPT_R, SCRYPT_P)
    matches = verify_password(password[:PASSWORD_MAX_LENGTH], stored)
    return usable and matches


# ------------------------------------------------------------------------- throttle

class Throttle:
    """After MAX_ATTEMPTS wrong passwords for one (account, address), blocks for BLOCK_S.

    In memory and for one process. An attempt is counted before the password is checked, so
    parallel guesses cannot slip past the limit; success forgets the count.
    """
    MAX_ATTEMPTS = 5
    BLOCK_S = 60.0
    MAX_KEYS = 1000

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._entries: OrderedDict[Hashable, tuple[int, float]] = OrderedDict()
        self._lock = threading.Lock()

    def attempt(self, key: Hashable,
                refusal: str = "Đăng nhập sai quá nhiều lần") -> None:
        """Counts an attempt; raises 429 when the limit has been reached."""
        with self._lock:
            now = self.clock()
            count, last = self._entries.get(key, (0, now))
            if now - last >= self.BLOCK_S:
                count = 0
            if count >= self.MAX_ATTEMPTS:
                wait = int(self.BLOCK_S - (now - last)) + 1
                raise HTTPException(
                    429, f"{refusal}. Thử lại sau {wait} giây.",
                    headers={"Retry-After": str(wait)})
            self._entries[key] = (count + 1, now)
            self._entries.move_to_end(key)
            while len(self._entries) > self.MAX_KEYS:
                self._entries.popitem(last=False)

    def succeed(self, key: Hashable) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


throttle = Throttle()


# ------------------------------------------------------------------------- sessions

def cookie_name(request: Request) -> str:
    # The port is part of the name so two servers on one PC keep separate cookies.
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return f"utest_session_{port}"


def _cookie_options() -> dict:
    return {"path": "/", "httponly": True, "samesite": "strict",
            "secure": os.environ.get("UTEST_COOKIE_SECURE") == "1"}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def start_session(conn, user_id: int) -> str:
    """Stores a new session (only the token's hash) and returns the token."""
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + SESSION_LIFETIME
    repo.insert_session(conn, _token_hash(token), user_id, expires.isoformat(timespec="seconds"))
    return token


def set_session_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(cookie_name(request), token,
                        max_age=int(SESSION_LIFETIME.total_seconds()), **_cookie_options())


def end_session(request: Request, response: Response) -> None:
    """Deletes this browser's session, if any, and clears the cookie."""
    token = request.cookies.get(cookie_name(request))
    if token:
        with connect(write=True) as conn:
            repo.delete_session(conn, _token_hash(token))
    response.delete_cookie(cookie_name(request), **_cookie_options())


# --------------------------------------------------------------------- dependencies

def current_user(request: Request) -> User:
    """The signed-in user, loaded on every request so role changes act at once; else 401."""
    token = request.cookies.get(cookie_name(request))
    if token:
        with connect() as conn:
            user = repo.session_user(conn, _token_hash(token))
        if user is not None:
            return user
    raise HTTPException(401, NOT_SIGNED_IN)


async def signed_in(user: User = Depends(current_user)) -> None:
    """Router-wide guard: 401 without a session."""


def check_role(user: User, *roles: str) -> None:
    if not set(roles) & set(user.roles):
        needed = " hoặc ".join(ROLE_NAMES[role] for role in roles)
        raise HTTPException(403, f"Bạn không có quyền thực hiện thao tác này (cần vai {needed})")


def require(*roles: str) -> Callable[..., User]:
    """`Depends(require("tester", "dev"))`: the user, who must hold one of the roles."""
    def dependency(user: User = Depends(current_user)) -> User:
        check_role(user, *roles)
        return user

    return dependency


def require_for_writes(*roles: str) -> Callable[..., None]:
    """For a whole router: reading needs a session only, anything else needs one of the roles."""
    def dependency(request: Request, user: User = Depends(current_user)) -> None:
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            check_role(user, *roles)

    return dependency
