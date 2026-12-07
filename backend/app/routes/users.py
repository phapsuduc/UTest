"""Account management (administrators only). Accounts are disabled, never deleted, so that
the names on contracts, test cases and submissions stay valid."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from app import accounts
from app import repository as repo
from app.auth import require
from app.db import connect
from app.models import NewUser, User, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[User])
def list_users(admin: User = Depends(require("admin"))):
    with connect() as conn:
        return repo.list_users(conn)


@router.post("", response_model=User)
def create_user(body: NewUser, admin: User = Depends(require("admin"))):
    created = accounts.create_user(body.username, body.display_name, body.roles, body.password)
    accounts.audit.warning("user %s created account %s with roles %s",
                           admin.id, created.id, ",".join(created.roles))
    return created


@router.put("/{user_id}", response_model=User)
def update_user(user_id: int, body: UserUpdate, admin: User = Depends(require("admin"))):
    updated = accounts.update_user(user_id, body.display_name, body.roles, body.disabled,
                                   body.password)
    accounts.audit.warning(
        "user %s updated account %s: roles %s, disabled %s, password %s", admin.id, user_id,
        ",".join(updated.roles), updated.disabled, "reset" if body.password else "unchanged")
    return updated
