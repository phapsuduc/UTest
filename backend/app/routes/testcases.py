"""ISTQB test cases, validated against their contract."""
from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app import repository as repo
from app.accounts import audit
from app.auth import require
from app.concurrency import require_revision
from app.db import connect
from app.models import AUDIT_FIELDS, StoredTestCase, TestCaseOut, TestCaseUpdate, User
from app.validation import (check_test_case, invalid_text_fields, invalid_text_message, save_errors,
                            unprocessable)
from core.schema import Contract, TestCase

router = APIRouter(tags=["test cases"])


def _out(tc: StoredTestCase, contract: Contract) -> TestCaseOut:
    _, warnings = check_test_case(tc, contract)
    return TestCaseOut(**tc.model_dump(), warnings=warnings)


def _checked(conn: sqlite3.Connection, tc: TestCase, contract: Contract,
             existing_id: Optional[int] = None) -> StoredTestCase:
    """Validate and normalise an incoming test case; raises 422 / 409.

    Also used by the Excel import. `revision` and the audit fields of the result are the
    stored ones (empty for a new case), never what the client sent.
    """
    bad_text = invalid_text_fields(tc)
    if bad_text:
        raise unprocessable("Test case không hợp lệ", [invalid_text_message(bad_text)])
    existing = None if existing_id is None else repo.get_test_case(conn, existing_id)
    data = {name: getattr(tc, name) for name in TestCase.model_fields}
    data.update(id=existing_id, contract_id=contract.id,
                code=tc.code.strip(), title=tc.title.strip(),
                revision=existing.revision if existing else 1)
    if existing:
        data.update({name: getattr(existing, name) for name in AUDIT_FIELDS})
    tc = StoredTestCase(**data)
    errors = save_errors(tc) + check_test_case(tc, contract)[0]
    if errors:
        raise unprocessable("Test case không hợp lệ", errors)
    if tc.expected.kind == "error":  # the value is meaningless here
        tc.expected = tc.expected.model_copy(update={"value": None})
    # An unchanged code is not checked, so older data with look-alike codes stays editable.
    unchanged = existing is not None and existing.code == tc.code
    if not unchanged and repo.is_code_taken(conn, contract.id, tc.code, exclude_id=existing_id):
        raise HTTPException(409, f"Mã test case '{tc.code}' đã tồn tại trong contract này "
                                 "(không phân biệt chữ hoa, chữ thường)")
    return tc


@router.get("/contracts/{contract_id}/testcases", response_model=list[TestCaseOut])
def list_test_cases(contract_id: int):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
        return [_out(tc, contract) for tc in repo.list_test_cases(conn, contract_id)]


@router.post("/contracts/{contract_id}/testcases", response_model=TestCaseOut)
def create_test_case(contract_id: int, body: TestCase,
                     user: User = Depends(require("tester"))):
    with connect(write=True) as conn:
        contract = repo.get_contract(conn, contract_id)
        created = repo.insert_test_case(conn, _checked(conn, body, contract), user.id)
        return _out(created, contract)


@router.put("/testcases/{test_case_id}", response_model=TestCaseOut)
def update_test_case(test_case_id: int, body: TestCaseUpdate,
                     user: User = Depends(require("tester"))):
    with connect(write=True) as conn:
        current = repo.get_test_case(conn, test_case_id)
        require_revision(body.revision, current.revision, "Test case")
        contract = repo.get_contract(conn, current.contract_id)
        tc = _checked(conn, body, contract, existing_id=test_case_id)
        return _out(repo.update_test_case(conn, tc, user.id), contract)


@router.delete("/testcases/{test_case_id}", status_code=204)
def delete_test_case(test_case_id: int, revision: Optional[int] = Query(None),
                     user: User = Depends(require("tester"))):
    with connect(write=True) as conn:
        if revision is not None:    # the UI always sends it, so a stale delete gets 409
            require_revision(revision, repo.get_test_case(conn, test_case_id).revision, "Test case")
        repo.delete_test_case(conn, test_case_id)
    audit.warning("user %s deleted test case %s", user.id, test_case_id)
    return Response(status_code=204)
