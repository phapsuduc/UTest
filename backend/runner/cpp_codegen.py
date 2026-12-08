"""C/C++ source generation: type mapping, literals, contract header, test driver, skeleton."""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from core.compare import to_float32
from core.schema import (ARRAY_TYPES, FLOAT32_OVERFLOW, INT_RANGES, SCALAR_TYPES, Contract, FunctionSpec,
                         canonical_type, element_type)
from runner.cpp_guard import forbidden_c_name

HEADER_NAME = "utest_contract.h"
IO_HEADER_NAME = "utest_io.h"
NONCE_VARIABLE = "UTEST_NONCE"      # environment variable carrying the per-run marker secret
CALL_SUFFIX = "CALL"                # <marker>CALL: the tested function is about to be entered

_SCALAR_C_TYPES = {
    **{name: f"{name}_t" for name in INT_RANGES},
    "float32": "float", "float64": "double", "bool": "bool", "char": "char",
}
_C_TYPES = {**_SCALAR_C_TYPES, "string": "const char*", "void": "void"}
_CPP_TYPES = {
    **_SCALAR_C_TYPES, "string": "std::string", "void": "void",
    **{name: f"std::vector<{_SCALAR_C_TYPES[name[:-2]]}>"
       for name in ARRAY_TYPES if name != "string[]"},
    "string[]": "std::vector<std::string>",
}
_C_LENGTH_TYPE = "uint32_t"

_C_KEYWORDS = set("""
auto break case char const continue default do double else enum extern float for goto if inline
int long register restrict return short signed sizeof static struct switch typedef union unsigned
void volatile while _Alignas _Alignof _Atomic _Bool _Complex _Generic _Imaginary _Noreturn
_Static_assert _Thread_local bool true false NULL UTEST_NOT_IMPLEMENTED
stdin stdout stderr errno EOF assert offsetof
""".split()) | {f"{name}_t" for name in INT_RANGES}
_CPP_KEYWORDS = _C_KEYWORDS | set("""
alignas alignof and and_eq asm bitand bitor catch char16_t char32_t class compl constexpr
const_cast decltype delete dynamic_cast explicit export friend mutable namespace new noexcept not
not_eq nullptr operator or or_eq private protected public reinterpret_cast static_assert
static_cast template this thread_local throw try typeid typename using virtual wchar_t xor xor_eq
""".split())


def type_name(data_type: str, language: str) -> str:
    return (_C_TYPES if language == "c" else _CPP_TYPES)[canonical_type(data_type)]


def _is_c_array(data_type: str, language: str) -> bool:
    """C passes an array as `const T* name, uint32_t name_len`."""
    element = element_type(data_type)
    return language == "c" and element is not None and element != "string"


# ------------------------------------------------------------------------ contract checks

def _valid_identifier(name: str, language: str) -> bool:
    keywords = _C_KEYWORDS if language == "c" else _CPP_KEYWORDS
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name)) and name not in keywords


def function_problems(f: FunctionSpec, language: str) -> list[str]:
    """Reasons why a contract function cannot be expressed in this language."""
    problems = []
    if (not _valid_identifier(f.name, language) or f.name == "main"
            or f.name.startswith("utest_")):
        problems.append(f"tên hàm '{f.name}' không hợp lệ trong {_label(language)}")
    elif language == "c" and forbidden_c_name(f.name):
        problems.append(f"tên hàm '{f.name}' không dùng được trong C: {forbidden_c_name(f.name)}")
    types = _C_TYPES if language == "c" else _CPP_TYPES
    known = set(SCALAR_TYPES) | set(ARRAY_TYPES)
    names = {p.name for p in f.params}
    for p in f.params:
        data_type = canonical_type(p.type)
        if data_type == "void":
            problems.append(f"kiểu void không dùng được cho tham số ({f.name}: tham số {p.name})")
        elif data_type not in known or not (data_type in types or _is_c_array(p.type, language)):
            problems.append(f"{_label(language)} không hỗ trợ kiểu {p.type} "
                            f"({f.name}: tham số {p.name})")
        elif _is_c_array(p.type, language) and f"{p.name}_len" in names:
            problems.append(f"tham số '{p.name}_len' trùng với tham số độ dài mà C sinh ra cho "
                            f"mảng '{p.name}' (hàm {f.name})")
        elif p.direction == "out" and data_type not in _SCALAR_C_TYPES:
            problems.append(f"tham số out chỉ nhận kiểu số, bool hoặc char ({f.name}: tham số "
                            f"{p.name})")
    for item, what in [*((p, f"tham số {p.name}") for p in f.params), (f.returns, "giá trị trả về")]:
        if item.c_type and (canonical_type(item.type) not in INT_RANGES
                            or not _valid_identifier(item.c_type, language)
                            or item.c_type.startswith("utest_")):
            problems.append(f"kiểu C '{item.c_type}' không dùng được ({f.name}: {what})")
    if canonical_type(f.returns.type) not in types:
        reason = "; hàm C không trả về được mảng" if element_type(f.returns.type) else ""
        problems.append(f"{_label(language)} không hỗ trợ kiểu {f.returns.type} "
                        f"({f.name}: giá trị trả về{reason})")
    return problems


def contract_problems(contract: Contract, language: str) -> list[str]:
    problems: list[str] = []
    seen: set[str] = set()
    for f in contract.functions:
        if f.name in seen:
            problems.append(f"hàm '{f.name}' bị khai báo nhiều lần trong contract")
        seen.add(f.name)
        problems.extend(function_problems(f, language))
    return problems


def _label(language: str) -> str:
    return "C" if language == "c" else "C++"


# ----------------------------------------------------------------------------- signatures

def _unique_name(wanted: str, used: set[str], language: str) -> str:
    name = wanted
    while not _valid_identifier(name, language) or name in used:
        name += "_"
    used.add(name)
    return name


def _param_names(f: FunctionSpec, language: str) -> list[str]:
    """Parameter names usable in code (parameter names are not part of the signature)."""
    used: set[str] = set()
    names = []
    for i, p in enumerate(f.params):
        name = re.sub(r"[^A-Za-z0-9_]", "_", p.name) or f"arg{i}"
        if name[0].isdigit():
            name = "_" + name
        names.append(_unique_name(name, used, language))
    return names


def _parameters(f: FunctionSpec, language: str, exact: bool = True) -> list[tuple[str, str]]:
    """The (type, name) list of the real function; a C array becomes two parameters and an out
    parameter a pointer. `exact=False` uses the mapped types instead of the C type names."""
    names = _param_names(f, language)
    used = set(names)
    result = []
    for p, name in zip(f.params, names):
        if _is_c_array(p.type, language):
            element = type_name(element_type(p.type), language)
            result.append((f"const {element}*", name))
            result.append((_C_LENGTH_TYPE, _unique_name(f"{name}_len", used, language)))
        else:
            base = (p.c_type if exact else "") or type_name(p.type, language)
            result.append((base + ("*" if p.direction == "out" else ""), name))
    return result


def _return_type(f: FunctionSpec, language: str, exact: bool = True) -> str:
    return (f.returns.c_type if exact else "") or type_name(f.returns.type, language)


def _adapted(f: FunctionSpec) -> bool:
    """The code uses its own type names (e.g. an enum) that the driver cannot see: the driver
    calls an adapter compiled with the code, which converts to and from plain integers."""
    return bool(f.returns.c_type) or any(p.c_type for p in f.params)


def callee(f: FunctionSpec) -> str:
    return f"utest_x_{f.name}" if _adapted(f) else f.name


def _empty_list(language: str) -> str:
    return "void" if language == "c" else ""


def signature(f: FunctionSpec, language: str) -> str:
    """e.g. `double chia(double a, double b)`"""
    params = ", ".join(f"{t} {n}" for t, n in _parameters(f, language))
    return f"{_return_type(f, language)} {f.name}({params or _empty_list(language)})"


def _parameter_types(f: FunctionSpec, language: str, exact: bool = True) -> str:
    return ", ".join(t for t, _ in _parameters(f, language, exact)) or _empty_list(language)


def _prototype(f: FunctionSpec, language: str, exact: bool = True) -> str:
    # no parameter names: they could collide with macros defined by the code under test
    name = f.name if exact else callee(f)
    return (f"{_return_type(f, language, exact)} {name}"
            f"({_parameter_types(f, language, exact)});")


def _adapter(f: FunctionSpec, language: str) -> list[str]:
    """Definition of the adapter: plain types outside, the code's own types inside."""
    plain = _parameters(f, language, exact=False)
    exact = _parameters(f, language)
    params = ", ".join(f"{t} utest_p{i}" for i, (t, _) in enumerate(plain))
    body, args, after = [], [], []
    for i, ((plain_type, _), (exact_type, _)) in enumerate(zip(plain, exact)):
        if plain_type == exact_type:
            args.append(f"utest_p{i}")
        elif exact_type.endswith("*"):              # out parameter of the code's own type
            body.append(f"{exact_type[:-1]} utest_t{i} = ({exact_type[:-1]})0;")
            args.append(f"&utest_t{i}")
            after.append(f"*utest_p{i} = ({plain_type[:-1]})utest_t{i};")
        else:
            args.append(f"({exact_type})utest_p{i}")
    call = f"{f.name}({', '.join(args)})"
    plain_return = _return_type(f, language, exact=False)
    if plain_return == "void":
        body += [f"{call};", *after]
    else:
        body += [f"{_return_type(f, language)} utest_r = {call};", *after,
                 f"return ({plain_return})utest_r;"]
    return [f"{plain_return} {callee(f)}({params or _empty_list(language)}) {{",
            *["    " + line for line in body], "}"]


def _std_includes(language: str) -> list[str]:
    if language == "c":
        return ["#include <stdbool.h>", "#include <stdint.h>"]
    return ["#include <cstdint>", "#include <string>", "#include <vector>"]


def generate_header(contract: Contract, language: str) -> tuple[str, dict[int, str]]:
    """Return (header text, {line number: function name}) so compiler errors can be traced."""
    lines = ["#pragma once", *_std_includes(language), ""]
    line_map: dict[int, str] = {}
    adapters: list[str] = []
    for f in contract.functions:
        if _adapted(f):
            # only the file holding the code knows its type names
            lines += ["#ifdef UTEST_UNIT", _prototype(f, language)]
            line_map[len(lines)] = f.name
            lines += ["#endif", _prototype(f, language, exact=False)]
            adapters += _adapter(f, language)
        else:
            lines.append(_prototype(f, language))
            line_map[len(lines)] = f.name
    if adapters:
        lines += ["#ifdef UTEST_UNIT", *adapters, "#endif"]
    return "\n".join(lines) + "\n", line_map


def generate_unit(contract: Contract, language: str, source_name: str,
                  check_contract: bool = True) -> str:
    """Translation unit holding the dev code. The contract header comes AFTER the code, so a
    conflicting declaration is a compile error and the dev's own includes are not affected.
    `check_contract=False` leaves the header out (does the dev code compile on its own?)."""
    lines = [
        # replaces the abort() fallback of the skeleton
        "void utest_not_implemented(void) __attribute__((noreturn));",
        "#define UTEST_NOT_IMPLEMENTED() utest_not_implemented()",
        f'#include "{source_name}"',
    ]
    if check_contract:
        lines.append("#define UTEST_UNIT 1")
        lines.append(f'#include "{HEADER_NAME}"')
        if language == "cpp" and contract.functions:
            # taking the address forces `inline` definitions to be emitted for the driver
            lines.append("void* utest_keep[] = {")
            for f in contract.functions:
                pointer = (f"{_return_type(f, language)} (*)"
                           f"({_parameter_types(f, language)})")
                lines.append(f"    reinterpret_cast<void*>(static_cast<{pointer}>(&::{f.name})),")
            lines.append("};")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------- literals

MAX_ARRAY_LEN = 100_000    # same cap as app.validation: bigger literals time out the compile


class InvalidInput(ValueError):
    """A test case value cannot be turned into a value of the contract type."""


def literal(value: Any, data_type: str, language: str) -> str:
    """C/C++ expression for one scalar (or string) JSON value."""
    data_type = canonical_type(data_type)
    if data_type in INT_RANGES:
        return _int_literal(value, data_type)
    if data_type in ("float32", "float64"):
        return _float_literal(value, data_type)
    if data_type == "bool":
        if not isinstance(value, bool):
            raise InvalidInput(f"kiểu bool cần true hoặc false, nhận {_show(value)}")
        return "true" if value else "false"
    if data_type == "char":
        if not isinstance(value, str) or len(value) != 1 or ord(value) > 255:
            raise InvalidInput(f"kiểu char cần đúng một ký tự một byte, nhận {_show(value)}")
        return f"((char){ord(value)})"
    if data_type == "string":
        if not isinstance(value, str):
            raise InvalidInput(f"kiểu string cần một chuỗi, nhận {_show(value)}")
        try:
            raw = value.encode("utf-8")
        except UnicodeEncodeError:
            raise InvalidInput("chuỗi không phải Unicode hợp lệ") from None
        if language == "c":
            if b"\0" in raw:
                raise InvalidInput("chuỗi C không được chứa ký tự NUL")
            return _quoted(raw)
        return f"std::string({_quoted(raw)}, {len(raw)})"
    raise InvalidInput(f"kiểu {data_type} không được hỗ trợ")


def declare(index: int, value: Any, data_type: str, language: str) -> tuple[list[str], list[str]]:
    """(declarations, call arguments) that pass `value` as parameter number `index`."""
    data_type = canonical_type(data_type)
    variable, data = f"utest_a{index}", f"utest_d{index}"
    element = element_type(data_type)
    if element is None:
        expression = literal(value, data_type, language)
        return [f"{type_name(data_type, language)} {variable} = {expression};"], [variable]

    if not isinstance(value, (list, tuple)):
        raise InvalidInput(f"kiểu {data_type} cần một mảng, nhận {_show(value)}")
    if len(value) > MAX_ARRAY_LEN:
        raise InvalidInput(f"mảng quá dài ({len(value)} phần tử, tối đa {MAX_ARRAY_LEN})")
    items = []
    for position, item in enumerate(value):
        try:
            items.append(literal(item, element, language))
        except InvalidInput as exc:
            raise InvalidInput(f"phần tử {position}: {exc}") from None
    listed = ",\n        ".join(", ".join(items[i:i + 16]) for i in range(0, len(items), 16))

    if element == "string":
        return [f"{type_name(data_type, language)} {variable}{{{listed}}};"], [variable]
    # numbers live in static storage: a large array must not overflow the stack
    element_name = type_name(element, language)
    storage = [f"static {element_name} {data}[{max(len(items), 1)}] = {{{listed or '0'}}};"]
    if language == "c":
        return storage, [data, f"{len(items)}u"]
    vector = type_name(data_type, language)
    if not items:
        return [f"{vector} {variable};"], [variable]
    return [*storage, f"{vector} {variable}({data}, {data} + {len(items)});"], [variable]


def _show(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _int_literal(value: Any, data_type: str) -> str:
    # 5.0 is accepted as 5, but a float beyond 2^53 may already have lost digits
    if isinstance(value, float) and value.is_integer() and abs(value) < 2 ** 53:
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidInput(f"kiểu {data_type} cần số nguyên, nhận {_show(value)}")
    low, high = INT_RANGES[data_type]
    if not low <= value <= high:
        raise InvalidInput(f"{_show(value)} nằm ngoài phạm vi của {data_type}")
    suffix = ("u" if low == 0 else "") + ("ll" if data_type.endswith("64") else "")
    if low and value == low:              # the positive part alone would not fit
        return f"({low + 1}{suffix} - 1)"
    return f"({value}{suffix})"


def _float_literal(value: Any, data_type: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidInput(f"kiểu {data_type} cần một số, nhận {_show(value)}")
    try:
        number = float(value)
    except OverflowError:
        raise InvalidInput(f"{_show(value)} nằm ngoài phạm vi của {data_type}") from None
    single = data_type == "float32"
    f = "f" if single else ""
    if math.isnan(number):
        return f'__builtin_nan{f}("")'
    if math.isinf(number):
        return f"(__builtin_inf{f}())" if number > 0 else f"(-__builtin_inf{f}())"
    if single:
        if abs(number) >= FLOAT32_OVERFLOW:
            raise InvalidInput(f"{_show(value)} nằm ngoài phạm vi của float32")
        number = to_float32(number)
    return f"({number!r}{f})"


def _quoted(raw: bytes) -> str:
    out = []
    for b in raw:
        ch = chr(b)
        if ch in '"\\?':                  # \? prevents trigraphs such as ??=
            out.append("\\" + ch)
        elif 32 <= b < 127:
            out.append(ch)
        else:
            out.append(f"\\{b:03o}")      # always 3 digits, so a following digit is safe
    return '"' + "".join(out) + '"'


# --------------------------------------------------------------------------------- driver

# The result writer is its own translation unit: it needs <stdio.h> and friends but never sees
# the contract, so a C function called e.g. `remove` or `div` does not clash with the library.
# Its functions get a random prefix per run, so the code under test cannot call them to write
# a result of its own.
_IO_PROTOTYPES = {
    "call_started": "void {}(void);",
    "put_raw": "void {}(const char* text);",
    "put_bytes": "void {}(const char* s, __SIZE_TYPE__ n);",
    "put_cstring": "void {}(const char* s);",
    "put_signed": "void {}(long long v);",
    "put_unsigned": "void {}(unsigned long long v);",
    "put_bool": "void {}(bool v);",
    "put_float": "void {}(float v);",
    "put_double": "void {}(double v);",
    "put_char": "void {}(char v);",
    "begin_ok": "void {}(void);",
    "end": "void {}(void);",
    "error": "void {}(const char* message);",
    "index": "int {}(int argc, char** argv);",
    "finish": "void {}(void);",
}

_IO_BODY = r"""
void utest_not_implemented(void) __attribute__((noreturn));

/* Coverage build only. gcov counts a block correctly only if it was left normally, so the data
   is written on a normal end and on abort(), never after a hardware fault or a timeout
   (docs/COVERAGE_DESIGN.md 2.3). exit() writes it by itself. */
#ifdef UTEST_COVERAGE
#ifdef __cplusplus
extern "C"
#endif
void UTEST_GCOV_FLUSH(void);
static void utest_on_abort(int sig) { signal(sig, SIG_DFL); UTEST_GCOV_FLUSH(); }
__attribute__((constructor(102))) static void utest_cov_init(void) {
    signal(SIGABRT, utest_on_abort);
}
#endif

static FILE* utest_out;          /* private copy of stdout: dev code may close or redirect it */
static char utest_marker[96];    /* "@@UTEST_<nonce>@@" */

/* Runs before main and before the global constructors of the code under test: take the nonce
   out of the environment so that code cannot read it. Constructors that would run earlier are
   refused (cpp_guard). The marker is copied by hand and written with fputs only, so it does not
   pass through helper functions that code under test could define itself. */
__attribute__((constructor(101))) static void utest_init(void) {
    const char* nonce = getenv("UTEST_NONCE");
    const char* start = "@@UTEST_";
    char* out = utest_marker;
    int i;
    while (*start) *out++ = *start++;
    for (i = 0; nonce && i < 64 && nonce[i]; ++i) *out++ = nonce[i];
    *out++ = '@';
    *out++ = '@';
    *out = '\0';
#ifdef _WIN32
    _putenv("UTEST_NONCE=");
    utest_out = _fdopen(_dup(1), "wb");
#else
    unsetenv("UTEST_NONCE");
    utest_out = fdopen(dup(1), "wb");
#endif
}

/* the leading newline separates our line from anything the code under test printed */
static void utest_line(const char* text) {
    fputc('\n', utest_out);
    fputs(utest_marker, utest_out);
    fputs(text, utest_out);
}

void utest_call_started(void) {
    utest_line("CALL\n");
    fflush(utest_out);           /* it must survive a crash inside the function */
}

void utest_put_raw(const char* text) { fputs(text, utest_out); }

void utest_put_bytes(const char* s, __SIZE_TYPE__ n) {
    __SIZE_TYPE__ i;
    fputc('"', utest_out);
    for (i = 0; i < n; ++i) {
        unsigned char c = (unsigned char)s[i];
        if (c == '"' || c == '\\') { fputc('\\', utest_out); fputc(c, utest_out); }
        else if (c < 32) fprintf(utest_out, "\\u%04x", (unsigned)c);
        else fputc(c, utest_out);
    }
    fputc('"', utest_out);
}

void utest_put_cstring(const char* s) {
    if (s) utest_put_bytes(s, strlen(s));
    else utest_put_raw("null");
}

void utest_put_signed(long long v) { fprintf(utest_out, "%lld", v); }
void utest_put_unsigned(unsigned long long v) { fprintf(utest_out, "%llu", v); }
void utest_put_bool(bool v) { utest_put_raw(v ? "true" : "false"); }

static void utest_put_number(double v, const char* format) {
    if (v != v) utest_put_raw("NaN");
    else if (v > DBL_MAX) utest_put_raw("Infinity");
    else if (v < -DBL_MAX) utest_put_raw("-Infinity");
    else fprintf(utest_out, format, v);
}
void utest_put_float(float v) { utest_put_number(v, "%.9g"); }
void utest_put_double(double v) { utest_put_number(v, "%.17g"); }

/* a char is one byte; bytes above 127 are reported as the code point with the same number */
void utest_put_char(char v) {
    unsigned char c = (unsigned char)v;
    if (c < 32 || c > 126 || c == '"' || c == '\\') fprintf(utest_out, "\"\\u%04x\"", (unsigned)c);
    else fprintf(utest_out, "\"%c\"", c);
}

void utest_begin_ok(void) {
    setlocale(LC_NUMERIC, "C");
    utest_line(" {\"ok\":true,\"value\":");
}

void utest_end(void) { utest_put_raw("}\n"); }

void utest_error(const char* message) {
    utest_line(" {\"ok\":false,\"error\":");
    utest_put_cstring(message);
    utest_end();
}

int utest_index(int argc, char** argv) { return argc > 1 ? atoi(argv[1]) : -1; }

/* the result is out: skip atexit handlers and destructors of the code under test */
void utest_finish(void) {
    fflush(utest_out);
#ifdef UTEST_COVERAGE
    UTEST_GCOV_FLUSH();          /* _Exit would lose the coverage data */
#endif
    _Exit(0);
}

/* called by the unfilled skeleton */
void utest_not_implemented(void) {
    utest_line(" {\"ok\":false,\"not_implemented\":true}\n");
    utest_finish();
    _Exit(0);
}
"""

_DRIVER_CPP = r"""
static void utest_put_string(const std::string& s) { utest_put_bytes(s.data(), s.size()); }

template <class T, class Put>
static void utest_put_vector(const std::vector<T>& v, Put put) {
    utest_put_raw("[");
    for (std::size_t i = 0; i < v.size(); ++i) {
        if (i) utest_put_raw(",");
        put(v[i]);
    }
    utest_put_raw("]");
}
"""


def _renames(prefix: str, names: Iterable[str]) -> list[str]:
    return [f"#define utest_{name} {prefix}_{name}" for name in names]


def generate_io(language: str, prefix: str) -> tuple[str, str]:
    """(utest_io.h, utest_io.c/.cpp): writes the lines the runner reads."""
    stdbool = ["#include <stdbool.h>"] if language == "c" else []
    header = "\n".join([
        "#pragma once",
        *stdbool,
        *_renames(prefix, _IO_PROTOTYPES),
        *[proto.format(f"utest_{name}") for name, proto in _IO_PROTOTYPES.items()],
    ]) + "\n"
    if language == "c":
        names = ["float.h", "locale.h", "stdio.h", "stdlib.h", "string.h"]
    else:
        names = ["cfloat", "clocale", "cstdio", "cstdlib", "cstring"]
    source = "\n".join([
        "#define __USE_MINGW_ANSI_STDIO 1",      # correct %lld, %llu and %.17g on MinGW
        "#ifndef _WIN32", "#define _POSIX_C_SOURCE 200809L", "#endif",
        *[f"#include <{name}>" for name in names],
        "#ifdef _WIN32", "#include <io.h>", "#else", "#include <unistd.h>", "#endif",
        "#ifdef UTEST_COVERAGE", "#include <signal.h>",
        "#if __GNUC__ >= 11", "#define UTEST_GCOV_FLUSH __gcov_dump",
        "#else", "#define UTEST_GCOV_FLUSH __gcov_flush", "#endif",
        "#endif",
        f'#include "{IO_HEADER_NAME}"',
        _IO_BODY,
    ])
    return header, source


Case = tuple[FunctionSpec, list[str], list[str]]     # function, declarations, call arguments


def generate_driver(language: str, cases: dict[int, Case]) -> str:
    """The executable takes a test index as its only argument, announces the call and prints
    one result line."""
    includes = (["stdbool.h", "stdint.h"] if language == "c"
                else ["cstdint", "exception", "string", "vector"])
    parts = [
        *[f"#include <{name}>" for name in includes],
        f'#include "{HEADER_NAME}"',
        f'#include "{IO_HEADER_NAME}"',
        "#undef main",                            # the build uses -Dmain=utest_user_main
        "" if language == "c" else _DRIVER_CPP,
    ]
    for index, case in cases.items():
        parts.append(_case_function(language, index, case))
    parts.append("int main(int argc, char** argv) {")
    parts.append("    switch (utest_index(argc, argv)) {")
    parts.extend(f"    case {i}: utest_case_{i}(); break;" for i in cases)
    parts.append("    default: break;")
    parts.append("    }")
    parts.append("    utest_finish();")
    parts.append("    return 0;")
    parts.append("}")
    return "\n".join(parts) + "\n"


def _put_function(data_type: str, language: str) -> str:
    if data_type in INT_RANGES:
        return "utest_put_unsigned" if data_type.startswith("u") else "utest_put_signed"
    if data_type == "string":
        return "utest_put_cstring" if language == "c" else "utest_put_string"
    return {"float32": "utest_put_float", "float64": "utest_put_double",
            "bool": "utest_put_bool", "char": "utest_put_char"}[data_type]


def _case_function(language: str, index: int, case: Case) -> str:
    f, declarations, args = case
    name = callee(f) if language == "c" else f"::{callee(f)}"   # :: avoids lookup into std
    call = f"{name}({', '.join(args)})"

    ret = canonical_type(f.returns.type)
    outputs = f.outputs()
    if outputs:
        body = [f"{type_name(ret, language)} utest_r = {call};" if ret != "void" else f"{call};",
                "utest_begin_ok();", 'utest_put_raw("{");']
        sources = {"return": "utest_r", **{p.name: f"utest_o{i}" for i, p in enumerate(f.params)
                                           if p.direction == "out"}}
        for position, (key, type_) in enumerate(outputs.items()):
            comma = "," if position else ""
            body.append(f'utest_put_raw("{comma}\\"{key}\\":");')
            element = element_type(canonical_type(type_))
            if element:
                body.append(f"utest_put_vector({sources[key]}, {_put_function(element, language)});")
            else:
                body.append(f"{_put_function(canonical_type(type_), language)}({sources[key]});")
        body += ['utest_put_raw("}");', "utest_end();"]
    elif ret == "void":
        body = [f"{call};", "utest_begin_ok();", 'utest_put_raw("null");', "utest_end();"]
    else:
        element = element_type(ret)
        if element:
            write = f"utest_put_vector(utest_r, {_put_function(element, language)});"
        else:
            write = f"{_put_function(ret, language)}(utest_r);"
        body = [f"{type_name(ret, language)} utest_r = {call};",
                "utest_begin_ok();", write, "utest_end();"]

    if language == "cpp":
        body = ["try {", *["    " + line for line in body],
                "} catch (const std::exception& e) {",
                "    utest_error(e.what());",
                "} catch (const std::string& e) {",
                "    utest_error(e.c_str());",
                "} catch (const char* e) {",
                '    utest_error(e ? e : "unknown exception");',
                "} catch (...) {",
                '    utest_error("unknown exception");',
                "}"]
    lines = [*declarations, "utest_call_started();", *body]
    inner = "\n".join("    " + line for line in lines)
    return f"static void utest_case_{index}(void) {{\n{inner}\n}}\n"


# ------------------------------------------------------------------------------- skeleton

_SKELETON_MARKER = """\
/* Marks a function that is not written yet: UTest reports "Not implemented" for it.
   Delete the UTEST_NOT_IMPLEMENTED() line when you write the body. */
#ifndef UTEST_NOT_IMPLEMENTED
#define UTEST_NOT_IMPLEMENTED() abort()
#endif"""


def _comment(lines: list[str]) -> str:
    out = ["/*"]
    for text in lines:
        for line in (text.splitlines() or [""]):
            line = line.replace("*/", "* /").replace("??/", "?? /")
            out.append(f" * {line}".rstrip())
    out.append(" */")
    return "\n".join(out)


def _range_text(low, high) -> str:
    if low is None and high is None:
        return ""

    def show(value, missing: str) -> str:
        if value is None:
            return missing
        return str(value) if isinstance(value, int) else f"{value:.15g}"

    return f" [{show(low, '-inf')}, {show(high, 'inf')}]"


def _default_return(data_type: str, language: str) -> str:
    data_type = canonical_type(data_type)
    if data_type == "string":
        return '""' if language == "c" else "std::string()"
    if element_type(data_type):
        return "{}"
    return {"float32": "0.0f", "float64": "0.0", "bool": "false",
            "char": "'\\0'"}.get(data_type, "0")


def generate_skeleton(contract: Contract, language: str) -> str:
    parts = [_comment([
        f"Module: {contract.module} (contract version {contract.version})",
        "Fill in the function bodies. Do not change function names or signatures.",
        ("To report an error, end the program with a non-zero code, e.g. exit(1)."
         if language == "c" else
         "To report an error, throw an exception, e.g. std::invalid_argument."),
    ])]
    if language == "c":
        includes = ["stdbool.h", "stdint.h", "stdlib.h"]
    else:
        includes = ["cstdint", "cstdlib", "stdexcept", "string", "vector"]
    parts.append("\n".join(f"#include <{name}>" for name in includes))
    parts.append(_SKELETON_MARKER)

    for f in contract.functions:
        doc = [f.description or f.name]
        if f.params:
            doc.append("")
            doc.append("Params:")
            for p, name in zip(f.params, _param_names(f, language)):
                length = (f" ({name}_len = number of elements)"
                          if _is_c_array(p.type, language) else "")
                desc = f" - {p.description}" if p.description else ""
                doc.append(f"  {name}: {p.type}{_range_text(p.min, p.max)}{length}{desc}")
        desc = f" - {f.returns.description}" if f.returns.description else ""
        doc.append(f"Returns: {f.returns.type}{desc}")

        problems = function_problems(f, language)
        if problems:      # keep the file compilable; run() reports the same problems
            parts.append(_comment([*doc, "", "NOT GENERATED:", *problems]))
            continue
        body = ["    UTEST_NOT_IMPLEMENTED(); /* TODO */"]
        if f.returns.type != "void":
            body.append(f"    return {_default_return(f.returns.type, language)};")
        parts.append("\n".join([_comment(doc), signature(f, language), "{", *body, "}"]))
    return "\n\n".join(parts) + "\n"
