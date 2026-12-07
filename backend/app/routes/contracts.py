"""Contract lifecycle, code skeleton, boundary values and traceability."""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app import bva
from app import repository as repo
from app import traceability as trace
from app.accounts import audit
from app.auth import ROLE_NAMES, current_user, require
from app.concurrency import require_revision
from app.db import connect
from app.models import (ApproveRequest, BoundaryValues, ContractUpdate, StoredContract,
                        TraceabilityRow, User)
from app.runners import load_runner
from app.validation import (contract_errors, invalid_text_fields, invalid_text_message,
                            normalise_bounds, number_type, unprocessable)
from core.schema import LANGUAGE_EXT, Contract, ContractStatus, Language

router = APIRouter(prefix="/contracts", tags=["contracts"])
log = logging.getLogger("utest.api")


def _checked(contract: Contract) -> Contract:
    """Validate and normalise incoming content; raises 422."""
    bad_text = invalid_text_fields(contract)
    errors = [invalid_text_message(bad_text)] if bad_text else contract_errors(contract)
    if errors:
        raise unprocessable("Contract không hợp lệ", errors)
    normalise_bounds(contract)
    return contract.model_copy(update={"languages": list(dict.fromkeys(contract.languages))})


@router.get("", response_model=list[StoredContract])
def list_contracts():
    with connect() as conn:
        return repo.list_contracts(conn)


@router.post("", response_model=StoredContract)
def create_contract(body: Contract, user: User = Depends(require("tester", "dev"))):
    draft = _checked(body).model_copy(update={
        "id": None, "status": ContractStatus.DRAFT, **repo.NO_APPROVALS,
    })
    with connect(write=True) as conn:
        return repo.insert_contract(conn, draft, user_id=user.id)


@router.get("/{contract_id}", response_model=StoredContract)
def get_contract(contract_id: int):
    with connect() as conn:
        return repo.get_contract(conn, contract_id)


@router.put("/{contract_id}", response_model=StoredContract)
def update_contract(contract_id: int, body: ContractUpdate,
                    user: User = Depends(require("tester", "dev"))):
    with connect(write=True) as conn:
        current = repo.get_contract(conn, contract_id)
        if current.status == ContractStatus.LOCKED:
            raise HTTPException(409, "Contract đã chốt. Tạo phiên bản mới để thay đổi.")
        require_revision(body.revision, current.revision, "Contract")
        incoming = _checked(body)
        updated = current.model_copy(update={f: getattr(incoming, f) for f in repo.AGREED_FIELDS})
        if updated.model_dump(include=repo.AGREED_FIELDS) != current.model_dump(include=repo.AGREED_FIELDS):
            updated = updated.model_copy(update=repo.NO_APPROVALS)
        return repo.update_contract(conn, updated, edited_by=user.id)


@router.delete("/{contract_id}", status_code=204)
def delete_contract(contract_id: int, revision: Optional[int] = Query(None),
                    test_cases: Optional[int] = Query(None),
                    user: User = Depends(require("admin", "tester"))):
    """Only drafts: a locked contract is the record of what was agreed and tested."""
    with connect(write=True) as conn:
        contract = repo.get_contract(conn, contract_id)
        if contract.status == ContractStatus.LOCKED:
            raise HTTPException(409, "Contract đã chốt nên không xóa được.")
        if revision is not None:    # the UI always sends it, so a stale delete gets 409
            require_revision(revision, contract.revision, "Contract")
        # Adding a test case does not bump the contract revision: compare the count the user saw.
        if test_cases is not None and test_cases != len(repo.list_test_cases(conn, contract_id)):
            raise HTTPException(409, "Bản nháp vừa có thêm hoặc bớt test case. Tải lại để xem trước khi xóa.")
        repo.delete_contract(conn, contract_id)
    audit.warning("user %s deleted contract %s", user.id, contract_id)
    return Response(status_code=204)


@router.post("/{contract_id}/approve", response_model=StoredContract)
def approve_contract(contract_id: int, body: ApproveRequest,
                     user: User = Depends(current_user)):
    """One side at a time; the two sides must be two different people."""
    side = body.role
    if side not in user.roles:
        raise HTTPException(403, f"Tài khoản của bạn không có vai {ROLE_NAMES[side]}")
    with connect(write=True) as conn:
        contract = repo.get_contract(conn, contract_id)
        require_revision(body.revision, contract.revision, "Contract")
        if contract.status == ContractStatus.LOCKED:
            return contract
        if not contract.functions or not contract.languages:
            raise HTTPException(
                422, "Contract cần ít nhất một hàm và một ngôn ngữ trước khi duyệt")
        other = "dev" if side == "tester" else "tester"
        if getattr(contract, f"{other}_approver_id") == user.id:
            raise HTTPException(
                403, "Người duyệt Tester và người duyệt Dev phải là hai người khác nhau")
        if getattr(contract, f"approved_by_{side}"):
            return contract  # the first approver stays on record
        changes = {f"approved_by_{side}": True, f"{side}_approver_id": user.id,
                   f"{side}_approved_at": repo.now()}
        if getattr(contract, f"approved_by_{other}"):
            changes["status"] = ContractStatus.LOCKED
        return repo.update_contract(conn, contract.model_copy(update=changes))


@router.post("/{contract_id}/new-version", response_model=StoredContract)
def new_version(contract_id: int, user: User = Depends(require("tester", "dev"))):
    """Copies any version; the new draft is numbered after the module's highest one."""
    with connect(write=True) as conn:
        source = repo.get_contract(conn, contract_id)
        draft = source.model_copy(update={
            "id": None, "version": source.next_version,
            "status": ContractStatus.DRAFT, **repo.NO_APPROVALS,
        })
        created = repo.insert_contract(conn, draft, user_id=user.id)
        for tc in repo.list_test_cases(conn, contract_id):
            repo.insert_test_case(conn, tc.model_copy(update={
                "id": None, "contract_id": created.id, "needs_review": True,
            }), user.id, created=tc)
        return created


@router.get("/{contract_id}/skeleton")
def download_skeleton(contract_id: int, language: Language):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
    if language not in contract.languages:
        raise HTTPException(422, f"Ngôn ngữ '{language}' không nằm trong contract này "
                                 f"({', '.join(contract.languages)})")
    runner = load_runner(language)
    try:
        code = runner.generate_skeleton(contract)
    except NotImplementedError as exc:
        log.warning("no skeleton for %s: %s", language, exc)
        raise HTTPException(501, f"Chưa tạo được file khung cho '{language}'") from exc
    except ValueError as exc:
        log.warning("skeleton refused for contract %s (%s): %s", contract_id, language, exc)
        raise HTTPException(422, f"Không tạo được file khung: {exc}") from exc
    except Exception as exc:
        log.exception("generate_skeleton failed for contract %s (%s)", contract_id, language)
        raise HTTPException(500, f"Lỗi khi tạo file khung ({type(exc).__name__}). "
                                 "Chi tiết trong log máy chủ.") from exc
    filename = contract.module + LANGUAGE_EXT[language]
    return Response(
        content=code,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/{contract_id}/bva", response_model=BoundaryValues)
def boundary_values(contract_id: int, function: str, param: str):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
    spec = contract.get_function(function)
    if spec is None:
        raise HTTPException(404, f"Contract không có hàm '{function}'")
    target = next((p for p in spec.params if p.name == param), None)
    if target is None:
        raise HTTPException(404, f"Hàm '{function}' không có tham số '{param}'")
    if number_type(target.type) is None:
        raise HTTPException(422, "Gợi ý giá trị biên chỉ dùng cho tham số kiểu số; "
                                 f"'{param}' có kiểu {target.type}")
    values = bva.boundary_values(target)
    if values is None:
        raise HTTPException(422, f"Tham số '{param}' chưa khai báo min/max trong contract")
    return BoundaryValues(values=values)


@router.get("/{contract_id}/traceability", response_model=list[TraceabilityRow])
def traceability(contract_id: int):
    with connect() as conn:
        repo.get_contract(conn, contract_id)
        test_cases = repo.list_test_cases(conn, contract_id)
        submissions = repo.latest_submissions(conn, contract_id)
    return trace.build(test_cases, submissions)
