"""API tests. The language runners are replaced by a fake, so these do not depend on them."""
from __future__ import annotations

import copy
import json
import math
import sqlite3
import struct
import sys
import unicodedata
from functools import partial
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app import main as app_main  # noqa: E402
from app import repository as repo  # noqa: E402
from app import runners  # noqa: E402
from app.db import connect  # noqa: E402
from app.main import app  # noqa: E402
from runner.base import Runner  # noqa: E402
from core.schema import (ARRAY_TYPES, INT_RANGES, SCALAR_TYPES, CoverageReport,  # noqa: E402
                         RunReport, Status, TestResult as Result)

SAMPLES = BACKEND_DIR.parent / "samples"

CONTRACT = {
    "module": "tinh_toan",
    "languages": ["python", "cpp"],
    "functions": [
        {
            "name": "tinh_tong",
            "params": [
                {"name": "a", "type": "int", "min": -1000, "max": 1000},
                {"name": "b", "type": "int", "min": -1000, "max": 1000},
            ],
            "returns": {"type": "int"},
        },
        {
            "name": "chia",
            "params": [{"name": "a", "type": "double"}, {"name": "b", "type": "double"}],
            "returns": {"type": "double"},
        },
    ],
}


class FakeRunner:
    """Stands in for a language runner and records what the API handed to it."""

    def __init__(self):
        self.calls: list[dict] = []
        self.statuses: dict[str, Status] = {}
        self.actual = None
        self.error: Exception | None = None
        self.report: dict = {}                       # extra RunReport fields
        self.coverage_calls: list[dict] = []
        self.coverage = CoverageReport(status="measured", tool="fake", lines_total=2,
                                       lines_covered=1)
        self.coverage_error: Exception | None = None

    def generate_skeleton(self, contract):
        return f"# skeleton of {contract.module}\n"

    def run(self, source_code, contract, test_cases, time_limit_s=2.0, files=None):
        if self.error:
            raise self.error
        self.calls.append({"source": source_code, "contract": contract, "files": files,
                           "codes": [tc.code for tc in test_cases],
                           "inputs": [tc.inputs for tc in test_cases]})
        return RunReport(language=self.language, **self.report, results=[
            Result(test_case_id=tc.id, code=tc.code, actual=self.actual,
                       status=self.statuses.get(tc.code, Status.PASS))
            for tc in test_cases
        ])

    def measure_coverage(self, source_code, contract, test_cases, report, time_limit_s=2.0, files=None):
        self.coverage_calls.append({"source": source_code, "module": contract.module,
                                    "cases": [(tc.code, tc.inputs) for tc in test_cases],
                                    "report": report.model_copy(deep=True)})
        if self.coverage_error:
            raise self.coverage_error
        return self.coverage


@pytest.fixture
def runner(monkeypatch):
    fake = FakeRunner()

    def fake_get_runner(language):
        fake.language = language
        return fake

    monkeypatch.setattr(runners, "get_runner", fake_get_runner)
    return fake


@pytest.fixture
def client(tmp_path, monkeypatch, runner, login_team):
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "sub" / "test.db"))
    with TestClient(app) as test_client:
        yield login_team(test_client)  # see conftest.py


# --------------------------------------------------------------------------- helpers

def make_contract(client, **overrides) -> dict:
    response = client.post("/api/contracts", json={**copy.deepcopy(CONTRACT), **overrides})
    assert response.status_code == 200, response.text
    return response.json()


def approve(client, contract_id, role, revision=None):
    """Approves what is currently stored unless a revision is given. The dev side is a
    second person (`client.dev`)."""
    if revision is None:
        revision = client.get(f"/api/contracts/{contract_id}").json()["revision"]
    return (client.dev if role == "dev" else client).post(f"/api/contracts/{contract_id}/approve",
                       json={"role": role, "revision": revision})


def lock(client, contract_id) -> dict:
    for role in ("tester", "dev"):
        response = approve(client, contract_id, role)
        assert response.status_code == 200, response.text
    return response.json()


def put_contract(client, contract_id, content, revision=None):
    if revision is None:
        revision = client.get(f"/api/contracts/{contract_id}").json()["revision"]
    return client.put(f"/api/contracts/{contract_id}", json={**content, "revision": revision})


def put_case(client, stored, **changes):
    """Saves changes on top of the revision in `stored`."""
    return client.put(f"/api/testcases/{stored['id']}", json={**stored, **changes})


def case(code="TC_001", function="tinh_tong", inputs=(1, 2), expected=3, **extra) -> dict:
    return {"code": code, "title": code, "function": function, "inputs": list(inputs),
            "expected": {"kind": "value", "value": expected}, **extra}


def add_case(client, contract_id, **kwargs) -> dict:
    response = client.post(f"/api/contracts/{contract_id}/testcases", json=case(**kwargs))
    assert response.status_code == 200, response.text
    return response.json()


def submit(client, contract_id, language="python", content=b"def tinh_tong(a, b): ...\n",
           filename="tinh_toan.py"):
    return client.post(f"/api/contracts/{contract_id}/submissions",
                       files={"file": (filename, content)}, data={"language": language})


# -------------------------------------------------------------------------- contracts

def test_create_ignores_server_controlled_fields(client):
    created = make_contract(client, id=99, status="locked",
                            approved_by_tester=True, approved_by_dev=True)
    assert created["id"] == 1
    assert (created["revision"], created["next_version"]) == (1, 2)
    assert created["status"] == "draft"
    assert not created["approved_by_tester"] and not created["approved_by_dev"]
    assert client.get("/api/contracts").json() == [created]
    assert client.get("/api/contracts/1").json() == created


def test_unknown_ids_are_404(client):
    assert client.get("/api/contracts/5").status_code == 404
    assert client.get("/api/contracts/5/testcases").status_code == 404
    assert client.get("/api/contracts/5/submissions").status_code == 404
    assert client.get("/api/contracts/5/traceability").status_code == 404
    assert client.post("/api/contracts/5/testcases", json=case()).status_code == 404
    assert client.put("/api/testcases/5", json=case()).status_code == 404
    assert client.delete("/api/testcases/5").status_code == 404
    assert client.get("/api/submissions/5").status_code == 404
    assert submit(client, 5).status_code == 404


@pytest.mark.parametrize("change, fragment", [
    ({"module": "../evil"}, "không hợp lệ"),
    ({"functions": CONTRACT["functions"] * 2}, "nhiều lần"),
    ({"functions": [{"name": "f", "returns": {"type": "int"},
                     "params": [{"name": "a", "type": "void"}]}]}, "kiểu 'void'"),
    ({"functions": [{"name": "f", "returns": {"type": "int"},
                     "params": [{"name": "a", "type": "int", "min": 5, "max": 1}]}]},
     "min lớn hơn max"),
    ({"languages": ["java"]}, "languages"),
])
def test_invalid_contract_is_rejected(client, change, fragment):
    response = client.post("/api/contracts", json={**CONTRACT, **change})
    assert response.status_code == 422
    assert fragment in response.json()["detail"]


def test_lifecycle_draft_approve_lock(client):
    contract_id = make_contract(client)["id"]

    edited = put_contract(client, contract_id, {**CONTRACT, "module": "may_tinh"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["module"] == "may_tinh" and edited.json()["revision"] == 2

    first = approve(client, contract_id, "tester").json()
    assert first["approved_by_tester"] and first["status"] == "draft" and first["revision"] == 3
    again = approve(client, contract_id, "tester").json()
    assert again["status"] == "draft"

    locked = approve(client, contract_id, "dev").json()
    assert locked["status"] == "locked" and locked["approved_by_dev"]

    refused = put_contract(client, contract_id, CONTRACT)
    assert refused.status_code == 409 and "đã chốt" in refused.json()["detail"]
    assert client.get(f"/api/contracts/{contract_id}").json() == locked
    assert approve(client, contract_id, "dev").json() == locked  # no write, no new revision
    assert approve(client, contract_id, "boss").status_code == 422


def test_editing_a_draft_withdraws_approvals(client):
    contract_id = make_contract(client)["id"]
    approve(client, contract_id, "tester")

    unchanged = put_contract(client, contract_id, CONTRACT).json()
    assert unchanged["approved_by_tester"]

    # The client cannot grant approvals or lock through PUT either.
    changed = put_contract(client, contract_id, {**CONTRACT, "module": "khac", "status": "locked",
                                                 "approved_by_dev": True}).json()
    assert changed["status"] == "draft"
    assert not changed["approved_by_tester"] and not changed["approved_by_dev"]


def test_empty_contract_cannot_be_approved(client):
    contract_id = make_contract(client, functions=[])["id"]
    assert approve(client, contract_id, "dev").status_code == 422


def test_new_version_copies_test_cases_for_review(client):
    original = lock(client, make_contract(client)["id"])
    add_case(client, original["id"], code="TC_A")
    add_case(client, original["id"], code="TC_B")

    draft = client.post(f"/api/contracts/{original['id']}/new-version").json()
    assert draft["id"] != original["id"]
    assert draft["version"] == 2 and draft["status"] == "draft"
    assert not draft["approved_by_tester"] and not draft["approved_by_dev"]
    assert draft["functions"] == original["functions"]

    copies = client.get(f"/api/contracts/{draft['id']}/testcases").json()
    assert [c["code"] for c in copies] == ["TC_A", "TC_B"]
    assert all(c["needs_review"] and c["contract_id"] == draft["id"] for c in copies)

    originals = client.get(f"/api/contracts/{original['id']}/testcases").json()
    assert not any(c["needs_review"] for c in originals)
    assert {c["id"] for c in originals}.isdisjoint(c["id"] for c in copies)

    # Branching from the old version again must not produce a second version 2.
    third = client.post(f"/api/contracts/{original['id']}/new-version").json()
    assert third["version"] == 3


# ------------------------------------------------------------------------- test cases

def test_test_case_crud(client):
    contract_id = make_contract(client)["id"]
    created = add_case(client, contract_id, requirement_id="REQ-01", technique="error_guessing")
    assert created["contract_id"] == contract_id and created["warnings"] == []

    updated = put_case(client, created, title="new title", contract_id=999)
    assert updated.status_code == 200
    assert updated.json()["title"] == "new title"
    assert updated.json()["contract_id"] == contract_id

    assert len(client.get(f"/api/contracts/{contract_id}/testcases").json()) == 1
    stale = created["revision"]     # someone edited it since
    assert client.delete(f"/api/testcases/{created['id']}?revision={stale}").status_code == 409
    fresh = updated.json()["revision"]
    assert client.delete(f"/api/testcases/{created['id']}?revision={fresh}").status_code == 204
    assert client.get(f"/api/contracts/{contract_id}/testcases").json() == []


@pytest.mark.parametrize("payload, fragment", [
    (case(function="khong_co"), "không có trong contract"),
    (case(inputs=[1]), "cần 2 đầu vào, nhận được 1"),
    (case(inputs=[1, 2, 3]), "cần 2 đầu vào, nhận được 3"),
    (case(inputs=["1", 2]), "đầu vào 1 'a'"),
    (case(inputs=[1, 2.5]), "đầu vào 2 'b'"),
    (case(inputs=[True, 2]), "số nguyên"),
    (case(inputs=[1, None]), "đầu vào 2 'b'"),
    (case(inputs=[2**31, 0]), "2147483648 nằm ngoài phạm vi của int32"),
    (case(expected="3"), "kết quả mong đợi"),
    (case(code="  "), "(code) không được để trống"),
    (case(compare={"mode": "float", "tolerance": -1}), "tolerance"),
    ({"title": "no code", "function": "tinh_tong"}, "body.code"),
])
def test_invalid_test_case_is_422(client, payload, fragment):
    contract_id = make_contract(client)["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases", json=payload)
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]
    assert client.get(f"/api/contracts/{contract_id}/testcases").json() == []


@pytest.mark.parametrize("type_, good, bad", [
    ("long", 2**40, 1.5),
    ("double", 3, "3"),
    ("bool", False, 0),
    ("char", "x", "xy"),
    ("string", "", 1),
    ("int[]", [1, 2], [1, "2"]),
    ("double[]", [], 1.0),
    ("string[]", ["a"], [None]),
])
def test_type_checks(client, type_, good, bad):
    function = {"name": "f", "params": [{"name": "x", "type": type_}],
                "returns": {"type": "void"}}
    contract_id = make_contract(client, functions=[function])["id"]
    url = f"/api/contracts/{contract_id}/testcases"
    ok = client.post(url, json=case(code="OK", function="f", inputs=[good], expected=None))
    assert ok.status_code == 200, ok.text
    assert ok.json()["inputs"] == [good]
    no = client.post(url, json=case(code="NO", function="f", inputs=[bad], expected=None))
    assert no.status_code == 422, no.text


def test_out_of_range_input_is_only_a_warning(client):
    contract_id = make_contract(client)["id"]
    created = add_case(client, contract_id, inputs=[1001, 0], expected=1001)
    assert len(created["warnings"]) == 1
    assert "nằm ngoài khoảng của contract [-1000, 1000]" in created["warnings"][0]
    listed = client.get(f"/api/contracts/{contract_id}/testcases").json()
    assert listed[0]["warnings"] == created["warnings"]


def test_error_expectation_needs_no_value(client):
    contract_id = make_contract(client)["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases", json={
        **case(function="chia", inputs=[1, 0]), "expected": {"kind": "error", "value": "x"}})
    assert response.status_code == 200
    assert response.json()["expected"] == {"kind": "error", "value": None}


def test_duplicate_code_is_409(client):
    contract_id = make_contract(client)["id"]
    first = add_case(client, contract_id, code="TC_A")
    second = add_case(client, contract_id, code="TC_B")
    url = f"/api/contracts/{contract_id}/testcases"
    assert client.post(url, json=case(code="TC_A")).status_code == 409
    assert put_case(client, second, code="TC_A").status_code == 409
    assert put_case(client, first, code="TC_A").status_code == 200


# ------------------------------------------------------------------- bva and skeleton

def test_boundary_values(client):
    contract_id = make_contract(client)["id"]
    url = f"/api/contracts/{contract_id}/bva"
    response = client.get(url, params={"function": "tinh_tong", "param": "a"})
    assert response.json() == {"values": [-1001, -1000, -999, 999, 1000, 1001]}
    assert all(isinstance(v, int) for v in response.json()["values"])

    assert client.get(url, params={"function": "x", "param": "a"}).status_code == 404
    assert client.get(url, params={"function": "chia", "param": "z"}).status_code == 404
    no_range = client.get(url, params={"function": "chia", "param": "a"})
    assert no_range.status_code == 422 and "chưa khai báo min/max" in no_range.json()["detail"]


def test_skeleton_download(client):
    contract_id = make_contract(client)["id"]
    response = client.get(f"/api/contracts/{contract_id}/skeleton", params={"language": "cpp"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["content-disposition"] == 'attachment; filename="tinh_toan.cpp"'
    assert response.text == "# skeleton of tinh_toan\n"

    url = f"/api/contracts/{contract_id}/skeleton"
    assert client.get(url, params={"language": "c"}).status_code == 422  # not in contract
    assert client.get(url, params={"language": "java"}).status_code == 422


def test_a_runner_bug_is_not_reported_as_missing(client, monkeypatch):
    def broken(language):
        raise AttributeError("typo inside the runner")

    monkeypatch.setattr(runners, "get_runner", broken)
    with pytest.raises(AttributeError):
        runners.load_runner("python")


def test_missing_runner_is_501(client, monkeypatch):
    def missing(language):
        raise ImportError("No module named 'runner.cpp_runner'")

    monkeypatch.setattr(runners, "get_runner", missing)
    contract_id = lock(client, make_contract(client)["id"])["id"]
    response = client.get(f"/api/contracts/{contract_id}/skeleton", params={"language": "cpp"})
    assert response.status_code == 501
    assert submit(client, contract_id, language="cpp").status_code == 501


# ------------------------------------------------------------------------ submissions

def test_submission_on_draft_is_409(client, runner):
    contract_id = make_contract(client)["id"]
    assert submit(client, contract_id).status_code == 409
    assert runner.calls == []


def test_submission_rejects_wrong_language_and_binary(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    assert submit(client, contract_id, language="c").status_code == 422
    assert submit(client, contract_id, language="java").status_code == 422
    assert submit(client, contract_id, content=b"\xff\xfe\x00\x81").status_code == 422
    assert submit(client, contract_id, content=b"#" * 1_000_001).status_code == 413
    assert runner.calls == []


def test_submission_runs_and_is_stored(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id, code="TC_A")
    add_case(client, contract_id, code="TC_B")
    runner.statuses = {"TC_B": Status.FAIL}

    source = "\ufeff# tổng\ndef tinh_tong(a, b): return a + b\n".encode("utf-8")
    response = submit(client, contract_id, content=source, filename="C:\\work\\bai.py")
    assert response.status_code == 200, response.text
    submission = response.json()
    assert submission["contract_id"] == contract_id
    assert submission["contract_version"] == 1
    assert submission["language"] == "python"
    assert submission["filename"] == "bai.py"
    assert submission["created_at"]
    assert submission["summary"] == {"PASS": 1, "FAIL": 1, "BLOCKED": 0, "NOT_RUN": 0}
    assert [r["status"] for r in submission["report"]["results"]] == ["PASS", "FAIL"]
    assert "source_code" not in submission

    assert runner.calls[0]["codes"] == ["TC_A", "TC_B"]
    assert runner.calls[0]["source"] == "# tổng\ndef tinh_tong(a, b): return a + b\n"

    listed = client.get(f"/api/contracts/{contract_id}/submissions").json()
    assert listed == [submission]
    detail = client.get(f"/api/submissions/{submission['id']}").json()
    assert detail == {**submission, "source_code": runner.calls[0]["source"], "extra_files": {}}


def test_test_cases_that_no_longer_fit_are_blocked(client, runner):
    original = lock(client, make_contract(client)["id"])
    add_case(client, original["id"], code="TC_A", function="chia", inputs=[4, 2], expected=2)
    add_case(client, original["id"], code="TC_B")
    add_case(client, original["id"], code="TC_C", function="chia", inputs=[1, 1], expected=1)

    draft = client.post(f"/api/contracts/{original['id']}/new-version").json()
    without_sum = {**CONTRACT, "functions": CONTRACT["functions"][1:]}
    assert put_contract(client, draft["id"], without_sum).status_code == 200
    lock(client, draft["id"])

    submission = submit(client, draft["id"]).json()
    assert runner.calls[0]["codes"] == ["TC_A", "TC_C"]
    results = submission["report"]["results"]
    assert [r["code"] for r in results] == ["TC_A", "TC_B", "TC_C"]
    assert results[1]["status"] == "BLOCKED"
    assert results[1]["message"].startswith("Contract mismatch")
    assert submission["summary"]["BLOCKED"] == 1
    assert submission["contract_version"] == 2


def test_non_finite_actual_value_is_stored_as_text(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id)
    runner.actual = [float("inf"), float("-inf"), float("nan")]
    response = submit(client, contract_id)
    assert response.status_code == 200, response.text
    assert response.json()["report"]["results"][0]["actual"] == ["Infinity", "-Infinity", "NaN"]


def test_crashing_runner_is_500_and_nothing_is_stored(client, runner, caplog):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    runner.error = RuntimeError("boom")
    response = submit(client, contract_id)
    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "RuntimeError" in detail and "boom" not in detail  # internals stay in the log
    assert "boom" in caplog.text and "runner failed" in caplog.text
    assert client.get(f"/api/contracts/{contract_id}/submissions").json() == []


# ----------------------------------------------------------------------- traceability

def trace_of(client, contract_id) -> dict:
    response = client.get(f"/api/contracts/{contract_id}/traceability")
    assert response.status_code == 200, response.text
    return {row["requirement_id"]: row for row in response.json()}


def test_traceability_loads_only_the_latest_submission_per_language(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id, code="TC_A")
    ids = [submit(client, contract_id, language=lang).json()["id"]
           for lang in ("python", "cpp", "python")]
    with connect() as conn:
        assert [s.id for s in repo.latest_submissions(conn, contract_id)] == [ids[1], ids[2]]


def test_traceability_uses_the_latest_result(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    first = add_case(client, contract_id, code="TC_A", requirement_id="REQ-01")
    add_case(client, contract_id, code="TC_B", requirement_id="REQ-02")
    add_case(client, contract_id, code="TC_C")

    runner.statuses = {"TC_A": Status.FAIL, "TC_B": Status.FAIL}
    submit(client, contract_id)
    runner.statuses = {"TC_B": Status.PASS}
    latest = submit(client, contract_id).json()["id"]
    add_case(client, contract_id, code="TC_D", requirement_id="REQ-01")
    # Renaming a test case keeps its history.
    put_case(client, first, code="TC_A2")

    response = client.get(f"/api/contracts/{contract_id}/traceability").json()
    assert [row["requirement_id"] for row in response] == ["REQ-01", "REQ-02", ""]
    statuses = {"TC_A2": "PASS", "TC_D": "NOT_RUN"}
    assert response[0] == {
        "requirement_id": "REQ-01", "test_cases": ["TC_A2", "TC_D"],
        "latest_status": statuses, "status": "NOT_RUN",
        "by_language": {"python": {"submission_id": latest, "status": "NOT_RUN",
                                   "latest_status": statuses}},
    }
    assert response[1]["status"] == "PASS" and response[2]["status"] == "PASS"


# ------------------------------------------------------------------------ demo & CORS

def test_demo_seed_is_idempotent(client):
    expected = json.loads((SAMPLES / "tinh_toan.testcases.json").read_text(encoding="utf-8"))
    first = client.post("/api/demo/seed").json()
    assert first["module"] == "tinh_toan" and first["status"] == "draft"
    assert not first["approved_by_tester"] and not first["approved_by_dev"]
    cases = client.get(f"/api/contracts/{first['id']}/testcases").json()
    assert [c["code"] for c in cases] == [c["code"] for c in expected]
    assert all(c["warnings"] == [] for c in cases)

    client.delete(f"/api/testcases/{cases[0]['id']}")
    assert client.post("/api/demo/seed").json() == first
    assert len(client.get("/api/contracts").json()) == 1
    assert len(client.get(f"/api/contracts/{first['id']}/testcases").json()) == len(expected)

    # Approved by real people, it is still the sample: no second copy appears.
    locked = lock(client, first["id"])
    assert locked["tester_approver_name"] and locked["dev_approver_name"]
    assert client.post("/api/demo/seed").json() == locked
    assert len(client.get("/api/contracts").json()) == 1


@pytest.mark.parametrize("origin, status", [
    ("http://testserver", 200),          # the server's own pages (any host name or address)
    ("http://localhost:5173", 403),      # another local web app is same-"site" for cookies
    ("http://127.0.0.1:8000", 403),
    ("http://testserver:8000", 403),
    ("https://evil.example", 403),
    ("http://testserver.evil.example", 403),
    ("null", 403),
])
def test_cross_site_writes_are_blocked(client, origin, status):
    response = client.post("/api/demo/seed", headers={"Origin": origin})
    assert response.status_code == status
    preflight = client.options("/api/contracts", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in preflight.headers  # no CORS at all


# --------------------------------------------------------------------- lead decisions

def contract_named(module="m", function="f", param="x") -> dict:
    return {"module": module, "functions": [
        {"name": function, "returns": {"type": "int"},
         "params": [{"name": param, "type": "int"}]}]}


@pytest.mark.parametrize("name", [
    "from", "class", "int", "return", "new", "delete", "template",   # named by the lead
    "None", "lambda", "restrict", "_Bool", "bool", "true", "nullptr", "and_eq", "co_await",
])
@pytest.mark.parametrize("position", ["module", "function", "param"])
def test_keyword_names_are_rejected_on_save(client, position, name):
    bad = contract_named(**{position: name})
    created = client.post("/api/contracts", json=bad)
    assert created.status_code == 422, created.text
    assert f"'{name}' là từ khóa của" in created.json()["detail"]
    assert client.get("/api/contracts").json() == []

    draft = make_contract(client)
    assert put_contract(client, draft["id"], bad).status_code == 422
    assert client.get(f"/api/contracts/{draft['id']}").json() == draft


@pytest.mark.parametrize("name", [
    "From", "classify", "int_", "match", "type", "_", "override", "final", "main_value",
])
def test_names_that_only_resemble_keywords_are_accepted(client, name):
    make_contract(client, **contract_named(function=name, param=name))


def test_frontend_files_are_always_revalidated(tmp_path, monkeypatch, login):
    (tmp_path / "js").mkdir()
    (tmp_path / "index.html").write_text("<p>ui</p>", encoding="utf-8")
    (tmp_path / "js" / "app.js").write_text("export const a = 1;", encoding="utf-8")
    monkeypatch.setattr(app_main, "FRONTEND_DIR", tmp_path)
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "test.db"))

    with TestClient(app_main.create_app()) as client:
        for path in ("/", "/index.html", "/js/app.js"):
            first = client.get(path)
            assert first.status_code == 200
            assert first.headers["cache-control"] == "no-cache"
            again = client.get(path, headers={"If-None-Match": first.headers["etag"]})
            assert again.status_code == 304
            assert again.headers["cache-control"] == "no-cache"
        api = login(client).get("/api/contracts")
        assert api.status_code == 200 and "cache-control" not in api.headers


@pytest.mark.parametrize("type_, value, status", [
    ("double", "NaN", 200),
    ("double", "Infinity", 200),
    ("double", "-Infinity", 200),
    ("double", "nan", 200),
    ("double", "-inf", 200),
    ("double[]", [1.5, "inf"], 200),
    ("double", "infinite", 422),
    ("double", "1.5", 422),
    ("int", "NaN", 422),
])
def test_non_finite_expected_values(client, type_, value, status):
    function = {"name": "f", "params": [], "returns": {"type": type_}}
    contract_id = make_contract(client, functions=[function])["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases",
                           json=case(function="f", inputs=[], expected=value))
    assert response.status_code == status, response.text
    if status == 200:
        assert response.json()["expected"]["value"] == value


def test_non_finite_text_is_not_an_input(client):
    contract_id = make_contract(client)["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases",
                           json=case(function="chia", inputs=["NaN", 1], expected=1))
    assert response.status_code == 422


# ------------------------------------------------------------------- fixed-width types

U64_MAX = 2**64 - 1
I64_MIN = -2**63


def one_function(params=(), returns="void", languages=("python", "cpp")) -> dict:
    return {"module": "m", "languages": list(languages), "functions": [{
        "name": "f", "returns": {"type": returns},
        "params": [{"name": name, "type": type_} for name, type_ in params]}]}


def contract_of(client, *types, returns="void", module="m", **kwargs) -> int:
    params = [(f"p{index}", type_) for index, type_ in enumerate(types)]
    content = {**one_function(params, returns, **kwargs), "module": module}
    return make_contract(client, **content)["id"]


def post_case(client, contract_id, inputs, expected=None, code="TC"):
    return client.post(f"/api/contracts/{contract_id}/testcases",
                       json=case(code=code, function="f", inputs=inputs, expected=expected))


@pytest.mark.parametrize("type_", SCALAR_TYPES + ARRAY_TYPES)
def test_every_new_type_is_accepted_for_python_and_cpp(client, type_):
    created = make_contract(client, **one_function([("x", type_)], returns=type_))
    assert created["functions"][0]["params"][0]["type"] == type_
    assert created["functions"][0]["returns"]["type"] == type_


@pytest.mark.parametrize("type_", SCALAR_TYPES)
def test_c_accepts_every_scalar_type(client, type_):
    make_contract(client, **one_function([("x", type_)], returns=type_, languages=["c"]))


@pytest.mark.parametrize("type_", [t for t in ARRAY_TYPES if t != "string[]"] + ["int[]"])
def test_c_accepts_numeric_array_params_but_no_array_return(client, type_):
    make_contract(client, **one_function([("x", type_)], languages=["c"]))
    response = client.post("/api/contracts",
                           json=one_function(returns=type_, languages=["c", "cpp"]))
    assert response.status_code == 422
    assert "C không trả về được mảng" in response.json()["detail"]


@pytest.mark.parametrize("contract, fragment", [
    (one_function([("x", "string[]")], languages=["c"]), "C không hỗ trợ kiểu string[]"),
    (one_function(returns="string[]", languages=["python", "c"]), "C không trả về được mảng"),
    (one_function([("data", "uint8[]"), ("data_len", "uint32")], languages=["c"]),
     "'data_len' trùng"),
    ({**one_function([("x", "string[]")]), "languages": ["python", "c", "cpp"]},
     "C không hỗ trợ kiểu string[]"),
])
def test_c_rules(client, contract, fragment):
    response = client.post("/api/contracts", json=contract)
    assert response.status_code == 422
    assert fragment in response.json()["detail"]
    # The same contract is fine without C.
    make_contract(client, **{**contract, "languages": ["python", "cpp"]})


def test_adding_c_to_a_draft_applies_the_c_rules(client):
    contract = one_function([("x", "string[]")])
    created = make_contract(client, **contract)
    response = put_contract(client, created["id"], {**contract, "languages": ["c"]})
    assert response.status_code == 422


@pytest.mark.parametrize("type_", INT_RANGES)
def test_integer_ranges_for_inputs_expected_and_arrays(client, type_):
    low, high = INT_RANGES[type_]
    contract_id = contract_of(client, type_, f"{type_}[]", returns=type_)
    ok = post_case(client, contract_id, [low, [low, 0, high]], expected=high)
    assert ok.status_code == 200, ok.text
    assert ok.json()["inputs"] == [low, [low, 0, high]]
    assert ok.json()["expected"]["value"] == high

    for value in (low - 1, high + 1):
        for inputs, expected, where in (
            ([value, []], 0, "đầu vào 1 'p0': "),
            ([0, [0, value]], 0, "đầu vào 2 'p1': phần tử 1: "),
            ([0, []], value, "kết quả mong đợi: "),
        ):
            response = post_case(client, contract_id, inputs, expected, code="BAD")
            assert response.status_code == 422, response.text
            assert f"{where}{value} nằm ngoài phạm vi của {type_}" in response.json()["detail"]
    for wrong in (1.0, "1", True, None):
        assert post_case(client, contract_id, [wrong, []], 0, code="BAD").status_code == 422


def test_update_is_range_checked_too(client):
    contract_id = contract_of(client, "uint8")
    created = post_case(client, contract_id, [1]).json()
    response = client.put(f"/api/testcases/{created['id']}", json={**created, "inputs": [300]})
    assert response.status_code == 422
    assert "300 nằm ngoài phạm vi của uint8" in response.json()["detail"]


def test_64_bit_integers_stay_exact_end_to_end(client, runner):
    big = [U64_MAX, I64_MIN, [U64_MAX, 2**53 + 1]]
    contract_id = contract_of(client, "uint64", "int64", "uint64[]", returns="uint64")
    created = post_case(client, contract_id, big, expected=U64_MAX - 1)
    assert created.status_code == 200, created.text
    assert created.json()["warnings"] == []

    def check(item):
        assert item["inputs"] == big
        assert all(type(v) is int for v in (*item["inputs"][:2], *item["inputs"][2]))
        assert item["expected"]["value"] == U64_MAX - 1
        assert type(item["expected"]["value"]) is int

    listing = client.get(f"/api/contracts/{contract_id}/testcases")
    for digits in (U64_MAX, U64_MAX - 1, I64_MIN, 2**53 + 1):
        assert str(digits) in listing.text
    check(listing.json()[0])

    draft = client.post(f"/api/contracts/{contract_id}/new-version").json()
    check(client.get(f"/api/contracts/{draft['id']}/testcases").json()[0])

    lock(client, contract_id)
    runner.actual = [U64_MAX, 2**53 + 1, 10**30]
    response = submit(client, contract_id)
    assert response.status_code == 200, response.text
    assert runner.calls[0]["inputs"] == [big]
    assert all(type(v) is int for v in runner.calls[0]["inputs"][0][:2])
    detail = client.get(f"/api/submissions/{response.json()['id']}")
    for body in (response.json(), detail.json()):
        actual = body["report"]["results"][0]["actual"]
        assert actual == runner.actual and all(type(v) is int for v in actual)
    assert str(U64_MAX) in detail.text


@pytest.mark.parametrize("type_", ["float32", "float64"])
def test_float_types_accept_whole_numbers(client, type_):
    contract_id = contract_of(client, type_, f"{type_}[]", returns=type_)
    ok = post_case(client, contract_id, [3, [1, 2.5]], expected=7)
    assert ok.status_code == 200, ok.text
    assert ok.json()["inputs"] == [3, [1, 2.5]]
    assert post_case(client, contract_id, [0, []], "-Infinity", code="INF").status_code == 200
    assert post_case(client, contract_id, ["NaN", []], 0, code="BAD").status_code == 422
    assert post_case(client, contract_id, [True, []], 0, code="BAD").status_code == 422


def test_float32_has_a_narrower_range_than_float64(client):
    narrow = contract_of(client, "float32")
    response = post_case(client, narrow, [1e39])
    assert response.status_code == 422
    assert "nằm ngoài phạm vi của float32" in response.json()["detail"]
    assert post_case(client, narrow, [3.4028234e38]).status_code == 200
    wide = contract_of(client, "float64", module="wide")
    assert post_case(client, wide, [1e39]).status_code == 200


def bva_of(client, type_, **bounds):
    function = {"name": "f", "returns": {"type": "void"},
                "params": [{"name": "x", "type": type_, **bounds}]}
    contract_id = make_contract(client, functions=[function])["id"]
    return client.get(f"/api/contracts/{contract_id}/bva",
                      params={"function": "f", "param": "x"})


@pytest.mark.parametrize("type_", list(INT_RANGES))
def test_bva_without_range_uses_the_type_limits(client, type_):
    low, high = INT_RANGES[type_]
    response = bva_of(client, type_)
    assert response.status_code == 200, response.text
    values = response.json()["values"]
    assert values == [low, low + 1, high - 1, high]
    assert all(type(v) is int for v in values)


@pytest.mark.parametrize("type_, bounds, values", [
    ("uint8", {}, [0, 1, 254, 255]),
    ("uint8[]", {}, [0, 1, 254, 255]),
    ("int", {}, [-2**31, -2**31 + 1, 2**31 - 2, 2**31 - 1]),
    ("uint8", {"min": 10, "max": 20}, [9, 10, 11, 19, 20, 21]),
    ("uint8", {"min": 0, "max": 255}, [0, 1, 254, 255]),
    ("uint8", {"min": 10}, [9, 10, 11, 254, 255]),
    ("int16", {"max": 100}, [-32768, -32767, 99, 100, 101]),
    ("int8", {"min": 1.0, "max": 9.0}, [0, 1, 2, 8, 9, 10]),
    ("uint64", {"min": 0, "max": U64_MAX}, [0, 1, U64_MAX - 1, U64_MAX]),
    ("int64", {"min": I64_MIN, "max": 2**63 - 1},
     [I64_MIN, I64_MIN + 1, 2**63 - 2, 2**63 - 1]),
    ("float64", {"min": 0.5, "max": 2.5},
     [0.499999, 0.5, 0.500001, 2.499999, 2.5, 2.500001]),
    ("float64", {"min": 0, "max": 1}, [-1e-6, 0, 1e-6, 0.999999, 1, 1.000001]),
    ("float64", {"max": 1000000}, [999999.999999, 1000000, 1000000.000001]),
])
def test_bva_values(client, type_, bounds, values):
    response = bva_of(client, type_, **bounds)
    assert response.status_code == 200, response.text
    # Duplicates are removed.
    assert response.json()["values"] == list(dict.fromkeys(values))


@pytest.mark.parametrize("type_, fragment", [
    ("float32", "chưa khai báo min/max"), ("float64[]", "chưa khai báo min/max"),
    ("bool", "kiểu số"), ("char", "kiểu số"), ("string[]", "kiểu số"),
])
def test_bva_without_a_suggestion_is_422(client, type_, fragment):
    response = bva_of(client, type_)
    assert response.status_code == 422
    assert fragment in response.json()["detail"]


def test_narrowed_type_blocks_old_test_cases(client, runner):
    original = lock(client, make_contract(client, **one_function([("x", "int32")]))["id"])
    post_case(client, original["id"], [300], code="BIG")
    post_case(client, original["id"], [3], code="SMALL")
    draft = client.post(f"/api/contracts/{original['id']}/new-version").json()
    assert put_contract(client, draft["id"], one_function([("x", "uint8")])).status_code == 200
    lock(client, draft["id"])

    results = submit(client, draft["id"]).json()["report"]["results"]
    assert runner.calls[0]["codes"] == ["SMALL"]
    assert results[0]["status"] == "BLOCKED"
    assert results[0]["message"] == "Invalid test input: đầu vào 1 'x': 300 nằm ngoài phạm vi của uint8"


# ---------------------------------------------------------------- QA round 2: revisions

STALE_CONTRACT = "Contract đã bị người khác sửa, tải lại để xem"


def test_approving_content_that_changed_meanwhile_is_refused(client):
    contract_id = make_contract(client)["id"]
    seen = approve(client, contract_id, "tester").json()          # what the dev is looking at
    assert put_contract(client, contract_id, {**CONTRACT, "module": "doi"}).status_code == 200
    approve(client, contract_id, "tester")

    response = approve(client, contract_id, "dev", revision=seen["revision"])
    assert response.status_code == 409
    assert response.json()["detail"] == STALE_CONTRACT
    stored = client.get(f"/api/contracts/{contract_id}").json()
    assert stored["status"] == "draft" and not stored["approved_by_dev"]

    lock(client, contract_id)
    # Stale even though the contract is locked by now: the dev never saw this content.
    assert approve(client, contract_id, "dev", revision=seen["revision"]).status_code == 409


def test_contract_writes_need_the_current_revision(client):
    contract_id = make_contract(client)["id"]
    url = f"/api/contracts/{contract_id}"
    first = put_contract(client, contract_id, {**CONTRACT, "module": "mot"}, revision=1)
    assert first.json()["revision"] == 2

    stale = put_contract(client, contract_id, {**CONTRACT, "module": "hai"}, revision=1)
    assert stale.status_code == 409 and stale.json()["detail"] == STALE_CONTRACT
    assert client.get(url).json()["module"] == "mot"

    for response in (client.put(url, json=CONTRACT),
                     client.post(f"{url}/approve", json={"role": "dev"})):
        assert response.status_code == 422 and "revision" in response.json()["detail"]
    assert client.get(url).json()["revision"] == 2
    # Every write counts, so an editor opened before an approval is stale too.
    approve(client, contract_id, "dev")
    assert put_contract(client, contract_id, CONTRACT, revision=2).status_code == 409


def test_test_case_writes_need_the_current_revision(client):
    contract_id = make_contract(client)["id"]
    opened = add_case(client, contract_id)
    assert opened["revision"] == 1
    saved = put_case(client, opened, title="của người khác", expected={"value": 777})
    assert saved.json()["revision"] == 2

    stale = put_case(client, opened, priority="low")
    assert stale.status_code == 409
    assert stale.json()["detail"] == "Test case đã bị người khác sửa, tải lại để xem"
    without = {k: v for k, v in opened.items() if k != "revision"}
    assert client.put(f"/api/testcases/{opened['id']}", json=without).status_code == 422
    stored = client.get(f"/api/contracts/{contract_id}/testcases").json()[0]
    assert stored == saved.json()
    # A client cannot choose the revision of a new test case.
    assert add_case(client, contract_id, code="TC_NEW", revision=50)["revision"] == 1


# --------------------------------------------------------------- QA round 2: snapshots

def test_report_keeps_what_was_executed(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    tc = add_case(client, contract_id, code="TC_A", expected=3)
    add_case(client, contract_id, code="TC_B", function="chia", inputs=[1, 0],
             expected=0.5, compare={"mode": "float", "tolerance": 0.01})
    submission = submit(client, contract_id).json()

    first, second = submission["report"]["results"]
    assert (first["function"], first["inputs"]) == ("tinh_tong", [1, 2])
    assert first["expected"] == {"kind": "value", "value": 3}
    assert first["compare"]["mode"] == "exact"
    assert second["compare"] == {"mode": "float", "tolerance": 0.01}

    put_case(client, tc, inputs=[9, 9], expected={"value": 999})
    client.delete(f"/api/testcases/{second['test_case_id']}")
    assert client.get(f"/api/submissions/{submission['id']}").json()["report"] \
        == submission["report"]


def test_snapshot_comes_from_the_api_not_the_runner(client, runner, monkeypatch):
    def tampering_run(source_code, contract, test_cases, time_limit_s=2.0, files=None):
        results = [Result(code=tc.code, status=Status.PASS, function="khac", inputs=[0])
                   for tc in test_cases]
        for tc in test_cases:
            tc.inputs.append("changed by the runner")
        results.append(Result(code="UNKNOWN", status=Status.PASS, function="khac"))
        return RunReport(language="python", results=results)

    monkeypatch.setattr(runner, "run", tampering_run)
    contract_id = lock(client, make_contract(client)["id"])["id"]
    tc = add_case(client, contract_id)
    known, unknown = submit(client, contract_id).json()["report"]["results"]
    assert known["test_case_id"] == tc["id"]
    assert (known["function"], known["inputs"]) == ("tinh_tong", [1, 2])
    assert unknown["function"] is None and unknown["inputs"] is None


def test_blocked_results_have_a_snapshot_too(client, runner):
    original = lock(client, make_contract(client)["id"])
    add_case(client, original["id"])
    draft = client.post(f"/api/contracts/{original['id']}/new-version").json()
    put_contract(client, draft["id"], {**CONTRACT, "functions": CONTRACT["functions"][1:]})
    lock(client, draft["id"])
    result = submit(client, draft["id"]).json()["report"]["results"][0]
    assert result["status"] == "BLOCKED" and result["inputs"] == [1, 2]


# ------------------------------------------------------------ QA round 2: traceability

def test_traceability_is_per_language_and_takes_the_worst(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id, code="TC_A", requirement_id="R1")
    add_case(client, contract_id, code="TC_B", requirement_id="R1")
    add_case(client, contract_id, code="TC_C", requirement_id="R2")
    assert trace_of(client, contract_id)["R1"]["by_language"] == {}
    assert trace_of(client, contract_id)["R1"]["status"] == "NOT_RUN"

    runner.statuses = {"TC_A": Status.FAIL, "TC_C": Status.BLOCKED}
    cpp = submit(client, contract_id, language="cpp").json()["id"]
    runner.statuses = {}
    python = submit(client, contract_id).json()["id"]

    rows = trace_of(client, contract_id)
    first = rows["R1"]
    assert first["by_language"]["cpp"] == {
        "submission_id": cpp, "status": "FAIL",
        "latest_status": {"TC_A": "FAIL", "TC_B": "PASS"}}
    assert first["by_language"]["python"]["submission_id"] == python
    assert first["by_language"]["python"]["status"] == "PASS"
    assert first["latest_status"] == {"TC_A": "FAIL", "TC_B": "PASS"}
    assert first["status"] == "FAIL"
    assert rows["R2"]["status"] == "BLOCKED"


@pytest.mark.parametrize("change, status", [
    ({"expected": {"value": 4}}, "NOT_RUN"),
    ({"expected": {"kind": "error"}}, "NOT_RUN"),
    ({"inputs": [2, 1]}, "NOT_RUN"),
    ({"function": "chia", "inputs": [1, 2]}, "NOT_RUN"),
    ({"compare": {"mode": "float", "tolerance": 0.5}}, "NOT_RUN"),
    ({"title": "đổi tiêu đề"}, "PASS"),
    ({"requirement_id": "R1", "priority": "low", "steps": "x", "needs_review": True}, "PASS"),
])
def test_a_test_case_edited_after_the_run_is_not_run(client, runner, change, status):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    tc = add_case(client, contract_id, requirement_id="R1")
    submit(client, contract_id)
    assert put_case(client, tc, **change).status_code == 200
    assert trace_of(client, contract_id)["R1"]["status"] == status


def test_results_stored_before_snapshots_count_only_if_never_edited(client, runner, tmp_path):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id, code="TC_A", requirement_id="R1")
    edited = add_case(client, contract_id, code="TC_B", requirement_id="R2")
    submit(client, contract_id)
    with connect(write=True) as conn:  # make the stored report look like an old one
        report = json.loads(conn.execute("SELECT report FROM submissions").fetchone()[0])
        for result in report["results"]:
            for field in ("function", "inputs", "expected", "compare"):
                del result[field]
        conn.execute("UPDATE submissions SET report = ?", (json.dumps(report),))
    put_case(client, edited, title="sửa sau khi chạy")

    rows = trace_of(client, contract_id)
    assert rows["R1"]["status"] == "PASS"
    assert rows["R2"]["status"] == "NOT_RUN"


# ---------------------------------------------------- QA round 2: unique versions, delete

def test_module_and_version_are_unique(client, tmp_path):
    first = make_contract(client)
    duplicate = client.post("/api/contracts", json=CONTRACT)
    assert duplicate.status_code == 409
    assert "Đã có contract 'tinh_toan' phiên bản 1" in duplicate.json()["detail"]

    other = make_contract(client, module="khac")
    renamed = put_contract(client, other["id"], CONTRACT)
    assert renamed.status_code == 409
    assert client.get(f"/api/contracts/{other['id']}").json() == other
    assert put_contract(client, first["id"], CONTRACT).status_code == 200  # keeps its own
    assert make_contract(client, version=7)["next_version"] == 8
    assert client.get(f"/api/contracts/{first['id']}").json()["next_version"] == 8

    # The database enforces it as well.
    with pytest.raises(sqlite3.IntegrityError), connect(write=True) as conn:
        conn.execute("UPDATE contracts SET module = 'tinh_toan', version = 1 WHERE id = ?",
                     (other["id"],))


def test_new_version_from_an_old_one_uses_the_announced_number(client):
    old = lock(client, make_contract(client)["id"])
    client.post(f"/api/contracts/{old['id']}/new-version")
    announced = client.get(f"/api/contracts/{old['id']}").json()["next_version"]
    assert announced == 3
    assert client.post(f"/api/contracts/{old['id']}/new-version").json()["version"] == announced


def test_only_drafts_can_be_deleted(client):
    draft = make_contract(client)
    tc = add_case(client, draft["id"])
    assert client.delete(f"/api/contracts/{draft['id']}").status_code == 204
    assert client.get(f"/api/contracts/{draft['id']}").status_code == 404
    assert put_case(client, tc).status_code == 404  # its test cases went with it
    assert client.delete(f"/api/contracts/{draft['id']}").status_code == 404

    locked = lock(client, make_contract(client)["id"])
    assert locked["id"] != draft["id"]  # ids are never reused
    refused = client.delete(f"/api/contracts/{locked['id']}")
    assert refused.status_code == 409 and "đã chốt" in refused.json()["detail"]
    assert client.get(f"/api/contracts/{locked['id']}").json() == locked


def test_demo_seed_leaves_a_users_contract_alone(client):
    own = make_contract(client, functions=CONTRACT["functions"][:1])
    seeded = client.post("/api/demo/seed")
    assert seeded.status_code == 200, seeded.text
    assert seeded.json()["version"] == 2
    assert client.get(f"/api/contracts/{own['id']}").json()["status"] == "draft"
    assert client.post("/api/demo/seed").json()["id"] == seeded.json()["id"]


OLD_SCHEMA = """
CREATE TABLE contracts (id INTEGER PRIMARY KEY AUTOINCREMENT, module TEXT NOT NULL,
    version INTEGER NOT NULL, status TEXT NOT NULL, languages TEXT NOT NULL,
    functions TEXT NOT NULL, approved_by_tester INTEGER NOT NULL DEFAULT 0,
    approved_by_dev INTEGER NOT NULL DEFAULT 0);
CREATE TABLE test_cases (id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    code TEXT NOT NULL, title TEXT NOT NULL, requirement_id TEXT NOT NULL,
    technique TEXT NOT NULL, priority TEXT NOT NULL, preconditions TEXT NOT NULL,
    steps TEXT NOT NULL, postconditions TEXT NOT NULL, function TEXT NOT NULL,
    inputs TEXT NOT NULL, expected TEXT NOT NULL, compare TEXT NOT NULL,
    needs_review INTEGER NOT NULL DEFAULT 0, UNIQUE (contract_id, code));
CREATE TABLE submissions (id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    contract_version INTEGER NOT NULL, language TEXT NOT NULL, filename TEXT NOT NULL,
    created_at TEXT NOT NULL, source_code TEXT NOT NULL, report TEXT NOT NULL,
    summary TEXT NOT NULL);
"""


def test_old_database_is_upgraded_in_place(tmp_path, monkeypatch, runner, login_team):
    db = tmp_path / "old.db"
    functions = json.dumps(CONTRACT["functions"])
    report = json.dumps({"language": "python", "results": [
        {"test_case_id": 1, "code": "TC_A", "status": "PASS"}]})
    conn = sqlite3.connect(db)
    conn.executescript(OLD_SCHEMA)
    for module, version, status in [("trung", 1, "draft"), ("trung", 1, "locked"),
                                    ("trung", 1, "draft"), ("trung", 2, "draft")]:
        conn.execute("INSERT INTO contracts (module, version, status, languages, functions) "
                     "VALUES (?, ?, ?, '[\"python\"]', ?)", (module, version, status, functions))
    for code in ("TC_A", "tc_a"):  # look-alike codes were allowed before
        conn.execute(
            "INSERT INTO test_cases (contract_id, code, title, requirement_id, technique, "
            "priority, preconditions, steps, postconditions, function, inputs, expected, compare) "
            "VALUES (2, ?, '', 'R1', 'other', 'medium', '', '', '', 'tinh_tong', '[1, 2]', "
            "'{\"value\": 3}', '{}')", (code,))
    conn.execute("INSERT INTO submissions (contract_id, contract_version, language, filename, "
                 "created_at, source_code, report, summary) VALUES (1, 1, 'python', 'a.py', "
                 "'2026-11-27T00:00:00+00:00', '', ?, '{}')", (report,))
    conn.commit()
    conn.close()
    monkeypatch.setenv("UTEST_DB", str(db))

    for _ in range(2):  # a second start changes nothing
        with TestClient(app) as client:
            login_team(client)
            contracts = client.get("/api/contracts").json()
            # The locked duplicate keeps the number, the others move past the highest one.
            assert [(c["id"], c["version"], c["revision"]) for c in contracts] == [
                (1, 3, 2), (2, 1, 1), (3, 4, 2), (4, 2, 1)]
            assert client.get("/api/submissions/1").json()["contract_version"] == 3
            cases = client.get("/api/contracts/2/testcases").json()
            assert [c["revision"] for c in cases] == [1, 1]
            assert client.get("/api/contracts/2/traceability").status_code == 200
            assert client.get("/api/submissions/1/coverage").json()["status"] == "not_measured"

    with TestClient(app) as client:
        login_team(client)
        # Old rows without a title still run, and can be fixed without renaming the code.
        assert submit(client, 2).json()["summary"]["PASS"] == 2
        saved = put_case(client, cases[1], title="đã đặt tiêu đề")
        assert saved.status_code == 200, saved.text


# ------------------------------------------------------------- QA round 2: no more 500s

HUGE = 99999999999999999999999


@pytest.mark.parametrize("method, url", [
    ("get", f"/api/contracts/{HUGE}"),
    ("get", f"/api/contracts/{HUGE}/testcases"),
    ("get", f"/api/contracts/{HUGE}/submissions"),
    ("get", f"/api/contracts/{HUGE}/traceability"),
    ("get", f"/api/contracts/{HUGE}/skeleton?language=python"),
    ("get", f"/api/contracts/{HUGE}/bva?function=f&param=x"),
    ("get", f"/api/contracts/{HUGE}/testcases.xlsx"),
    ("get", f"/api/submissions/{HUGE}"),
    ("get", f"/api/submissions/{HUGE}/report.xlsx"),
    ("get", f"/api/contracts/-{HUGE}"),
    ("delete", f"/api/contracts/{HUGE}"),
    ("delete", f"/api/testcases/{HUGE}"),
    ("post", f"/api/contracts/{HUGE}/new-version"),
])
def test_huge_ids_are_404(client, method, url):
    response = getattr(client, method)(url)
    assert response.status_code == 404, response.text


def test_huge_ids_with_a_body_are_404(client):
    assert approve(client, HUGE, "dev", revision=1).status_code == 404
    assert put_contract(client, HUGE, CONTRACT, revision=1).status_code == 404
    assert client.post(f"/api/contracts/{HUGE}/testcases", json=case()).status_code == 404
    assert client.put(f"/api/testcases/{HUGE}", json=case()).status_code == 404
    assert submit(client, HUGE).status_code == 404


def send_raw(client, method, url, payload):
    """json.dumps escapes a lone surrogate, which is how a client can transmit one."""
    return client.request(method, url, content=json.dumps(payload),
                          headers={"Content-Type": "application/json"})


BAD = "x\ud800y"


@pytest.mark.parametrize("change", [
    {"module": BAD},
    {"functions": [{**CONTRACT["functions"][0], "description": BAD}]},
    {"functions": [{**CONTRACT["functions"][0], "name": BAD}]},
    {"languages": [BAD]},
])
def test_lone_surrogates_in_a_contract_are_422(client, change):
    response = send_raw(client, "POST", "/api/contracts", {**CONTRACT, **change})
    assert response.status_code == 422, response.text
    draft = make_contract(client)
    response = send_raw(client, "PUT", f"/api/contracts/{draft['id']}",
                        {**CONTRACT, **change, "revision": 1})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("change", [
    {"title": BAD}, {"code": BAD}, {"steps": BAD}, {"requirement_id": BAD}, {"function": BAD},
    {"inputs": [BAD, 1]}, {"inputs": [[{BAD: 1}], 1]},
    {"expected": {"value": BAD}}, {"expected": {"kind": "error", "value": [BAD]}},
    {"technique": BAD},
])
def test_lone_surrogates_in_a_test_case_are_422(client, change):
    contract_id = make_contract(client)["id"]
    url = f"/api/contracts/{contract_id}/testcases"
    response = send_raw(client, "POST", url, {**case(), **change})
    assert response.status_code == 422, response.text
    stored = add_case(client, contract_id)
    response = send_raw(client, "PUT", f"/api/testcases/{stored['id']}", {**stored, **change})
    assert response.status_code == 422, response.text
    assert client.get(url).json() == [stored]


@pytest.mark.parametrize("content", [
    {**CONTRACT, "version": HUGE},
    {**CONTRACT, "version": 0},
    {**CONTRACT, "functions": [{"name": "f", "returns": {"type": "void"}, "params": [
        {"name": "x", "type": "float64", "max": 10**400}]}]},
    {**CONTRACT, "functions": [{"name": "f", "returns": {"type": "void"}, "params": [
        {"name": "x", "type": "int64", "min": -10**400}]}]},
])
def test_absurd_numbers_in_a_contract_are_422(client, content):
    response = client.post("/api/contracts", json=content)
    assert response.status_code == 422, response.text


def test_deeply_nested_values_are_422_not_500(client):
    contract_id = make_contract(client)["id"]
    nested: list = []
    for _ in range(300):
        nested = [nested]
    response = client.post(f"/api/contracts/{contract_id}/testcases",
                           json=case(inputs=[nested, 1]))
    assert response.status_code == 422, response.text


# ------------------------------------------------------------------ QA round 2: minors

@pytest.mark.parametrize("name", ["main", "std", "utest_user_main", "UTEST_X", "a" * 65])
@pytest.mark.parametrize("position", ["module", "function", "param"])
def test_reserved_and_overlong_names_are_rejected(client, position, name):
    response = client.post("/api/contracts", json=contract_named(**{position: name}))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert ("tối đa 64" if len(name) > 64 else "dành riêng") in detail
    assert len(detail) < 300


def test_names_at_the_limit_are_accepted(client):
    make_contract(client, **contract_named(module="a" * 64, function="my_utest_", param="mains"))


@pytest.mark.parametrize("type_, bounds, fragment", [
    ("uint8", {"min": -5}, "min = -5 nằm ngoài phạm vi của uint8"),
    ("uint8", {"max": 300}, "max = 300 nằm ngoài phạm vi của uint8"),
    ("uint8[]", {"max": 256}, "nằm ngoài phạm vi của uint8"),
    ("int32", {"min": 0.5, "max": 0.7}, "phải là số nguyên"),
    ("int", {"max": 2**31}, "nằm ngoài phạm vi của int32"),
    ("uint64", {"max": 2**64}, "nằm ngoài phạm vi của uint64"),
    ("int64", {"min": -2**63 - 1}, "nằm ngoài phạm vi của int64"),
    ("float32", {"max": 1e39}, "nằm ngoài phạm vi của float32"),
])
def test_bounds_must_fit_the_type(client, type_, bounds, fragment):
    function = {"name": "f", "returns": {"type": "void"},
                "params": [{"name": "x", "type": type_, **bounds}]}
    response = client.post("/api/contracts", json={**CONTRACT, "functions": [function]})
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]


def test_integer_bounds_are_stored_exactly(client):
    big = 9007199254740993  # 2**53 + 1, not representable as a float
    params = [{"name": "a", "type": "int64", "min": -big, "max": big},
              {"name": "b", "type": "uint64", "max": U64_MAX},
              {"name": "c", "type": "int8", "min": -5.0, "max": 5.0},
              {"name": "d", "type": "float64", "min": 0.5}]
    function = {"name": "f", "returns": {"type": "void"}, "params": params}
    created = make_contract(client, functions=[function])
    stored = client.get(f"/api/contracts/{created['id']}").json()["functions"][0]["params"]
    assert [(p["min"], p["max"]) for p in stored] == [
        (-big, big), (None, U64_MAX), (-5, 5), (0.5, None)]
    assert all(type(stored[2][key]) is int for key in ("min", "max"))
    values = client.get(f"/api/contracts/{created['id']}/bva",
                        params={"function": "f", "param": "a"}).json()["values"]
    assert values == [-big - 1, -big, -big + 1, big - 1, big, big + 1]


@pytest.mark.parametrize("type_", ["float32", "float64"])
@pytest.mark.parametrize("bound", [0.0, 1.0, -1000000.0, 3.0e9, 1.0e30])
def test_float_bva_steps_survive_the_precision_of_the_type(client, type_, bound):
    def stored(value):  # the value as the tested function receives it
        return struct.unpack("f", struct.pack("f", value))[0] if type_ == "float32" else value

    below, edge, above = bva_of(client, type_, min=bound).json()["values"]
    assert stored(below) < stored(edge) < stored(above)
    assert above - below <= max(3e-6, abs(bound) * 2e-6)  # still close to the boundary


def test_float_bva_stays_finite_at_the_type_limit(client):
    values = bva_of(client, "float64", max=sys.float_info.max).json()["values"]
    assert all(math.isfinite(v) for v in values) and values[-1] == sys.float_info.max


@pytest.mark.parametrize("change, fragment", [
    ({"title": ""}, "title"),
    ({"title": "   "}, "title"),
    ({"code": "A\nB"}, "xuống dòng"),
    ({"code": "A\tB"}, "ký tự điều khiển"),
    ({"code": "A B"}, "xuống dòng"),
])
def test_descriptive_fields_are_checked(client, change, fragment):
    contract_id = make_contract(client)["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases",
                           json={**case(), **change})
    assert response.status_code == 422, response.text
    assert fragment in response.json()["detail"]


def test_codes_are_trimmed_and_unique_regardless_of_case(client):
    contract_id = make_contract(client)["id"]
    url = f"/api/contracts/{contract_id}/testcases"
    first = client.post(url, json={**case(code="  Tổng_Đ1\n"), "title": "  Tiêu đề  "}).json()
    assert (first["code"], first["title"]) == ("Tổng_Đ1", "Tiêu đề")
    for look_alike in ("tổng_đ1", "TỔNG_Đ1 ", unicodedata.normalize("NFD", "Tổng_Đ1")):
        response = client.post(url, json=case(code=look_alike))
        assert response.status_code == 409, look_alike
    second = add_case(client, contract_id, code="TC_2")
    assert put_case(client, second, code="tổng_đ1").status_code == 409
    assert put_case(client, first, code="TỔNG_đ1").status_code == 200  # its own code
    # The same code is fine in another contract.
    other = make_contract(client, module="khac")["id"]
    add_case(client, other, code="TC_2")


def test_framework_errors_are_in_vietnamese_too(client):
    assert client.get("/api/khong-co").json()["detail"] == "Không tìm thấy"
    wrong_method = client.patch("/api/contracts")
    assert wrong_method.status_code == 405 and "Phương thức" in wrong_method.json()["detail"]
    invalid = client.post("/api/contracts", json={})
    assert invalid.json()["detail"] \
        == "Dữ liệu không hợp lệ: body.module: thiếu trường bắt buộc"
    assert invalid.json()["errors"] == [
        {"loc": ["body", "module"], "msg": "thiếu trường bắt buộc"}]
    broken = client.post("/api/contracts", content=b"{", headers={
        "Content-Type": "application/json"})
    assert broken.status_code == 422 and "JSON không hợp lệ" in broken.json()["detail"]
    language = client.get("/api/contracts/1/skeleton", params={"language": "java"})
    assert "chỉ nhận: 'python', 'c' hoặc 'cpp'" in language.json()["detail"]
    assert "Không tìm thấy contract 5" == client.get("/api/contracts/5").json()["detail"]


# ------------------------------------------------------------------------- coverage

def submit_measured(client, contract_id, value="true"):
    return client.post(f"/api/contracts/{contract_id}/submissions",
                       files={"file": ("a.py", b"# code\n")},
                       data={"language": "python", "coverage": value})


def coverage_of(client, submission_id) -> dict:
    response = client.get(f"/api/submissions/{submission_id}/coverage")
    assert response.status_code == 200, response.text
    return response.json()


NOT_MEASURED = CoverageReport().model_dump(mode="json")


def test_coverage_is_off_unless_asked_for(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id)
    for response in (submit(client, contract_id), submit_measured(client, contract_id, "false")):
        assert response.status_code == 200, response.text
        assert coverage_of(client, response.json()["id"]) == NOT_MEASURED
    assert NOT_MEASURED["status"] == "not_measured"
    assert runner.coverage_calls == []
    assert submit_measured(client, contract_id, "perhaps").status_code == 422


def test_coverage_is_measured_stored_and_served(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id, code="TC_A")
    runner.coverage = CoverageReport.model_validate({
        "status": "partial", "message": "một phần \ud800", "tool": "fake 1.0",
        "lines_total": 2, "lines_covered": 1, "branches_total": 2, "branches_covered": 1,
        "lines": [{"line": 1, "tests": 1, "count": 2**40,
                   "branches": [{"id": "1:0", "tests": 1}, {"id": "1:1"}]}, {"line": 2}],
        "cases": [{"test_case_id": 1, "code": "TC_A", "state": "partial", "reason": "Timeout",
                   "lines": [1], "branches": ["1:0"], "unique_lines": [1]}],
        "duration_ms": 12.5})
    response = submit_measured(client, contract_id)
    assert response.status_code == 200, response.text
    submission = response.json()
    assert "coverage" not in submission

    call, = runner.coverage_calls
    assert call["source"] == "# code\n" and call["module"] == "tinh_toan"
    assert call["cases"] == [("TC_A", [1, 2])]
    assert [r.status for r in call["report"].results] == [Status.PASS]

    expected = {**runner.coverage.model_dump(mode="json"), "message": "một phần ?"}
    assert coverage_of(client, submission["id"]) == expected
    # Kept apart from the report, which the list loads in full.
    listed, = client.get(f"/api/contracts/{contract_id}/submissions").json()
    assert listed == submission


def test_coverage_gets_the_cases_that_ran_as_they_were_sent(client, runner, monkeypatch):
    original = lock(client, make_contract(client)["id"])
    add_case(client, original["id"], code="TC_SUM")
    add_case(client, original["id"], code="TC_DIV", function="chia", inputs=[4, 2], expected=2)
    draft = client.post(f"/api/contracts/{original['id']}/new-version").json()
    put_contract(client, draft["id"], {**CONTRACT, "functions": CONTRACT["functions"][1:]})
    lock(client, draft["id"])
    plain_run = runner.run

    def tampering_run(source_code, contract, test_cases, time_limit_s=2.0, files=None):
        report = plain_run(source_code, contract, test_cases, time_limit_s)
        for tc in test_cases:
            tc.inputs.append("changed by the run")
        test_cases.clear()
        return report

    monkeypatch.setattr(runner, "run", tampering_run)
    assert submit_measured(client, draft["id"]).status_code == 200
    assert runner.coverage_calls[0]["cases"] == [("TC_DIV", [4, 2])]  # not the BLOCKED one


@pytest.mark.parametrize("failure", ["raises", "returns nothing", "no runner support"])
def test_a_coverage_failure_never_loses_the_submission(client, runner, monkeypatch, caplog,
                                                       failure):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id)
    runner.statuses = {"TC_001": Status.FAIL}
    if failure == "raises":
        runner.coverage_error = RuntimeError("gcov exploded at C:\\secret")
    elif failure == "returns nothing":
        runner.coverage = None
    else:  # a runner that has not implemented the second pass yet
        monkeypatch.setattr(runner, "measure_coverage",
                            partial(Runner.measure_coverage, runner))
    response = submit_measured(client, contract_id)
    assert response.status_code == 200, response.text
    assert response.json()["summary"]["FAIL"] == 1
    stored = client.get(f"/api/submissions/{response.json()['id']}").json()
    assert stored["report"] == response.json()["report"]

    coverage = coverage_of(client, response.json()["id"])
    assert coverage["status"] == "unavailable"
    if failure == "no runner support":
        assert coverage["message"] == "not supported"
    else:
        assert "Không đo được độ phủ" in coverage["message"]
        assert "secret" not in coverage["message"]
        assert "coverage failed for submission" in caplog.text


@pytest.mark.parametrize("broken", [{"compile_ok": False}, {"contract_ok": False}])
def test_no_coverage_for_code_that_did_not_run(client, runner, broken):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id)
    runner.report = broken
    response = submit_measured(client, contract_id)
    assert response.status_code == 200, response.text
    assert runner.coverage_calls == []
    reason = ("không khớp contract" if "contract_ok" in broken
              else "không biên dịch hoặc không nạp được")
    assert coverage_of(client, response.json()["id"]) == {
        **NOT_MEASURED, "message": f"Không đo được độ phủ vì code {reason}."}
    # Not asked for: no reason to give.
    plain = submit(client, contract_id)
    assert coverage_of(client, plain.json()["id"]) == NOT_MEASURED


def test_coverage_of_an_unknown_submission_is_404(client):
    for submission_id in (5, HUGE):
        response = client.get(f"/api/submissions/{submission_id}/coverage")
        assert response.status_code == 404, response.text


# ------------------------------------------------------- QA round 2 (second pass): names

@pytest.mark.parametrize("name", [
    "int32_t", "uint8_t", "size_t", "int_fast16_t", "uintptr_t", "FILE", "time_t", "NULL", "EOF",
    "stdin", "stdout", "stderr", "errno", "offsetof", "INT32_MAX", "UINT8_C",
    "INT_MIN", "SIZE_MAX", "CHAR_BIT", "FLT_EPSILON", "SIGABRT", "EXIT_FAILURE", "RAND_MAX",
    "INFINITY", "__LINE__", "_WIN32",
])
@pytest.mark.parametrize("position", ["module", "function", "param"])
def test_c_types_and_macros_are_no_names_at_all(client, position, name):
    response = client.post("/api/contracts", json=contract_named(**{position: name}))
    assert response.status_code == 422, response.text
    assert f"'{name}' trùng với tên kiểu hoặc macro của C/C++" in response.json()["detail"]


@pytest.mark.parametrize("name", [
    "exit", "abort", "malloc", "free", "abs", "div", "rand", "system", "itoa", "printf",
    "scanf", "fopen", "remove", "memcpy", "strlen", "pow", "round", "log", "isdigit", "time",
    "signal",
])
def test_library_functions_cannot_name_a_function(client, name):
    response = client.post("/api/contracts", json=contract_named(function=name))
    assert response.status_code == 422, response.text
    assert f"tên hàm '{name}' trùng với hàm của thư viện chuẩn C" in response.json()["detail"]
    # Harmless as a parameter or module name.
    make_contract(client, **contract_named(module=name, param=name))


def test_ordinary_names_stay_available(client):
    names = ["max", "min", "sum", "add", "sort", "swap", "find", "count", "index", "read",
             "write", "open", "close", "average", "my_exit", "exit2", "Exit", "stdin_data",
             "int32", "integer_t", "size", "null", "_", "_x", "sig", "float_value"]
    functions = [{"name": name, "returns": {"type": "int32"},
                  "params": [{"name": "value", "type": "int32"}]} for name in names]
    make_contract(client, functions=functions)


@pytest.mark.parametrize("value, status", [
    ("a", 200), ("\u0000", 200), ("é", 200), ("\u00ff", 200),
    ("\u0100", 422), ("đ", 422), ("€", 422), ("\U0001f600", 422),
])
def test_char_is_one_byte(client, value, status):
    function = {"name": "f", "params": [{"name": "c", "type": "char"}],
                "returns": {"type": "char"}}
    contract_id = make_contract(client, functions=[function])["id"]
    url = f"/api/contracts/{contract_id}/testcases"
    for code, inputs, expected in (("IN", [value], "a"), ("OUT", ["a"], value)):
        response = client.post(url, json=case(code=code, function="f", inputs=inputs,
                                              expected=expected))
        assert response.status_code == status, response.text
        if status == 422:
            assert "nằm ngoài phạm vi của char" in response.json()["detail"]


# ------------------------------------------------- QA round 2 (second pass): demo labels

def test_approvals_nobody_gave_are_withdrawn_on_start(tmp_path, monkeypatch, runner,
                                                      login_team):
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "claimed.db"))
    with TestClient(app) as client:
        login_team(client)
        claimed = make_contract(client, module="gia")
        used = make_contract(client, module="da_chay")
        old = make_contract(client, module="cu")
        real = lock(client, make_contract(client, module="that")["id"])
        with connect(write=True) as conn:  # what the earlier demo seed used to store
            conn.execute("UPDATE contracts SET status = 'locked', approved_by_tester = 1, "
                         "approved_by_dev = 1 WHERE id IN (?, ?, ?)",
                         (claimed["id"], used["id"], old["id"]))
            conn.execute("UPDATE contracts SET created_at = NULL, created_by = NULL "
                         "WHERE id = ?", (old["id"],))
        assert submit(client, used["id"]).status_code == 200

    for _ in range(2):
        with TestClient(app) as client:
            login_team(client)
            stored = {c["module"]: c for c in client.get("/api/contracts").json()}
            assert stored["gia"]["status"] == "draft"
            assert not stored["gia"]["approved_by_tester"] and not stored["gia"]["approved_by_dev"]
            assert stored["gia"]["revision"] == 2
            assert stored["da_chay"]["status"] == "locked"   # something was run against it
            assert stored["cu"]["status"] == "locked"        # genuinely from before login
            assert stored["that"] == real


def test_oversize_body_is_413(client):
    response = client.post("/api/contracts", content=b" " * 2_100_000,
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_chunked_body_is_refused(client):
    response = client.post("/api/contracts", content=iter([b"{}"]),
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 411


def test_oversize_title_is_422(client):
    contract_id = make_contract(client)["id"]
    response = client.post(f"/api/contracts/{contract_id}/testcases", json=case(title="x" * 60_000))
    assert response.status_code == 422
    assert "dài quá" in response.json()["detail"]


def test_min_max_on_a_non_numeric_param_is_422(client):
    function = {"name": "f", "returns": {"type": "int"},
                "params": [{"name": "a", "type": "bool", "min": 1, "max": 5}]}
    response = client.post("/api/contracts", json={**CONTRACT, "functions": [function]})
    assert response.status_code == 422
    assert "chỉ dùng cho tham số kiểu số" in response.json()["detail"]


def test_delete_contract_checks_the_revision(client):
    draft = make_contract(client)
    url = f"/api/contracts/{draft['id']}"
    assert client.delete(url, params={"revision": draft["revision"] + 1}).status_code == 409
    assert client.get(url).status_code == 200
    assert client.delete(url, params={"revision": draft["revision"]}).status_code == 204


def test_delete_contract_refuses_when_test_cases_were_added(client):
    draft = make_contract(client)
    url = f"/api/contracts/{draft['id']}"
    add_case(client, draft["id"])      # someone else adds a case after the user saw 0
    assert client.delete(url, params={"revision": draft["revision"], "test_cases": 0}).status_code == 409
    assert client.delete(url, params={"revision": draft["revision"], "test_cases": 1}).status_code == 204


# ------------------------------------------------------------- files sent with the code

def submit_with(client, contract_id, extras, language="cpp"):
    return client.post(f"/api/contracts/{contract_id}/submissions",
                       files=[("file", ("tinh_toan.cpp", b"int x;\n")),
                              *[("extra_files", (name, body)) for name, body in extras]],
                       data={"language": language})


def test_extra_files_are_run_and_stored(client, runner):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    add_case(client, contract_id)
    response = submit_with(client, contract_id, [("a.h", b"#define A 1\n"),
                                                 ("Base\\b.h", b"int b;\n"),
                                                 ("src/Application/tinh_toan.cpp", b"old\n")])
    assert response.status_code == 200, response.text
    # paths are kept; the copy of the module file takes the submitted code
    stored = {"a.h": "#define A 1\n", "Base/b.h": "int b;\n",
              "src/Application/tinh_toan.cpp": "int x;\n"}
    assert runner.calls[0]["files"] == stored
    detail = client.get(f"/api/submissions/{response.json()['id']}").json()
    assert detail["extra_files"] == stored


@pytest.mark.parametrize("extras, language, message", [
    ([("a.h", b"")], "python", "Python chỉ nộp một file"),
    ([("a.py", b"")], "cpp", "chỉ nhận .h, .hpp, .cpp"),
    ([("a.c", b"")], "cpp", "chỉ nhận"),
    ([("utest_x.h", b"")], "cpp", "trùng tên file UTest dùng"),
    ([("a/tinh_toan.cpp", b""), ("b/tinh_toan.cpp", b"")], "cpp", "trùng tên file đang test"),
    ([("utest_x/a.h", b"")], "cpp", "trùng tên file UTest dùng"),
    ([("../a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("Base/../a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("/etc/a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("C:/x/a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("Base//a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("Base./a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("d/" * 8 + "a.h", b"")], "cpp", "đường dẫn tương đối"),
    ([("Base/a.h", b""), ("base/A.h", b"")], "cpp", "bị chọn hai lần"),
    ([("a.h", b""), ("A.h", b"")], "cpp", "bị chọn hai lần"),
    ([("a b.h", b"")], "cpp", "tên gồm chữ không dấu"),
])
def test_extra_files_are_refused(client, runner, extras, language, message):
    contract_id = lock(client, make_contract(client)["id"])["id"]
    response = submit_with(client, contract_id, extras, language)
    assert response.status_code == 422
    assert message in response.json()["detail"]
    assert runner.calls == []


def test_stubs_are_part_of_the_agreement(client):
    created = make_contract(client)
    contract_id = lock(client, created["id"])["id"]
    stored = client.get(f"/api/contracts/{contract_id}").json()
    assert stored["stubs"] == ""
    draft = client.post(f"/api/contracts/{contract_id}/new-version").json()
    response = put_contract(client, draft["id"], {**draft, "stubs": "int bsw(void) { return 1; }"})
    assert response.status_code == 200, response.text
    assert response.json()["stubs"] == "int bsw(void) { return 1; }"
