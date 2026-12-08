"""SQL <-> pydantic conversion. Every function takes an open connection from `db.connect()`."""
from __future__ import annotations

import json
import math
import sqlite3
import unicodedata
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import HTTPException

from app.models import StoredContract, StoredTestCase, Submission, SubmissionDetail, User
from core.compare import canonical_non_finite
from core.schema import Contract, CoverageReport, RunReport, TestCase

_TC_JSON_FIELDS = ("inputs", "expected", "compare")
_TC_COLUMNS = (
    "contract_id", "code", "title", "requirement_id", "technique", "priority", "preconditions",
    "steps", "postconditions", "function", "inputs", "expected", "compare", "needs_review",
)
_APPROVAL_COLUMNS = ("tester_approver_id", "tester_approved_at",
                     "dev_approver_id", "dev_approved_at")

# What tester and dev agree on. Changing any of it withdraws both approvals.
AGREED_FIELDS = {"module", "languages", "functions", "stubs"}
NO_APPROVALS = {
    "approved_by_tester": False, "approved_by_dev": False,
    "tester_approver_id": None, "tester_approved_at": None,
    "dev_approver_id": None, "dev_approved_at": None,
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _name_of(column: str, alias: str, table: str) -> str:
    return f"(SELECT display_name FROM users WHERE users.id = {table}.{column}) AS {alias}"


_SUBMISSION_COLUMNS = ", ".join((
    "id, contract_id, contract_version, language, filename, created_at, report, summary",
    "submitted_by", _name_of("submitted_by", "submitted_by_name", "submissions"),
))


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def _row_by_id(conn: sqlite3.Connection, query: str, row_id: int, what: str) -> sqlite3.Row:
    """404 for unknown ids, including ones too large for SQLite to even look up."""
    row = (conn.execute(query, (row_id,)).fetchone()
           if 0 < row_id < 2**63 else None)
    if row is None:
        raise HTTPException(404, f"Không tìm thấy {what} {row_id}")
    return row


# ------------------------------------------------------------------------ contracts

_CONTRACT_SELECT = "SELECT {} FROM contracts".format(", ".join((
    "*",
    "(SELECT MAX(version) + 1 FROM contracts AS other "
    " WHERE other.module = contracts.module) AS next_version",
    _name_of("created_by", "created_by_name", "contracts"),
    _name_of("updated_by", "updated_by_name", "contracts"),
    _name_of("tester_approver_id", "tester_approver_name", "contracts"),
    _name_of("dev_approver_id", "dev_approver_name", "contracts"),
)))


def _contract(row: sqlite3.Row) -> StoredContract:
    data = dict(row)
    data["languages"] = json.loads(data["languages"])
    data["functions"] = json.loads(data["functions"])
    return StoredContract.model_validate(data)


def _contract_values(contract: Contract) -> dict[str, Any]:
    # Only the fields of the shared schema; the other columns are written explicitly.
    data = contract.model_dump(mode="json", include=set(Contract.model_fields) - {"id"})
    data["languages"] = _dumps(data["languages"])
    data["functions"] = _dumps(data["functions"])
    return data


def _require_free_version(conn: sqlite3.Connection, contract: Contract) -> None:
    taken = conn.execute(
        "SELECT 1 FROM contracts WHERE module = ? AND version = ? AND id IS NOT ?",
        (contract.module, contract.version, contract.id),
    ).fetchone()
    if taken:
        raise HTTPException(409, f"Đã có contract '{contract.module}' phiên bản {contract.version}. "
                                 "Dùng 'Tạo phiên bản mới' trên contract đó, hoặc đổi tên module.")


def version_taken(conn: sqlite3.Connection, module: str, version: int) -> bool:
    return conn.execute("SELECT 1 FROM contracts WHERE module = ? AND version = ?",
                        (module, version)).fetchone() is not None


def list_contracts(conn: sqlite3.Connection) -> list[StoredContract]:
    return [_contract(r) for r in conn.execute(f"{_CONTRACT_SELECT} ORDER BY id")]


def get_contract(conn: sqlite3.Connection, contract_id: int) -> StoredContract:
    return _contract(_row_by_id(conn, f"{_CONTRACT_SELECT} WHERE id = ?", contract_id, "contract"))


def insert_contract(conn: sqlite3.Connection, contract: Contract, *,
                    user_id: int) -> StoredContract:
    """A new contract has no approver on record, whatever the object carries."""
    contract = contract.model_copy(update={"id": None})
    _require_free_version(conn, contract)
    values = _contract_values(contract)
    stamp = now()
    values.update(created_by=user_id, created_at=stamp, updated_by=user_id, updated_at=stamp)
    cursor = conn.execute(
        f"INSERT INTO contracts ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        list(values.values()),
    )
    return get_contract(conn, cursor.lastrowid)


def update_contract(conn: sqlite3.Connection, contract: StoredContract, *,
                    edited_by: Optional[int] = None) -> StoredContract:
    """Writes content, status and approvals from `contract`. Pass `edited_by` for a change of
    content; an approval alone does not count as an edit."""
    _require_free_version(conn, contract)
    values = _contract_values(contract)
    values.update({column: getattr(contract, column) for column in _APPROVAL_COLUMNS})
    if edited_by is not None:
        values.update(updated_by=edited_by, updated_at=now())
    assignments = ", ".join(f"{column} = ?" for column in values)
    conn.execute(f"UPDATE contracts SET {assignments}, revision = revision + 1 WHERE id = ?",
                 [*values.values(), contract.id])
    return get_contract(conn, contract.id)


def delete_contract(conn: sqlite3.Connection, contract_id: int) -> None:
    """Its test cases go with it (foreign key cascade)."""
    conn.execute("DELETE FROM contracts WHERE id = ?", (contract_id,))


def next_version(conn: sqlite3.Connection, module: str) -> int:
    row = conn.execute("SELECT MAX(version) FROM contracts WHERE module = ?", (module,)).fetchone()
    return (row[0] or 0) + 1


# ----------------------------------------------------------------------- test cases

def _test_case(row: sqlite3.Row) -> StoredTestCase:
    data = dict(row)
    for field in _TC_JSON_FIELDS:
        data[field] = json.loads(data[field])
    return StoredTestCase.model_validate(data)


def _test_case_values(tc: TestCase) -> list[Any]:
    # model_dump() in python mode keeps input values exactly as sent (enums are str subclasses).
    data = tc.model_dump(include=set(_TC_COLUMNS))
    data["technique"] = tc.technique.value
    data["priority"] = tc.priority.value
    for field in _TC_JSON_FIELDS:
        data[field] = _dumps(data[field])
    return [data[column] for column in _TC_COLUMNS]


_CASE_SELECT = "SELECT {} FROM test_cases".format(", ".join((
    "*",
    _name_of("created_by", "created_by_name", "test_cases"),
    _name_of("updated_by", "updated_by_name", "test_cases"),
)))


def list_test_cases(conn: sqlite3.Connection, contract_id: int) -> list[StoredTestCase]:
    rows = conn.execute(f"{_CASE_SELECT} WHERE contract_id = ? ORDER BY id", (contract_id,))
    return [_test_case(r) for r in rows]


def get_test_case(conn: sqlite3.Connection, test_case_id: int) -> StoredTestCase:
    return _test_case(_row_by_id(conn, f"{_CASE_SELECT} WHERE id = ?", test_case_id,
                                 "test case"))


def _code_key(code: str) -> str:
    return unicodedata.normalize("NFC", code).casefold()


def is_code_taken(conn: sqlite3.Connection, contract_id: int, code: str,
                  exclude_id: Optional[int] = None) -> bool:
    """Codes are unique within a contract regardless of letter case."""
    rows = conn.execute("SELECT code FROM test_cases WHERE contract_id = ? AND id IS NOT ?",
                        (contract_id, exclude_id))
    wanted = _code_key(code)
    return any(_code_key(row["code"]) == wanted for row in rows)


def insert_test_case(conn: sqlite3.Connection, tc: TestCase, user_id: int,
                     created: Optional[StoredTestCase] = None) -> StoredTestCase:
    """`created`: the case this one is a copy of; its author and creation time are kept."""
    stamp = now()
    author = ((created.created_by, created.created_at) if created is not None
              else (user_id, stamp))
    columns = (*_TC_COLUMNS, "created_by", "created_at", "updated_by", "updated_at")
    cursor = conn.execute(
        f"INSERT INTO test_cases ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        [*_test_case_values(tc), *author, user_id, stamp],
    )
    return get_test_case(conn, cursor.lastrowid)


def update_test_case(conn: sqlite3.Connection, tc: TestCase, user_id: int) -> StoredTestCase:
    columns = (*_TC_COLUMNS, "updated_by", "updated_at")
    assignments = ", ".join(f"{column} = ?" for column in columns)
    conn.execute(f"UPDATE test_cases SET {assignments}, revision = revision + 1 WHERE id = ?",
                 [*_test_case_values(tc), user_id, now(), tc.id])
    return get_test_case(conn, tc.id)


def delete_test_case(conn: sqlite3.Connection, test_case_id: int) -> None:
    get_test_case(conn, test_case_id)
    conn.execute("DELETE FROM test_cases WHERE id = ?", (test_case_id,))


# ---------------------------------------------------------------------- submissions

def json_safe(value: Any) -> Any:
    """Dev code can return anything; make it storable and sendable as strict JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return canonical_non_finite(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {json_safe(str(k)): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return json_safe(repr(value))


def _submission_data(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["report"] = json.loads(data["report"])
    data["summary"] = json.loads(data["summary"])
    if "extra_files" in data:
        data["extra_files"] = json.loads(data["extra_files"])
    return data


def insert_submission(conn: sqlite3.Connection, contract: Contract, language: str,
                      filename: str, source_code: str, report: RunReport,
                      user_id: Optional[int], extra_files: Optional[dict[str, str]] = None
                      ) -> Submission:
    values = {
        "contract_id": contract.id,
        "contract_version": contract.version,
        "language": language,
        "filename": filename,
        "created_at": now(),
        "submitted_by": user_id,
        "source_code": source_code,
        "extra_files": _dumps(extra_files or {}),
        "report": _dumps(json_safe(report.model_dump())),
        "summary": _dumps(report.summary),
    }
    cursor = conn.execute(
        f"INSERT INTO submissions ({', '.join(values)}) VALUES ({', '.join('?' * len(values))})",
        list(values.values()),
    )
    return get_submission(conn, cursor.lastrowid)


def list_submissions(conn: sqlite3.Connection, contract_id: int) -> list[Submission]:
    """Oldest first. Source code is not loaded."""
    rows = conn.execute(
        f"SELECT {_SUBMISSION_COLUMNS} FROM submissions WHERE contract_id = ? ORDER BY id",
        (contract_id,),
    )
    return [Submission.model_validate(_submission_data(r)) for r in rows]


def latest_submissions(conn: sqlite3.Connection, contract_id: int) -> list[Submission]:
    """The newest submission of each language, oldest first."""
    rows = conn.execute(
        f"SELECT {_SUBMISSION_COLUMNS} FROM submissions WHERE id IN "
        "(SELECT MAX(id) FROM submissions WHERE contract_id = ? GROUP BY language) ORDER BY id",
        (contract_id,),
    )
    return [Submission.model_validate(_submission_data(r)) for r in rows]


def get_submission(conn: sqlite3.Connection, submission_id: int) -> SubmissionDetail:
    row = _row_by_id(conn, f"SELECT {_SUBMISSION_COLUMNS}, source_code, extra_files FROM submissions "
                           "WHERE id = ?", submission_id, "lần nộp")
    return SubmissionDetail.model_validate(_submission_data(row))


# ------------------------------------------------------------------------- coverage

def save_coverage(conn: sqlite3.Connection, submission_id: int, report: CoverageReport) -> None:
    conn.execute("INSERT OR REPLACE INTO coverage (submission_id, data) VALUES (?, ?)",
                 (submission_id, _dumps(json_safe(report.model_dump(mode="json")))))


def get_coverage(conn: sqlite3.Connection, submission_id: int) -> CoverageReport:
    """404 for an unknown submission; `not_measured` when nothing was stored for it."""
    _row_by_id(conn, "SELECT id FROM submissions WHERE id = ?", submission_id, "lần nộp")
    row = conn.execute("SELECT data FROM coverage WHERE submission_id = ?",
                       (submission_id,)).fetchone()
    return CoverageReport() if row is None else CoverageReport.model_validate_json(row["data"])


# ------------------------------------------------------------------ users, sessions

_USER_COLUMNS = "users.id, username, display_name, roles, disabled"


def _user(row: sqlite3.Row) -> User:
    return User(id=row["id"], username=row["username"], display_name=row["display_name"],
                roles=json.loads(row["roles"]), disabled=bool(row["disabled"]))


def has_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def list_users(conn: sqlite3.Connection) -> list[User]:
    return [_user(r) for r in conn.execute(f"SELECT {_USER_COLUMNS} FROM users ORDER BY id")]


def get_user(conn: sqlite3.Connection, user_id: int) -> User:
    return _user(_row_by_id(conn, f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", user_id,
                            "tài khoản"))


def find_login(conn: sqlite3.Connection, username: str) -> Optional[tuple[User, str]]:
    """The account and its password hash, for verifying a password."""
    row = conn.execute(f"SELECT {_USER_COLUMNS}, password_hash FROM users WHERE username = ?",
                       (username,)).fetchone()
    return None if row is None else (_user(row), row["password_hash"])


def insert_user(conn: sqlite3.Connection, username: str, display_name: str,
                roles: list[str], password_hash: str) -> User:
    if find_login(conn, username) is not None:
        raise HTTPException(409, f"Tên đăng nhập '{username}' đã có người dùng")
    cursor = conn.execute(
        "INSERT INTO users (username, display_name, password_hash, roles, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (username, display_name, password_hash, _dumps(roles), now()))
    return get_user(conn, cursor.lastrowid)


def update_user(conn: sqlite3.Connection, user: User,
                password_hash: Optional[str] = None) -> User:
    """Writes name, roles and disabled; the password only when a new hash is given."""
    conn.execute("UPDATE users SET display_name = ?, roles = ?, disabled = ? WHERE id = ?",
                 (user.display_name, _dumps(user.roles), user.disabled, user.id))
    if password_hash is not None:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user.id))
    return get_user(conn, user.id)


def has_enabled_admin(conn: sqlite3.Connection) -> bool:
    return any("admin" in u.roles and not u.disabled for u in list_users(conn))


def insert_session(conn: sqlite3.Connection, token_hash: str, user_id: int,
                   expires_at: str) -> None:
    stamp = now()
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (stamp,))
    conn.execute("INSERT INTO sessions (token_hash, user_id, created_at, expires_at) "
                 "VALUES (?, ?, ?, ?)", (token_hash, user_id, stamp, expires_at))


def session_user(conn: sqlite3.Connection, token_hash: str) -> Optional[User]:
    """The enabled user of a session that has not expired."""
    row = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM sessions JOIN users ON users.id = sessions.user_id "
        "WHERE token_hash = ? AND expires_at > ? AND disabled = 0",
        (token_hash, now())).fetchone()
    return None if row is None else _user(row)


def delete_session(conn: sqlite3.Connection, token_hash: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def delete_sessions_of(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
