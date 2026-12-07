"""The only place the API touches the language runners."""
from __future__ import annotations

import logging

from fastapi import HTTPException

from runner import get_runner
from runner.base import Runner

log = logging.getLogger("utest.api")


def load_runner(language: str) -> Runner:
    try:
        return get_runner(language)
    except (ImportError, NotImplementedError) as exc:
        log.exception("runner for %s is not available", language)
        raise HTTPException(501, f"Chưa có bộ chạy cho ngôn ngữ '{language}'") from exc
