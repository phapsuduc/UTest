"""All `/api` routes. `public_router` is reachable without a session; the application puts
the sign-in guard on everything in `router`."""
from __future__ import annotations

from fastapi import APIRouter

from app.routes import auth, contracts, demo, submissions, testcases, users

public_router = APIRouter(prefix="/api")
public_router.include_router(auth.public_router)

router = APIRouter(prefix="/api")
for module in (auth, users, contracts, testcases, submissions, demo):
    router.include_router(module.router)
