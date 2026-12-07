"""Optimistic concurrency: a write must be based on the current revision of the record."""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException


def require_revision(sent: Optional[int], current: int, what: str) -> None:
    if sent is None:
        raise HTTPException(422, "Thiếu 'revision': tải lại dữ liệu rồi gửi kèm revision đang xem")
    if sent != current:
        raise HTTPException(409, f"{what} đã bị người khác sửa, tải lại để xem")
