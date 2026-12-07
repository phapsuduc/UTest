"""Rules for accounts, shared by the API and the command line tool."""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Optional

from fastapi import HTTPException

from app import repository as repo
from app.auth import PASSWORD_MAX_LENGTH, hash_password
from app.db import connect
from app.models import ROLES, User
from app.validation import unprocessable

audit = logging.getLogger("utest.audit")

PASSWORD_MIN_LENGTH = 8
DISPLAY_NAME_MAX_LENGTH = 80
_USERNAME = re.compile(r"[a-z0-9._-]{3,32}")


def normalise_username(username: str) -> str:
    return username.strip().lower()


def _password_errors(password: str, username: str) -> list[str]:
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        return [f"mật khẩu phải dài từ {PASSWORD_MIN_LENGTH} đến {PASSWORD_MAX_LENGTH} ký tự"]
    if any(unicodedata.category(c) == "Cs" for c in password):
        return ["mật khẩu chứa ký tự Unicode không hợp lệ"]
    if password.lower() == username:
        return ["mật khẩu không được trùng tên đăng nhập"]
    return []


def _profile(display_name: str, roles: list[str]) -> tuple[str, list[str], list[str]]:
    """Normalised display name and roles, plus what is wrong with them."""
    errors: list[str] = []
    display_name = display_name.strip()
    if not 1 <= len(display_name) <= DISPLAY_NAME_MAX_LENGTH:
        errors.append(f"tên hiển thị phải dài từ 1 đến {DISPLAY_NAME_MAX_LENGTH} ký tự")
    elif any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in display_name):
        errors.append("tên hiển thị chứa ký tự không hợp lệ")
    unknown = [role for role in roles if role not in ROLES]
    if unknown:
        errors.append(f"vai không hợp lệ: {', '.join(unknown)} (chỉ nhận {', '.join(ROLES)})")
    roles = [role for role in ROLES if role in roles]  # fixed order, no duplicates
    if not roles and not unknown:
        errors.append("phải chọn ít nhất một vai")
    return display_name, roles, errors


def create_user(username: str, display_name: str, roles: list[str], password: str) -> User:
    """Raises 422 for invalid values and 409 for a taken name."""
    username = normalise_username(username)
    display_name, roles, errors = _profile(display_name, roles)
    if not _USERNAME.fullmatch(username):
        errors.insert(0, "tên đăng nhập dài 3-32 ký tự, chỉ gồm chữ không dấu, số, '.', '_', '-'")
    errors += _password_errors(password, username)
    if errors:
        raise unprocessable("Thông tin tài khoản không hợp lệ", errors)
    hashed = hash_password(password)  # slow on purpose, so done before taking the write lock
    with connect(write=True) as conn:
        return repo.insert_user(conn, username, display_name, roles, hashed)


def update_user(user_id: int, display_name: str, roles: list[str], disabled: bool,
                password: Optional[str] = None) -> User:
    """A new password or disabling ends the user's sessions."""
    with connect() as conn:
        username = repo.get_user(conn, user_id).username
    display_name, roles, errors = _profile(display_name, roles)
    if password is not None:
        errors += _password_errors(password, username)
    if errors:
        raise unprocessable("Thông tin tài khoản không hợp lệ", errors)
    hashed = None if password is None else hash_password(password)
    with connect(write=True) as conn:
        had_admin = repo.has_enabled_admin(conn)
        current = repo.get_user(conn, user_id)
        updated = repo.update_user(conn, current.model_copy(update={
            "display_name": display_name, "roles": roles, "disabled": disabled}), hashed)
        if had_admin and not repo.has_enabled_admin(conn):  # rolls the change back
            raise HTTPException(409, "Phải còn ít nhất một tài khoản quản trị đang hoạt động")
        if disabled or hashed is not None:
            repo.delete_sessions_of(conn, user_id)
    return updated


def new_password_hash(password: str, username: str) -> str:
    errors = _password_errors(password, username)
    if errors:
        raise unprocessable("Thông tin tài khoản không hợp lệ", errors)
    return hash_password(password)
