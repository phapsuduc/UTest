"""Login, sessions, roles, the two-person approval rule and the audit fields."""
from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ALL_ROLES, PASSWORD
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import accounts, admin_cli, auth, runners
from app import repository as repo
from app.db import connect, init_db
from app.main import app
from core.schema import RunReport, Status, TestResult as Result

BACKEND_DIR = Path(__file__).resolve().parents[1]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

CONTRACT = {
    "module": "tinh_toan", "languages": ["python"],
    "functions": [{"name": "tong", "returns": {"type": "int32"},
                   "params": [{"name": "a", "type": "int32"}]}],
}
CASE = {"code": "TC_1", "title": "Một", "function": "tong", "inputs": [1],
        "expected": {"value": 1}}


class PassingRunner:
    def run(self, source_code, contract, test_cases, time_limit_s=2.0, files=None):
        return RunReport(language="python", results=[
            Result(test_case_id=tc.id, code=tc.code, status=Status.PASS) for tc in test_cases])


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A running application with an empty database; the returned client is anonymous."""
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "auth.db"))
    monkeypatch.setattr(runners, "get_runner", lambda language: PassingRunner())
    with TestClient(app) as client:
        yield client


@pytest.fixture
def user(server, login):
    """`user(name, *roles)`: a new client signed in as that account."""
    def signed_in(name: str, *roles: str) -> TestClient:
        return login(TestClient(app), name, roles or ALL_ROLES)

    return signed_in


def sign_in(client, username, password=PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def user_id(client) -> int:
    return client.get("/api/auth/me").json()["id"]


def ok(response):
    assert response.status_code in (200, 204), response.text
    return response.json() if response.content else None


def approve(client, contract_id, role):
    revision = client.get(f"/api/contracts/{contract_id}").json()["revision"]
    return client.post(f"/api/contracts/{contract_id}/approve",
                       json={"role": role, "revision": revision})


def query(sql, *parameters):
    with connect() as conn:
        return [tuple(row) for row in conn.execute(sql, parameters)]


# ------------------------------------------------------------------------ passwords

def test_password_hashing():
    first, second = auth.hash_password("mật khẩu dài"), auth.hash_password("mật khẩu dài")
    assert first != second and first.startswith("scrypt$")
    assert "mật khẩu" not in first
    assert auth.verify_password("mật khẩu dài", first)
    assert auth.verify_password("mật khẩu dài", second)
    assert not auth.verify_password("mật khẩu dai", first)
    assert not auth.verify_password("\ud800", first)


@pytest.mark.parametrize("stored", [
    "", "plain text", "scrypt$1$2$3", "md5$16$8$1$QUJD$QUJD", "scrypt$x$8$1$QUJD$QUJD",
    "scrypt$15$8$1$QUJD$QUJD", "scrypt$16$8$1$!!!$QUJD", "scrypt$16$8$1$QUJD$",
    f"scrypt${2**40}$8$1$QUJD$QUJD",
])
def test_a_malformed_stored_hash_verifies_as_false(stored):
    assert auth.verify_password("anything", stored) is False


def test_the_real_parameters_work(monkeypatch):
    monkeypatch.undo()  # the cheap test settings
    stored = auth.hash_password("mat-khau-that")
    assert stored.startswith("scrypt$16384$8$5$")
    assert auth.verify_password("mat-khau-that", stored)


def test_parameters_come_from_the_stored_value(monkeypatch):
    old = auth.hash_password("mat-khau-cu")
    monkeypatch.setattr(auth, "SCRYPT_N", 2**5)
    assert auth.verify_password("mat-khau-cu", old)


# ---------------------------------------------------------------------------- login

def test_login_sets_a_protected_cookie_and_stores_only_a_hash(server, make_user):
    make_user("lan", ("tester",))
    response = sign_in(server, "  LAN ")
    assert response.status_code == 200, response.text
    assert response.json() == {"id": 1, "username": "lan", "display_name": "Lan",
                               "roles": ["tester"], "disabled": False}
    header = response.headers["set-cookie"].lower()
    assert header.startswith("utest_session_80=")
    for attribute in ("httponly", "samesite=strict", "path=/", "max-age=604800"):
        assert attribute in header
    assert "secure" not in header

    token = server.cookies["utest_session_80"]
    (stored,), = query("SELECT token_hash FROM sessions")
    assert token not in stored and len(stored) == 64
    assert ok(server.get("/api/auth/me"))["username"] == "lan"


def test_cookie_name_follows_the_port_and_secure_is_opt_in(server, make_user, monkeypatch):
    make_user("lan")
    monkeypatch.setenv("UTEST_COOKIE_SECURE", "1")
    client = TestClient(app, base_url="https://testserver:8443")
    response = sign_in(client, "lan")
    header = response.headers["set-cookie"].lower()
    assert header.startswith("utest_session_8443=") and "secure" in header
    assert client.get("/api/auth/me").status_code == 200


def test_wrong_unknown_and_disabled_look_the_same(server, make_user, caplog):
    make_user("lan")
    blocked = make_user("khoa", ("dev",))
    accounts.update_user(blocked.id, "Khoa", ["dev"], disabled=True)
    answers = [sign_in(server, "lan", "sai-mat-khau"), sign_in(server, "khong_co"),
               sign_in(server, "khoa"), sign_in(server, "lan", "x" * 100_000),
               sign_in(server, "Đức")]
    for response in answers:
        assert response.status_code == 401
        assert response.json() == {"detail": "Sai tên đăng nhập hoặc mật khẩu"}
        assert "set-cookie" not in response.headers
    surrogate = server.post("/api/auth/login", headers={"Content-Type": "application/json"},
                            content=json.dumps({"username": "\ud800", "password": "\ud800"}))
    assert surrogate.status_code == 401
    assert "sai-mat-khau" not in caplog.text and PASSWORD not in caplog.text


def test_invalid_login_bodies_do_not_echo_the_password(server, caplog):
    caplog.set_level(logging.DEBUG, logger="utest")
    response = server.post("/api/auth/login", json={"username": 5, "password": ["bi-mat-123"]})
    assert response.status_code == 422
    assert "bi-mat-123" not in response.text and "bi-mat-123" not in caplog.text


def test_repeated_failures_are_throttled(server, make_user, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth.throttle, "clock", lambda: clock[0])
    make_user("lan")
    make_user("tuan")
    for _ in range(5):
        assert sign_in(server, "lan", "sai-mat-khau").status_code == 401
    refused = sign_in(server, "LAN")                  # even the right password, any spelling
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "61"
    assert "Thử lại sau" in refused.json()["detail"]
    assert sign_in(server, "tuan").status_code == 200  # other accounts are not affected

    clock[0] += 59
    assert sign_in(server, "lan").status_code == 429   # refusals do not extend the block
    clock[0] += 1
    assert sign_in(server, "lan").status_code == 200


def test_login_cannot_throttle_the_password_change(server, make_user):
    make_user("alice")
    for _ in range(5):
        sign_in(server, "password:alice", "sai-mat-khau")
    sign_in(server, "alice")
    wrong = server.post("/api/auth/password", json={"current_password": "sai-mat-khau",
                                                    "new_password": "mat-khau-moi"})
    assert wrong.status_code != 429


def test_success_forgets_earlier_failures(server, make_user):
    make_user("lan")
    for _ in range(3):
        for _ in range(4):
            assert sign_in(server, "lan", "sai-mat-khau").status_code == 401
        assert sign_in(server, "lan").status_code == 200


def test_the_throttle_is_bounded():
    throttle = auth.Throttle(clock=lambda: 0.0)
    for number in range(throttle.MAX_KEYS + 50):
        throttle.attempt((f"user{number}", "10.0.0.1"))
    assert len(throttle._entries) == throttle.MAX_KEYS
    for _ in range(throttle.MAX_ATTEMPTS):
        throttle.attempt(("x", "10.0.0.1"))
    with pytest.raises(HTTPException) as refused:
        throttle.attempt(("x", "10.0.0.1"))
    assert refused.value.status_code == 429
    throttle.attempt(("x", "10.0.0.2"))              # per address


def test_status_says_whether_an_account_exists(server, make_user):
    assert ok(server.get("/api/auth/status")) == {"setup_required": True}
    make_user("lan")
    assert ok(server.get("/api/auth/status")) == {"setup_required": False}


# ------------------------------------------------------------------------- sessions

def test_logout_ends_only_this_session(user, server):
    first, second = user("lan"), user("lan")
    token = first.cookies["utest_session_80"]
    response = first.post("/api/auth/logout")
    assert response.status_code == 204
    assert 'utest_session_80=""' in response.headers["set-cookie"]
    assert first.get("/api/auth/me").status_code == 401
    replay = TestClient(app, cookies={"utest_session_80": token})
    assert replay.get("/api/auth/me").status_code == 401
    assert second.get("/api/auth/me").status_code == 200
    assert server.post("/api/auth/logout").status_code == 204  # nothing to end is fine


def test_sessions_expire_and_are_cleaned_up(user):
    client = user("lan")
    with connect(write=True) as conn:
        conn.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00+00:00'")
    response = client.get("/api/auth/me")
    assert response.status_code == 401
    assert response.json() == {"detail": "Bạn chưa đăng nhập hoặc phiên đã hết hạn"}
    ok(sign_in(client, "lan"))
    assert len(query("SELECT * FROM sessions")) == 1


def test_changing_the_password(user):
    here, elsewhere = user("lan"), user("lan")
    url = "/api/auth/password"
    wrong = here.post(url, json={"current_password": "sai-mat-khau",
                                 "new_password": "mat-khau-moi"})
    assert wrong.status_code == 422
    assert wrong.json()["detail"] == "Mật khẩu hiện tại không đúng"
    for bad in ("ngan", "x" * 129, "\ud800" * 9):
        response = here.post(url, content=json.dumps(
            {"current_password": PASSWORD, "new_password": bad}),
            headers={"Content-Type": "application/json"})
        assert response.status_code == 422, response.text
    assert elsewhere.get("/api/auth/me").status_code == 200

    old_token = here.cookies["utest_session_80"]
    changed = here.post(url, json={"current_password": PASSWORD, "new_password": "mat-khau-moi"})
    assert changed.status_code == 204
    assert here.cookies["utest_session_80"] != old_token
    assert here.get("/api/auth/me").status_code == 200
    assert elsewhere.get("/api/auth/me").status_code == 401
    assert sign_in(TestClient(app), "lan").status_code == 401
    assert sign_in(TestClient(app), "lan", "mat-khau-moi").status_code == 200


@pytest.mark.parametrize("change", [{"password": "mat-khau-moi"}, {"disabled": True}])
def test_admin_reset_or_disable_ends_the_sessions(user, change):
    admin, victim = user("sep", "admin"), user("lan", "tester")
    body = {"display_name": "Lan", "roles": ["tester"], "disabled": False, **change}
    ok(admin.put(f"/api/users/{user_id(victim)}", json=body))
    assert victim.get("/api/contracts").status_code == 401
    assert admin.get("/api/contracts").status_code == 200


def test_a_role_change_acts_on_the_next_request(user):
    admin, member = user("sep", "admin"), user("lan", "dev")
    assert member.post("/api/demo/seed").status_code == 403
    ok(admin.put(f"/api/users/{user_id(member)}", json={
        "display_name": "Lan", "roles": ["admin"], "disabled": False}))
    ok(member.post("/api/demo/seed"))


# --------------------------------------------------------------- every route, every role

ANY = set(ALL_ROLES)
PUBLIC = {("GET", "/api/auth/status"), ("POST", "/api/auth/login"),
          ("POST", "/api/auth/logout")}
# Mirrors section 3 of docs/AUTH_DESIGN.md. A new route must be added here.
MATRIX = {
    ("GET", "/api/auth/me"): ANY,
    ("POST", "/api/auth/password"): ANY,
    ("GET", "/api/users"): {"admin"},
    ("POST", "/api/users"): {"admin"},
    ("PUT", "/api/users/{user_id}"): {"admin"},
    ("GET", "/api/contracts"): ANY,
    ("POST", "/api/contracts"): {"tester", "dev"},
    ("GET", "/api/contracts/{contract_id}"): ANY,
    ("PUT", "/api/contracts/{contract_id}"): {"tester", "dev"},
    ("DELETE", "/api/contracts/{contract_id}"): {"admin", "tester"},
    ("POST", "/api/contracts/{contract_id}/approve"): {"tester", "dev"},
    ("POST", "/api/contracts/{contract_id}/new-version"): {"tester", "dev"},
    ("GET", "/api/contracts/{contract_id}/skeleton"): ANY,
    ("GET", "/api/contracts/{contract_id}/bva"): ANY,
    ("GET", "/api/contracts/{contract_id}/traceability"): ANY,
    ("GET", "/api/contracts/{contract_id}/testcases"): ANY,
    ("POST", "/api/contracts/{contract_id}/testcases"): {"tester"},
    ("PUT", "/api/testcases/{test_case_id}"): {"tester"},
    ("DELETE", "/api/testcases/{test_case_id}"): {"tester"},
    ("POST", "/api/contracts/{contract_id}/submissions"): {"dev"},
    ("GET", "/api/contracts/{contract_id}/submissions"): ANY,
    ("GET", "/api/submissions/{submission_id}"): ANY,
    ("GET", "/api/submissions/{submission_id}/coverage"): ANY,
    ("GET", "/api/contracts/{contract_id}/testcases.xlsx"): ANY,
    ("GET", "/api/contracts/{contract_id}/testcases-template.xlsx"): ANY,
    ("POST", "/api/contracts/{contract_id}/testcases/import"): {"tester"},
    ("GET", "/api/submissions/{submission_id}/report.xlsx"): ANY,
    ("POST", "/api/demo/seed"): {"admin"},
}


def operations() -> list[tuple[str, str]]:
    # From the OpenAPI description: app.routes holds wrappers for included routers.
    found = [(method.upper(), path) for path, item in app.openapi()["paths"].items()
             for method in item if path.startswith("/api/")]
    assert len(found) >= len(MATRIX) + len(PUBLIC)
    return found


def call(client, method, path, role="tester"):
    url = path
    for name in ("contract_id", "test_case_id", "submission_id", "user_id"):
        url = url.replace("{" + name + "}", "999999")
    body = None
    if path.endswith("/approve"):
        body = {"role": role if role != "admin" else "tester", "revision": 1}
    return client.request(method, url, json=body)


def test_the_matrix_lists_every_route():
    assert set(operations()) == set(MATRIX) | PUBLIC


def test_every_route_but_the_public_ones_needs_a_session(server):
    forged = TestClient(app, cookies={"utest_session_80": "khong-phai-phien-that"})
    for method, path in operations():
        if (method, path) in PUBLIC:
            continue
        for client in (server, forged):
            response = call(client, method, path)
            assert response.status_code == 401, (method, path, response.text)
            assert response.json() == {"detail": "Bạn chưa đăng nhập hoặc phiên đã hết hạn"}


@pytest.mark.parametrize("role", ALL_ROLES)
def test_each_role_alone_can_do_exactly_what_the_matrix_says(user, role):
    client = user(f"chi_{role}", role)
    for (method, path), allowed in MATRIX.items():
        response = call(client, method, path, role)
        if role in allowed:
            assert response.status_code not in (401, 403), (method, path, response.text)
        else:
            assert response.status_code == 403, (method, path, response.text)
            assert isinstance(response.json()["detail"], str)


def test_permission_is_checked_before_anything_else(user):
    dev = user("lan", "dev")
    contract_id = ok(dev.post("/api/contracts", json=CONTRACT))["id"]
    # Would be 422 (invalid) and 404 (unknown id) for somebody who is allowed to try.
    assert dev.post(f"/api/contracts/{contract_id}/testcases", json={}).status_code == 403
    assert dev.put("/api/testcases/999999", json=CASE).status_code == 403


# ------------------------------------------------------------------------- approval

def make_draft(client) -> int:
    return ok(client.post("/api/contracts", json=CONTRACT))["id"]


def test_two_different_people_lock_a_contract(user):
    lan, tuan = user("lan", "tester"), user("tuan", "dev")
    contract_id = make_draft(lan)

    first = ok(approve(lan, contract_id, "tester"))
    assert first["tester_approver_id"] == user_id(lan)
    assert first["tester_approver_name"] == "Lan" and first["tester_approved_at"]
    assert first["status"] == "draft" and first["dev_approver_id"] is None

    locked = ok(approve(tuan, contract_id, "dev"))
    assert locked["status"] == "locked"
    assert locked["dev_approver_id"] == user_id(tuan)
    assert locked["dev_approver_name"] == "Tuan" and locked["dev_approved_at"]
    assert locked["tester_approver_name"] == "Lan"
    assert ok(lan.get(f"/api/contracts/{contract_id}")) == locked


@pytest.mark.parametrize("roles, side, name", [
    (("tester",), "dev", "Dev"), (("dev",), "tester", "Tester"),
    (("admin",), "tester", "Tester"), (("admin",), "dev", "Dev"),
])
def test_approving_needs_that_role(user, roles, side, name):
    author = user("lan", "tester")
    contract_id = make_draft(author)
    response = approve(user("khac", *roles), contract_id, side)
    assert response.status_code == 403
    assert response.json()["detail"] == f"Tài khoản của bạn không có vai {name}"


@pytest.mark.parametrize("first, second", [("tester", "dev"), ("dev", "tester")])
def test_one_person_cannot_approve_both_sides(user, first, second):
    both = user("lan", "tester", "dev")
    contract_id = make_draft(both)
    ok(approve(both, contract_id, first))
    response = approve(both, contract_id, second)
    assert response.status_code == 403
    assert response.json()["detail"] \
        == "Người duyệt Tester và người duyệt Dev phải là hai người khác nhau"
    assert ok(both.get(f"/api/contracts/{contract_id}"))["status"] == "draft"


def test_the_first_approver_stays_on_record(user):
    lan, minh = user("lan", "tester"), user("minh", "tester")
    contract_id = make_draft(lan)
    first = ok(approve(lan, contract_id, "tester"))
    again = ok(approve(minh, contract_id, "tester"))
    assert again == first  # nothing written, the revision is unchanged


def test_changing_the_content_withdraws_approvals_and_names(user):
    lan, tuan = user("lan", "tester"), user("tuan", "dev")
    contract_id = make_draft(lan)
    approved = ok(approve(lan, contract_id, "tester"))

    same = ok(tuan.put(f"/api/contracts/{contract_id}",
                       json={**CONTRACT, "revision": approved["revision"]}))
    assert same["tester_approver_id"] == user_id(lan)
    changed = ok(tuan.put(f"/api/contracts/{contract_id}", json={
        **CONTRACT, "module": "khac", "revision": same["revision"]}))
    assert not changed["approved_by_tester"]
    for side in ("tester", "dev"):
        for field in ("approver_id", "approver_name", "approved_at"):
            assert changed[f"{side}_{field}"] is None
    # The same person may now take the other side: no approval is left on record.
    ok(approve(lan, contract_id, "tester"))


def test_removing_a_role_does_not_undo_an_approval(user):
    admin, lan, tuan = user("sep", "admin"), user("lan", "tester"), user("tuan", "dev")
    contract_id = make_draft(lan)
    ok(approve(lan, contract_id, "tester"))
    ok(admin.put(f"/api/users/{user_id(lan)}", json={
        "display_name": "Lan", "roles": ["dev"], "disabled": True}))
    assert ok(approve(tuan, contract_id, "dev"))["status"] == "locked"


# ---------------------------------------------------------------------- audit fields

FORGED = {"created_by": 99, "created_by_name": "Giả", "created_at": "1999-01-01",
          "updated_by": 99, "updated_by_name": "Giả", "updated_at": "1999-01-01",
          "tester_approver_id": 99, "tester_approver_name": "Giả", "dev_approver_id": 99,
          "submitted_by": 99}


def stamps(item) -> tuple:
    return item["created_by"], item["created_by_name"], item["updated_by"], item["updated_by_name"]


def test_contract_audit_fields(user):
    lan, tuan = user("lan", "tester"), user("tuan", "dev")
    created = ok(lan.post("/api/contracts", json={**CONTRACT, **FORGED}))
    assert stamps(created) == (1, "Lan", 1, "Lan")
    assert created["created_at"] == created["updated_at"] > "2026"
    assert created["tester_approver_id"] is None and created["dev_approver_id"] is None

    changed = ok(tuan.put(f"/api/contracts/{created['id']}", json={
        **CONTRACT, **FORGED, "revision": created["revision"]}))
    assert stamps(changed) == (1, "Lan", 2, "Tuan")
    assert changed["created_at"] == created["created_at"]
    assert changed["tester_approver_id"] is None

    approved = ok(approve(lan, created["id"], "tester"))
    assert stamps(approved) == (1, "Lan", 2, "Tuan")  # an approval is not an edit
    ok(approve(tuan, created["id"], "dev"))

    version = ok(tuan.post(f"/api/contracts/{created['id']}/new-version"))
    assert stamps(version) == (2, "Tuan", 2, "Tuan")
    assert version["tester_approver_id"] is None and version["dev_approver_id"] is None


def test_test_case_and_submission_audit_fields(user):
    lan, minh, tuan = user("lan", "tester"), user("minh", "tester"), user("tuan", "dev")
    contract_id = make_draft(lan)
    url = f"/api/contracts/{contract_id}/testcases"
    created = ok(lan.post(url, json={**CASE, **FORGED}))
    assert stamps(created) == (1, "Lan", 1, "Lan") and created["created_at"] > "2026"

    changed = ok(minh.put(f"/api/testcases/{created['id']}",
                          json={**created, **FORGED, "title": "Sửa"}))
    assert stamps(changed) == (1, "Lan", 2, "Minh")
    assert changed["created_at"] == created["created_at"]
    assert ok(lan.get(url)) == [changed]

    ok(approve(lan, contract_id, "tester"))
    ok(approve(tuan, contract_id, "dev"))
    submission = ok(tuan.post(f"/api/contracts/{contract_id}/submissions",
                              files={"file": ("a.py", b"pass")},
                              data={"language": "python", "submitted_by": "99"}))
    assert (submission["submitted_by"], submission["submitted_by_name"]) == (3, "Tuan")
    listed, = ok(lan.get(f"/api/contracts/{contract_id}/submissions"))
    assert listed == submission
    detail = ok(lan.get(f"/api/submissions/{submission['id']}"))
    assert detail["submitted_by_name"] == "Tuan" and detail["source_code"] == "pass"

    version = ok(tuan.post(f"/api/contracts/{contract_id}/new-version"))
    copy, = ok(lan.get(f"/api/contracts/{version['id']}/testcases"))
    assert stamps(copy) == (1, "Lan", 3, "Tuan")
    assert copy["created_at"] == created["created_at"]


def test_seed_records_the_administrator(user):
    admin = user("sep", "admin")
    contract = ok(admin.post("/api/demo/seed"))
    assert stamps(contract) == (1, "Sep", 1, "Sep")
    assert contract["status"] == "draft"           # nobody has approved it
    assert not contract["approved_by_tester"] and not contract["approved_by_dev"]
    assert contract["tester_approver_id"] is None and contract["dev_approver_id"] is None
    cases = ok(admin.get(f"/api/contracts/{contract['id']}/testcases"))
    assert all(stamps(tc) == (1, "Sep", 1, "Sep") for tc in cases)


def import_workbook(client, contract_id, content, mode):
    return ok(client.post(f"/api/contracts/{contract_id}/testcases/import",
                          params={"mode": mode},
                          files={"file": ("tc.xlsx", content, XLSX)}))


def test_excel_import_is_audited_and_unchanged_rows_stay_unchanged(user):
    lan, minh = user("lan", "tester"), user("minh", "tester")
    contract_id = make_draft(lan)
    url = f"/api/contracts/{contract_id}/testcases"
    ok(lan.post(url, json={**CASE, "needs_review": True}))
    ok(lan.post(url, json={**CASE, "code": "TC_2"}))
    exported = minh.get(f"/api/contracts/{contract_id}/testcases.xlsx")
    assert exported.status_code == 200

    again = import_workbook(minh, contract_id, exported.content, "commit")
    assert (again["unchanged"], again["updated"], again["created"]) == (2, 0, 0)
    before = ok(lan.get(url))
    assert before[0]["needs_review"] and stamps(before[0]) == (1, "Lan", 1, "Lan")

    workbook = load_workbook(io.BytesIO(exported.content))
    sheet = workbook["Test Cases"]
    sheet["B3"] = "Sửa trong Excel"
    sheet.append([("TC_3" if cell.column == 1 else cell.value) for cell in sheet[3]])
    buffer = io.BytesIO()
    workbook.save(buffer)
    result = import_workbook(minh, contract_id, buffer.getvalue(), "commit")
    assert (result["unchanged"], result["updated"], result["created"]) == (1, 1, 1)
    first, second, third = ok(lan.get(url))
    assert stamps(first) == (1, "Lan", 1, "Lan")
    assert stamps(second) == (1, "Lan", 2, "Minh")
    assert stamps(third) == (2, "Minh", 2, "Minh")


def test_excel_import_is_for_testers_only(user):
    lan, tuan = user("lan", "tester"), user("tuan", "dev")
    contract_id = make_draft(lan)
    template = tuan.get(f"/api/contracts/{contract_id}/testcases-template.xlsx")
    assert template.status_code == 200
    for mode in ("preview", "commit"):
        response = tuan.post(f"/api/contracts/{contract_id}/testcases/import",
                             params={"mode": mode},
                             files={"file": ("tc.xlsx", template.content, XLSX)})
        assert response.status_code == 403


def test_deletes_and_account_changes_are_logged(user, caplog):
    caplog.set_level(logging.WARNING, logger="utest.audit")
    admin, lan = user("sep", "admin"), user("lan", "tester")
    contract_id = make_draft(lan)
    tc = ok(lan.post(f"/api/contracts/{contract_id}/testcases", json=CASE))
    ok(lan.delete(f"/api/testcases/{tc['id']}"))
    ok(admin.delete(f"/api/contracts/{contract_id}"))
    ok(admin.post("/api/users", json={
        "username": "moi", "display_name": "Mới", "roles": ["dev"], "password": "mat-khau-moi"}))
    messages = [r.getMessage() for r in caplog.records if r.name == "utest.audit"]
    assert f"user 2 deleted test case {tc['id']}" in messages
    assert f"user 1 deleted contract {contract_id}" in messages
    assert any(m.startswith("user 1 created account 3") for m in messages)
    assert "mat-khau-moi" not in caplog.text


# ---------------------------------------------------------------------------- users

def new_user(**changes) -> dict:
    return {"username": "moi", "display_name": "Người mới", "roles": ["dev"],
            "password": "mat-khau-moi", **changes}


def test_account_management(user):
    admin = user("sep", "admin")
    created = ok(admin.post("/api/users", json=new_user(
        username="  Moi.Nguoi ", roles=["dev", "tester", "dev"])))
    assert created == {"id": 2, "username": "moi.nguoi", "display_name": "Người mới",
                       "roles": ["tester", "dev"], "disabled": False}
    assert sign_in(TestClient(app), "moi.nguoi", "mat-khau-moi").status_code == 200

    taken = admin.post("/api/users", json=new_user(username="MOI.NGUOI"))
    assert taken.status_code == 409 and "đã có người dùng" in taken.json()["detail"]

    updated = ok(admin.put("/api/users/2", json={
        "display_name": " Tên khác ", "roles": ["admin"], "disabled": False}))
    assert updated["display_name"] == "Tên khác" and updated["roles"] == ["admin"]
    assert sign_in(TestClient(app), "moi.nguoi", "mat-khau-moi").status_code == 200

    listing = admin.get("/api/users")
    assert [u["username"] for u in listing.json()] == ["sep", "moi.nguoi"]
    assert "scrypt" not in listing.text and "password" not in listing.text
    assert admin.put("/api/users/999", json=updated).status_code == 404
    assert admin.put(f"/api/users/{10**30}", json=updated).status_code == 404
    assert admin.delete("/api/users/2").status_code == 405  # accounts are never deleted


@pytest.mark.parametrize("change, fragment", [
    ({"username": "ab"}, "tên đăng nhập"),
    ({"username": "x" * 33}, "tên đăng nhập"),
    ({"username": "có dấu"}, "tên đăng nhập"),
    ({"display_name": "  "}, "tên hiển thị"),
    ({"display_name": "x" * 81}, "tên hiển thị"),
    ({"display_name": "a\nb"}, "tên hiển thị"),
    ({"display_name": "a\ud800"}, "tên hiển thị"),
    ({"roles": []}, "ít nhất một vai"),
    ({"roles": ["boss"]}, "roles"),
    ({"password": "1234567"}, "từ 8 đến 128"),
    ({"password": "x" * 129}, "từ 8 đến 128"),
    ({"username": "trungnhau", "password": "TrungNhau"}, "trùng tên đăng nhập"),
])
def test_invalid_accounts_are_rejected(user, change, fragment):
    admin = user("sep", "admin")
    response = admin.post("/api/users", content=json.dumps(new_user(**change)),
                          headers={"Content-Type": "application/json"})
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]
    assert len(ok(admin.get("/api/users"))) == 1


@pytest.mark.parametrize("change", [{"disabled": True}, {"roles": ["tester"]}])
def test_the_last_administrator_cannot_be_removed(user, change):
    admin = user("sep", "admin")
    body = {"display_name": "Sep", "roles": ["admin"], "disabled": False, **change}
    response = admin.put("/api/users/1", json=body)
    assert response.status_code == 409
    assert "quản trị" in response.json()["detail"]
    assert ok(admin.get("/api/auth/me"))["roles"] == ["admin"]  # session and role intact

    ok(admin.post("/api/users", json=new_user(roles=["admin"])))
    ok(admin.put("/api/users/1", json=body))


def test_login_is_covered_by_the_origin_check(server, make_user):
    make_user("lan")
    response = server.post("/api/auth/login", headers={"Origin": "http://localhost:5173"},
                           json={"username": "lan", "password": PASSWORD})
    assert response.status_code == 403 and "set-cookie" not in response.headers


# ------------------------------------------------------------------------ migration

def test_database_from_before_login_is_upgraded(tmp_path, monkeypatch, caplog):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
    CREATE TABLE contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, module TEXT NOT NULL,
        version INTEGER NOT NULL, status TEXT NOT NULL, languages TEXT NOT NULL,
        functions TEXT NOT NULL, approved_by_tester INTEGER NOT NULL DEFAULT 0,
        approved_by_dev INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 1);
    INSERT INTO contracts (module, version, status, languages, functions,
                           approved_by_tester, approved_by_dev, revision) VALUES
        ('a', 1, 'draft',  '["python"]', '[]', 1, 0, 4),
        ('b', 1, 'draft',  '["python"]', '[]', 0, 1, 1),
        ('c', 1, 'draft',  '["python"]', '[]', 0, 0, 2),
        ('d', 1, 'locked', '["python"]', '[]', 1, 1, 7);
    """)
    conn.close()
    monkeypatch.setenv("UTEST_DB", str(db))

    init_db()
    assert "approvals of 2 draft contract(s) were reset" in caplog.text
    init_db()  # a second start changes nothing
    rows = query("SELECT module, approved_by_tester, approved_by_dev, revision, created_by, "
                 "tester_approver_id FROM contracts ORDER BY id")
    assert rows == [("a", 0, 0, 5, None, None), ("b", 0, 0, 2, None, None),
                    ("c", 0, 0, 2, None, None), ("d", 1, 1, 7, None, None)]
    for table, column in (("test_cases", "updated_by"), ("submissions", "submitted_by"),
                          ("users", "password_hash"), ("sessions", "token_hash")):
        assert column in [r[1] for r in query(f"PRAGMA table_info({table})")]

    # An approval given after the upgrade is not reset by the next start.
    with connect(write=True) as conn:
        conn.execute("UPDATE contracts SET approved_by_tester = 1 WHERE module = 'a'")
    init_db()
    assert query("SELECT approved_by_tester FROM contracts WHERE module = 'a'") == [(1,)]
    with TestClient(app) as client:
        accounts.create_user("lan", "Lan", ["dev"], "mat-khau-moi")
        ok(sign_in(client, "lan", "mat-khau-moi"))
        locked = ok(client.get("/api/contracts/4"))
        assert locked["status"] == "locked" and locked["created_by_name"] is None


# --------------------------------------------------------------------- command line

@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "cli.db"))

    def run(*argv, stdin: bytes = b""):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin), "utf-8"))
        return admin_cli.run(list(argv))

    return run


def test_cli_create_list_and_reset(cli, capsys):
    secret = "mật-khẩu-rất-dài"
    piped = ("﻿" + secret + "\r\n").encode("utf-8")  # as PowerShell sends it
    assert cli("create-user", "Sep", "--roles", "admin, tester", "--display", "Sếp",
               "--password-stdin", stdin=piped) == 0
    (stored,), = query("SELECT password_hash FROM users")
    assert auth.verify_password(secret, stored)
    assert cli("list-users") == 0
    output = capsys.readouterr().out
    assert "sep" in output and "admin,tester" in output and "Sếp" in output
    assert secret not in output and "scrypt" not in output

    assert cli("create-user", "sep", "--roles", "dev", "--password-stdin",
               stdin=b"mat-khau-khac\n") == 1
    assert cli("create-user", "ai", "--roles", "dev", "--password-stdin", stdin=b"x\n") == 1
    assert "LỖI" in capsys.readouterr().err

    user = accounts.update_user(1, "Sếp", ["admin"], disabled=False)
    with connect(write=True) as conn:
        auth.start_session(conn, user.id)
        conn.execute("UPDATE users SET disabled = 1")
    assert cli("reset-password", "SEP", "--password-stdin", stdin=b"mat-khau-moi\n") == 0
    (stored, disabled), = query("SELECT password_hash, disabled FROM users")
    assert auth.verify_password("mat-khau-moi", stored) and not disabled
    assert query("SELECT * FROM sessions") == []
    assert cli("reset-password", "khong_co", "--password-stdin", stdin=b"mat-khau-moi\n") == 1


def test_cli_takes_no_password_argument(cli):
    with pytest.raises(SystemExit):
        cli("create-user", "sep", "--roles", "admin", "--password", "mat-khau-moi")


@pytest.mark.parametrize("extra, roles", [("", ["admin"]),
                                          ("tester, dev", ["admin", "tester", "dev"])])
def test_ensure_admin_creates_the_first_account(cli, monkeypatch, extra, roles):
    answers = iter(["", extra, "Quản trị"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda prompt: "mat-khau-moi")
    assert cli("ensure-admin") == 0
    with connect() as conn:
        account, = repo.list_users(conn)
    assert (account.username, account.display_name, account.roles) == ("admin", "Quản trị", roles)

    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked again"))
    assert cli("ensure-admin") == 0


def test_ensure_admin_retries_and_gives_up(cli, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    monkeypatch.setattr(admin_cli.getpass, "getpass", lambda prompt: "ngan")
    assert cli("ensure-admin") == 1
    assert capsys.readouterr().err.count("từ 8 đến 128") == 3
    assert query("SELECT * FROM users") == []


def test_ensure_admin_without_a_keyboard_exits_cleanly(tmp_path):
    """The real thing, as an unattended start would run it."""
    environment = {**os.environ, "UTEST_DB": str(tmp_path / "auto.db"),
                   "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run(
        [sys.executable, "-m", "app.admin_cli", "ensure-admin"], cwd=BACKEND_DIR,
        stdin=subprocess.DEVNULL, capture_output=True, env=environment, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "chưa tạo tài khoản" in done.stderr.decode("utf-8")


# --------------------------------------------------------- password change throttling

def change(client, current=PASSWORD, new="mat-khau-moi", **kwargs):
    return client.post("/api/auth/password",
                       json={"current_password": current, "new_password": new}, **kwargs)


def test_wrong_current_passwords_are_throttled(user, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(auth.throttle, "clock", lambda: clock[0])
    client = user("lan")
    for _ in range(5):
        assert change(client, current="sai-mat-khau").status_code == 422
    refused = change(client)                          # the right password has to wait too
    assert refused.status_code == 429
    assert refused.json()["detail"].startswith("Nhập sai mật khẩu hiện tại quá nhiều lần")
    assert refused.headers["retry-after"] == "61"
    # Counted apart from logins: the owner can still sign in, others can change theirs.
    assert sign_in(TestClient(app), "lan").status_code == 200
    assert change(user("tuan")).status_code == 204
    clock[0] += 60
    assert change(client).status_code == 204


def test_a_correct_current_password_forgets_earlier_failures(user):
    client = user("lan")
    for round_number in range(3):
        for _ in range(4):
            assert change(client, current="sai-mat-khau").status_code == 422
        current = PASSWORD if round_number == 0 else f"mat-khau-moi-{round_number - 1}"
        assert change(client, current, f"mat-khau-moi-{round_number}").status_code == 204


def test_the_new_password_must_differ(user):
    here, elsewhere = user("lan"), user("lan")
    response = change(here, new=PASSWORD)
    assert response.status_code == 422
    assert response.json()["detail"] == "Mật khẩu mới phải khác mật khẩu hiện tại"
    assert "set-cookie" not in response.headers
    assert elsewhere.get("/api/auth/me").status_code == 200


# --------------------------------------------------------- X-Forwarded-For

def spoofed(number: int) -> dict:
    return {"X-Forwarded-For": f"10.9.8.{number}"}


def test_a_forwarded_header_does_not_reset_the_login_throttle(server, make_user):
    make_user("lan")
    answers = [server.post("/api/auth/login", headers=spoofed(number),
                           json={"username": "lan", "password": "sai-mat-khau"}).status_code
               for number in range(9)]
    assert answers == [401] * 5 + [429] * 4


def test_the_throttle_holds_when_the_server_rewrites_the_address(tmp_path, monkeypatch,
                                                                 make_user):
    """uvicorn's default: a request from 127.0.0.1 takes its address from the header."""
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "proxy.db"))
    proxied = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")
    with TestClient(app):
        make_user("lan")
        client = TestClient(proxied, client=("127.0.0.1", 50000))
        answers = [client.post("/api/auth/login", headers=spoofed(number),
                               json={"username": "lan", "password": "sai-mat-khau"}).status_code
                   for number in range(9)]
        assert answers == [401] * 5 + [429] * 4
        # A request without the header shares the same count.
        assert TestClient(app).post("/api/auth/login", json={
            "username": "lan", "password": "sai-mat-khau"}).status_code == 429


def test_alternating_the_forwarded_header_does_not_add_guesses(server, make_user):
    make_user("lan")
    body = {"username": "lan", "password": "sai-mat-khau"}
    answers = [server.post("/api/auth/login", json=body,
                           headers=spoofed(n) if n % 2 else None).status_code
               for n in range(9)]
    assert answers == [401] * 5 + [429] * 4


def test_a_forwarded_header_does_not_reset_the_password_throttle(user):
    client = user("lan")
    answers = [change(client, current="sai-mat-khau", headers=spoofed(number)).status_code
               for number in range(9)]
    assert answers == [422] * 5 + [429] * 4
