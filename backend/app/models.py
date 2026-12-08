"""API-only models. Domain models live in `core.schema`."""
from __future__ import annotations

from typing import Literal, Optional, get_args

from pydantic import BaseModel, Field

from core.schema import Contract, Language, RunReport, Status, TestCase

# ------------------------------------------------------------------------- accounts

Role = Literal["admin", "tester", "dev"]
ROLES: tuple[str, ...] = get_args(Role)


class User(BaseModel):
    """An account as the API shows it. The password hash is never part of it."""
    id: int
    username: str
    display_name: str
    roles: list[Role]
    disabled: bool = False


class LoginRequest(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class NewUser(BaseModel):
    username: str
    display_name: str
    roles: list[Role]
    password: str


class UserUpdate(BaseModel):
    display_name: str
    roles: list[Role]
    disabled: bool
    password: Optional[str] = None


class AuthStatus(BaseModel):
    setup_required: bool           # true while no account exists


# ------------------------------------------------------------------------ contracts

# `revision` counts the writes of a record. A client changing a record sends back the revision
# it read; a different stored value means somebody else wrote in between (409).
#
# The audit fields are filled by the server only: `*_by` / `*_id` are user ids, `*_name` the
# display name of that user. None on records from before login existed.

AUDIT_FIELDS = ("created_by", "created_by_name", "created_at",
                "updated_by", "updated_by_name", "updated_at")


class _Audited(BaseModel):
    created_by: Optional[int] = None
    created_by_name: Optional[str] = None
    created_at: Optional[str] = None
    updated_by: Optional[int] = None
    updated_by_name: Optional[str] = None
    updated_at: Optional[str] = None


class StoredContract(Contract, _Audited):
    revision: int = 1
    next_version: int = 2          # the number "new version" would give this module now
    tester_approver_id: Optional[int] = None
    tester_approver_name: Optional[str] = None
    tester_approved_at: Optional[str] = None
    dev_approver_id: Optional[int] = None
    dev_approver_name: Optional[str] = None
    dev_approved_at: Optional[str] = None


class ContractUpdate(Contract):
    revision: Optional[int] = None


class ApproveRequest(BaseModel):
    role: Literal["tester", "dev"]
    revision: Optional[int] = None


class StoredTestCase(TestCase, _Audited):
    revision: int = 1


class TestCaseUpdate(TestCase):
    revision: Optional[int] = None


class TestCaseOut(StoredTestCase):
    """A stored test case plus non-blocking warnings (e.g. input outside the contract range)."""
    warnings: list[str] = Field(default_factory=list)


class Submission(BaseModel):
    id: int
    contract_id: int
    contract_version: int
    language: Language
    filename: str
    created_at: str
    submitted_by: Optional[int] = None
    submitted_by_name: Optional[str] = None
    report: RunReport
    summary: dict[str, int]


class SubmissionDetail(Submission):
    source_code: Optional[str] = None
    extra_files: dict[str, str] = Field(default_factory=dict)   # headers, other modules


class BoundaryValues(BaseModel):
    values: list[int | float]


class LanguageTrace(BaseModel):
    """What the latest submission of one language says about a requirement."""
    submission_id: int
    status: Status                      # worst of its test cases
    latest_status: dict[str, Status]    # test case code -> status


class TraceabilityRow(BaseModel):
    requirement_id: str
    test_cases: list[str]
    latest_status: dict[str, Status]    # test case code -> worst across languages
    status: Status                      # worst of the requirement across languages
    by_language: dict[Language, LanguageTrace]
