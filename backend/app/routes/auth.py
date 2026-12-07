"""Signing in and out, and changing one's own password."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app import accounts, auth
from app import repository as repo
from app.db import connect
from app.models import AuthStatus, LoginRequest, PasswordChange, User

public_router = APIRouter(prefix="/auth", tags=["auth"])   # reachable without a session
router = APIRouter(prefix="/auth", tags=["auth"])


@public_router.get("/status", response_model=AuthStatus)
def status():
    with connect() as conn:
        return AuthStatus(setup_required=not repo.has_users(conn))


@public_router.post("/login", response_model=User)
def login(body: LoginRequest, request: Request, response: Response):
    username = accounts.normalise_username(body.username)
    # Per account only: a client can choose its address (X-Forwarded-For), not the account.
    key = username[:64]
    auth.throttle.attempt(key)
    with connect() as conn:
        found = repo.find_login(conn, username) if username.isascii() else None
    if not auth.check_login(body.password, found):  # no database lock while hashing
        accounts.audit.warning("failed login from %s", request.client.host if request.client else "?")
        raise HTTPException(401, auth.WRONG_LOGIN)
    user, stored = found
    with connect(write=True) as conn:
        # The account may have been disabled or given a new password in the meantime.
        if repo.find_login(conn, username) != (user, stored):
            raise HTTPException(401, auth.WRONG_LOGIN)
        token = auth.start_session(conn, user.id)
    auth.throttle.succeed(key)
    auth.set_session_cookie(request, response, token)
    return user


@public_router.post("/logout", status_code=204)
def logout(request: Request):
    response = Response(status_code=204)
    auth.end_session(request, response)
    return response


@router.get("/me", response_model=User)
def me(user: User = Depends(auth.current_user)):
    return user


@router.post("/password", status_code=204)
def change_password(body: PasswordChange, request: Request,
                    user: User = Depends(auth.current_user)):
    # Throttled like login (a stolen session must not allow guessing the password), but
    # counted apart, so it cannot lock the owner out of signing in.
    key = ("password", user.id)    # a tuple: no login name can spell it
    auth.throttle.attempt(key, "Nhập sai mật khẩu hiện tại quá nhiều lần")
    with connect() as conn:
        found = repo.find_login(conn, user.username)
    if not auth.check_login(body.current_password, found):
        # 422, not 401: the session is fine, a form field is wrong.
        accounts.audit.warning("user %s gave a wrong current password", user.id)
        raise HTTPException(422, "Mật khẩu hiện tại không đúng")
    auth.throttle.succeed(key)
    if body.new_password == body.current_password:
        raise HTTPException(422, "Mật khẩu mới phải khác mật khẩu hiện tại")
    hashed = accounts.new_password_hash(body.new_password, user.username)
    with connect(write=True) as conn:
        repo.update_user(conn, repo.get_user(conn, user.id), hashed)
        repo.delete_sessions_of(conn, user.id)       # signs every other browser out
        token = auth.start_session(conn, user.id)
    accounts.audit.warning("user %s changed their password", user.id)
    response = Response(status_code=204)
    auth.set_session_cookie(request, response, token)
    return response
