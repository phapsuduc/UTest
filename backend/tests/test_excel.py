"""Excel import / export and the Excel report. The language runners are replaced by a fake."""
from __future__ import annotations

import copy
import io
import json
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402

from app import excel, repository, runners  # noqa: E402
from app.db import connect  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AUDIT_FIELDS  # noqa: E402
from core.schema import (INT_RANGES, Compare, Expected, RunReport, Status,  # noqa: E402
                         TestResult as Result)

HEADERS = ["Mã TC", "Tiêu đề", "Requirement", "Kỹ thuật", "Ưu tiên", "Tiền điều kiện",
           "Các bước", "Hàm", "Input (JSON)", "Kết quả mong đợi", "Kiểu so sánh",
           "Sai số tuyệt đối", "Hậu điều kiện"]


def _param(name, type_, **extra):
    return {"name": name, "type": type_, **extra}


def _function(name, params, returns, description=""):
    return {"name": name, "params": params, "returns": {"type": returns},
            "description": description}


CONTRACT = {
    "module": "tinh_toan",
    "languages": ["python", "cpp"],
    "functions": [
        _function("tinh_tong", [_param("a", "int", min=-1000, max=1000),
                                _param("b", "int", min=-1000, max=1000)], "int",
                  "Tổng hai số nguyên"),
        _function("chia", [_param("a", "double"), _param("b", "double")], "double"),
        _function("nhan_long", [_param("a", "long")], "long"),
        _function("ghep", [_param("s", "string"), _param("c", "char"),
                           _param("flag", "bool")], "string"),
        _function("sap_xep", [_param("a", "int[]")], "int[]"),
        _function("ten", [_param("a", "string[]"), _param("b", "double[]")], "string[]"),
        _function("khoi_tao", [], "void"),
        # fixed-width types
        _function("hep", [_param("a", "int8"), _param("b", "uint8"), _param("c", "int16"),
                          _param("d", "uint16"), _param("e", "int32"), _param("f", "uint32")],
                  "uint32"),
        _function("rong", [_param("a", "int64", min=-(2**63), max=2**63 - 1),
                           _param("b", "uint64", min=0, max=2**64 - 1)], "uint64"),
        _function("mang", [_param("a", "uint8[]"), _param("b", "int64[]"),
                           _param("c", "uint64[]")], "uint64[]"),
        _function("so_thuc", [_param("a", "float32"), _param("b", "float64")], "float32"),
        _function("mang_thuc", [_param("a", "float32[]")], "float64[]"),
        _function("co_dau", [_param("a", "int64")], "int64"),
    ],
}

BIG = 9223372036854775807
INT64_MIN, UINT64_MAX = -(2**63), 2**64 - 1


def case(code="TC_001", function="tinh_tong", inputs=(1, 2), expected=3, **extra) -> dict:
    return {"code": code, "title": code, "function": function, "inputs": list(inputs),
            "expected": {"kind": "value", "value": expected}, **extra}


SAMPLE_CASES = [
    case("TC_TONG_001", title="Tổng hai số dương — kiểm thử đơn vị",
         requirement_id="REQ-01", technique="equivalence_partitioning", priority="high",
         preconditions="Đã nạp mô-đun\nDữ liệu hợp lệ", steps="- Bước 1: gọi hàm\n- Bước 2: so sánh",
         postconditions="Không đổi trạng thái", inputs=(5, 10), expected=15),
    case("TC_TONG_002", title="=1+1", requirement_id="007", technique="boundary_value_analysis",
         priority="low", preconditions="#N/A", steps="  thụt đầu dòng  ", inputs=(1000, 1000),
         expected=2000),
    case("TC_CHIA_001", "chia", (1, 3), 0.333333, technique="decision_table",
         compare={"mode": "float", "tolerance": 1e-5}),
    {**case("TC_CHIA_002", "chia", (1.0, 0), technique="error_guessing"),
     "expected": {"kind": "error"}},
    case("TC_CHIA_003", "chia", (2.5, 1.25), 2.0, compare={"mode": "exact", "tolerance": 0}),
    case("TC_CHIA_004", "chia", (0, 1), "NaN", compare={"mode": "float", "tolerance": 0.25}),
    case("TC_LONG_001", "nhan_long", (BIG,), -BIG - 1, technique="state_transition"),
    case("TC_GHEP_001", "ghep", ('Xin chào "bạn"\n\t\u0001', "é", True), "ERROR"),
    case("TC_GHEP_002", "ghep", ("", " ", False), ""),
    case("TC_SX_001", "sap_xep", ([3, 1, 2],), [1, 2, 3]),
    case("TC_TEN_001", "ten", (["Đức", "Ánh"], [1, 2.5]), []),
    case("TC_VOID_001", "khoi_tao", (), None, title="Hàm void"),
    case("TC_HEP_MIN", "hep", [INT_RANGES[t][0] for t in
                               ("int8", "uint8", "int16", "uint16", "int32", "uint32")], 0),
    case("TC_HEP_MAX", "hep", [INT_RANGES[t][1] for t in
                               ("int8", "uint8", "int16", "uint16", "int32", "uint32")],
         2**32 - 1),
    case("TC_RONG", "rong", (INT64_MIN, UINT64_MAX), 2**53 + 1),
    case("TC_MANG", "mang", ([0, 255], [INT64_MIN, 2**53 + 1], [UINT64_MAX]),
         [UINT64_MAX, 9007199254740993]),
    case("TC_THUC", "so_thuc", (1.5, 1e300), 1.25, compare={"mode": "float", "tolerance": 0.5}),
    case("TC_MANG_THUC", "mang_thuc", ([0.5, -2],), [0.5, "Infinity"],
         compare={"mode": "float", "tolerance": 1e-3}),
]


@pytest.fixture
def client(tmp_path, monkeypatch, login_team):
    monkeypatch.setenv("UTEST_DB", str(tmp_path / "excel.db"))
    with TestClient(app) as test_client:
        yield login_team(test_client)     # alice (all roles); test_client.dev is bob (dev)


def make_contract(client, **overrides) -> int:
    body = {**copy.deepcopy(CONTRACT), **overrides}
    taken = [c["module"] for c in client.get("/api/contracts").json()]
    if body["module"] in taken:          # module + version is unique
        body["module"] = f"{body['module']}_{len(taken) + 1}"
    response = client.post("/api/contracts", json=body)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def add_cases(client, contract_id, cases=SAMPLE_CASES) -> list[dict]:
    for item in cases:
        response = client.post(f"/api/contracts/{contract_id}/testcases", json=item)
        assert response.status_code == 200, response.text
    return list_cases(client, contract_id)


def list_cases(client, contract_id) -> list[dict]:
    return client.get(f"/api/contracts/{contract_id}/testcases").json()


def comparable(cases: list[dict]) -> list[str]:
    """JSON text per case without database fields: 1, 1.0 and true stay different."""
    skipped = ("id", "contract_id", "revision", *AUDIT_FIELDS)
    return [json.dumps({k: v for k, v in c.items() if k not in skipped},
                       sort_keys=True, ensure_ascii=False) for c in cases]


def download(client, url):
    response = client.get(url)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == excel.XLSX_MIME
    return response.content, response.headers["content-disposition"]


def export(client, contract_id) -> bytes:
    return download(client, f"/api/contracts/{contract_id}/testcases.xlsx")[0]


def load(content: bytes):
    return load_workbook(io.BytesIO(content))


def save(workbook) -> bytes:
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def sheet_file(rows: list[dict], headers=HEADERS, title="Test Cases") -> bytes:
    workbook = Workbook()
    ws = workbook.active
    ws.title = title
    ws.append(headers)
    for row in rows:
        ws.append([row.get(h) for h in headers])
    return save(workbook)


def row(code="TC_A", function="tinh_tong", inputs="[1, 2]", expected="3", **cells) -> dict:
    return {"Mã TC": code, "Tiêu đề": "Tiêu đề " + str(code), "Hàm": function,
            "Input (JSON)": inputs, "Kết quả mong đợi": expected, **cells}


def upload(client, contract_id, content, mode="preview", strict=False):
    return client.post(f"/api/contracts/{contract_id}/testcases/import",
                       params={"mode": mode, "strict": strict},
                       files={"file": ("tc.xlsx", content, excel.XLSX_MIME)})


def imported(client, contract_id, content, **kwargs) -> dict:
    response = upload(client, contract_id, content, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def commit_after_preview(client, contract_id, content, preview, overwrite=None, strict=False):
    form = {"base": json.dumps({r["row"]: r["revision"] for r in preview["rows"]})}
    if overwrite is not None:
        form["overwrite"] = json.dumps(overwrite)
    return client.post(f"/api/contracts/{contract_id}/testcases/import",
                       params={"mode": "commit", "strict": strict}, data=form,
                       files={"file": ("tc.xlsx", content, excel.XLSX_MIME)})


def overwritten(client, contract_id, content, strict=False) -> dict:
    """Preview, tick every conflict row, commit: what a user does to apply a hand-made file."""
    preview = imported(client, contract_id, content)
    ticks = [r["row"] for r in preview["rows"] if r["conflict"]]
    response = commit_after_preview(client, contract_id, content, preview, ticks, strict)
    assert response.status_code == 200, response.text
    return response.json()


# ----------------------------------------------------------------------- export

def test_export_layout(client):
    cid = make_contract(client)
    add_cases(client, cid)
    content, disposition = download(client, f"/api/contracts/{cid}/testcases.xlsx")
    assert 'filename="testcases_tinh_toan_v1.xlsx"' in disposition
    workbook = load(content)
    assert workbook.sheetnames == ["Test Cases", "Contract", "_lists"]
    assert workbook["_lists"].sheet_state == "hidden"
    ws = workbook["Test Cases"]
    assert [c.value for c in ws[1]] == [*HEADERS, excel.STAMP_HEADER]
    assert ws.max_row == len(SAMPLE_CASES) + 1
    assert ws["A2"].value == "TC_TONG_001"
    assert ws["B2"].value == "Tổng hai số dương — kiểm thử đơn vị"
    assert ws["D2"].value == "Phân vùng tương đương (EP)"
    assert ws["E2"].value == "Cao"
    assert ws["I2"].value == "[5, 10]"
    assert ws["J5"].value == "ERROR"
    # User text that looks like a formula or an Excel error stays plain text.
    assert (ws["B3"].value, ws["B3"].data_type) == ("=1+1", "s")
    assert (ws["F3"].value, ws["F3"].data_type) == ("#N/A", "s")

    reference = [[c.value for c in r] for r in workbook["Contract"].iter_rows()]
    flat = [v for r in reference for v in r]
    assert "Tổng hai số nguyên" in flat and "sap_xep" in flat and "(không có tham số)" in flat
    assert any(r[0] == "tinh_tong" and r[4] == "b" and r[5] == "int" and r[6:8] == [-1000, 1000]
               for r in reference)
    bounds = {(r[0], r[4]): (r[5], r[6], r[7]) for r in reference}
    assert bounds[("rong", "a")] == ("int64", str(INT64_MIN), str(2**63 - 1))
    assert bounds[("rong", "b")] == ("uint64", 0, str(UINT64_MAX))


def test_export_has_dropdowns(client):
    cid = make_contract(client)
    workbook = load(export(client, cid))
    validations = {str(v.sqref).split("2:")[0]: v
                   for v in workbook["Test Cases"].data_validations.dataValidation}
    assert set(validations) == {"H", "D", "E", "K"}    # Hàm, Kỹ thuật, Ưu tiên, Kiểu so sánh

    def choices(column):
        reference = validations[column].formula1.split("!")[1].replace("$", "")
        return [c[0].value for c in workbook["_lists"][reference]]

    assert choices("H") == [f["name"] for f in CONTRACT["functions"]]
    assert "Đoán lỗi (EG)" in choices("D") and len(choices("D")) == 6
    assert choices("E") == ["Cao", "Trung bình", "Thấp"]


def test_template_is_empty_with_same_layout(client):
    cid = make_contract(client)
    add_cases(client, cid)
    content, disposition = download(client, f"/api/contracts/{cid}/testcases-template.xlsx")
    assert 'filename="mau_testcases_tinh_toan_v1.xlsx"' in disposition
    workbook = load(content)
    ws = workbook["Test Cases"]
    assert [c.value for c in ws[1]] == [*HEADERS, excel.STAMP_HEADER] and ws.max_row == 1
    assert ws.column_dimensions["I"].number_format == "@"
    assert len(ws.data_validations.dataValidation) == 4
    assert imported(client, cid, content)["total"] == 0


def test_contract_without_functions(client):
    cid = make_contract(client, functions=[])
    content, _ = download(client, f"/api/contracts/{cid}/testcases-template.xlsx")
    assert len(load(content)["Test Cases"].data_validations.dataValidation) == 3


@pytest.mark.parametrize("path", ["testcases.xlsx", "testcases-template.xlsx"])
def test_unknown_contract(client, path):
    assert client.get(f"/api/contracts/99/{path}").status_code == 404
    assert upload(client, 99, b"x").status_code == 404
    assert client.get("/api/submissions/99/report.xlsx").status_code == 404


LONG_CASES = [
    case("TC_LONG_TEXT", "ghep", ("x" * 40_000, "a", True), "", steps="😀" * 20_000),
    case("TC_SHORT", inputs=(1, 2), expected=3),
]


def test_long_cells_are_cut_marked_and_warned(client):
    cid = make_contract(client)
    add_cases(client, cid, LONG_CASES)
    response = client.get(f"/api/contracts/{cid}/testcases.xlsx")
    assert response.status_code == 200, response.text
    assert response.headers["x-utest-truncated"] == "2"
    workbook = load(response.content)
    assert workbook.sheetnames == ["Test Cases", "Contract", "Cảnh báo", "_lists"]
    ws = workbook["Test Cases"]
    for reference in ("G2", "I2"):                       # Các bước (emoji), Input (JSON)
        value = ws[reference].value
        assert value.endswith(excel.CUT_MARKER)
        assert len(value.encode("utf-16-le")) // 2 <= 32_767      # as Excel counts
        assert ws[reference].fill.fgColor.rgb.endswith("FFEB9C")
    assert ws["I3"].value == "[1, 2]"                    # the other cells are complete
    warnings = workbook["Cảnh báo"]
    assert "bị cắt" in warnings["A1"].value
    listed = [[c.value for c in r] for r in warnings.iter_rows(min_row=3)]
    assert [r[:2] for r in listed] == [["TC_LONG_TEXT", "Các bước"],
                                       ["TC_LONG_TEXT", "Input (JSON)"]]


def test_no_warning_without_long_cells(client):
    cid = make_contract(client)
    add_cases(client, cid, SAMPLE_CASES[:1])
    response = client.get(f"/api/contracts/{cid}/testcases.xlsx")
    assert "x-utest-truncated" not in response.headers


def test_reimporting_cut_cells_keeps_the_stored_text(client):
    cid = make_contract(client)
    original = add_cases(client, cid, LONG_CASES)
    content = export(client, cid)
    result = imported(client, cid, content, mode="commit", strict=True)
    assert (result["unchanged"], result["invalid"]) == (2, 0), result
    assert sum("giữ nguyên" in w for w in result["rows"][0]["warnings"]) == 2
    assert list_cases(client, cid) == original

    workbook = load(content)                               # edit another cell of that row
    workbook["Test Cases"]["B2"].value = "Tiêu đề mới"
    result = imported(client, cid, save(workbook), mode="commit")
    assert result["updated"] == 1, result
    stored = list_cases(client, cid)[0]
    assert stored["title"] == "Tiêu đề mới"
    assert (stored["steps"], stored["inputs"]) == (original[0]["steps"], original[0]["inputs"])


def test_cut_cells_are_never_imported(client):
    source = make_contract(client)
    add_cases(client, source, LONG_CASES)
    content = export(client, source)

    # into a contract that does not hold the full text
    target = make_contract(client)
    result = imported(client, target, content, mode="commit")
    assert (result["created"], result["invalid"]) == (1, 1)
    assert all("bị cắt" in e for e in result["rows"][0]["errors"])
    assert [c["code"] for c in list_cases(client, target)] == ["TC_SHORT"]

    # edited inside a cut cell
    workbook = load(content)
    cell = workbook["Test Cases"]["G2"]
    cell.value = "đã sửa " + cell.value[100:]
    result = imported(client, source, save(workbook))
    assert result["invalid"] == 1 and "Các bước" in result["rows"][0]["errors"][0]


# ------------------------------------------------------------------- round trip

def test_round_trip_into_empty_contract(client):
    source = make_contract(client)
    original = add_cases(client, source)
    target = make_contract(client)

    result = imported(client, target, export(client, source), mode="commit", strict=True)
    assert result["committed"] is True, result
    assert (result["total"], result["created"], result["invalid"]) == (len(original), len(original), 0)
    assert comparable(list_cases(client, target)) == comparable(original)


def test_round_trip_into_same_contract_changes_nothing(client):
    cid = make_contract(client)
    original = add_cases(client, cid)
    result = imported(client, cid, export(client, cid), mode="commit")
    assert (result["unchanged"], result["created"], result["updated"]) == (len(original), 0, 0)
    assert list_cases(client, cid) == original


def test_round_trip_with_control_characters_changes_nothing(client):
    cid = make_contract(client)
    original = add_cases(client, cid, [case("TC_CTRL", title="a\x01b", steps="l1\r\nl2\rl3",
                                            inputs=(1, 2), expected=3)])
    result = imported(client, cid, export(client, cid), mode="commit")
    assert (result["unchanged"], result["updated"]) == (1, 0), result
    assert list_cases(client, cid) == original


def test_round_trip_after_excel_resaves_the_file(client):
    """Load and save once more: cell values must survive a second writer."""
    source = make_contract(client)
    original = add_cases(client, source)
    target = make_contract(client)
    content = save(load(export(client, source)))
    assert imported(client, target, content, mode="commit")["invalid"] == 0
    assert comparable(list_cases(client, target)) == comparable(original)


def test_needs_review_is_kept_when_unchanged_and_cleared_when_edited(client):
    cid = make_contract(client)
    add_cases(client, cid, SAMPLE_CASES[:2])
    newer = client.post(f"/api/contracts/{cid}/new-version").json()["id"]
    workbook = load(export(client, newer))
    workbook["Test Cases"]["B3"].value = "Đã sửa trong Excel"
    result = imported(client, newer, save(workbook), mode="commit")
    assert [r["action"] for r in result["rows"]] == ["unchanged", "update"]
    first, second = list_cases(client, newer)
    assert first["needs_review"] is True
    assert (second["needs_review"], second["title"]) == (False, "Đã sửa trong Excel")


# ----------------------------------------------------------------------- import

def test_preview_reports_bad_rows_with_row_numbers_and_writes_nothing(client):
    cid = make_contract(client)
    content = sheet_file([
        row("TC_OK"),                                                      # row 2
        row("TC_FUNC", function="khong_co"),                               # 3
        row("TC_JSON", inputs="[1, 2"),                                    # 4
        row("TC_COUNT", inputs="[1]"),                                     # 5
        row("TC_TYPE", expected='"ba"'),                                   # 6
        {},                                                                # 7: blank, skipped
        row(None),                                                         # 8
        row("TC_OK"),                                                      # 9: duplicate
        row("TC_TECH", **{"Kỹ thuật": "linh tinh", "Ưu tiên": "gấp"}),     # 10
        row("TC_TOL", **{"Kiểu so sánh": "float", "Sai số tuyệt đối": -1}),          # 11
        row("TC_SCALAR", inputs="5"),                                      # 12
        row("TC_CMP", **{"Kiểu so sánh": "gần đúng", "Sai số tuyệt đối": "abc"}),    # 13
        row("TC_RANGE", inputs="[5000, 1]", expected="5001"),              # 14: warning only
    ])
    result = imported(client, cid, content)
    rows = {r["row"]: r for r in result["rows"]}
    assert sorted(rows) == [2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14]
    assert [n for n, r in rows.items() if r["ok"]] == [2, 14]
    assert (result["total"], result["valid"], result["invalid"], result["created"]) == (12, 2, 10, 2)
    assert result["committed"] is False

    def errors(number):
        return " | ".join(rows[number]["errors"])

    assert "khong_co" in errors(3) and "không có trong contract" in errors(3)
    assert "Input (JSON)" in errors(4) and "JSON" in errors(4)
    assert "cần 2 đầu vào, nhận được 1" in errors(5)
    assert "kết quả mong đợi" in errors(6)
    assert "không được để trống" in errors(8)
    assert "trùng với dòng 2" in errors(9)
    assert "Kỹ thuật" in errors(10) and "Ưu tiên" in errors(10)
    assert "compare.tolerance phải là số" in errors(11)
    assert "mảng JSON" in errors(12)
    assert "Kiểu so sánh" in errors(13)
    assert rows[14]["warnings"] and "ngoài khoảng của contract" in rows[14]["warnings"][0]
    assert list_cases(client, cid) == []


def test_import_uses_the_same_checks_as_the_api(client):
    cid = make_contract(client)
    bad = case("TC_BAD", inputs=(1, "x"))
    api_detail = client.post(f"/api/contracts/{cid}/testcases", json=bad).json()["detail"]
    content = sheet_file([row("TC_BAD", inputs='[1, "x"]')])
    assert imported(client, cid, content)["rows"][0]["errors"] == [api_detail]


def test_commit_saves_valid_rows_and_updates_by_code(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_OLD", title="Cũ", requirement_id="REQ-9")])
    old_id = list_cases(client, cid)[0]["id"]
    content = sheet_file([
        row("TC_NEW"), row("TC_BAD", inputs="oops"),
        row("TC_OLD", inputs="[2, 2]", expected="4", Requirement="REQ-10"),
    ])
    result = overwritten(client, cid, content)
    assert (result["committed"], result["created"], result["updated"], result["invalid"]) == (True, 1, 1, 1)
    stored = {c["code"]: c for c in list_cases(client, cid)}
    assert set(stored) == {"TC_OLD", "TC_NEW"}
    assert stored["TC_OLD"]["id"] == old_id
    assert stored["TC_OLD"]["inputs"] == [2, 2] and stored["TC_OLD"]["requirement_id"] == "REQ-10"


def test_codes_are_matched_regardless_of_letter_case(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_Old", title="Cũ")])
    old_id = list_cases(client, cid)[0]["id"]
    content = sheet_file([row("tc_old"), row("TC_NEW"), row("tc_new")])
    result = overwritten(client, cid, content)
    assert [r["action"] for r in result["rows"]] == ["update", "create", None], result
    assert "trùng với dòng 3" in result["rows"][2]["errors"][0]
    stored = {c["code"]: c for c in list_cases(client, cid)}
    assert set(stored) == {"tc_old", "TC_NEW"} and stored["tc_old"]["id"] == old_id


def test_blank_title_is_refused_like_in_the_api(client):
    cid = make_contract(client)
    result = imported(client, cid, sheet_file([row("TC_A", **{"Tiêu đề": "  "})]), mode="commit")
    assert result["committed"] is False
    assert "tiêu đề (title) không được để trống" in result["rows"][0]["errors"][0]


@pytest.mark.parametrize("change", ["edited", "deleted", "added"])
def test_commit_is_refused_when_data_changed_after_the_preview(client, change):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_OLD", title="Cũ")])
    content = sheet_file([row("TC_OLD"), row("TC_NEW")])
    preview = imported(client, cid, content)
    assert [r["revision"] for r in preview["rows"]] == [1, None]

    old = list_cases(client, cid)[0]
    if change == "edited":
        response = client.put(f"/api/testcases/{old['id']}", json={**old, "title": "Người khác sửa"})
    elif change == "deleted":
        response = client.delete(f"/api/testcases/{old['id']}")
    else:
        response = client.post(f"/api/contracts/{cid}/testcases", json=case("TC_NEW"))
    assert response.status_code in (200, 204), response.text
    before = list_cases(client, cid)

    refused = commit_after_preview(client, cid, content, preview)
    assert refused.status_code == 409, refused.text
    assert "xem trước lại" in refused.json()["detail"]
    assert list_cases(client, cid) == before

    again = overwritten(client, cid, content)
    assert again["committed"] and again["conflicts"] == 0, again


def test_commit_after_an_unrelated_change_goes_through(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_OTHER")])
    content = sheet_file([row("TC_NEW")])
    preview = imported(client, cid, content)
    other = list_cases(client, cid)[0]
    client.put(f"/api/testcases/{other['id']}", json={**other, "title": "Đổi"})
    assert commit_after_preview(client, cid, content, preview).json()["created"] == 1


def test_update_by_import_raises_the_revision(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_OLD", title="Cũ")])
    overwritten(client, cid, sheet_file([row("TC_OLD")]))
    assert list_cases(client, cid)[0]["revision"] == 2


@pytest.mark.parametrize("base", ["nonsense", "[1]"])
def test_malformed_base(client, base):
    cid = make_contract(client)
    response = client.post(f"/api/contracts/{cid}/testcases/import", params={"mode": "commit"},
                           data={"base": base},
                           files={"file": ("tc.xlsx", sheet_file([row()]), excel.XLSX_MIME)})
    assert response.status_code == 422 and "base" in response.json()["detail"]


def test_strict_is_all_or_nothing(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_OLD", title="Cũ")])
    before = list_cases(client, cid)
    content = sheet_file([row("TC_NEW"), row("TC_OLD"), row("TC_BAD", inputs="oops")])
    result = imported(client, cid, content, mode="commit", strict=True)
    assert result["committed"] is False
    assert (result["created"], result["updated"], result["unchanged"], result["invalid"]) == (0, 0, 0, 1)
    assert list_cases(client, cid) == before
    # Preview ignores strict and still shows what a non-strict commit would do.
    preview = imported(client, cid, content, strict=True)
    assert (preview["created"], preview["updated"], preview["conflicts"]) == (1, 0, 1)


def test_commit_with_no_valid_row(client):
    cid = make_contract(client)
    result = imported(client, cid, sheet_file([row("TC_BAD", inputs="oops")]), mode="commit")
    assert result["committed"] is False and list_cases(client, cid) == []


def test_hand_typed_cells(client):
    """What a tester gets when Excel stores numbers and booleans, or types labels loosely."""
    cid = make_contract(client)
    content = sheet_file([
        row("TC_NUM", expected=3),
        row("TC_FLOAT_INT", expected=3.0),
        row("TC_DOUBLE", "chia", "[1, 4]", 0.25, **{"Kỹ thuật": "bva", "Ưu tiên": " CAO "}),
        row("TC_VOID", "khoi_tao", None, None),
        row("TC_ERR", expected="phải báo lỗi"),
        row("TC_SX", "sap_xep", "[[2, 1]]", "[1, 2]",
            **{"Kỹ thuật": unicodedata.normalize("NFD", "Đoán lỗi (EG)"),
               "Kiểu so sánh": "Bằng chính xác"}),
        row("TC_TOL", "chia", "[1, 3]", "0.333", **{"Sai số tuyệt đối": "0,01"}),
        row(123, **{"Requirement": 7.0}),
    ])
    result = imported(client, cid, content, mode="commit", strict=True)
    assert result["committed"], result
    stored = {c["code"]: c for c in list_cases(client, cid)}
    assert stored["TC_NUM"]["expected"] == {"kind": "value", "value": 3}
    assert type(stored["TC_FLOAT_INT"]["expected"]["value"]) is int
    double = stored["TC_DOUBLE"]
    assert (double["technique"], double["priority"]) == ("boundary_value_analysis", "high")
    assert double["compare"] == {"mode": "float", "tolerance": 1e-6}     # UI default
    assert stored["TC_NUM"]["compare"]["mode"] == "exact"
    assert stored["TC_NUM"]["technique"] == "other" and stored["TC_NUM"]["priority"] == "medium"
    assert stored["TC_VOID"]["inputs"] == []
    assert stored["TC_ERR"]["expected"] == {"kind": "error", "value": None}
    assert stored["TC_SX"]["technique"] == "error_guessing"
    assert stored["TC_TOL"]["compare"]["tolerance"] == 0.01
    assert stored["123"]["requirement_id"] == "7"


def test_large_numeric_cells_are_warned(client):
    cid = make_contract(client)
    content = sheet_file([
        row("TC_ABOVE_2_53", "co_dau", "[1]", float(2**53 + 2)),
        row("TC_16_DIGITS", "co_dau", "[1]", 1234567890123450),
        row("TC_15_DIGITS", "co_dau", "[1]", 999_999_999_999_999),
        row("TC_TEXT", "co_dau", "[9007199254740993]", "9007199254740993"),
        row("TC_OVERFLOW", "nhan_long", "[1]", 9.22337203685478e18),
        row("TC_FLOAT", "so_thuc", "[1, 2]", 1e20),
        row("TC_REQ", **{"Requirement": 12345678901234567.0}),
    ])
    result = imported(client, cid, content, mode="commit")
    rows = {r["code"]: r for r in result["rows"]}

    def warned(code):
        return [w for w in rows[code]["warnings"] if "làm tròn" in w]

    for code in ("TC_ABOVE_2_53", "TC_16_DIGITS", "TC_FLOAT"):
        assert rows[code]["ok"] and warned(code)[0].startswith("Kết quả mong đợi"), rows[code]
    assert not warned("TC_15_DIGITS") and not warned("TC_TEXT")
    assert not rows["TC_OVERFLOW"]["ok"] and warned("TC_OVERFLOW")
    assert "nằm ngoài phạm vi của int64" in rows["TC_OVERFLOW"]["errors"][0]
    assert warned("TC_REQ")[0].startswith("Requirement")
    stored = {c["code"]: c for c in list_cases(client, cid)}
    assert stored["TC_TEXT"]["inputs"] == [9007199254740993]
    assert stored["TC_TEXT"]["expected"]["value"] == 9007199254740993       # exact
    assert stored["TC_ABOVE_2_53"]["expected"]["value"] == 2**53 + 2


@pytest.mark.parametrize("type_", sorted(INT_RANGES) + ["int", "long"])
def test_whole_float_cell_for_every_integer_type(client, type_):
    cid = make_contract(client, functions=[_function("f", [], type_)])
    content = sheet_file([row("TC_F", "f", None, 5.0)])
    result = imported(client, cid, content, mode="commit")
    assert result["created"] == 1, result
    stored = list_cases(client, cid)[0]
    assert type(stored["expected"]["value"]) is int and stored["compare"]["mode"] == "exact"


@pytest.mark.parametrize("type_", ["float32", "float64", "double", "float32[]", "float64[]",
                                   "double[]"])
def test_blank_compare_mode_is_float_for_float_returns(client, type_):
    cid = make_contract(client, functions=[_function("f", [], type_)])
    expected = "[1.5]" if type_.endswith("[]") else "1.5"
    assert imported(client, cid, sheet_file([row("TC_F", "f", None, expected)]),
                    mode="commit")["created"] == 1
    assert list_cases(client, cid)[0]["compare"]["mode"] == "float"


def test_out_of_range_for_fixed_width_types(client):
    cid = make_contract(client)
    content = sheet_file([
        row("TC_A", "hep", "[128, 0, 0, 0, 0, 0]", "0"),
        row("TC_B", "rong", f"[0, {UINT64_MAX + 1}]", "0"),
        row("TC_C", "hep", "[0, 0, 0, 0, 0, 0]", -1),
    ])
    errors = [r["errors"][0] for r in imported(client, cid, content)["rows"]]
    assert "nằm ngoài phạm vi của int8" in errors[0]
    assert "nằm ngoài phạm vi của uint64" in errors[1]
    assert "nằm ngoài phạm vi của uint32" in errors[2]


def test_error_cells(client):
    cid = make_contract(client)
    content = sheet_file([row("TC_ERRCELL", **{"Các bước": "#NAME?"})])
    assert "#NAME?" in imported(client, cid, content)["rows"][0]["errors"][0]


@pytest.mark.parametrize("header", ["Sai số", "Sai số tuyệt đối"])
def test_old_and_new_tolerance_header(client, header):
    cid = make_contract(client)
    headers = [header if h == "Sai số tuyệt đối" else h for h in HEADERS]
    content = sheet_file([row("TC_A", "chia", "[1, 2]", "0.5",
                              **{header: 0.125, "Kiểu so sánh": "Số thực (sai số tuyệt đối)"})],
                         headers)
    result = imported(client, cid, content, mode="commit")
    assert result["created"] == 1 and not result["notes"], result
    assert list_cases(client, cid)[0]["compare"] == {"mode": "float", "tolerance": 0.125}


def test_columns_can_be_reordered_and_optional_ones_missing(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_KEEP", steps="Giữ nguyên", priority="high")])
    headers = ["Ghi chú", "Kết quả mong đợi", "Input (JSON)", "Hàm", "Tiêu đề",
               unicodedata.normalize("NFD", "Mã TC")]
    cells = {"Kết quả mong đợi": "7", "Input (JSON)": "[3, 4]", "Hàm": "tinh_tong",
             "Tiêu đề": "Mới", headers[-1]: "TC_KEEP", "Ghi chú": "bỏ qua"}
    result = overwritten(client, cid, sheet_file([cells], headers, title="Sheet1"))
    assert result["updated"] == 1, result
    assert any("Các bước" in note for note in result["notes"])
    stored = list_cases(client, cid)[0]
    assert (stored["steps"], stored["priority"], stored["title"]) == ("Giữ nguyên", "high", "Mới")
    assert stored["inputs"] == [3, 4]


def test_title_rows_above_the_header(client):
    cid = make_contract(client)
    workbook = load(sheet_file([row("TC_A")]))
    workbook["Test Cases"].insert_rows(1, 2)
    workbook["Test Cases"]["A1"] = "Bộ test case dự án"
    result = imported(client, cid, save(workbook))
    assert [(r["row"], r["ok"]) for r in result["rows"]] == [(4, True)]


def test_missing_required_column(client):
    cid = make_contract(client)
    headers = [h for h in HEADERS if h != "Input (JSON)"]
    response = upload(client, cid, sheet_file([row()], headers))
    assert response.status_code == 422 and "Input (JSON)" in response.json()["detail"]


@pytest.mark.parametrize("content", [b"", b"not a workbook", b"PK\x03\x04broken"])
def test_not_an_excel_file(client, content):
    cid = make_contract(client)
    response = upload(client, cid, content)
    assert response.status_code == 422 and ".xlsx" in response.json()["detail"]


def test_workbook_without_header(client):
    cid = make_contract(client)
    workbook = Workbook()
    workbook.active.append(["a", "b"])
    response = upload(client, cid, save(workbook))
    assert response.status_code == 422 and "Mã TC" in response.json()["detail"]


def test_upload_limits(client, monkeypatch):
    cid = make_contract(client)
    content = sheet_file([row("TC_A"), row("TC_B")])
    monkeypatch.setattr(excel, "MAX_DATA_ROWS", 1)
    assert upload(client, cid, content).status_code == 422
    monkeypatch.setattr(excel, "MAX_UNPACKED_BYTES", 10)
    assert upload(client, cid, content).status_code == 413
    monkeypatch.setattr(excel, "MAX_UPLOAD_BYTES", 10)
    assert upload(client, cid, content).status_code == 413


def test_bad_mode(client):
    cid = make_contract(client)
    assert upload(client, cid, sheet_file([]), mode="delete").status_code == 422


def test_excel_routes_need_a_login_and_import_needs_a_tester(client):
    cid = make_contract(client)
    anonymous = TestClient(app)
    for path in (f"contracts/{cid}/testcases.xlsx", f"contracts/{cid}/testcases-template.xlsx",
                 "submissions/1/report.xlsx"):
        assert anonymous.get(f"/api/{path}").status_code == 401, path
    assert upload(anonymous, cid, sheet_file([row()])).status_code == 401
    assert client.dev.get(f"/api/contracts/{cid}/testcases.xlsx").status_code == 200
    for mode in ("preview", "commit"):
        assert upload(client.dev, cid, sheet_file([row()]), mode=mode).status_code == 403
    assert list_cases(client, cid) == []


def test_import_records_who_wrote(client):
    cid = make_contract(client)
    assert imported(client, cid, sheet_file([row("TC_A")]), mode="commit")["created"] == 1
    stored = list_cases(client, cid)[0]
    assert (stored["created_by_name"], stored["updated_by_name"]) == ("Alice", "Alice")


def test_cross_site_import_is_blocked(client):
    cid = make_contract(client)
    response = client.post(f"/api/contracts/{cid}/testcases/import",
                           headers={"Origin": "http://evil.example"},
                           files={"file": ("tc.xlsx", sheet_file([row()]))})
    assert response.status_code == 403


# ----------------------------------------------------------------------- report

class FakeRunner:
    def run(self, source_code, contract, test_cases, time_limit_s=2.0, files=None):
        statuses = [Status.PASS, Status.FAIL, Status.BLOCKED, Status.NOT_RUN]
        messages = ["", "Wrong answer", "Compile error", ""]
        actuals = [15, '=HYPERLINK("x")\x1b[31m', None, None]
        return RunReport(
            language="python", compile_output="cảnh báo\x1b[0m",
            contract_errors=["tên tham số khác"],
            results=[Result(test_case_id=tc.id, code=tc.code, status=statuses[i % 4],
                            message=messages[i % 4], actual=actuals[i % 4], time_ms=1.26)
                     for i, tc in enumerate(test_cases)])


def approve(client, contract_id):
    for role, person in (("tester", client), ("dev", client.dev)):
        revision = client.get(f"/api/contracts/{contract_id}").json()["revision"]
        response = person.post(f"/api/contracts/{contract_id}/approve",
                               json={"role": role, "revision": revision})
        assert response.status_code == 200, response.text


def run_submission(client, monkeypatch, cases) -> tuple[int, int]:
    monkeypatch.setattr(runners, "get_runner", lambda language: FakeRunner())
    cid = make_contract(client)
    add_cases(client, cid, cases)
    approve(client, cid)
    response = client.post(f"/api/contracts/{cid}/submissions",
                           files={"file": ("tính_toán.py", b"pass")}, data={"language": "python"})
    assert response.status_code == 200, response.text
    return cid, response.json()["id"]


def test_report_workbook(client, monkeypatch):
    cases = [SAMPLE_CASES[0], SAMPLE_CASES[1], SAMPLE_CASES[2], SAMPLE_CASES[3]]
    cid, sid = run_submission(client, monkeypatch, cases)
    content, disposition = download(client, f"/api/submissions/{sid}/report.xlsx")
    assert f'filename="bao_cao_tinh_toan_v1_lan{sid}.xlsx"' in disposition
    workbook = load(content)
    assert workbook.sheetnames == ["Tổng hợp", "Kết quả"]

    summary = {r[0].value: r[1] for r in workbook["Tổng hợp"].iter_rows(max_col=2) if r[0].value}
    assert summary["Module (contract)"].value == "tinh_toan"
    assert summary["Phiên bản contract"].value == 1
    assert summary["Ngôn ngữ"].value == "Python"
    assert [summary[label].value for label in ("Người nộp", "Tester duyệt", "Dev duyệt")] == [
        "Alice", "Alice", "Bob"]
    assert summary["File code"].value == "tính_toán.py"
    assert summary["Thời điểm chạy"].value
    assert summary["Tổng số test case"].value == 4
    assert [summary[s].value for s in ("PASS", "FAIL", "BLOCKED", "NOT_RUN")] == [1, 1, 1, 1]
    assert summary["Tỷ lệ PASS"].value == 0.25 and summary["Tỷ lệ PASS"].number_format == "0.0%"
    assert summary["Lỗi / cảnh báo contract"].value == "tên tham số khác"

    ws = workbook["Kết quả"]
    header = [c.value for c in ws[1]]
    rows = [dict(zip(header, r)) for r in ws.iter_rows(min_row=2)]
    assert [r["Mã TC"].value for r in rows] == [c["code"] for c in cases]
    assert [r["Trạng thái"].value for r in rows] == ["PASS", "FAIL", "BLOCKED", "NOT_RUN"]
    colours = [r["Trạng thái"].fill.fgColor.rgb[-6:] for r in rows]
    assert colours == ["C6EFCE", "FFC7CE", "FFEB9C", "D9D9D9"]
    assert rows[0]["Tiêu đề"].value == "Tổng hai số dương — kiểm thử đơn vị"
    assert rows[0]["Kết quả thực tế"].value == "15"
    assert rows[0]["Thời gian (ms)"].value == 1.3
    assert rows[1]["Tiêu đề"].data_type == "s"
    assert rows[1]["Kết quả thực tế"].data_type == "s"
    assert rows[2]["Kết quả mong đợi"].value == "0.333333"
    assert rows[2]["Sai số tuyệt đối"].value == 1e-5
    assert rows[0]["Sai số tuyệt đối"].value == "—"
    assert rows[2]["Thời gian (ms)"].value == "—"
    assert rows[3]["Kết quả mong đợi"].value == "Phải báo lỗi"
    assert "ERROR" not in [c.value for r in ws.iter_rows() for c in r]


def test_report_without_results_and_deleted_test_case(client, monkeypatch):
    cid, empty = run_submission(client, monkeypatch, [])
    workbook = load(download(client, f"/api/submissions/{empty}/report.xlsx")[0])
    summary = {r[0].value: r[1].value for r in workbook["Tổng hợp"].iter_rows(max_col=2)}
    assert summary["Tổng số test case"] == 0 and summary["Tỷ lệ PASS"] == "—"
    assert workbook["Kết quả"].max_row == 1

    cid, sid = run_submission(client, monkeypatch, SAMPLE_CASES[:1])
    client.delete(f"/api/testcases/{list_cases(client, cid)[0]['id']}")
    workbook = load(download(client, f"/api/submissions/{sid}/report.xlsx")[0])
    assert workbook["Kết quả"]["B2"].value == "(test case không còn)"
    assert workbook["Kết quả"]["K2"].value == "PASS"


def store_submission(contract_id, results) -> int:
    """A submission exactly as given, so a test controls which results carry a snapshot."""
    with connect(write=True) as conn:
        contract = repository.get_contract(conn, contract_id)
        report = RunReport(language="python", results=results)
        return repository.insert_submission(conn, contract, "python", "a.py", "", report, None).id


def report_rows(client, submission_id):
    response = client.get(f"/api/submissions/{submission_id}/report.xlsx")
    assert response.status_code == 200, response.text
    workbook = load(response.content)
    ws = workbook["Kết quả"]
    header = [c.value for c in ws[1]]
    rows = {r[0].value: dict(zip(header, r)) for r in ws.iter_rows(min_row=2)}
    summary = "\n".join(str(r[0].value) for r in workbook["Tổng hợp"].iter_rows() if r[0].value)
    return rows, summary, response


def test_report_shows_what_was_executed(client):
    cid = make_contract(client)
    stored = add_cases(client, cid, [
        case("TC_SNAP", inputs=(1, 2), expected=3), case("TC_OLD", inputs=(1, 1), expected=2),
        case("TC_GONE", inputs=(2, 2), expected=4)])
    ids = {c["code"]: c["id"] for c in stored}
    snapshot = dict(function="chia", inputs=[UINT64_MAX, 2], compare=Compare(mode="float",
                                                                             tolerance=0.5))
    sid = store_submission(cid, [
        Result(test_case_id=ids["TC_SNAP"], code="TC_SNAP", status=Status.PASS, actual=1,
               expected=Expected(value=1), **snapshot),
        Result(test_case_id=ids["TC_OLD"], code="TC_OLD", status=Status.PASS, actual=2),
        Result(test_case_id=ids["TC_GONE"], code="TC_GONE", status=Status.PASS,
               expected=Expected(kind="error"), **snapshot),
        Result(test_case_id=9999, code="TC_NEVER", status=Status.BLOCKED),
    ])
    # edit after the run, and delete one case
    edited = case("TC_SNAP", inputs=(7, 7), expected=999)
    assert client.put(f"/api/testcases/{ids['TC_SNAP']}",
                      json={**stored[0], **edited}).status_code == 200
    assert client.delete(f"/api/testcases/{ids['TC_GONE']}").status_code == 204

    rows, summary, _ = report_rows(client, sid)
    snap = rows["TC_SNAP"]
    assert [snap[h].value for h in ("Hàm", "Input (JSON)", "Kết quả mong đợi",
                                    "Sai số tuyệt đối")] == [
        "chia", f"[{UINT64_MAX}, 2]", "1", 0.5]
    assert snap["Dữ liệu đã chạy"].value == excel.SOURCE_SNAPSHOT

    old = rows["TC_OLD"]
    assert old["Input (JSON)"].value == "[1, 1]"
    assert old["Dữ liệu đã chạy"].value == excel.SOURCE_CURRENT
    assert old["Dữ liệu đã chạy"].fill.fgColor.rgb.endswith("FFEB9C")

    gone = rows["TC_GONE"]                       # deleted, but the snapshot still tells all
    assert gone["Tiêu đề"].value == "(test case không còn)"
    assert (gone["Hàm"].value, gone["Kết quả mong đợi"].value) == ("chia", "Phải báo lỗi")
    assert gone["Kết quả thực tế"].value == "—"
    assert gone["Sai số tuyệt đối"].value == "—"
    assert gone["Dữ liệu đã chạy"].value == excel.SOURCE_SNAPSHOT

    assert rows["TC_NEVER"]["Dữ liệu đã chạy"].value == excel.SOURCE_NONE
    assert "2 dòng không có dữ liệu lưu lúc chạy" in summary
    assert "Sai số" in summary


def test_report_keeps_64_bit_values_and_cuts_long_output(client):
    cid = make_contract(client)
    sid = store_submission(cid, [
        Result(code="TC_BIG", status=Status.PASS, actual=UINT64_MAX, function="rong",
               inputs=[INT64_MIN, UINT64_MAX], expected=Expected(value=UINT64_MAX),
               compare=Compare()),
        Result(code="TC_LONG", status=Status.FAIL, actual="y" * 50_000, message="Wrong answer"),
    ])
    rows, summary, response = report_rows(client, sid)
    big = rows["TC_BIG"]
    assert big["Kết quả thực tế"].value == big["Kết quả mong đợi"].value == str(UINT64_MAX)
    assert big["Input (JSON)"].value == f"[{INT64_MIN}, {UINT64_MAX}]"
    assert rows["TC_LONG"]["Kết quả thực tế"].value.endswith(excel.CUT_MARKER)
    assert response.headers["x-utest-truncated"] == "1"
    assert "1 ô dài quá" in summary
    assert "không có dữ liệu lưu lúc chạy" in summary      # TC_LONG has no snapshot


# ------------------------------------------------- no silent overwrite (R2-03)

EDITED = "Đã bị sửa trên web sau khi xuất file"


def edit_on_web(client, contract_id, current_code, /, **changes):
    stored = next(c for c in list_cases(client, contract_id) if c["code"] == current_code)
    response = client.put(f"/api/testcases/{stored['id']}", json={**stored, **changes})
    assert response.status_code == 200, response.text


def titles(client, contract_id) -> dict:
    return {c["code"]: c["title"] for c in list_cases(client, contract_id)}


@pytest.fixture
def stale(client):
    """The R2-03 steps: export, change one row in the file, then somebody edits another case."""
    cid = make_contract(client)
    add_cases(client, cid, [case("STR", title="Gốc"), case("OTHER", title="Khác")])
    workbook = load(export(client, cid))
    workbook["Test Cases"]["B3"].value = "Sửa trong file"          # OTHER
    content = save(workbook)
    edit_on_web(client, cid, "STR", title="Mới trên web", inputs=[7, 8])
    return cid, content


def test_export_stamps_every_row_in_a_hidden_column(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A"), case("TC_B")])
    ws = load(export(client, cid))["Test Cases"]
    assert ws["N1"].value == excel.STAMP_HEADER
    assert ws.column_dimensions["N"].hidden is True
    assert ws.auto_filter.ref == "A1:N3"                    # sorting moves stamps along
    stored = list_cases(client, cid)[1]
    assert json.loads(ws["N3"].value) == [cid, stored["id"], 1, stored["updated_at"], "TC_B"]


def test_preview_marks_rows_edited_on_the_web_and_shows_the_difference(client, stale):
    cid, content = stale
    result = imported(client, cid, content)
    rows = {r["code"]: r for r in result["rows"]}
    assert (result["updated"], result["conflicts"], result["unchanged"]) == (1, 1, 0)
    assert rows["OTHER"]["conflict"] is None and rows["OTHER"]["changes"] == []
    conflict = rows["STR"]
    assert conflict["conflict"].startswith(EDITED) and "Alice" in conflict["conflict"]
    assert conflict["changes"] == [
        {"field": "Tiêu đề", "web": "Mới trên web", "file": "Gốc"},
        {"field": "Input (JSON)", "web": "[7, 8]", "file": "[1, 2]"},
    ]


@pytest.mark.parametrize("with_base", [True, False])
def test_commit_does_not_overwrite_newer_edits(client, stale, with_base):
    cid, content = stale
    if with_base:
        response = commit_after_preview(client, cid, content, imported(client, cid, content))
    else:
        response = upload(client, cid, content, mode="commit")
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["committed"], result["updated"], result["conflicts"]) == (True, 1, 1)
    assert titles(client, cid) == {"STR": "Mới trên web", "OTHER": "Sửa trong file"}


def test_ticked_rows_are_overwritten(client, stale):
    cid, content = stale
    preview = imported(client, cid, content)
    result = commit_after_preview(client, cid, content, preview, overwrite=[2]).json()
    assert (result["updated"], result["conflicts"]) == (2, 0)
    assert [r["overwrite"] for r in result["rows"]] == [True, False]
    assert titles(client, cid) == {"STR": "Gốc", "OTHER": "Sửa trong file"}


def test_strict_refuses_while_a_conflict_is_unticked(client, stale):
    cid, content = stale
    preview = imported(client, cid, content)
    result = commit_after_preview(client, cid, content, preview, strict=True).json()
    assert (result["committed"], result["updated"], result["conflicts"]) == (False, 0, 1)
    assert titles(client, cid) == {"STR": "Mới trên web", "OTHER": "Khác"}
    result = commit_after_preview(client, cid, content, preview, [2], strict=True).json()
    assert result["committed"] and result["updated"] == 2


def test_only_conflicts_means_nothing_is_committed(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("STR", title="Gốc")])
    content = export(client, cid)
    edit_on_web(client, cid, "STR", title="Mới trên web")
    result = imported(client, cid, content, mode="commit")
    assert (result["committed"], result["conflicts"]) == (False, 1)
    assert titles(client, cid) == {"STR": "Mới trên web"}


def test_tick_needs_the_preview_it_answers(client, stale):
    cid, content = stale
    url = f"/api/contracts/{cid}/testcases/import"
    files = {"file": ("tc.xlsx", content, excel.XLSX_MIME)}
    response = client.post(url, params={"mode": "commit"}, files=files, data={"overwrite": "[2]"})
    assert response.status_code == 422 and "base" in response.json()["detail"]
    for bad in ("nonsense", "{}", '["2"]', "[true]"):
        response = client.post(url, params={"mode": "commit"}, files=files,
                               data={"overwrite": bad, "base": "{}"})
        assert response.status_code == 422 and "overwrite" in response.json()["detail"], bad
    assert titles(client, cid)["STR"] == "Mới trên web"


def test_edit_after_the_tick_is_not_overwritten(client, stale):
    cid, content = stale
    preview = imported(client, cid, content)
    edit_on_web(client, cid, "STR", title="Sửa lần hai")
    response = commit_after_preview(client, cid, content, preview, overwrite=[2])
    assert response.status_code == 409
    assert titles(client, cid) == {"STR": "Sửa lần hai", "OTHER": "Khác"}


def test_row_that_turns_stale_after_the_preview_is_reported(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("STR", title="Gốc")])
    workbook = load(export(client, cid))
    workbook["Test Cases"]["B2"].value = "Sửa trong file"
    content = save(workbook)
    preview = imported(client, cid, content)
    assert preview["conflicts"] == 0
    edit_on_web(client, cid, "STR", title="Mới trên web")
    assert commit_after_preview(client, cid, content, preview).status_code == 409
    assert titles(client, cid) == {"STR": "Mới trên web"}


def test_unedited_export_never_conflicts_with_identical_data(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A", title="Một")])
    content = export(client, cid)
    edit_on_web(client, cid, "TC_A", title="Hai")
    edit_on_web(client, cid, "TC_A", title="Một")              # newer revision, same content
    result = imported(client, cid, content, mode="commit")
    assert (result["unchanged"], result["conflicts"]) == (1, 0)


def test_case_deleted_on_the_web_is_not_brought_back(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_GONE"), case("TC_RENAMED")])
    content = export(client, cid)
    gone = list_cases(client, cid)[0]
    assert client.delete(f"/api/testcases/{gone['id']}").status_code == 204
    edit_on_web(client, cid, "TC_RENAMED", code="TC_NEW_NAME")
    result = imported(client, cid, content, mode="commit")
    assert (result["created"], result["conflicts"]) == (0, 2), result
    assert all("Đã bị xóa hoặc đổi mã" in r["conflict"] for r in result["rows"])
    assert [c["code"] for c in list_cases(client, cid)] == ["TC_NEW_NAME"]
    preview = imported(client, cid, content)
    ticked = commit_after_preview(client, cid, content, preview, overwrite=[2]).json()
    assert ticked["created"] == 1
    assert sorted(c["code"] for c in list_cases(client, cid)) == ["TC_GONE", "TC_NEW_NAME"]


def test_case_recreated_on_the_web_is_a_conflict(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A", title="Cũ")])
    content = export(client, cid)
    client.delete(f"/api/testcases/{list_cases(client, cid)[0]['id']}")
    add_cases(client, cid, [case("TC_A", title="Tạo lại")])
    result = imported(client, cid, content, mode="commit")
    assert result["conflicts"] == 1 and "tạo lại" in result["rows"][0]["conflict"]
    assert titles(client, cid) == {"TC_A": "Tạo lại"}


def test_new_rows_need_no_tick(client):
    """Template rows, and rows copied inside an exported file under a new code."""
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A")])
    workbook = load(export(client, cid))
    ws = workbook["Test Cases"]
    ws.append([c.value for c in ws[2]])                         # copy of TC_A, stamp included
    ws["A3"].value = "TC_COPY"
    assert imported(client, cid, save(workbook), mode="commit")["created"] == 1
    template = load(download(client, f"/api/contracts/{cid}/testcases-template.xlsx")[0])
    values = row("TC_TEMPLATE")
    for column, header in enumerate(HEADERS, start=1):
        template["Test Cases"].cell(2, column, values.get(header))
    result = imported(client, cid, save(template), mode="commit")
    assert (result["created"], result["conflicts"]) == (1, 0), result


@pytest.mark.parametrize("stamp", [None, "", "rác", "[1]", '["a","b","c",null,"TC_A"]'])
def test_row_without_a_usable_stamp_cannot_overwrite(client, stamp):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A", title="Trên web")])
    workbook = load(export(client, cid))
    workbook["Test Cases"]["B2"].value = "Từ file"
    workbook["Test Cases"]["N2"].value = stamp
    result = imported(client, cid, save(workbook), mode="commit")
    assert result["conflicts"] == 1 and "không ghi phiên bản" in result["rows"][0]["conflict"]
    assert titles(client, cid) == {"TC_A": "Trên web"}


def test_file_of_a_previous_export_without_the_column(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A", title="Trên web")])
    workbook = load(export(client, cid))
    workbook["Test Cases"].delete_cols(len(HEADERS) + 1)
    workbook["Test Cases"]["B2"].value = "Từ file"
    result = imported(client, cid, save(workbook), mode="commit")
    assert result["conflicts"] == 1 and not result["notes"]


def test_export_of_one_contract_cannot_overwrite_another(client):
    source = make_contract(client)
    add_cases(client, source, [case("TC_A", title="Nguồn")])
    newer = client.post(f"/api/contracts/{source}/new-version").json()["id"]
    workbook = load(export(client, source))
    workbook["Test Cases"]["B2"].value = "Từ file v1"
    result = imported(client, newer, save(workbook), mode="commit")
    assert result["conflicts"] == 1 and "contract khác" in result["rows"][0]["conflict"]
    assert titles(client, newer) == {"TC_A": "Nguồn"}


def test_restored_backup_with_the_same_revision_is_a_conflict(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A", title="Trên web")])
    workbook = load(export(client, cid))
    ws = workbook["Test Cases"]
    stamp = json.loads(ws["N2"].value)
    stamp[3] = "2020-01-01T00:00:00+00:00"                 # same revision, written another time
    ws["N2"].value = json.dumps(stamp)
    ws["B2"].value = "Từ file"
    assert imported(client, cid, save(workbook))["conflicts"] == 1


def test_stamp_alone_does_not_make_a_row(client):
    cid = make_contract(client)
    add_cases(client, cid, [case("TC_A")])
    workbook = load(export(client, cid))
    ws = workbook["Test Cases"]
    for column in range(1, len(HEADERS) + 1):
        ws.cell(2, column).value = None
    assert imported(client, cid, save(workbook))["total"] == 0
