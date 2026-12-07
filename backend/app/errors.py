"""Turns framework errors into the API's error shape, with Vietnamese text for the user.

`detail` is always a readable string. Logs keep the original English.
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("utest.api")

# Messages the framework itself produces.
_FRAMEWORK_DETAILS = {
    "Not Found": "Không tìm thấy",
    "Method Not Allowed": "Phương thức không được hỗ trợ cho địa chỉ này",
    "There was an error parsing the body": "Không đọc được nội dung gửi lên",
}
# pydantic error type -> message
_VALIDATION_MESSAGES = {
    "missing": "thiếu trường bắt buộc",
    "json_invalid": "JSON không hợp lệ",
    "string_type": "phải là chuỗi",
    "string_unicode": "chuỗi chứa ký tự Unicode không hợp lệ",
    "int_type": "phải là số nguyên",
    "int_parsing": "phải là số nguyên",
    "int_parsing_size": "số quá lớn",
    "int_from_float": "phải là số nguyên",
    "float_type": "phải là số",
    "float_parsing": "phải là số",
    "finite_number": "phải là số hữu hạn",
    "bool_type": "phải là true hoặc false",
    "bool_parsing": "phải là true hoặc false",
    "list_type": "phải là danh sách (mảng JSON)",
    "dict_type": "phải là đối tượng JSON",
    "model_type": "phải là đối tượng JSON",
    "model_attributes_type": "phải là đối tượng JSON",
}


def _text(value: object) -> str:
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _message(error: dict) -> str:
    kind = error["type"]
    if kind in ("literal_error", "enum"):
        allowed = _text(error.get("ctx", {}).get("expected", "")).replace(" or ", " hoặc ")
        return f"giá trị không hợp lệ, chỉ nhận: {allowed}"
    return _VALIDATION_MESSAGES.get(kind, f"giá trị không hợp lệ ({kind})")


async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    originals = exc.errors()
    log.info("rejected %s %s: %s", request.method, request.url.path,
             [(e["loc"], e["msg"]) for e in originals])
    errors = [{"loc": [part if isinstance(part, int) else _text(part) for part in e["loc"]],
               "msg": _message(e)} for e in originals]
    detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in errors)
    return JSONResponse({"detail": f"Dữ liệu không hợp lệ: {detail}", "errors": errors}, 422)


async def _http_error(request: Request, exc: StarletteHTTPException):
    if isinstance(exc.detail, str) and exc.detail in _FRAMEWORK_DETAILS:
        exc = StarletteHTTPException(exc.status_code, _FRAMEWORK_DETAILS[exc.detail], exc.headers)
    return await http_exception_handler(request, exc)


def register(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
