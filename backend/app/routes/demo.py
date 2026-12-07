"""Load the sample contract and its test cases (handy for trying the UI)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends

from app import repository as repo
from app.auth import require
from app.db import connect
from app.models import StoredContract, User
from core.schema import Contract, ContractStatus, TestCase

router = APIRouter(prefix="/demo", tags=["demo"])

SAMPLES_DIR = Path(__file__).resolve().parents[3] / "samples"


def _load(name: str):
    return json.loads((SAMPLES_DIR / name).read_text(encoding="utf-8"))


@router.post("/seed", response_model=StoredContract)
def seed(user: User = Depends(require("admin"))):
    """Idempotent: calling it again returns the same contract and restores deleted samples.

    The sample arrives as a draft: nobody has approved it, so a tester and a dev still have
    to, like for any other contract.
    """
    sample = Contract.model_validate(_load("tinh_toan.contract.json")).model_copy(update={
        "id": None, "status": ContractStatus.DRAFT, **repo.NO_APPROVALS})
    test_cases = [TestCase.model_validate(item) for item in _load("tinh_toan.testcases.json")]
    agreed = repo.AGREED_FIELDS

    with connect(write=True) as conn:
        contract = next(
            (c for c in repo.list_contracts(conn)
             if c.model_dump(include=agreed) == sample.model_dump(include=agreed)),
            None,
        )
        if contract is None:  # somebody else's contract may already hold this version number
            if repo.version_taken(conn, sample.module, sample.version):
                sample.version = repo.next_version(conn, sample.module)
            contract = repo.insert_contract(conn, sample, user_id=user.id)
        for tc in test_cases:
            if not repo.is_code_taken(conn, contract.id, tc.code):
                repo.insert_test_case(conn, tc.model_copy(
                    update={"id": None, "contract_id": contract.id}), user.id)
    return contract
