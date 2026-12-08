"""Checks for contracts and for test cases against their contract.

Messages are shown to testers and developers, so they are written in Vietnamese.
"""
from __future__ import annotations

import json
import keyword
import math
import re
import sys
import unicodedata
from typing import Any, Optional

from fastapi import HTTPException
from pydantic import BaseModel

from core.compare import compare_value
from core.schema import (FLOAT32_MAX, FLOAT32_OVERFLOW, FLOAT_TYPES, INT_RANGES, Compare, Contract, FunctionSpec, Param, TestCase,
                         canonical_type, element_type, int_range)

# Names end up in file names and in generated source code, so only plain identifiers pass.
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_NAME_LENGTH = 64
MAX_VERSION = 1_000_000
MAX_TEXT_CHARS = 50_000   # above Excel's 32,767 per cell, so import/export never trips it
_RESERVED_NAMES = frozenset({"main", "std"})  # the program entry point and the C++ library
_RESERVED_PREFIX = "utest_"                   # names the generated test drivers use
_C_KEYWORDS = frozenset("""
    auto break case char const continue default do double else enum extern float for goto if
    inline int long register restrict return short signed sizeof static struct switch typedef
    union unsigned void volatile while _Alignas _Alignof _Atomic _Bool _Complex _Generic
    _Imaginary _Noreturn _Static_assert _Thread_local bool true false
""".split())  # C11, plus the <stdbool.h> macros every generated C file includes
_CPP_KEYWORDS = frozenset("""
    alignas alignof and and_eq asm auto bitand bitor bool break case catch char char8_t
    char16_t char32_t class compl concept const consteval constexpr constinit const_cast
    continue co_await co_return co_yield decltype default delete do double dynamic_cast else
    enum explicit export extern false float for friend goto if inline int long mutable
    namespace new noexcept not not_eq nullptr operator or or_eq private protected public
    register reinterpret_cast requires return short signed sizeof static static_assert
    static_cast struct switch template this thread_local throw true try typedef typeid
    typename union unsigned using virtual void volatile wchar_t while xor xor_eq
""".split())
_KEYWORDS = {"Python": frozenset(keyword.kwlist), "C": _C_KEYWORDS, "C++": _CPP_KEYWORDS}

# Types and macros of the C/C++ standard headers: unusable as any name, because the
# preprocessor replaces a macro everywhere and a parameter may hide a type that the next
# parameter needs.
_C_TYPES_AND_MACROS = frozenset("""
    size_t ssize_t ptrdiff_t wint_t nullptr_t max_align_t mbstate_t sig_atomic_t jmp_buf
    FILE fpos_t off_t pid_t va_list time_t clock_t div_t ldiv_t lldiv_t
    NULL EOF stdin stdout stderr errno assert offsetof BUFSIZ EXIT_SUCCESS EXIT_FAILURE
    RAND_MAX FILENAME_MAX FOPEN_MAX TMP_MAX SEEK_SET SEEK_CUR SEEK_END L_tmpnam
    INFINITY NAN HUGE_VAL HUGE_VALF HUGE_VALL CLOCKS_PER_SEC MB_CUR_MAX
    va_start va_end va_arg va_copy setjmp
""".split())
_C_RESERVED_PATTERN = re.compile(
    r"u?int(_fast|_least)?\d+_t|u?int(ptr|max)_t"                          # <stdint.h> types
    r"|(U?INT(_FAST|_LEAST)?\d+|U?INTPTR|U?INTMAX|SIZE|PTRDIFF|SIG_ATOMIC|WCHAR|WINT)_(MIN|MAX)"
    r"|U?INT(\d+|MAX)_C"
    r"|(CHAR|SCHAR|UCHAR|SHRT|USHRT|INT|UINT|LONG|ULONG|LLONG|ULLONG|MB_LEN)_(MIN|MAX|BIT)"
    r"|(FLT|DBL|LDBL)_[A-Z0-9_]+"
    r"|SIG[A-Z_]+"
    r"|__.*|_[A-Z].*")                                       # reserved for the compiler
# Functions of the C standard library. They live in the global namespace, so a unit function
# of the same name clashes as soon as the header is included. Parameters may use them.
_C_LIBRARY_FUNCTIONS = frozenset("""
    abort abs aligned_alloc atexit atof atoi atol atoll at_quick_exit bsearch calloc div exit
    free getenv labs ldiv llabs lldiv malloc mblen mbstowcs mbtowc qsort quick_exit rand
    realloc srand strtod strtof strtol strtold strtoll strtoul strtoull system wcstombs wctomb
    itoa ltoa swab
    clearerr fclose feof ferror fflush fgetc fgetpos fgets fopen fprintf fputc fputs fread
    freopen fscanf fseek fsetpos ftell fwrite getc getchar gets perror printf putc putchar puts
    remove rename rewind scanf setbuf setvbuf snprintf sprintf sscanf tmpfile tmpnam ungetc
    vfprintf vfscanf vprintf vscanf vsnprintf vsprintf vsscanf
    memchr memcmp memcpy memmove memset strcat strchr strcmp strcoll strcpy strcspn strerror
    strlen strncat strncmp strncpy strpbrk strrchr strspn strstr strtok strxfrm
    acos acosh asin asinh atan atan2 atanh cbrt ceil copysign cos cosh erf erfc exp exp2 expm1
    fabs fdim floor fma fmax fmin fmod frexp hypot ilogb ldexp lgamma llrint llround log log10
    log1p log2 logb lrint lround modf nan nearbyint nextafter nexttoward pow remainder remquo
    rint round scalbln scalbn sin sinh sqrt tan tanh tgamma trunc
    isalnum isalpha isblank iscntrl isdigit isgraph islower isprint ispunct isspace isupper
    isxdigit tolower toupper
    asctime clock ctime difftime gmtime localtime mktime strftime time
    longjmp raise signal
""".split())


def number_type(type_: str) -> Optional[str]:
    """Canonical numeric type of a scalar or of an array's elements; None if not numeric."""
    base = element_type(type_) or canonical_type(type_)
    return base if base in INT_RANGES or base in FLOAT_TYPES else None


# ---------------------------------------------------------------------------- text

def _is_utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def invalid_text_fields(model: BaseModel) -> list[str]:
    """Paths of strings that are not valid Unicode (lone surrogates such as "\\ud800").
    They can be neither stored nor sent back, so they must be rejected before anything else."""
    found: set[str] = set()
    pending: list[tuple[str, Any]] = [("", model)]
    while pending:  # a loop: client data may be nested deeper than Python can recurse
        path, value = pending.pop()
        if isinstance(value, BaseModel):
            value = dict(value)
        if isinstance(value, str):
            if len(value) > MAX_TEXT_CHARS or not _is_utf8(value):
                found.add(path)
        elif isinstance(value, dict):
            for key, item in value.items():
                name = str(key).encode("utf-8", "replace").decode("utf-8")
                child = f"{path}.{name}" if path else name
                if isinstance(key, str) and not _is_utf8(key):
                    found.add(child)
                pending.append((child, item))
        elif isinstance(value, (list, tuple)):
            pending.extend((f"{path}.{index}", item) for index, item in enumerate(value))
    return sorted(found)


def unprocessable(what: str, errors: list[str]) -> HTTPException:
    return HTTPException(422, f"{what}: " + "; ".join(errors))


def invalid_text_message(fields: list[str]) -> str:
    return (f"chuỗi chứa ký tự Unicode không hợp lệ (surrogate đơn lẻ) hoặc dài quá "
            f"{MAX_TEXT_CHARS} ký tự ở: " + ", ".join(fields[:5]))


# ------------------------------------------------------------------------ contract

def _c_errors(function: FunctionSpec) -> list[str]:
    """What C cannot express (see "Types" in docs/CONTRACTS.md)."""
    errors: list[str] = []
    where = f"hàm '{function.name}'"
    if element_type(function.returns.type):
        errors.append(f"{where}: C không trả về được mảng ({function.returns.type}); "
                      "bỏ 'c' khỏi ngôn ngữ của contract hoặc đổi kiểu trả về")
    names = {param.name for param in function.params}
    for param in function.params:
        if param.type == "string[]":
            errors.append(f"{where}, tham số '{param.name}': C không hỗ trợ kiểu string[]; "
                          "bỏ 'c' khỏi ngôn ngữ của contract hoặc đổi kiểu")
        elif element_type(param.type) and f"{param.name}_len" in names:
            errors.append(f"{where}: tham số '{param.name}_len' trùng với tham số độ dài mà C "
                          f"tự thêm cho mảng '{param.name}'")
    return errors


def _name_error(name: str, what: str, is_function: bool = False) -> Optional[str]:
    if len(name) > MAX_NAME_LENGTH:
        return (f"{what} '{name[:20]}...' dài {len(name)} ký tự, "
                f"tối đa {MAX_NAME_LENGTH} ký tự")
    if not _IDENTIFIER.fullmatch(name):
        return (f"{what} {name!r} không hợp lệ: chỉ dùng chữ không dấu, số và '_', "
                "không bắt đầu bằng số")
    # Rejected whatever the contract's languages are: they can change in a later version.
    reserved_in = [language for language, words in _KEYWORDS.items() if name in words]
    if reserved_in:
        return f"{what} '{name}' là từ khóa của {', '.join(reserved_in)}"
    if name in _RESERVED_NAMES or name.lower().startswith(_RESERVED_PREFIX):
        return f"{what} '{name}' là tên dành riêng của công cụ hoặc ngôn ngữ, hãy đổi tên khác"
    if name in _C_TYPES_AND_MACROS or _C_RESERVED_PATTERN.fullmatch(name):
        return f"{what} '{name}' trùng với tên kiểu hoặc macro của C/C++, hãy đổi tên khác"
    if is_function and name in _C_LIBRARY_FUNCTIONS:
        return f"{what} '{name}' trùng với hàm của thư viện chuẩn C, hãy đổi tên khác"
    return None


def _show_bound(value: int | float) -> str:
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        value = int(value)
    return str(value)


def _bound_errors(param: Param, where: str) -> list[str]:
    """min / max must be finite, fit the parameter type, and be whole for integer types."""
    bounds = [(name, value) for name, value in (("min", param.min), ("max", param.max))
              if value is not None]
    if any(isinstance(v, float) and not math.isfinite(v) for _, v in bounds):
        return [f"{where}: min/max phải là số hữu hạn"]
    kind = number_type(param.type)
    if bounds and kind is None:
        return [f"{where}: min/max chỉ dùng cho tham số kiểu số"]
    errors: list[str] = []
    for name, value in bounds:
        if kind in INT_RANGES:
            low, high = INT_RANGES[kind]
            if isinstance(value, float) and not value.is_integer():
                errors.append(f"{where}: {name} = {value} phải là số nguyên (kiểu {kind})")
            elif not low <= value <= high:  # compared exactly, never converted to float
                errors.append(f"{where}: {name} = {_show_bound(value)} nằm ngoài phạm vi của "
                              f"{kind} ({low}..{high})")
        elif kind in FLOAT_TYPES:
            if abs(value) >= FLOAT32_OVERFLOW if kind == "float32" else abs(value) > sys.float_info.max:
                errors.append(f"{where}: {name} nằm ngoài phạm vi của {kind}")
    if not errors and len(bounds) == 2 and param.min > param.max:
        errors.append(f"{where}: min lớn hơn max")
    return errors


def contract_errors(contract: Contract) -> list[str]:
    """Problems that make a contract unusable. An empty function list is fine for a draft."""
    errors: list[str] = []

    def check_name(name: str, what: str, is_function: bool = False) -> None:
        error = _name_error(name, what, is_function)
        if error:
            errors.append(error)

    check_name(contract.module, "tên module")
    if not 1 <= contract.version <= MAX_VERSION:
        errors.append(f"phiên bản phải là số từ 1 đến {MAX_VERSION}")
    seen_functions: set[str] = set()
    for function in contract.functions:
        check_name(function.name, "tên hàm", is_function=True)
        if function.name in seen_functions:
            errors.append(f"hàm '{function.name}' được khai báo nhiều lần")
        seen_functions.add(function.name)
        if "c" in contract.languages:
            errors.extend(_c_errors(function))

        seen_params: set[str] = set()
        for param in function.params:
            where = f"hàm '{function.name}', tham số '{param.name}'"
            check_name(param.name, f"hàm '{function.name}': tên tham số")
            if param.name in seen_params:
                errors.append(f"{where} được khai báo nhiều lần")
            seen_params.add(param.name)
            if param.type == "void":
                errors.append(f"{where}: kiểu 'void' chỉ dùng cho kiểu trả về")
            errors.extend(_bound_errors(param, where))
            errors.extend(_c_only_errors(param, param.type, where, contract))
        errors.extend(_c_only_errors(function.returns, function.returns.type,
                                     f"hàm '{function.name}', giá trị trả về", contract))
    if len(contract.stubs) > MAX_STUBS_CHARS:
        errors.append(f"stub dài {len(contract.stubs)} ký tự, tối đa {MAX_STUBS_CHARS}")
    return errors


MAX_STUBS_CHARS = 200_000


def _c_only_errors(item: Any, type_: str, where: str, contract: Contract) -> list[str]:
    """Out parameters and C type names (C/C++ only)."""
    errors: list[str] = []
    kind = canonical_type(type_)
    if getattr(item, "direction", "in") == "out":
        if "python" in contract.languages:
            errors.append(f"{where}: tham số out chỉ dùng cho C/C++; bỏ 'python' khỏi ngôn ngữ "
                          "của contract")
        if kind not in INT_RANGES and kind not in (*FLOAT_TYPES, "bool", "char"):
            errors.append(f"{where}: tham số out chỉ nhận kiểu số, bool hoặc char")
    if item.c_type:
        if kind not in INT_RANGES:
            errors.append(f"{where}: kiểu C riêng (như enum) chỉ dùng với kiểu số nguyên")
        elif (not _IDENTIFIER.fullmatch(item.c_type) or len(item.c_type) > MAX_NAME_LENGTH
              or item.c_type in _C_KEYWORDS or item.c_type in _CPP_KEYWORDS
              or item.c_type.lower().startswith(_RESERVED_PREFIX)):
            errors.append(f"{where}: kiểu C '{item.c_type[:40]}' không hợp lệ; ghi tên kiểu, "
                          "ví dụ lenh_t")
    return errors


def normalise_bounds(contract: Contract) -> None:
    """Store the bounds of integer parameters as integers (5.0 -> 5). Call after validation."""
    for function in contract.functions:
        for param in function.params:
            if int_range(param.type):
                param.min = None if param.min is None else int(param.min)
                param.max = None if param.max is None else int(param.max)


# ----------------------------------------------------------------------- test case

def _show(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False)
    text = text.encode("utf-8", "replace").decode("utf-8")
    return text if len(text) <= 60 else text[:57] + "..."


def _is_non_finite_text(value: Any) -> bool:
    """A string such as "NaN" or "-inf" that `core.compare` reads as a non-finite double."""
    return isinstance(value, str) and any(
        # value is an *expected* value: compare.py applies the "nan"/"inf" aliases there only
        compare_value(number, value, Compare()) for number in (math.nan, math.inf, -math.inf))


MAX_ARRAY_LEN = 100_000    # the C/C++ driver writes every element as a literal


def type_error(value: Any, type_: str, expected: bool = False) -> Optional[str]:
    """None when the JSON value fits the contract type, otherwise an explanation.

    `expected=True` is for expected results, where JSON can only spell a non-finite
    float as a string. Integers are only compared, never converted, so 64-bit values
    stay exact.
    """
    if element_type(type_):
        if not isinstance(value, list):
            return f"cần {type_} (mảng JSON), nhận được {_show(value)}"
        if len(value) > MAX_ARRAY_LEN:
            return f"mảng quá dài ({len(value)} phần tử, tối đa {MAX_ARRAY_LEN})"
        for index, item in enumerate(value):
            error = type_error(item, type_[:-2], expected)
            if error:
                return f"phần tử {index}: {error}"
        return None

    kind = canonical_type(type_)
    is_int = isinstance(value, int) and not isinstance(value, bool)
    if kind in INT_RANGES:
        if not is_int:
            return f"cần {type_} (số nguyên), nhận được {_show(value)}"
        low, high = INT_RANGES[kind]
        if not low <= value <= high:
            return f"{_show(value)} nằm ngoài phạm vi của {kind}"
        return None
    if kind in FLOAT_TYPES:
        if expected and _is_non_finite_text(value):
            return None
        if not (is_int or isinstance(value, float)):
            return f"cần {type_} (số), nhận được {_show(value)}"
        try:
            finite = math.isfinite(value)
        except OverflowError:  # an integer too large for any float
            return f"{_show(value)} nằm ngoài phạm vi của {kind}"
        if not finite:
            return f"cần {type_}, nhận được số không hữu hạn"
        if kind == "float32" and abs(value) >= FLOAT32_OVERFLOW:
            return f"{_show(value)} nằm ngoài phạm vi của {kind}"
        return None
    if type_ == "bool":
        if isinstance(value, bool):
            return None
        return f"cần bool (true/false), nhận được {_show(value)}"
    if type_ in ("char", "string"):
        if not isinstance(value, str) or not _is_utf8(value):
            return f"cần {type_} (chuỗi JSON), nhận được {_show(value)}"
        if type_ == "char":
            if len(value) != 1:
                return f"cần char (đúng 1 ký tự), nhận được {_show(value)}"
            if ord(value) > 255:
                return f"{_show(value)} nằm ngoài phạm vi của char (một byte, mã 0..255)"
        return None
    if type_ == "void":
        if value is None:
            return None
        return f"hàm trả về void nên giá trị phải là null, nhận được {_show(value)}"
    return f"kiểu {type_} không được hỗ trợ"


def _range_warnings(value: Any, param: Param, label: str) -> list[str]:
    if number_type(param.type) is None:
        return []
    items = value if isinstance(value, list) else [value]
    low = -math.inf if param.min is None else param.min
    high = math.inf if param.max is None else param.max
    outside = [v for v in items if not low <= v <= high]
    if not outside:
        return []
    shown_low = "-inf" if param.min is None else _show_bound(param.min)
    shown_high = "inf" if param.max is None else _show_bound(param.max)
    return [f"{label}: {_show(outside[0])} nằm ngoài khoảng của contract "
            f"[{shown_low}, {shown_high}]"]


def save_errors(tc: TestCase) -> list[str]:
    """Rules for the descriptive fields, applied when a test case is saved. They do not
    affect execution, so a test case stored before them still runs."""
    errors: list[str] = []
    if not tc.title.strip():
        errors.append("tiêu đề (title) không được để trống")
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in tc.code):
        errors.append("mã test case (code) không được chứa ký tự xuống dòng "
                      "hoặc ký tự điều khiển")
    return errors


def check_test_case(tc: TestCase, contract: Contract) -> tuple[list[str], list[str]]:
    """Returns (errors, warnings). Errors mean the test case cannot be executed."""
    errors: list[str] = []
    warnings: list[str] = []

    if not tc.code.strip():
        errors.append("mã test case (code) không được để trống")
    if not math.isfinite(tc.compare.tolerance) or tc.compare.tolerance < 0:
        errors.append("compare.tolerance phải là số hữu hạn >= 0")

    function = contract.get_function(tc.function)
    if function is None:
        available = ", ".join(f.name for f in contract.functions) or "không có hàm nào"
        errors.append(f"hàm '{tc.function}' không có trong contract "
                      f"'{contract.module}' (các hàm: {available})")
        return errors, warnings

    inputs = function.inputs()
    if len(tc.inputs) != len(inputs):
        signature = ", ".join(f"{p.type} {p.name}" for p in inputs)
        errors.append(f"hàm '{function.name}({signature})' cần {len(inputs)} "
                      f"đầu vào, nhận được {len(tc.inputs)}")
    else:
        for position, (value, param) in enumerate(zip(tc.inputs, inputs), start=1):
            label = f"đầu vào {position} '{param.name}'"
            error = type_error(value, param.type)
            if error:
                errors.append(f"{label}: {error}")
            else:
                warnings.extend(_range_warnings(value, param, label))

    if tc.expected.kind == "value":
        errors.extend(f"kết quả mong đợi: {error}" for error in _expected_errors(tc, function))
    return errors, warnings


def _expected_errors(tc: TestCase, function: FunctionSpec) -> list[str]:
    outputs = function.outputs()
    if not outputs:
        error = type_error(tc.expected.value, function.returns.type, expected=True)
        return [error] if error else []
    value = tc.expected.value
    keys = ", ".join(outputs)
    if not isinstance(value, dict) or set(value) != set(outputs):
        return [f"hàm có tham số out nên cần một object có đúng các khóa {keys}, "
                f"nhận được {_show(value)}"]
    return [f"'{key}': {error}" for key, type_ in outputs.items()
            if (error := type_error(value[key], type_, expected=True))]
