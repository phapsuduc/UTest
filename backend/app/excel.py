"""Excel (.xlsx) import / export of ISTQB test cases, and the test execution report.

A row is turned into the same JSON a client would POST and then goes through the single
test case checks of `app.routes.testcases`, so Excel accepts exactly what the API accepts.

Cell formats of the test case sheet:
- "Input (JSON)": a JSON array in the order of the contract parameters, e.g. `[1, "a"]`.
- "Kết quả mong đợi": a JSON value (`15`, `"abc"`, `[1,2]`, `true`, `null`) or the bare
  word `ERROR` for "the function must raise".

Excel limits: a text longer than a cell can hold is cut and ends with `CUT_MARKER`; such a
cell is never imported over the stored value. Numbers of more than 15 digits are written as
text, because Excel rounds numeric cells.

No silent overwrite: the export stamps every row, in a hidden column, with the revision of its
test case. An import row that would change a stored case, or bring back a removed one, without
a stamp proving it is based on the current data is a "conflict": it is written only when the
user ticks it.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile
from datetime import date, datetime, time
from typing import Any, Literal, NamedTuple, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet
from pydantic import BaseModel, Field, ValidationError

from app import repository as repo
from app.auth import current_user
from app.db import connect
from app.errors import _message as validation_message  # Vietnamese, as the API says it
from app.models import StoredTestCase, SubmissionDetail, User
from app.routes.testcases import _checked  # the checks of POST / PUT test case
from app.validation import check_test_case
from core.compare import is_float_type
from core.schema import (Compare, Contract, ContractStatus, Expected, Priority,
                         Status, Technique, TestCase, TestResult, element_type,
                         int_range)

router = APIRouter(prefix="/api", tags=["excel"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD_BYTES = 5_000_000
MAX_UNPACKED_BYTES = 50_000_000
MAX_DATA_ROWS = 5_000
MAX_SHEET_ROWS = 1_048_576          # the Excel limit
MAX_CELL_CHARS = 32_767             # the Excel limit
HEADER_SEARCH_ROWS = 10
BLANK_ROWS_WITH_DROPDOWN = 500
EXACT_INT_LIMIT = 2**53             # Excel stores numbers as doubles
EXCEL_DIGITS_LIMIT = 10**15         # Excel keeps 15 significant digits (this is below 2**53)
CUT_MARKER = " …[ĐÃ CẮT: quá 32767 ký tự]"

TEST_SHEET = "Test Cases"
CONTRACT_SHEET = "Contract"
LIST_SHEET = "_lists"
WARNING_SHEET = "Cảnh báo"
STAMP_HEADER = "Phiên bản (không sửa)"      # hidden column of the test case sheet
STAMP_KEY = "stamp"
MAX_DIFF_CHARS = 200


class Column(NamedTuple):
    key: str
    header: str
    width: int
    note: str = ""


COLUMNS = (
    Column("code", "Mã TC", 22, "Bắt buộc, không trùng trong contract. Mã đã có sẽ được cập nhật."),
    Column("title", "Tiêu đề", 32, "Bắt buộc."),
    Column("requirement_id", "Requirement", 14),
    Column("technique", "Kỹ thuật", 30, "Chọn trong danh sách. Bỏ trống = Khác."),
    Column("priority", "Ưu tiên", 12, "Chọn trong danh sách. Bỏ trống = Trung bình."),
    Column("preconditions", "Tiền điều kiện", 24),
    Column("steps", "Các bước", 30),
    Column("function", "Hàm", 18, "Bắt buộc. Xem tham số ở sheet Contract."),
    Column("inputs", "Input (JSON)", 26,
           'Mảng JSON theo đúng thứ tự tham số. Ví dụ: [5, 10]  ["abc", true]  [[1,2,3]]'),
    Column("expected", "Kết quả mong đợi", 22,
           'Giá trị JSON: 15  1.5  true  "abc"  [1,2]. Chuỗi phải có dấu nháy kép. '
           "Gõ ERROR nếu hàm phải báo lỗi. Hàm void: bỏ trống. "
           "Số nguyên 64-bit: giữ ô ở dạng Text."),
    Column("compare_mode", "Kiểu so sánh", 14,
           "exact = bằng chính xác, float = số thực có sai số tuyệt đối. "
           "Bỏ trống: float nếu hàm trả về float32 / float64, còn lại exact."),
    Column("tolerance", "Sai số tuyệt đối", 17,
           "Chỉ dùng với float: đạt khi |thực tế − mong đợi| ≤ sai số. Bỏ trống = 0.000001."),
    Column("postconditions", "Hậu điều kiện", 24),
)
REQUIRED_COLUMNS = ("code", "title", "function", "inputs", "expected")

TECHNIQUE_LABELS = {
    Technique.EP: "Phân vùng tương đương (EP)",
    Technique.BVA: "Phân tích giá trị biên (BVA)",
    Technique.DT: "Bảng quyết định (DT)",
    Technique.ST: "Chuyển trạng thái (ST)",
    Technique.EG: "Đoán lỗi (EG)",
    Technique.OTHER: "Khác",
}
PRIORITY_LABELS = {Priority.HIGH: "Cao", Priority.MEDIUM: "Trung bình", Priority.LOW: "Thấp"}
COMPARE_MODES = ("exact", "float")
LANGUAGE_LABELS = {"python": "Python", "c": "C", "cpp": "C++"}
ERROR_WORD = "ERROR"                # what testers type; reports say ERROR_LABEL
ERROR_LABEL = "Phải báo lỗi"


def _norm(text: str) -> str:
    """For matching headers and dropdown labels: Vietnamese may arrive composed or not."""
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


_TECHNIQUE_BY_TEXT = {
    **{_norm(label): t.value for t, label in TECHNIQUE_LABELS.items()},
    **{_norm(t.value): t.value for t in Technique},
    **{_norm(t.name): t.value for t in Technique},
}
_PRIORITY_BY_TEXT = {
    **{_norm(label): p.value for p, label in PRIORITY_LABELS.items()},
    **{_norm(p.value): p.value for p in Priority},
}
_MODE_BY_TEXT = {
    "exact": "exact", "float": "float",
    _norm("Bằng chính xác"): "exact", _norm("Số thực (có sai số)"): "float",
    _norm("Số thực (sai số tuyệt đối)"): "float",
}
_ERROR_TEXTS = {_norm(t) for t in (ERROR_WORD, "lỗi", "báo lỗi", "phải báo lỗi")}
_COLUMN_BY_HEADER = {
    **{_norm(c.header): c.key for c in COLUMNS},
    _norm("Sai số"): "tolerance",     # header of files exported by earlier versions
    _norm(STAMP_HEADER): STAMP_KEY,
}


# ------------------------------------------------------------------- writing cells

_ILLEGAL_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_BOLD = Font(bold=True)
_TOP_WRAP = Alignment(vertical="top", wrap_text=True)
_THIN = Side(style="thin", color="BFC7D5")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_CUT_FILL = PatternFill("solid", fgColor="FFEB9C")
_STATUS_STYLE = {            # status -> (background, text)
    Status.PASS: ("C6EFCE", "006100"),
    Status.FAIL: ("FFC7CE", "9C0006"),
    Status.BLOCKED: ("FFEB9C", "9C5700"),
    Status.NOT_RUN: ("D9D9D9", "404040"),
}


def _cell_length(text: str) -> int:
    """Length as Excel counts it: UTF-16 units, so an emoji is 2."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _fit(text: str) -> str:
    """The text as a cell holds it: nothing XML refuses, never over the Excel limit."""
    text = _ILLEGAL_XML.sub("", text)
    if _cell_length(text) <= MAX_CELL_CHARS:
        return text
    room = MAX_CELL_CHARS - _cell_length(CUT_MARKER)
    # "ignore" drops half of a surrogate pair left at the cut.
    return text.encode("utf-16-le")[:2 * room].decode("utf-16-le", "ignore") + CUT_MARKER


def _is_cut(value: Any) -> bool:
    return isinstance(value, str) and value.rstrip().endswith(CUT_MARKER.strip())


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _put(ws: Worksheet, row: int, column: int, value: Any):
    """Write one cell. Strings stay strings: "=..." must never become a formula."""
    cell = ws.cell(row=row, column=column)
    if isinstance(value, int) and _is_number(value) and abs(value) >= EXCEL_DIGITS_LIMIT:
        value = str(value)             # as a number Excel would round it
    if isinstance(value, str):
        cell.value = _fit(value)
        cell.data_type = "s"
        if _is_cut(cell.value):
            cell.fill = _CUT_FILL
    else:
        cell.value = value
    cell.alignment = _TOP_WRAP
    return cell


def _json_text(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    # Characters XML cannot hold stay readable by JSON as \uXXXX.
    return _ILLEGAL_XML.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


def _header_row(ws: Worksheet, row: int, titles: list[str]) -> None:
    for column, title in enumerate(titles, start=1):
        cell = _put(ws, row, column, title)
        cell.fill, cell.font, cell.border = _HEADER_FILL, _HEADER_FONT, _BORDER


def _widths(ws: Worksheet, widths: list[int]) -> None:
    for column, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(column)].width = width


def _print_to_width(ws: Worksheet) -> None:
    """Printing (or saving as PDF) must not split the columns over several pages."""
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.page_setup.paperSize = ws.PAPERSIZE_A4


def _cut_cells(workbook: Workbook) -> int:
    return sum(_is_cut(cell.value) for ws in workbook.worksheets
               for row in ws.iter_rows() for cell in row)


def _xlsx_response(workbook: Workbook, filename: str) -> Response:
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }
    cut = _cut_cells(workbook)
    if cut:                            # lets the UI warn right at the download
        headers["X-UTest-Truncated"] = str(cut)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return Response(buffer.getvalue(), media_type=XLSX_MIME, headers=headers)


# ------------------------------------------------------------- test case workbook

def _test_case_cells(tc: TestCase) -> dict[str, Any]:
    return {
        "code": tc.code,
        "title": tc.title,
        "requirement_id": tc.requirement_id,
        "technique": TECHNIQUE_LABELS[tc.technique],
        "priority": PRIORITY_LABELS[tc.priority],
        "preconditions": tc.preconditions,
        "steps": tc.steps,
        "function": tc.function,
        "inputs": _json_text(tc.inputs),
        "expected": ERROR_WORD if tc.expected.kind == "error" else _json_text(tc.expected.value),
        "compare_mode": tc.compare.mode,
        "tolerance": tc.compare.tolerance,
        "postconditions": tc.postconditions,
    }


class Stamp(NamedTuple):
    """Which stored test case, in which state, an exported row was written from."""
    contract_id: int
    test_case_id: int
    revision: int
    updated_at: Optional[str]     # tells apart equal revisions, e.g. after a restored backup
    code: str


def _stamp_text(tc: StoredTestCase) -> str:
    return _json_text(list(Stamp(tc.contract_id, tc.id, tc.revision, tc.updated_at, tc.code)))


def _read_stamp(value: Any) -> Optional[Stamp]:
    """None for an empty or damaged cell: such a row proves nothing."""
    try:
        stamp = Stamp(*json.loads(value))
    except (TypeError, ValueError, RecursionError):
        return None
    numbers = (stamp.contract_id, stamp.test_case_id, stamp.revision)
    return stamp if all(map(_is_number, numbers)) and isinstance(stamp.code, str) else None


def _warning_sheet(ws: Worksheet, cut: list[tuple[str, str, int, int]]) -> None:
    _put(ws, 1, 1, f"⚠ {len(cut)} ô dài quá {MAX_CELL_CHARS} ký tự (giới hạn của Excel) nên "
                   "đã bị cắt, đánh dấu màu vàng. Nội dung đầy đủ vẫn còn trong UTest. Khi nhập "
                   "lại, ô còn nguyên dấu cắt được giữ giá trị đang lưu.").font = _BOLD
    ws.merge_cells("A1:D1")
    ws.row_dimensions[1].height = 48
    _header_row(ws, 2, ["Test case", "Cột", "Số ký tự gốc", "Dòng"])
    for row, values in enumerate(cut, start=3):
        for column, value in enumerate(values, start=1):
            _put(ws, row, column, value).border = _BORDER
    _widths(ws, [28, 28, 16, 8])


def _contract_sheet(ws: Worksheet, contract: Contract) -> None:
    info = [("Module", contract.module), ("Phiên bản", contract.version),
            ("Trạng thái", "Đã chốt" if contract.status == ContractStatus.LOCKED else "Bản nháp"),
            ("Ngôn ngữ", ", ".join(LANGUAGE_LABELS[x] for x in contract.languages))]
    for row, (label, value) in enumerate(info, start=1):
        _put(ws, row, 1, label).font = _BOLD
        _put(ws, row, 2, value).alignment = Alignment(horizontal="left", vertical="top")

    row = len(info) + 2
    _header_row(ws, row, ["Hàm", "Mô tả hàm", "Kiểu trả về", "Thứ tự", "Tham số",
                          "Kiểu", "Min", "Max", "Mô tả tham số"])
    for function in contract.functions:
        for position, param in enumerate(function.params or [None], start=1):
            row += 1
            values = [function.name, function.description, _type_text(function.returns)]
            if param is None:
                values += ["", "(không có tham số)", "", "", "", ""]
            else:
                values += [position, param.name, _type_text(param), _number(param.min),
                           _number(param.max), param.description]
            for column, value in enumerate(values, start=1):
                _put(ws, row, column, value).border = _BORDER
    _widths(ws, [20, 32, 14, 8, 18, 12, 12, 12, 32])


def _type_text(item) -> str:
    """e.g. "uint32 (C: lenh_t)", "int16 (out)"."""
    notes = [*(["out"] if getattr(item, "direction", "in") == "out" else []),
             *([f"C: {item.c_type}"] if item.c_type else [])]
    return f"{item.type} ({', '.join(notes)})" if notes else item.type


def _number(value: Optional[int | float]):
    """A contract bound. Large integers stay exact: `_put` writes them as text."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < EXCEL_DIGITS_LIMIT:
        return int(value)
    return value


def _dropdowns(workbook: Workbook, ws: Worksheet, contract: Contract, last_row: int) -> None:
    """The choices live on a hidden sheet, so any number of functions fits."""
    lists = workbook.create_sheet(LIST_SHEET)
    lists.sheet_state = "hidden"
    choices = {
        "function": [f.name for f in contract.functions],
        "technique": list(TECHNIQUE_LABELS.values()),
        "priority": list(PRIORITY_LABELS.values()),
        "compare_mode": list(COMPARE_MODES),
    }
    keys = [c.key for c in COLUMNS]
    for list_column, (key, values) in enumerate(choices.items(), start=1):
        if not values:
            continue
        for row, value in enumerate(values, start=1):
            _put(lists, row, list_column, value)
        source = get_column_letter(list_column)
        header = COLUMNS[keys.index(key)].header
        validation = DataValidation(
            type="list", formula1=f"'{LIST_SHEET}'!${source}$1:${source}${len(values)}",
            allow_blank=True, showErrorMessage=True, errorTitle="Giá trị không hợp lệ",
            error=f"Chọn một giá trị trong danh sách của cột {header}.")
        target = get_column_letter(keys.index(key) + 1)
        validation.add(f"{target}2:{target}{last_row}")
        ws.add_data_validation(validation)


def build_test_case_workbook(contract: Contract,
                             test_cases: list[StoredTestCase]) -> Workbook:
    workbook = Workbook()
    ws = workbook.active
    ws.title = TEST_SHEET
    _header_row(ws, 1, [*(c.header for c in COLUMNS), STAMP_HEADER])
    stamp_column = len(COLUMNS) + 1
    stamps = ws.column_dimensions[get_column_letter(stamp_column)]
    stamps.width, stamps.hidden = 30, True
    for index, column in enumerate(COLUMNS, start=1):
        if column.note:
            ws.cell(1, index).comment = Comment(column.note, "UTest", width=320, height=90)
        dimension = ws.column_dimensions[get_column_letter(index)]
        dimension.width = column.width
        # Text format: Excel must not turn "true", "- bước 1" or a long integer into
        # something else while the tester types.
        if column.key != "tolerance":
            dimension.number_format = "@"
    cut: list[tuple[str, str, int, int]] = []        # code, column, length, row
    for row, tc in enumerate(test_cases, start=2):
        cells = _test_case_cells(tc)
        for index, column in enumerate(COLUMNS, start=1):
            cell = _put(ws, row, index, cells[column.key])
            if _is_cut(cell.value):
                cut.append((tc.code, column.header, _cell_length(cells[column.key]), row))
            cell.border = _BORDER
            if column.key != "tolerance":
                cell.number_format = "@"
        _put(ws, row, stamp_column, _stamp_text(tc)).alignment = Alignment(vertical="top")
    ws.freeze_panes = "B2"
    if test_cases:
        # The stamp column is part of the range, so sorting keeps each stamp on its row.
        ws.auto_filter.ref = f"A1:{get_column_letter(stamp_column)}{len(test_cases) + 1}"

    _contract_sheet(workbook.create_sheet(CONTRACT_SHEET), contract)
    if cut:
        _warning_sheet(workbook.create_sheet(WARNING_SHEET), cut)
    _dropdowns(workbook, ws, contract, len(test_cases) + 1 + BLANK_ROWS_WITH_DROPDOWN)
    return workbook


@router.get("/contracts/{contract_id}/testcases.xlsx")
def export_test_cases(contract_id: int):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
        test_cases = repo.list_test_cases(conn, contract_id)
    return _xlsx_response(build_test_case_workbook(contract, test_cases),
                          f"testcases_{contract.module}_v{contract.version}.xlsx")


@router.get("/contracts/{contract_id}/testcases-template.xlsx")
def test_case_template(contract_id: int):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
    return _xlsx_response(build_test_case_workbook(contract, []),
                          f"mau_testcases_{contract.module}_v{contract.version}.xlsx")


# ------------------------------------------------------------------------- import

class FieldChange(BaseModel):
    field: str                     # column header
    web: str                       # what is stored now
    file: str                      # what the row would write


class ImportRow(BaseModel):
    row: int                       # row number as Excel shows it
    code: str = ""
    title: str = ""
    function: str = ""
    ok: bool = False
    action: Optional[Literal["create", "update", "unchanged"]] = None   # None when not ok
    revision: Optional[int] = None  # of the stored test case this row matches; None = new
    conflict: Optional[str] = None  # why writing this row needs the user's tick
    overwrite: bool = False         # a conflict row the user ticked
    changes: list[FieldChange] = Field(default_factory=list)   # conflicts: web -> file
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ImportResult(BaseModel):
    mode: Literal["preview", "commit"]
    strict: bool
    committed: bool                # True when the valid rows were saved
    total: int
    valid: int
    invalid: int
    # preview: what a commit would do. commit: what was done (all 0 when refused).
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    conflicts: int = 0             # conflict rows not ticked: they are never written
    notes: list[str] = Field(default_factory=list)
    rows: list[ImportRow]


class Cell(NamedTuple):
    value: Any = None
    is_error: bool = False         # an Excel error such as #NAME?


class Sheet(NamedTuple):
    columns: set[str]                          # column keys present in the header row
    rows: list[tuple[int, dict[str, Cell]]]    # (row number, cells), blank rows skipped


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _find_sheet(workbook) -> Sheet:
    names = workbook.sheetnames
    ordered = sorted(names, key=lambda n: _norm(n) != _norm(TEST_SHEET))  # stable
    closest: list[str] = []
    for name in ordered:
        if name in (CONTRACT_SHEET, LIST_SHEET, WARNING_SHEET):
            continue
        ws = workbook[name]
        if not hasattr(ws, "iter_rows"):       # chart sheet
            continue
        ws.reset_dimensions()                  # some tools write a wrong size
        columns: dict[int, str] = {}
        rows: list[tuple[int, dict[str, Cell]]] = []
        for number, cells in enumerate(ws.iter_rows(), start=1):
            if number > MAX_SHEET_ROWS:
                raise HTTPException(422, "File Excel không hợp lệ: quá nhiều dòng")
            if not columns:
                found: dict[int, str] = {}
                for index, cell in enumerate(cells):
                    key = _COLUMN_BY_HEADER.get(_norm(str(cell.value or "")))
                    if key and key not in found.values():
                        found[index] = key
                if "code" in found.values():
                    missing = [c.header for c in COLUMNS
                               if c.key in REQUIRED_COLUMNS and c.key not in found.values()]
                    if missing:
                        closest = missing
                        break
                    columns = found
                elif number >= HEADER_SEARCH_ROWS:
                    break
                continue
            data = {key: Cell(cells[i].value, getattr(cells[i], "data_type", None) == "e")
                    for i, key in columns.items() if i < len(cells)}
            if all(_is_blank(c.value) for key, c in data.items() if key != STAMP_KEY):
                continue
            if len(rows) >= MAX_DATA_ROWS:
                raise HTTPException(422, f"File có hơn {MAX_DATA_ROWS} dòng test case")
            rows.append((number, data))
        if columns:
            return Sheet(set(columns.values()), rows)
    if closest:
        raise HTTPException(422, "File thiếu cột bắt buộc: " + ", ".join(closest))
    raise HTTPException(422, "Không tìm thấy dòng tiêu đề có cột 'Mã TC'. "
                             "Hãy dùng file mẫu (nút 'Tải mẫu Excel').")


def read_sheet(content: bytes) -> Sheet:
    workbook = None
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise HTTPException(413, "File Excel giải nén ra quá lớn")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        return _find_sheet(workbook)
    except HTTPException:
        raise
    except Exception as exc:  # a damaged file can fail anywhere inside the parser
        raise HTTPException(422, "Không đọc được file. Cần file Excel .xlsx hợp lệ "
                                 f"({type(exc).__name__})") from exc
    finally:
        if workbook is not None:
            workbook.close()


def _lines(text: str) -> str:
    """Excel turns a stored CR into a line break of its own, so only the text between breaks counts."""
    return re.sub(r"[\r\n]+", "\n", text.replace("_x000D_", ""))


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer() and abs(value) < EXACT_INT_LIMIT:
        return str(int(value))
    if isinstance(value, datetime) and value.time() == time():
        return value.strftime("%d/%m/%Y")
    # Excel writes a carriage return inside a cell as _x000D_.
    return str(value).replace("_x000D_", "").replace("\r\n", "\n")


def _json_cell(value: Any, header: str) -> Any:
    """The JSON typed into a text cell. Raises ValueError with a readable message."""
    text = _text(value).strip()
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as exc:
        hint = " Dùng dấu nháy thẳng \" thay cho “ ”." if "“" in text or "”" in text else ""
        shown = text if len(text) <= 60 else text[:57] + "..."
        raise ValueError(f"{header}: không phải JSON hợp lệ: {shown}.{hint}") from exc


def _parse_inputs(value: Any) -> list[Any]:
    if _is_blank(value):
        return []
    parsed = _json_cell(value, "Input (JSON)") if isinstance(value, str) else value
    if not isinstance(parsed, list):
        raise ValueError(f"Input (JSON): phải là mảng JSON, ví dụ [1, 2] — đang là: {_text(value)}")
    return parsed


def _parse_expected(value: Any, return_type: str) -> dict[str, Any]:
    header = "Kết quả mong đợi"
    if _is_blank(value):
        return {"kind": "value", "value": None}
    if isinstance(value, str):
        if _norm(value) in _ERROR_TEXTS:
            return {"kind": "error", "value": None}
        return {"kind": "value", "value": _json_cell(value, header)}
    if isinstance(value, (date, time)):
        raise ValueError(f"{header}: Excel đã đổi ô này thành ngày/giờ. "
                         "Định dạng ô là Text rồi nhập lại.")
    # The cell holds a real number or TRUE/FALSE.
    scalar_int = int_range(return_type) is not None and element_type(return_type) is None
    if scalar_int and isinstance(value, float) and value.is_integer():
        value = int(value)
    return {"kind": "value", "value": value}


def _choice(value: Any, choices: dict[str, str], header: str, allowed: str) -> str:
    found = choices.get(_norm(_text(value)))
    if found is None:
        raise ValueError(f"{header}: '{_text(value)}' không hợp lệ (chọn: {allowed})")
    return found


def _rounding_warnings(cells: dict[str, Cell]) -> list[str]:
    return [f"{c.header}: ô kiểu số có giá trị {cells[c.key].value} quá lớn — Excel chỉ giữ 15 "
            "chữ số (trên 2^53 chắc chắn mất chính xác) nên số có thể đã bị làm tròn. "
            "Định dạng ô là Text rồi nhập lại."
            for c in COLUMNS
            if c.key in cells and _is_number(cells[c.key].value)
            and abs(cells[c.key].value) >= EXCEL_DIGITS_LIMIT]


def _skip_cut_cells(cells: dict[str, Cell], columns: set[str], existing: Optional[TestCase],
                    problems: list[str], warnings: list[str]) -> set[str]:
    """Columns left to read. A cell cut by the export keeps the stored value, but only when it
    is still exactly what the export wrote: otherwise the missing text would be lost."""
    stored = _test_case_cells(existing) if existing else {}
    remaining = set(columns)
    for column in COLUMNS:
        value = cells[column.key].value if column.key in cells else None
        if column.key not in columns or not _is_cut(value):
            continue
        if existing and _text(_fit(str(stored[column.key]))) == _text(value):
            remaining.discard(column.key)
            warnings.append(f"{column.header}: ô đã bị cắt khi xuất Excel — giữ nguyên giá trị "
                            "đang lưu")
        else:
            problems.append(f"{column.header}: ô đã bị cắt khi xuất Excel (quá "
                            f"{MAX_CELL_CHARS} ký tự) nên không nhập được. "
                            "Hãy sửa test case này trên web.")
    return remaining


def _row_data(cells: dict[str, Cell], columns: set[str], contract: Contract,
              existing: Optional[TestCase]) -> tuple[dict[str, Any], list[str], list[str]]:
    """The JSON a client would send for this row, the cells that could not be read, warnings.

    A column missing from the file keeps the stored value; an empty cell means "default".
    """
    data: dict[str, Any] = existing.model_dump() if existing else {}
    problems = [f"{c.header}: ô đang báo lỗi công thức {cells[c.key].value} "
                "(định dạng ô là Text rồi nhập lại)"
                for c in COLUMNS if c.key in cells and cells[c.key].is_error]
    warnings = _rounding_warnings(cells)
    if not problems:
        columns = _skip_cut_cells(cells, columns, existing, problems, warnings)
    if problems:
        return data, problems, warnings

    def raw(key: str) -> Any:
        return cells[key].value if key in cells else None

    for key in ("code", "title", "requirement_id", "preconditions", "steps", "postconditions",
                "function"):
        if key in columns:
            text = _text(raw(key))
            # Export drops control characters and \r: a cell still equal to that keeps the
            # stored text, so re-importing an untouched file changes nothing.
            if not (existing and _lines(text) == _lines(_fit(str(data.get(key) or "")))):
                data[key] = text
    data["code"] = data["code"].strip()
    data["function"] = data["function"].strip()
    function = contract.get_function(data["function"])
    return_type = function.returns.type if function else ""

    def attempt(action) -> None:
        try:
            action()
        except ValueError as exc:
            problems.append(str(exc))

    def optional_choice(key: str, choices: dict[str, str], header: str, allowed: str) -> None:
        if key not in columns:
            return
        if _is_blank(raw(key)):
            data.pop(key, None)
        else:
            data[key] = _choice(raw(key), choices, header, allowed)

    attempt(lambda: optional_choice(
        "technique", _TECHNIQUE_BY_TEXT, "Kỹ thuật", ", ".join(TECHNIQUE_LABELS.values())))
    attempt(lambda: optional_choice(
        "priority", _PRIORITY_BY_TEXT, "Ưu tiên", ", ".join(PRIORITY_LABELS.values())))
    if "inputs" in columns:
        attempt(lambda: data.update(inputs=_parse_inputs(raw("inputs"))))
    if "expected" in columns:
        attempt(lambda: data.update(expected=_parse_expected(raw("expected"), return_type)))

    compare = dict(data.get("compare") or {})
    default_mode = "float" if is_float_type(return_type) else "exact"  # same as the UI
    if "compare_mode" in columns and not _is_blank(raw("compare_mode")):
        attempt(lambda: compare.update(mode=_choice(
            raw("compare_mode"), _MODE_BY_TEXT, "Kiểu so sánh", ", ".join(COMPARE_MODES))))
    elif "compare_mode" in columns or not existing:
        compare["mode"] = default_mode
    if "tolerance" in columns:
        tolerance = raw("tolerance")
        if _is_blank(tolerance):
            compare.pop("tolerance", None)
        else:  # typed as text in a Vietnamese locale: "0,001"
            compare["tolerance"] = (tolerance.strip().replace(",", ".")
                                    if isinstance(tolerance, str) else tolerance)
    data["compare"] = compare
    return data, problems, warnings


def _content(tc: TestCase) -> str:
    # Compared as JSON text: in Python 1 == 1.0 == True, but the stored inputs differ.
    return json.dumps(tc.model_dump(mode="json", exclude={"needs_review", "revision"}),
                      sort_keys=True)


def _conflict(contract: Contract, stamp: Optional[Stamp], existing: Optional[StoredTestCase],
              key: str) -> Optional[str]:
    """Why a row must not be written unless ticked, or None when it is safe."""
    if existing is None:
        # A stamp of this contract whose code was not changed in the file: the case it came
        # from is gone. A changed code is a new case, e.g. a copied row.
        if stamp and stamp.contract_id == contract.id and repo._code_key(stamp.code) == key:
            return "Đã bị xóa hoặc đổi mã trên web sau khi xuất file"
        return None
    if stamp is None:
        return ("File không ghi phiên bản của test case này (dòng tự nhập, file mẫu hoặc file "
                "xuất từ bản cũ) nên không biết bản trên web có mới hơn không")
    if (stamp.contract_id, stamp.test_case_id) != (contract.id, existing.id):
        return ("Dòng này không được xuất từ test case đang lưu (file của contract khác, dòng "
                "sao chép, hoặc test case đã được tạo lại trên web)")
    if (stamp.revision, stamp.updated_at) == (existing.revision, existing.updated_at):
        return None
    who = (f" ({existing.updated_by_name}, {_local_time(existing.updated_at)})"
           if existing.updated_by_name and existing.updated_at else "")
    return "Đã bị sửa trên web sau khi xuất file" + who


def _changes(existing: TestCase, tc: TestCase) -> list[FieldChange]:
    def short(value: Any) -> str:
        shown = str(value)
        return shown if len(shown) <= MAX_DIFF_CHARS else shown[:MAX_DIFF_CHARS - 1] + "…"

    old, new = _test_case_cells(existing), _test_case_cells(tc)
    return [FieldChange(field=c.header, web=short(old[c.key]), file=short(new[c.key]))
            for c in COLUMNS if str(old[c.key]) != str(new[c.key])]


def _plan(conn, contract: Contract, sheet: Sheet) -> list[tuple[ImportRow, Optional[TestCase]]]:
    """Validate every row. The test case is set only for rows that can be saved."""
    test_cases = repo.list_test_cases(conn, contract.id)
    exact = {tc.code: tc for tc in test_cases}
    # "Mã TC" is matched the way the API keeps it unique: regardless of letter case.
    similar = {repo._code_key(tc.code): tc for tc in test_cases}
    seen: dict[str, int] = {}
    plan: list[tuple[ImportRow, Optional[TestCase]]] = []
    for number, cells in sheet.rows:
        def shown(key: str) -> str:
            return _text(cells[key].value).strip() if key in cells else ""

        code = shown("code")
        key = repo._code_key(code)
        existing = exact.get(code) or similar.get(key)
        data, problems, warnings = _row_data(cells, sheet.columns, contract, existing)
        row = ImportRow(row=number, code=code, title=shown("title"), function=shown("function"),
                        revision=existing.revision if existing else None)
        if code:
            if key in seen:
                problems.insert(0, f"Mã TC '{code}' trùng với dòng {seen[key]} trong file "
                                   "(không phân biệt chữ hoa, chữ thường)")
            else:
                seen[key] = number
        tc = None
        if not problems:
            try:
                tc = _checked(conn, TestCase.model_validate(data), contract,
                              existing_id=existing.id if existing else None)
            except ValidationError as exc:
                problems = [f"{'.'.join(map(str, e['loc']))}: {validation_message(e)}"
                            for e in exc.errors()]
            except HTTPException as exc:
                problems = [str(exc.detail)]
        row.warnings = warnings
        if tc is None:
            row.errors = problems
        else:
            row.ok = True
            row.warnings = warnings + check_test_case(tc, contract)[1]
            if existing is None:
                row.action = "create"
                tc = tc.model_copy(update={"needs_review": False})
            elif _content(tc) == _content(existing):
                row.action = "unchanged"
            else:  # saving an edited case counts as reviewing it, as in the UI
                row.action = "update"
                tc = tc.model_copy(update={"needs_review": False})
            if row.action != "unchanged":
                stamp = _read_stamp(cells[STAMP_KEY].value) if STAMP_KEY in cells else None
                row.conflict = _conflict(contract, stamp, existing, key)
                if row.conflict and existing is not None:
                    row.changes = _changes(existing, tc)
        plan.append((row, tc))
    return plan


def _form_json(text: str, kind: type, message: str) -> Any:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, kind):
        raise HTTPException(422, message)
    return data


def _ticked_rows(overwrite: str) -> set[int]:
    message = "'overwrite' phải là mảng JSON gồm số dòng"
    numbers = _form_json(overwrite, list, message)
    if not all(type(number) is int for number in numbers):
        raise HTTPException(422, message)
    return set(numbers)


def _require_unchanged(changing: list[ImportRow], base: dict[str, Optional[int]]) -> None:
    """The API's concurrency rule for an import: what the user decided on must still be what
    the preview showed. `base` maps a row number to the revision the preview showed."""
    stale = [row.code for row in changing if base.get(str(row.row), -1) != row.revision]
    if stale:
        more = f" và {len(stale) - 5} test case khác" if len(stale) > 5 else ""
        raise HTTPException(409, f"Test case {', '.join(stale[:5])}{more} đã bị người khác sửa "
                                 "sau khi xem trước. Chưa ghi gì, hãy xem trước lại.")


@router.post("/contracts/{contract_id}/testcases/import", response_model=ImportResult)
def import_test_cases(contract_id: int, file: UploadFile = File(...),
                      mode: Literal["preview", "commit"] = "preview", strict: bool = False,
                      base: Optional[str] = Form(None), overwrite: Optional[str] = Form(None),
                      user: User = Depends(current_user)):
    """Conflict rows (see the module docstring) are skipped by every commit, with or without
    `base`, unless their row number is in `overwrite` (JSON array).

    `base` (JSON `{row: revision}` from the preview) → 409 when a row to be written is based on
    something that changed since. Required with `overwrite`: a tick answers one preview.
    """
    seen_in_preview = None if base is None else _form_json(
        base, dict, "'base' phải là đối tượng JSON {số dòng: revision}")
    ticked = set() if overwrite is None else _ticked_rows(overwrite)
    if ticked and seen_in_preview is None:
        raise HTTPException(422, "Ghi đè cần kèm 'base' (revision của lần xem trước)")
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"File lớn hơn {MAX_UPLOAD_BYTES} byte")
    with connect() as conn:
        repo.get_contract(conn, contract_id)       # 404 before parsing
    sheet = read_sheet(content)                    # no DB lock while parsing

    with connect(write=mode == "commit") as conn:
        contract = repo.get_contract(conn, contract_id)
        plan = _plan(conn, contract, sheet)
        rows = [row for row, _ in plan]
        for row in rows:
            row.overwrite = row.conflict is not None and row.row in ticked
        written = [(row, tc) for row, tc in plan if row.action in ("create", "update")
                   and (row.conflict is None or row.overwrite)]
        invalid = sum(not row.ok for row in rows)
        conflicts = sum(row.conflict is not None and not row.overwrite for row in rows)
        refused = mode == "commit" and strict and (invalid > 0 or conflicts > 0)
        committed = mode == "commit" and not refused and invalid + conflicts < len(rows)
        # Also covers rows that only became a conflict after the preview: they must not be
        # skipped quietly when the user saw them as safe to write.
        if mode == "commit" and not refused and seen_in_preview is not None:
            _require_unchanged([row for row in rows if row.action in ("create", "update")],
                               seen_in_preview)
        if committed:
            for row, tc in written:
                if row.action == "create":
                    repo.insert_test_case(conn, tc, user.id)
                else:
                    repo.update_test_case(conn, tc, user.id)

    counts = {action: 0 if refused else sum(row.action == action for row, _ in written)
              for action in ("create", "update")}
    unchanged = 0 if refused else sum(row.action == "unchanged" for row in rows)
    notes = [f"File không có cột '{c.header}': dòng cập nhật giữ giá trị cũ, "
             "dòng mới dùng giá trị mặc định." for c in COLUMNS if c.key not in sheet.columns]
    return ImportResult(
        mode=mode, strict=strict, committed=committed, total=len(rows),
        valid=len(rows) - invalid, invalid=invalid, created=counts["create"],
        updated=counts["update"], unchanged=unchanged, conflicts=conflicts, notes=notes,
        rows=rows)


# ------------------------------------------------------------------------- report

def _local_time(text: str) -> str:
    try:
        return datetime.fromisoformat(text).astimezone().strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return text


class Executed(NamedTuple):
    """What a result was produced from."""
    function: str
    inputs: list[Any]
    expected: Expected
    compare: Compare
    snapshot: bool                 # False: taken from the test case as it is now


def _executed(result: TestResult, tc: Optional[TestCase]) -> Optional[Executed]:
    stored = (result.function, result.inputs, result.expected, result.compare)
    if all(value is not None for value in stored):
        return Executed(*stored, snapshot=True)
    if tc is None:
        return None
    return Executed(tc.function, tc.inputs, tc.expected, tc.compare, snapshot=False)


def _actual_text(result: TestResult, executed: Optional[Executed]) -> str:
    """Same rule as the report screen: a crashed or skipped run has no return value."""
    if result.actual is not None:
        return _json_text(result.actual)
    if result.status == Status.PASS and executed and executed.expected.kind == "error":
        return "—"
    returned = ((result.status == Status.PASS and not result.message)
                or result.message.startswith("Wrong answer"))
    return "null" if returned else "—"


def _status_cell(cell, status: Status) -> None:
    background, colour = _STATUS_STYLE[status]
    cell.fill = PatternFill("solid", fgColor=background)
    cell.font = Font(bold=True, color=colour)


def _summary_sheet(ws: Worksheet, contract: Contract, submission: SubmissionDetail,
                   notes: list[str]) -> None:
    report = submission.report
    counts = report.summary
    total = sum(counts.values())
    _put(ws, 1, 1, "BÁO CÁO THỰC HIỆN KIỂM THỬ (ISTQB Test Execution Report)"
         ).alignment = Alignment(vertical="center")
    ws.cell(1, 1).font = Font(bold=True, size=14)
    row = 2

    def line(label: str, value: Any):
        nonlocal row
        row += 1
        head = _put(ws, row, 1, label)
        head.font, head.border = _BOLD, _BORDER
        cell = _put(ws, row, 2, value)
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        return cell

    line("Module (contract)", contract.module)
    line("Phiên bản contract", submission.contract_version)
    line("Ngôn ngữ", LANGUAGE_LABELS.get(submission.language, submission.language))
    line("File code", submission.filename)
    line("Lần nộp", submission.id)
    # "—": the record is older than the login feature.
    line("Người nộp", submission.submitted_by_name or "—")
    line("Tester duyệt", contract.tester_approver_name or "—")
    line("Dev duyệt", contract.dev_approver_name or "—")
    line("Thời điểm chạy", _local_time(submission.created_at))
    line("Ngày xuất báo cáo", datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
    line("Khớp contract", "Có" if report.contract_ok else "Không")
    line("Biên dịch / nạp code", "Thành công" if report.compile_ok else "Lỗi")
    row += 1
    line("Tổng số test case", total)
    for status in Status:
        _status_cell(line(status.value, counts[status.value]), status)
        _status_cell(ws.cell(row, 1), status)
    rate = line("Tỷ lệ PASS", counts[Status.PASS.value] / total if total else "—")
    rate.number_format = "0.0%"

    if report.contract_errors:
        row += 1
        line("Lỗi / cảnh báo contract", "\n".join(report.contract_errors))
    if report.compile_output.strip():
        line("Thông báo biên dịch", report.compile_output.strip())
    row += 1
    for note in notes:
        row += 1
        _put(ws, row, 1, note)
        ws.cell(row, 1).font = Font(italic=True, color="595959")
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
        ws.row_dimensions[row].height = 32
    _widths(ws, [28, 70])
    _print_to_width(ws)


SOURCE_SNAPSHOT = "Lưu lúc chạy"
SOURCE_CURRENT = "⚠ Test case hiện tại (không lưu lúc chạy)"
SOURCE_NONE = "⚠ Không có dữ liệu"


def _results_sheet(ws: Worksheet, submission: SubmissionDetail,
                   test_cases: list[TestCase]) -> int:
    """Returns how many rows have no snapshot of what was executed."""
    titles = ["Mã TC", "Tiêu đề", "Requirement", "Kỹ thuật", "Ưu tiên", "Hàm", "Input (JSON)",
              "Kết quả mong đợi", "Sai số tuyệt đối", "Kết quả thực tế", "Trạng thái",
              "Thông báo", "Thời gian (ms)", "Dữ liệu đã chạy"]
    _header_row(ws, 1, titles)
    by_id = {tc.id: tc for tc in test_cases}
    by_code = {tc.code: tc for tc in test_cases}
    status_column = titles.index("Trạng thái") + 1
    unrecorded = 0
    for row, result in enumerate(submission.report.results, start=2):
        tc = by_id.get(result.test_case_id) or by_code.get(result.code)
        executed = _executed(result, tc)
        # Title and the other ISTQB fields are documentation: always the current ones.
        about = (["(test case không còn)", "", "", ""] if tc is None else
                 [tc.title, tc.requirement_id, TECHNIQUE_LABELS[tc.technique],
                  PRIORITY_LABELS[tc.priority]])
        if executed is None:
            ran_with, source = ["", "", "", ""], SOURCE_NONE
        else:
            must_fail = executed.expected.kind == "error"
            absolute = not must_fail and executed.compare.mode == "float"
            ran_with = [executed.function, _json_text(executed.inputs),
                        ERROR_LABEL if must_fail else _json_text(executed.expected.value),
                        executed.compare.tolerance if absolute else "—"]
            source = SOURCE_SNAPSHOT if executed.snapshot else SOURCE_CURRENT
        timed = result.status in (Status.PASS, Status.FAIL)
        values = [result.code, *about, *ran_with, _actual_text(result, executed),
                  result.status.value, result.message,
                  round(result.time_ms, 1) if timed else "—", source]
        for column, value in enumerate(values, start=1):
            _put(ws, row, column, value).border = _BORDER
        _status_cell(ws.cell(row, status_column), result.status)
        if source != SOURCE_SNAPSHOT:
            unrecorded += 1
            ws.cell(row, len(titles)).fill = _CUT_FILL
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(titles))}{len(submission.report.results) + 1}"
    _widths(ws, [22, 32, 14, 30, 12, 18, 26, 22, 17, 22, 12, 40, 14, 24])
    _print_to_width(ws)
    ws.page_setup.orientation = "landscape"
    ws.print_title_rows = "1:1"
    return unrecorded


@router.get("/submissions/{submission_id}/report.xlsx")
def export_report(submission_id: int):
    with connect() as conn:
        submission = repo.get_submission(conn, submission_id)
        contract = repo.get_contract(conn, submission.contract_id)
        test_cases = repo.list_test_cases(conn, submission.contract_id)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Tổng hợp"
    unrecorded = _results_sheet(workbook.create_sheet("Kết quả"), submission, test_cases)
    notes = ["Tiêu đề, Requirement, Kỹ thuật và Ưu tiên trong sheet 'Kết quả' lấy theo test "
             "case hiện tại. Hàm, Input, Kết quả mong đợi và Sai số là dữ liệu lưu lúc chạy."]
    if unrecorded:
        notes.append(f"⚠ {unrecorded} dòng không có dữ liệu lưu lúc chạy (xem cột 'Dữ liệu đã "
                     "chạy'): Hàm, Input, Kết quả mong đợi và Sai số của các dòng đó có thể đã "
                     "bị sửa sau lần chạy.")
    cut = _cut_cells(workbook) + sum(_cell_length(t) > MAX_CELL_CHARS for t in (
        "\n".join(submission.report.contract_errors), submission.report.compile_output.strip()))
    if cut:
        notes.append(f"⚠ {cut} ô dài quá {MAX_CELL_CHARS} ký tự đã bị cắt (đánh dấu màu vàng).")
    _summary_sheet(summary, contract, submission, notes)
    return _xlsx_response(
        workbook,
        f"bao_cao_{contract.module}_v{submission.contract_version}_lan{submission.id}.xlsx")
