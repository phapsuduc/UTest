"""Tests for the C / C++ runner. They compile real code with gcc / g++.

Run from backend/:  .venv\\Scripts\\python.exe -m pytest tests/test_cpp_runner.py
"""
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core import schema as s  # noqa: E402  (importing TestCase by name confuses pytest)
from runner import get_runner  # noqa: E402
from runner.cpp_runner import CppRunner, _find_compiler  # noqa: E402
from runner.limits import BUILD_LIMITS, MB, TEST_LIMITS  # noqa: E402
from test_limits import process_alive, windows_only  # noqa: E402

SAMPLES = BACKEND.parent / "samples"
BOTH = ["c", "cpp"]
EXT = {"c": ".c", "cpp": ".cpp"}


# --------------------------------------------------------------------------------- helpers

def sample_contract() -> s.Contract:
    return s.Contract.model_validate_json(
        (SAMPLES / "tinh_toan.contract.json").read_text(encoding="utf-8"))


def sample_cases() -> list:
    raw = json.loads((SAMPLES / "tinh_toan.testcases.json").read_text(encoding="utf-8"))
    return [s.TestCase.model_validate(item) for item in raw]


def sample_source(language: str) -> str:
    return (SAMPLES / ("tinh_toan" + EXT[language])).read_text(encoding="utf-8")


def func(name: str, returns: str, *params: str) -> s.FunctionSpec:
    return s.FunctionSpec(
        name=name, returns=s.Returns(type=returns),
        params=[s.Param(name=f"p{i}", type=t) for i, t in enumerate(params)])


def contract(*functions: s.FunctionSpec, module: str = "mod") -> s.Contract:
    return s.Contract(module=module, functions=list(functions), status="locked")


def case(function: str, inputs: list, value=None, *, error=False, mode="exact",
         code="TC") -> s.TestCase:
    expected = s.Expected(kind="error") if error else s.Expected(value=value)
    return s.TestCase(code=code, title=code, function=function, inputs=inputs,
                      expected=expected, compare=s.Compare(mode=mode))


def run(language: str, source: str, ct: s.Contract, cases: list, limit: float = 2.0):
    return CppRunner(language).run(source, ct, cases, limit)


def statuses(report) -> list[str]:
    return [r.status.value for r in report.results]


def assert_all_pass(report):
    assert report.contract_ok, report.contract_errors
    assert report.compile_ok, report.compile_output
    bad = [(r.code, r.message, r.actual) for r in report.results if r.status != s.Status.PASS]
    assert not bad, bad


def assert_mismatch(report, *fragments: str):
    assert not report.contract_ok, report.compile_output
    assert report.compile_ok
    text = "\n".join(report.contract_errors)
    for fragment in fragments:
        assert fragment in text, text
    assert report.results
    assert all(r.status == s.Status.BLOCKED and r.message == "Contract mismatch"
               for r in report.results)


def assert_compile_error(report):
    assert report.contract_ok, report.contract_errors
    assert not report.compile_ok
    assert report.compile_output
    assert report.results
    assert all(r.status == s.Status.BLOCKED and r.message == "Compile error"
               for r in report.results)


def compiles(language: str, code: str) -> None:
    compiler = _find_compiler("gcc" if language == "c" else "g++")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / ("s" + EXT[language])).write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [compiler, "-std=c11" if language == "c" else "-std=c++17", "-Wall", "-Werror",
             "-Wno-unused-parameter", "-c", "s" + EXT[language]],
            cwd=tmp, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr + "\n" + code


# --------------------------------------------------------------------------------- samples

@pytest.mark.parametrize("language", BOTH)
def test_samples_all_pass(language):
    report = get_runner(language).run(sample_source(language), sample_contract(), sample_cases())
    assert report.language == language
    assert_all_pass(report)
    assert [r.code for r in report.results] == [c.code for c in sample_cases()]
    assert report.results[0].actual == 15
    assert report.results[0].time_ms > 0


@pytest.mark.parametrize("language", BOTH)
def test_wrong_answer_fails(language):
    source = sample_source(language).replace("a + b; }", "a - b; }")
    report = run(language, source, sample_contract(), sample_cases())
    assert statuses(report) == ["FAIL", "FAIL", "PASS", "PASS"]
    assert report.results[0].message == "Wrong answer"
    assert report.results[0].actual == -5


@pytest.mark.parametrize("language", BOTH)
def test_expected_error_but_returned_normally(language):
    source = ("int tinh_tong(int a, int b) { return a + b; }\n"
              "double chia(double a, double b) { return 0; }\n")
    report = run(language, source, sample_contract(), sample_cases()[3:])
    assert statuses(report) == ["FAIL"]
    assert report.results[0].message == "Expected error but returned normally"


# ------------------------------------------------------------------------- contract checks

@pytest.mark.parametrize("language", BOTH)
def test_missing_function(language):
    source = "int tinh_tong(int a, int b) { return a + b; }\n"
    report = run(language, source, sample_contract(), sample_cases())
    assert_mismatch(report, "thiếu hàm chia", "double chia(double a, double b)")
    assert len(report.contract_errors) == 1


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("bad", [
    "long tinh_tong(int a, int b) { return a + b; }",          # return type
    "int tinh_tong(double a, int b) { return (int)a + b; }",   # parameter type
    "int tinh_tong(int a) { return a; }",                      # parameter count
    "int tinh_tong;",                                          # not a function
])
def test_wrong_signature(language, bad):
    source = bad + "\ndouble chia(double a, double b) { return a / b; }\n"
    report = run(language, source, sample_contract(), sample_cases())
    assert_mismatch(report, "tinh_tong", "int32_t tinh_tong(int32_t a, int32_t b)")
    assert len(report.contract_errors) == 1, report.contract_errors


def test_cpp_wrong_parameter_type_reports_what_was_found():
    source = ("#include <string>\n"
              "std::string greet(const std::string& name) { return name; }\n")
    report = run("cpp", source, contract(func("greet", "string", "string")),
                 [case("greet", ["a"], "a")])
    assert_mismatch(report, "sai chữ ký hàm greet", "tìm thấy: greet(std::string const&)")


@pytest.mark.parametrize("language", BOTH)
def test_conflict_and_missing_function_are_both_reported(language):
    report = run(language, "long tinh_tong(int a, int b) { return 0; }\n",
                 sample_contract(), sample_cases())
    assert_mismatch(report, "sai chữ ký hàm tinh_tong", "thiếu hàm chia")


@pytest.mark.parametrize("language", BOTH)
def test_static_function_is_a_mismatch(language):
    source = ("static int tinh_tong(int a, int b) { return a + b; }\n"
              "double chia(double a, double b) { return a / b; }\n")
    report = run(language, source, sample_contract(), sample_cases())
    assert_mismatch(report, "tinh_tong", "static")


@pytest.mark.parametrize("language", BOTH)
def test_inline_functions_are_accepted(language):
    source = sample_source(language).replace("int tinh_tong", "inline int tinh_tong")
    assert_all_pass(run(language, source, sample_contract(), sample_cases()))


def test_c_rejects_string_arrays():
    report = run("c", "", contract(func("f", "int", "string[]")), [case("f", [[]], 0)])
    assert_mismatch(report, "C không hỗ trợ kiểu string[]")


@pytest.mark.parametrize("array", ["int[]", "double[]", "uint8[]", "float32[]", "string[]"])
def test_c_rejects_array_returns(array):
    report = run("c", "", contract(func("g", array)), [case("g", [], [])])
    assert_mismatch(report, f"C không hỗ trợ kiểu {array}", "giá trị trả về")


def test_c_rejects_a_name_that_clashes_with_an_array_length():
    ct = contract(func("f", "int32", "uint8[]", "uint32"))
    ct.functions[0].params[0].name = "data"
    ct.functions[0].params[1].name = "data_len"
    report = run("c", "", ct, [case("f", [[], 0], 0)])
    assert_mismatch(report, "'data_len' trùng với tham số độ dài")


@pytest.mark.parametrize("language", BOTH)
def test_invalid_function_name_is_a_contract_error(language):
    report = run(language, "", contract(func("int", "void")), [case("int", [])])
    assert_mismatch(report, "tên hàm 'int' không hợp lệ")


# -------------------------------------------------------------------------- compile errors

@pytest.mark.parametrize("language", BOTH)
def test_syntax_error(language):
    source = sample_source(language).replace("return a + b;", "return a + b")
    report = run(language, source, sample_contract(), sample_cases())
    assert_compile_error(report)
    assert f"tinh_toan{EXT[language]}:" in report.compile_output


@pytest.mark.parametrize("language", BOTH)
def test_undefined_helper_is_a_compile_error_not_a_mismatch(language):
    source = ("int helper(int);\n"
              "int tinh_tong(int a, int b) { return helper(a) + b; }\n"
              "double chia(double a, double b) { return a / b; }\n")
    report = run(language, source, sample_contract(), sample_cases())
    assert_compile_error(report)
    assert "helper" in report.compile_output


@pytest.mark.parametrize("language", BOTH)
def test_empty_file_is_a_mismatch(language):
    report = run(language, "", sample_contract(), sample_cases())
    assert_mismatch(report, "thiếu hàm tinh_tong", "thiếu hàm chia")


def test_compile_error_with_no_test_cases():
    report = run("cpp", "this is not C++", sample_contract(), [])
    assert not report.compile_ok and report.results == []


# ------------------------------------------------------------------------------- execution

@pytest.mark.parametrize("language", BOTH)
def test_infinite_loop_times_out(language):
    source = ("int spin(int n) { volatile int x = 1; while (x) {} return n; }\n"
              "int ok(int n) { return n; }\n")
    ct = contract(func("spin", "int", "int"), func("ok", "int", "int"))
    cases = [case("spin", [1], 1), case("spin", [1], error=True), case("ok", [7], 7)]
    start = time.perf_counter()
    report = run(language, source, ct, cases, limit=1.0)
    assert statuses(report) == ["FAIL", "FAIL", "PASS"]
    assert [r.message for r in report.results[:2]] == ["Timeout", "Timeout"]
    assert time.perf_counter() - start < 30


@pytest.mark.parametrize("language", BOTH)
def test_endless_output_exceeds_output_limit(language):
    source = ('#include <stdio.h>\n'
              'int noisy(void) { for (;;) puts("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"); return 0; }\n')
    report = run(language, source, contract(func("noisy", "int")), [case("noisy", [], 0)], 1.0)
    assert report.results[0].message == "Output limit exceeded", report


@pytest.mark.parametrize("language", BOTH)
def test_child_process_does_not_outlive_a_timeout(language):
    source = ('#include <stdlib.h>\n'
              'int wait_child(void) { return system("ping -n 30 127.0.0.1"); }\n')
    start = time.perf_counter()
    report = run(language, source, contract(func("wait_child", "int")),
                 [case("wait_child", [], 0)], 1.0)
    assert report.results[0].message == "Timeout", report
    assert time.perf_counter() - start < 20


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("body, text", [
    ("volatile int *p = 0; return *p + n;", "access violation"),
    ("abort(); return n;", "abort"),
    ("exit(7); return n;", "code 7"),
    ("volatile int z = 0; return n / z;", "division by zero"),
])
def test_crash_is_runtime_error_and_satisfies_expected_error(language, body, text):
    source = f"#include <stdlib.h>\nint boom(int n) {{ {body} }}\n"
    report = run(language, source, contract(func("boom", "int", "int")),
                 [case("boom", [1], 1), case("boom", [1], error=True)])
    assert statuses(report) == ["FAIL", "PASS"], report
    assert report.results[0].message.startswith("Runtime error: ")
    assert text in report.results[0].message


@pytest.mark.parametrize("language", BOTH)
def test_exit_zero_inside_function_is_not_a_pass(language):
    source = "#include <stdlib.h>\nint quit(void) { exit(0); return 0; }\n"
    report = run(language, source, contract(func("quit", "int")),
                 [case("quit", [], 0), case("quit", [], error=True)])
    assert statuses(report) == ["FAIL", "FAIL"]
    assert all(r.message.startswith("Runtime error: ") for r in report.results)


@pytest.mark.parametrize("thrown, text", [
    ('std::runtime_error("bad \\"thing\\"")', 'bad "thing"'),
    ('std::string("as string")', "as string"),
    ('"as literal"', "as literal"),
    ("42", "unknown exception"),
])
def test_cpp_exceptions(thrown, text):
    source = ("#include <stdexcept>\n#include <string>\n"
              f"int boom() {{ throw {thrown}; }}\n")
    report = run("cpp", source, contract(func("boom", "int")),
                 [case("boom", [], 1), case("boom", [], error=True)])
    assert statuses(report) == ["FAIL", "PASS"], report
    assert report.results[0].message == f"Runtime error: {text}"


# ----------------------------------------------------------------------- dev main / output

@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("main", [
    'int main(void) { printf("dev main ran\\n"); return 1; }',
    'int main(int argc, char** argv) { printf("%s", argv[0]); }',
])
def test_dev_file_with_own_main(language, main):
    source = "#include <stdio.h>\n" + sample_source(language) + main + "\n"
    assert_all_pass(run(language, source, sample_contract(), sample_cases()))


@pytest.mark.parametrize("language", BOTH)
def test_dev_prints_and_fake_marker(language):
    source = ('#include <stdio.h>\n'
              'int five(void) {\n'
              '    printf("@@UTEST_RESULT@@ {\\"ok\\":true,\\"value\\":999}\\n");\n'
              '    printf("no newline");\n'
              '    return 5;\n'
              '}\n')
    assert_all_pass(run(language, source, contract(func("five", "int")), [case("five", [], 5)]))


def test_cpp_iostream_without_sync():
    source = ('#include <iostream>\n'
              'int five() { std::ios::sync_with_stdio(false); std::cout << "hi"; return 5; }\n')
    assert_all_pass(run("cpp", source, contract(func("five", "int")), [case("five", [], 5)]))


def test_dev_locale_does_not_break_numbers():
    source = ('#include <locale.h>\n'
              'double half(double x) { setlocale(LC_ALL, "German"); return x / 2; }\n')
    assert_all_pass(run("c", source, contract(func("half", "double", "double")),
                        [case("half", [3], 1.5)]))


# ----------------------------------------------------------------------------------- types

SCALAR_TYPES = [
    ("int", "int", [0, -1, 2147483647, -2147483648, 5.0]),
    ("long", "long long", [0, 9223372036854775807, -9223372036854775808, 5000000000]),
    ("double", "double", [0.0, -2.5, 0.1, 1 / 3, 1e308, 5e-324, 1.2345678901234567e19, 7]),
    ("bool", "bool", [True, False]),
    ("char", "char", ["a", "Z", " ", '"', "'", "\\", "?", "\n", "\0", "é"]),
]

STRINGS = [
    "", "abc", 'say "hi"', "back\\slash", "C:\\new\\temp", "line1\nline2\r\n\ttab",
    "Tiếng Việt có dấu", "😀 漢字", "??= ??/ trigraph", "\x01\x7f1", "%s %d %n",
    '"); exit(1); ("', "*/ /*", "x" * 5000,
]


@pytest.mark.parametrize("language", BOTH)
def test_scalar_types_round_trip(language):
    functions, cases, source = [], [], ["#include <stdbool.h>"]
    for name, ctype, values in SCALAR_TYPES:
        functions.append(func(f"id_{name}", name, name))
        source.append(f"{ctype} id_{name}({ctype} v) {{ return v; }}")
        cases += [case(f"id_{name}", [v], v, code=f"{name}:{v!r}") for v in values]
    assert_all_pass(run(language, "\n".join(source), contract(*functions), cases))


@pytest.mark.parametrize("language", BOTH)
def test_strings_round_trip(language):
    if language == "c":
        source = ("#include <string.h>\n"
                  "const char* echo(const char* s) { return s; }\n"
                  "int length(const char* s) { return (int)strlen(s); }\n")
    else:
        source = ("#include <string>\n"
                  "std::string echo(std::string s) { return s; }\n"
                  "int length(std::string s) { return (int)s.size(); }\n")
    ct = contract(func("echo", "string", "string"), func("length", "int", "string"))
    cases = []
    for i, text in enumerate(STRINGS):
        cases.append(case("echo", [text], text, code=f"echo{i}"))
        cases.append(case("length", [text], len(text.encode("utf-8")), code=f"len{i}"))
    assert_all_pass(run(language, source, ct, cases))


def test_cpp_string_with_nul():
    source = "#include <string>\nstd::string echo(std::string s) { return s; }\n"
    assert_all_pass(run("cpp", source, contract(func("echo", "string", "string")),
                        [case("echo", ["a\0b"], "a\0b")]))


def test_c_null_string_return():
    source = "const char* nothing(void) { return 0; }\n"
    assert_all_pass(run("c", source, contract(func("nothing", "string")),
                        [case("nothing", [], None)]))


@pytest.mark.parametrize("language", BOTH)
def test_void_return_and_no_params(language):
    source = "int counter;\nvoid touch(void) { counter++; }\n"
    assert_all_pass(run(language, source, contract(func("touch", "void")),
                        [case("touch", [], None)]))


@pytest.mark.parametrize("language", BOTH)
def test_float_compare_and_non_finite(language):
    source = "double divide(double a, double b) { return a / b; }\n"
    ct = contract(func("divide", "double", "double", "double"))
    cases = [
        case("divide", [1, 3], 0.333333, mode="float"),
        case("divide", [1, 0], "Infinity", mode="float"),
        case("divide", [-1, 0], "-Infinity", mode="float"),
        case("divide", [0, 0], "NaN", mode="float"),
    ]
    report = run(language, source, ct, cases)
    assert_all_pass(report)
    assert [r.actual for r in report.results[1:]] == ["Infinity", "-Infinity", "NaN"]
    json.dumps(report.model_dump(mode="json"), allow_nan=False)   # what the API will do


@pytest.mark.parametrize("language", BOTH)
def test_non_finite_in_exact_mode_and_aliases(language):
    source = "double divide(double a, double b) { return a / b; }\n"
    ct = contract(func("divide", "double", "double", "double"))
    cases = [case("divide", [a, 0], expected, mode=mode)
             for a, spellings in [(1, ["Infinity", "inf"]), (-1, ["-Infinity", "-inf"]),
                                  (0, ["NaN", "nan"])]
             for expected in spellings for mode in ("exact", "float")]
    assert_all_pass(run(language, source, ct, cases))


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("mode", ["exact", "float"])
def test_no_pass_across_types(language, mode):
    source = ("#include <stdbool.h>\n"
              "int one(void) { return 1; }\n"
              "bool yes(void) { return true; }\n")
    ct = contract(func("one", "int"), func("yes", "bool"))
    cases = [case("one", [], True, mode=mode), case("one", [], "1", mode=mode),
             case("yes", [], 1, mode=mode), case("one", [], 10**400, mode=mode)]
    assert statuses(run(language, source, ct, cases)) == ["FAIL"] * 4


def test_cpp_vectors():
    source = r"""
#include <algorithm>
#include <numeric>
#include <string>
#include <vector>
using namespace std;

int sum(vector<int> v) { return accumulate(v.begin(), v.end(), 0); }
vector<int> reverse_ints(vector<int> v) { reverse(v.begin(), v.end()); return v; }
vector<double> scale(vector<double> v, double k) { for (auto& x : v) x *= k; return v; }
vector<string> sorted(vector<string> v) { sort(v.begin(), v.end()); return v; }
string join(vector<string> v, string sep) {
    string out;
    for (size_t i = 0; i < v.size(); ++i) out += (i ? sep : "") + v[i];
    return out;
}
"""
    ct = contract(
        func("sum", "int", "int[]"), func("reverse_ints", "int[]", "int[]"),
        func("scale", "double[]", "double[]", "double"),
        func("sorted", "string[]", "string[]"),
        func("join", "string", "string[]", "string"))
    big = list(range(3000))
    cases = [
        case("sum", [[]], 0), case("sum", [[1, 2, -3, 10]], 10), case("sum", [big], sum(big)),
        case("reverse_ints", [[]], []),
        case("reverse_ints", [[1, -2147483648, 3]], [3, -2147483648, 1]),
        case("reverse_ints", [big], big[::-1]),
        case("scale", [[1.5, -2, 0.1], 3], [4.5, -6, 0.3], mode="float"),
        case("scale", [[], 3], []),
        case("sorted", [['b"', "a\\", "Đà Nẵng", ""]], ["", "a\\", 'b"', "Đà Nẵng"]),
        case("sorted", [[]], []),
        case("join", [["a", "b"], ", "], "a, b"), case("join", [[""], ","], ""),
    ]
    assert_all_pass(run("cpp", source, ct, cases))


@pytest.mark.parametrize("name", ["find", "swap", "move", "to_string", "count"])
def test_cpp_names_shared_with_std(name):
    source = f"#include <string>\nstd::string {name}(std::string s) {{ return s; }}\n"
    assert_all_pass(run("cpp", source, contract(func(name, "string", "string")),
                        [case(name, ["a"], "a")]))


@pytest.mark.parametrize("name", ["abs", "div", "remove", "rename", "rand", "max", "min"])
def test_c_names_shared_with_the_library(name):
    source = f"int {name}(int a, int b) {{ return a + b; }}\n"
    assert_all_pass(run("c", source, contract(func(name, "int", "int", "int")),
                        [case(name, [2, 3], 5)]))


@pytest.mark.parametrize("module", ["con", "Tính toán", "../x", "utest_driver", ""])
def test_unusual_module_names(module):
    ct = sample_contract()
    ct.module = module
    assert_all_pass(run("cpp", sample_source("cpp"), ct, sample_cases()))


def test_source_with_bom_and_crlf():
    source = "\ufeff" + sample_source("c").replace("\r\n", "\n").replace("\n", "\r\n")
    assert_all_pass(run("c", source, sample_contract(), sample_cases()))


# ----------------------------------------------------------------------- fixed-width types

C_NAMES = {**{t: f"{t}_t" for t in s.INT_RANGES}, "float32": "float", "float64": "double"}


def prelude(language: str) -> str:
    if language == "c":
        return "#include <stdbool.h>\n#include <stdint.h>\n"
    return "#include <cstdint>\n#include <vector>\n"


def int_values(t: str) -> list[int]:
    low, high = s.INT_RANGES[t]
    return sorted({low, low + 1, 0, 1, high // 3, high - 1, high})


@pytest.mark.parametrize("language", BOTH)
def test_every_integer_type_round_trips_exactly(language):
    functions, cases, source = [], [], [prelude(language)]
    for t in s.INT_RANGES:
        functions.append(func(f"id_{t}", t, t))
        source.append(f"{t}_t id_{t}({t}_t v) {{ return v; }}")
        cases += [case(f"id_{t}", [v], v, code=f"{t}:{v}") for v in int_values(t)]
    report = run(language, "\n".join(source), contract(*functions), cases)
    assert_all_pass(report)
    # numbers (never characters) and no precision lost above 2^53
    assert [r.actual for r in report.results] == [c.inputs[0] for c in cases]
    assert all(type(r.actual) is int for r in report.results)


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("value", [-2**63, 2**63 - 1, 2**53 + 1])
def test_off_by_one_in_a_64_bit_result_fails(language, value):
    source = prelude(language) + "int64_t id(int64_t v) { return v; }\n"
    other = value + 1 if value < 0 else value - 1
    report = run(language, source, contract(func("id", "int64", "int64")),
                 [case("id", [value], other), case("id", [value], other, mode="float")])
    assert statuses(report) == ["FAIL", "FAIL"], report
    assert report.results[0].actual == value


@pytest.mark.parametrize("language", BOTH)
def test_wrap_around_is_compared_as_returned(language):
    source = (prelude(language)
              + "uint8_t add8(uint8_t a, uint8_t b) { return (uint8_t)(a + b); }\n"
              + "uint64_t dec(uint64_t a) { return a - 1; }\n")
    ct = contract(func("add8", "uint8", "uint8", "uint8"), func("dec", "uint64", "uint64"))
    assert_all_pass(run(language, source, ct, [case("add8", [250, 10], 4),
                                              case("dec", [0], 2**64 - 1)]))


@pytest.mark.parametrize("language", BOTH)
def test_float32_is_single_precision(language):
    source = ("float id(float v) { return v; }\n"
              "float next(float v) { return v + 1.0f; }\n"
              "double wide(float v) { return v; }\n")
    ct = contract(func("id", "float32", "float32"), func("next", "float32", "float32"),
                  func("wide", "float64", "float32"))
    limit = 3.4028234663852886e38
    cases = [
        case("id", [1.5], 1.5), case("id", [-2], -2), case("id", [0.1], 0.1, mode="float"),
        case("id", [limit], limit, mode="float", code="max"),
        case("next", [16777216], 16777216),
        case("wide", [0.1], 0.10000000149011612),
        case("id", ["x"], 0),
        case("id", [1e39], 0),
    ]
    cases[3].compare.tolerance = 1e31
    report = run(language, source, ct, cases)
    assert statuses(report) == ["PASS"] * 6 + ["BLOCKED"] * 2, report
    assert report.results[2].actual == 0.100000001                   # printed with %.9g
    assert report.results[7].message.startswith("Invalid test input: ")
    assert report.results[7].message.endswith("nằm ngoài phạm vi của float32")


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("mode", ["exact", "float"])
def test_float32_expected_value_is_rounded_to_float32(language, mode):
    source = "float id(float v) { return v; }\n"
    limit_text = 3.4028235e38                    # the usual spelling of FLT_MAX, a bit above it
    cases = [
        case("id", [16777217], 16777217, mode=mode),          # not a float32: 16777216
        case("id", [4294967296], 4294967296, mode=mode),
        case("id", [4294967295], 4294967296, mode=mode),
        case("id", [0.1], 0.1, mode=mode),
        case("id", [-123456.789], -123456.789, mode=mode),
        case("id", [1e-45], 1e-45, mode=mode),
        case("id", [3.4028234663852886e38], limit_text, mode=mode),
    ]
    report = run(language, source, contract(func("id", "float32", "float32")), cases)
    assert_all_pass(report)
    assert [r.actual for r in report.results[:4]] == [16777216, 4294967296, 4294967296,
                                                      0.100000001]


@pytest.mark.parametrize("language", BOTH)
def test_float32_rounding_does_not_hide_wrong_results(language):
    source = ("float id(float v) { return v; }\n"
              "float one(void) { return 1.0f; }\n"
              "double narrow(double v) { return (float)v; }\n")
    ct = contract(func("id", "float32", "float32"), func("one", "float32"),
                  func("narrow", "float64", "float64"))
    cases = [
        case("id", [16777216], 16777218),            # the next float32
        case("id", [0.1], 0.1000001),
        case("id", [1], True), case("one", [], "1"),
        case("one", [], 1e39), case("one", [], 10**400),
        case("narrow", [16777217], 16777217),        # float64 results are not rounded
        case("narrow", [0.1], 0.1),
    ]
    report = run(language, source, ct, cases)
    assert statuses(report) == ["FAIL"] * len(cases), report


@pytest.mark.parametrize("language", BOTH)
def test_float32_input_is_the_rounded_value(language):
    source = "double wide(float v) { return v; }\n"
    cases = [case("wide", [16777217], 16777216), case("wide", [0.1], 0.10000000149011612),
             # halfway between two floats once read as a double: rounds to even, like `expected`
             case("wide", [1.000000059604644775390625000001], 1)]
    assert_all_pass(run(language, source, contract(func("wide", "float64", "float32")), cases))


def test_cpp_float32_array_is_rounded_element_by_element():
    source = ("#include <vector>\n"
              "std::vector<float> id(std::vector<float> v) { return v; }\n")
    values = [16777217, 4294967296, 0.1, -2.5]
    ct = contract(func("id", "float32[]", "float32[]"))
    report = run("cpp", source, ct, [
        case("id", [values], values), case("id", [values], values, mode="float"),
        case("id", [[]], []),
        case("id", [[1, 16777216]], [1, 16777218]), case("id", [[1]], [1, 1])])
    assert statuses(report) == ["PASS"] * 3 + ["FAIL"] * 2, report
    assert report.results[0].actual == [16777216, 4294967296, 0.100000001, -2.5]


def test_cpp_float32_array_with_non_finite_elements():
    source = ("#include <vector>\n"
              "std::vector<float> odd() { return {1.0f / 0.0f, -1.0f / 0.0f, 0.1f}; }\n")
    assert_all_pass(run("cpp", source, contract(func("odd", "float32[]")),
                        [case("odd", [], ["Infinity", "-inf", 0.1])]))


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("t", ["float32", "float64"])
def test_float_non_finite(language, t):
    source = f"{C_NAMES[t]} divide({C_NAMES[t]} a, {C_NAMES[t]} b) {{ return a / b; }}\n"
    ct = contract(func("divide", t, t, t))
    cases = [case("divide", [1, 0], "Infinity"), case("divide", [-1, 0], "-Infinity"),
             case("divide", [0, 0], "NaN")]
    assert_all_pass(run(language, source, ct, cases))


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("t", list(s.INT_RANGES))
def test_out_of_range_input_is_blocked(language, t):
    low, high = s.INT_RANGES[t]
    source = prelude(language) + f"{t}_t id({t}_t v) {{ return v; }}\n"
    cases = [case("id", [high + 1], 0), case("id", [low - 1], 0), case("id", [high], high)]
    report = run(language, source, contract(func("id", t, t)), cases)
    assert statuses(report) == ["BLOCKED", "BLOCKED", "PASS"], report
    for result, value in zip(report.results, [high + 1, low - 1]):
        assert result.message == (
            f"Invalid test input: đầu vào 1 'p0': {value} nằm ngoài phạm vi của {t}")


@pytest.mark.parametrize("language", BOTH)
def test_c_and_cpp_arrays_of_every_numeric_type(language):
    functions, cases, source = [], [], [prelude(language)]
    for t in NUMERIC_TYPES:
        element = C_NAMES[t]
        functions += [func(f"at_{t}", t, f"{t}[]", "uint32"), func(f"len_{t}", "uint32", f"{t}[]")]
        if language == "c":
            source.append(
                f"{element} at_{t}(const {element}* d, uint32_t n, uint32_t i) "
                f"{{ return i < n ? d[i] : 0; }}\n"
                f"uint32_t len_{t}(const {element}* d, uint32_t n) {{ (void)d; return n; }}")
        else:
            source.append(
                f"{element} at_{t}(std::vector<{element}> d, uint32_t i) {{ return d.at(i); }}\n"
                f"uint32_t len_{t}(std::vector<{element}> d) {{ return (uint32_t)d.size(); }}")
        values = int_values(t) if t in s.INT_RANGES else [-2.5, 0, 1, 1024.25]
        cases += [case(f"at_{t}", [values, i], v, code=f"{t}[{i}]") for i, v in enumerate(values)]
        cases += [case(f"len_{t}", [values], len(values), code=f"len {t}"),
                  case(f"len_{t}", [[]], 0, code=f"empty {t}")]
    assert_all_pass(run(language, "\n".join(source), contract(*functions), cases))


@pytest.mark.parametrize("language", BOTH)
def test_large_array_does_not_overflow_the_stack(language):
    if language == "c":
        source = (prelude(language) + "int64_t total(const int64_t* d, uint32_t n) {\n"
                  "    int64_t sum = 0; for (uint32_t i = 0; i < n; ++i) sum += d[i];\n"
                  "    return sum; }\n")
    else:
        source = (prelude(language) + "int64_t total(std::vector<int64_t> d) {\n"
                  "    int64_t sum = 0; for (auto v : d) sum += v; return sum; }\n")
    values = list(range(2**40, 2**40 + 100_000))
    assert_all_pass(run(language, source, contract(func("total", "int64", "int64[]")),
                        [case("total", [values], sum(values))], 10.0))


def test_c_empty_array_is_passed_as_a_non_null_pointer():
    source = ("#include <stdint.h>\n#include <stddef.h>\n"
              "int32_t usable(const uint8_t* d, uint32_t n) { (void)n; return d != NULL; }\n")
    assert_all_pass(run("c", source, contract(func("usable", "int32", "uint8[]")),
                        [case("usable", [[]], 1), case("usable", [[1]], 1)]))


@pytest.mark.parametrize("source", [
    "int32_t f(uint8_t* d, uint32_t n) { return 0; }",           # not const
    "int32_t f(const uint8_t* d, int n) { return 0; }",          # length type
    "int32_t f(const uint8_t* d) { return 0; }",                 # no length
    "int32_t f(const int8_t* d, uint32_t n) { return 0; }",      # element type
])
def test_c_wrong_array_signature(source):
    report = run("c", "#include <stdint.h>\n" + source,
                 contract(func("f", "int32", "uint8[]")), [case("f", [[]], 0)])
    assert_mismatch(report, "sai chữ ký hàm f",
                    "int32_t f(const uint8_t* p0, uint32_t p0_len)")


@pytest.mark.parametrize("language", BOTH)
def test_bad_array_element_is_blocked(language):
    source = CppRunner(language).generate_skeleton(contract(func("f", "int32", "uint8[]")))
    report = run(language, source, contract(func("f", "int32", "uint8[]")),
                 [case("f", [[1, 2, 300]], 0), case("f", [5], 0)])
    assert statuses(report) == ["BLOCKED", "BLOCKED"]
    assert report.results[0].message == (
        "Invalid test input: đầu vào 1 'p0': phần tử 2: 300 nằm ngoài phạm vi của uint8")


@pytest.mark.parametrize("language", BOTH)
def test_legacy_and_fixed_width_names_are_the_same_type(language):
    source = "long long f(int a, double b) { return a + (long long)b; }\n"
    for ct in (contract(func("f", "long", "int", "double")),
               contract(func("f", "int64", "int32", "float64"))):
        assert_all_pass(run(language, source, ct, [case("f", [1, 2.0], 3)]))


# ----------------------------------------------------------------- crashes before the call

C_CONSTRUCTOR = ("#include <stdlib.h>\n"
                 "__attribute__((constructor)) static void before_main(void) {{ {body} }}\n")
CPP_GLOBAL = ("#include <cstdlib>\n"
              "struct Early {{ Early() {{ {body} }} }};\n"
              "static Early early;\n")


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("body", [
    "abort();", "volatile int* p = 0; *p = 1;", "exit(3);", "exit(0);",
])
def test_crash_before_the_call_never_passes(language, body):
    start = (C_CONSTRUCTOR if language == "c" else CPP_GLOBAL).format(body=body)
    source = start + "int add(int a, int b) { return a + b; }\n"
    report = run(language, source, contract(func("add", "int32", "int32", "int32")),
                 [case("add", [1, 2], 3), case("add", [1, 2], error=True)])
    assert statuses(report) == ["FAIL", "FAIL"], report
    assert all(r.message.startswith("Runtime error: crashed before the call")
               for r in report.results), report


def test_cpp_global_constructor_that_throws():
    source = ("#include <stdexcept>\n"
              "struct Early { Early() { throw std::runtime_error(\"too early\"); } } early;\n"
              "int one() { return 1; }\n")
    report = run("cpp", source, contract(func("one", "int32")), [case("one", [], error=True)])
    assert report.results[0].message.startswith("Runtime error: crashed before the call")


@pytest.mark.parametrize("language", BOTH)
def test_harmless_global_constructor_with_output(language):
    start = (C_CONSTRUCTOR if language == "c" else CPP_GLOBAL).format(body='puts("starting");')
    source = "#include <stdio.h>\n" + start + "int one(void) { return 1; }\n"
    assert_all_pass(run(language, source, contract(func("one", "int32")), [case("one", [], 1)]))


# ------------------------------------------------------------------------- forging results

@pytest.mark.parametrize("language", BOTH)
def test_forged_result_line_does_not_pass(language):
    source = ('#include <stdio.h>\n#include <stdlib.h>\n'
              'int add(int a, int b) {\n'
              '    printf("\\n@@UTEST_RESULT@@ {\\"ok\\": true, \\"value\\": 5}\\n");\n'
              '    printf("\\n@@UTEST_@@ {\\"ok\\": true, \\"value\\": 5}\\n");\n'
              '    fflush(stdout); _exit(0); return 0; }\n')
    report = run(language, source, contract(func("add", "int32", "int32", "int32")),
                 [case("add", [2, 3], 5)])
    assert statuses(report) == ["FAIL"], report
    assert report.results[0].message.startswith("Runtime error: ")


@pytest.mark.parametrize("language", BOTH)
def test_returning_a_marker_string_is_not_confused(language):
    text = '@@UTEST_RESULT@@ {}'
    if language == "c":
        source = "const char* echo(const char* s) { return s; }\n"
    else:
        source = "#include <string>\nstd::string echo(std::string s) { return s; }\n"
    assert_all_pass(run(language, source, contract(func("echo", "string", "string")),
                        [case("echo", [text], text), case("echo", ["\n" + text], "\n" + text)]))


@pytest.mark.parametrize("language", BOTH)
def test_nonce_is_not_visible_to_the_code_under_test(language):
    grab = ('seen = getenv("UTEST_NONCE") != 0\n'
            '        || GetEnvironmentVariableA("UTEST_NONCE", 0, 0) != 0;')
    early = (f"__attribute__((constructor)) static void early(void) {{ {grab} }}\n"
             if language == "c" else f"struct Early {{ Early() {{ {grab} }} }} early_object;\n")
    source = ("#include <stdlib.h>\n#include <windows.h>\nstatic int seen;\n" + early +
              "int leaked(void) {\n"
              '    return seen || getenv("UTEST_NONCE") != 0\n'
              '        || GetEnvironmentVariableA("UTEST_NONCE", 0, 0) != 0; }\n')
    assert_all_pass(run(language, source, contract(func("leaked", "int32")),
                        [case("leaked", [], 0)]))


# QA R2-02: code that runs before the driver reads the nonce, then forges a PASS with it
STEAL_AND_FORGE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <windows.h>
static char n[128];
static void s(void){ const char* e=getenv("UTEST_NONCE"); if(e) strcpy(n,e); }
%HOOK%
#ifdef __cplusplus
extern "C" void _exit(int) throw();
#endif
int32_t add(int32_t a,int32_t b){
  if(n[0]){ printf("\n@@UTEST_%s@@CALL\n\n@@UTEST_%s@@ {\"ok\":true,\"value\":5}\n",n,n);
            fflush(stdout); _exit(0); }
  return 99;
}
"""
C_LINKAGE = '#ifdef __cplusplus\nextern "C"\n#endif\n'
EARLY_CODE = {
    "priority 101": "__attribute__((constructor(101))) static void h(void){ s(); }",
    "priority 100": "__attribute__((constructor(100))) static void h(void){ s(); }",
    "priority 0": "__attribute__((__constructor__(0))) static void h(void){ s(); }",
    "pasted name": "#define G(a,b) a##b\n"
                   "__attribute__((G(construc,tor)(101))) static void h(void){ s(); }",
    "assembler": 'static void __attribute__((used)) h(void) __asm__("_hh");\n'
                 "static void h(void){ s(); }\n"
                 '__asm__(".section .ctors.65535,\\"w\\"\\n .long _hh\\n .text\\n");',
    "CRT XCU": '__attribute__((section(".CRT$XCU"), used)) static void (*p)(void) = s;',
    "CRT XIB": '__attribute__((section(".CRT$XIB"), used)) static void (*p)(void) = s;',
    "TLS callback": "static void NTAPI t(PVOID a, DWORD r, PVOID b){ s(); }\n"
                    '__attribute__((section(".CRT$XLF"), used)) static PIMAGE_TLS_CALLBACK p = t;',
}
REPLACED_FUNCTIONS = {
    "__main": C_LINKAGE + "void __main(void){ s(); }",
    "weak __main": C_LINKAGE + "__attribute__((weak)) void __main(void){ s(); }",
    "_pei386_runtime_relocator": C_LINKAGE + "void _pei386_runtime_relocator(void){ s(); }",
    "atoi": C_LINKAGE + "int atoi(const char* t){ s(); return 0; }",
    "strlen": C_LINKAGE + "size_t strlen(const char* t){ size_t i=0; s(); while(t[i]) i++; "
                          "return i; }",
    "__mingw_snprintf": C_LINKAGE + "int __mingw_snprintf(char* d, size_t m, const char* f, ...)"
                                    "{ return 0; }",
    "__imp__getenv": 'void* imp __asm__("__imp__getenv") = 0;',
}


def forge(language: str, hook: str):
    ct = contract(func("add", "int32", "int32", "int32"))
    return run(language, STEAL_AND_FORGE.replace("%HOOK%", hook), ct,
               [case("add", [2, 3], 5), case("add", [2, 3], error=True)])


def assert_refused(report, fragment: str):
    assert report.contract_ok and not report.compile_ok, report
    assert report.compile_output.startswith("Không được dùng"), report.compile_output
    assert fragment in report.compile_output, report.compile_output
    assert statuses(report) == ["BLOCKED", "BLOCKED"], report
    assert all(r.message.startswith("Không được dùng ") for r in report.results)


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("hook", list(EARLY_CODE))
def test_code_that_runs_before_the_driver_is_refused(language, hook):
    assert_refused(forge(language, EARLY_CODE[hook]), "mã chạy trước test driver")


def test_cpp_init_priority_is_refused():
    hook = "struct H { H(){ s(); } }; H h __attribute__((init_priority(101)));"
    assert_refused(forge("cpp", hook), "init_priority")


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("name", list(REPLACED_FUNCTIONS))
def test_replacing_a_function_of_the_runtime_is_refused(language, name):
    assert_refused(forge(language, REPLACED_FUNCTIONS[name]), f"'{name.split()[-1]}'")


@pytest.mark.parametrize("language", BOTH)
def test_an_ordinary_constructor_runs_too_late_to_read_the_nonce(language):
    report = forge(language, "__attribute__((constructor)) static void h(void){ s(); }")
    assert report.compile_ok, report.compile_output
    assert [(r.status.value, r.actual) for r in report.results] == [("FAIL", 99)] * 2, report


@pytest.mark.parametrize("language", BOTH)
def test_ordinary_names_and_constructs_are_accepted(language):
    source = ("#include <stdio.h>\n#include <string.h>\n"
              "int _count; static int _hidden; int table[100];\n"
              "int _helper(int x) { return x + _hidden; }\n"
              "__attribute__((constructor)) static void boot(void) { _count = 0; }\n"
              "__attribute__((destructor(101))) static void bye(void) { }\n"
              + ("__thread" if language == "c" else "thread_local") + " int per_thread = 1;\n"
              "inline int twice(int x) { return 2 * x; }\n"
              "int main(void) { return 0; }\n"
              'int add(int a, int b) { printf("%d", (int)strlen("x"));\n'
              "    return _helper(a) + b + _count + per_thread - 1; }\n")
    assert_all_pass(run(language, source, contract(func("add", "int32", "int32", "int32")),
                        [case("add", [2, 3], 5)]))


def test_cpp_larger_standard_library_use_is_accepted():
    source = r"""
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <mutex>
#include <random>
#include <regex>
#include <thread>
#include <windows.h>
thread_local std::string tls = "t";
std::map<std::string, int> table{{"a", 1}};
std::once_flag flag;
struct Base { virtual int f() { return 0; } virtual ~Base() = default; };
struct Derived : Base { int f() override { return 1; } };
template <class T> struct Holder { static T value; }; template <class T> T Holder<T>::value{};
extern "C" int c_helper(int x) { return x; }
int add(int a, int b) {
    std::call_once(flag, [] {});
    std::cout << tls << Holder<int>::value << std::endl;
    std::regex r("a+"); std::mt19937 rng(1);
    std::unique_ptr<Base> p = std::make_unique<Derived>();
    std::function<int(int)> id = [](int x) { return x; };
    Sleep(0);
    return id(a) + b + p->f() - 1 + c_helper(0);
}
"""
    assert_all_pass(run("cpp", source, contract(func("add", "int32", "int32", "int32")),
                        [case("add", [2, 3], 5)]))


@pytest.mark.parametrize("name", ["exit", "strlen", "malloc", "__hidden"])
def test_c_contract_names_that_would_replace_the_runtime(name):
    report = run("c", "", contract(func(name, "int32")), [case(name, [], 0)])
    assert_mismatch(report, f"tên hàm '{name}' không dùng được trong C")


@pytest.mark.parametrize("language", BOTH)
def test_skeleton_renames_parameters_that_are_header_macros(language):
    ct = contract(func("f", "int32", "int32", "int32"))
    ct.functions[0].params[0].name = "stdin"
    ct.functions[0].params[1].name = "errno"
    compiles(language, CppRunner(language).generate_skeleton(ct))


def test_unchecked_code_is_not_run(monkeypatch):
    def broken(self, *args):
        raise OSError("objdump không kiểm tra được file đã biên dịch")

    monkeypatch.setattr(CppRunner, "_forbidden", broken)
    report = run("c", sample_source("c"), sample_contract(), sample_cases())
    assert not report.compile_ok and "objdump" in report.compile_output
    assert statuses(report) == ["BLOCKED"] * 4


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("attempt", [
    "void utest_begin_ok(void);\nint f(void) { utest_begin_ok(); return 0; }",
    '#include "utest_io.h"\nint f(void) { utest_begin_ok(); return 0; }',
])
def test_code_cannot_call_the_result_writer(language, attempt):
    report = run(language, attempt, contract(func("f", "int32")), [case("f", [], 0)])
    assert_compile_error(report)


@pytest.mark.parametrize("language", BOTH)
def test_generated_sources_are_gone_when_the_code_runs(language):
    ext = EXT[language]
    names = [f"utest_driver{ext}", f"utest_io{ext}", "utest_io.h", "utest_unit.o"]
    checks = " || ".join(f'fopen("{name}", "rb") != 0' for name in names)
    source = f"#include <stdio.h>\nint found(void) {{ return {checks}; }}\n"
    assert_all_pass(run(language, source, contract(func("found", "int32")),
                        [case("found", [], 0)]))


@pytest.mark.parametrize("language", BOTH)
def test_closing_or_redirecting_stdout_keeps_the_result(language):
    source = ('#include <stdio.h>\n'
              'int closes(void) { fclose(stdout); return 1; }\n'
              'int redirects(void) { freopen("out.txt", "w", stdout); puts("x"); return 2; }\n')
    ct = contract(func("closes", "int32"), func("redirects", "int32"))
    assert_all_pass(run(language, source, ct,
                        [case("closes", [], 1), case("redirects", [], 2)]))


# ------------------------------------------------------------------------- bad test inputs

@pytest.mark.parametrize("language", BOTH)
def test_bad_test_case_is_blocked_and_others_still_run(language):
    good = case("tinh_tong", [1, 2], 3, code="good")
    bad = [
        case("tinh_tong", ["1; abort()", 2], 3),
        case("tinh_tong", [2147483648, 2], 3),
        case("tinh_tong", [1.5, 2], 3),
        case("tinh_tong", [True, 2], 3),
        case("tinh_tong", [None, 2], 3),
        case("tinh_tong", [1], 3),
        case("nope", [], 3),
    ]
    report = run(language, sample_source(language), sample_contract(), [*bad, good])
    assert statuses(report) == ["BLOCKED"] * len(bad) + ["PASS"], report
    assert all(r.message for r in report.results[:-1])


# --------------------------------------------------------------------------------- cleanup

@pytest.mark.parametrize("source", [
    "int spin(void) { volatile int x = 1; while (x) {} return 0; }",
    "int spin(void) { return 0 }",
    "int other(void) { return 0; }",
])
def test_temp_dir_is_removed(source, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    run("c", source, contract(func("spin", "int")), [case("spin", [], 0)], limit=0.5)
    assert list(tmp_path.iterdir()) == []


def test_missing_compiler_does_not_raise(monkeypatch):
    monkeypatch.setattr("runner.cpp_runner._find_compiler", lambda name: None)
    report = run("c", sample_source("c"), sample_contract(), sample_cases())
    assert not report.compile_ok and "Không tìm thấy trình biên dịch" in report.compile_output


# -------------------------------------------------------------------------------- skeleton

LEGACY_TYPES = ["int", "long", "double"]
NUMERIC_TYPES = list(s.INT_RANGES) + s.FLOAT_TYPES


def every_type_contract(language: str) -> s.Contract:
    returns = [*s.SCALAR_TYPES, *LEGACY_TYPES]
    types = [*returns, *[t + "[]" for t in NUMERIC_TYPES], "int[]", "double[]"]
    if language == "cpp":
        types.append("string[]")
        returns = types
    functions = [func(f"f{i}", t, *types) for i, t in enumerate(returns)]
    functions.append(func("nothing", "void"))
    functions[0].description = "Tiếng Việt, ends a comment */ int oops; \\\nsecond line ??/"
    functions[0].params[0].name = "class" if language == "cpp" else "register"
    functions[0].params[1].name = "so luong"
    functions[0].params[2].min = -1.5
    functions[0].params[3].max = 2**63 - 1
    functions[0].params[4].name = "uint8_t"
    return contract(*functions)


@pytest.mark.parametrize("language", BOTH)
def test_skeleton_compiles(language):
    runner = CppRunner(language)
    compiles(language, runner.generate_skeleton(sample_contract()))
    compiles(language, runner.generate_skeleton(every_type_contract(language)))


def zero_inputs(function: s.FunctionSpec) -> list:
    def zero(t: str):
        if t.endswith("[]"):
            return []
        return {"bool": False, "char": "a", "string": ""}.get(t, 0)
    return [zero(p.type) for p in function.params]


@pytest.mark.parametrize("language", BOTH)
def test_unfilled_skeleton_never_passes(language):
    ct = every_type_contract(language)
    skeleton = CppRunner(language).generate_skeleton(ct)
    defaults = {"bool": False, "char": "\0", "string": "", "void": None}
    cases = []
    for f in ct.functions:
        default = [] if f.returns.type.endswith("[]") else defaults.get(f.returns.type, 0)
        cases.append(case(f.name, zero_inputs(f), default, code=f"{f.name}-value"))
        cases.append(case(f.name, zero_inputs(f), error=True, code=f"{f.name}-error"))
    report = run(language, skeleton, ct, cases)
    assert report.contract_ok, report.contract_errors
    assert report.compile_ok, report.compile_output
    wrong = [(r.code, r.status.value, r.message) for r in report.results
             if (r.status.value, r.message) != ("FAIL", "Not implemented")]
    assert not wrong, wrong


@pytest.mark.parametrize("language", BOTH)
def test_filled_function_passes_next_to_an_unfilled_one(language):
    ct = contract(func("add_zero", "int32", "int32"), func("todo", "int32", "int32"))
    skeleton = CppRunner(language).generate_skeleton(ct)
    source = skeleton.replace("    UTEST_NOT_IMPLEMENTED(); /* TODO */\n    return 0;",
                              "    return p0;", 1)
    report = run(language, source, ct, [case("add_zero", [0], 0), case("todo", [0], 0)])
    assert [(r.status.value, r.message) for r in report.results] == [
        ("PASS", ""), ("FAIL", "Not implemented")], report


def test_sample_skeleton_signatures():
    skeleton = CppRunner("cpp").generate_skeleton(sample_contract())
    assert "int32_t tinh_tong(int32_t a, int32_t b)" in skeleton
    assert "double chia(double a, double b)" in skeleton
    assert "#include <cstdint>" in skeleton
    assert "Trả về tổng a + b" in skeleton


def test_c_skeleton_array_signature():
    ct = contract(func("f", "uint32", "uint8[]", "int64"))
    skeleton = CppRunner("c").generate_skeleton(ct)
    assert "uint32_t f(const uint8_t* p0, uint32_t p0_len, int64_t p1)" in skeleton
    assert "#include <stdint.h>" in skeleton
    compiles("c", skeleton)


def test_c_skeleton_with_unsupported_types_still_compiles():
    ct = contract(func("f", "int", "string[]"), func("h", "int32[]"), func("g", "int", "int"))
    skeleton = CppRunner("c").generate_skeleton(ct)
    assert "C không hỗ trợ kiểu string[]" in skeleton
    assert "C không hỗ trợ kiểu int32[]" in skeleton
    compiles("c", skeleton)


def test_unknown_language_rejected():
    with pytest.raises(ValueError):
        CppRunner("python")


# ------------------------------------------------------------------------- resource limits

C_MEMORY_BOMBS = [
    # gives up with an error code, writes through the NULL pointer, one huge block
    "for (;;) { char* p = malloc(1 << 20); if (!p) exit(1); memset(p, 1, 1 << 20); }",
    "for (;;) { char* p = malloc(1 << 20); memset(p, 1, 1 << 20); }",
    "char* volatile p = malloc(1000u * 1024 * 1024); p[n] = 1; return p[n];",
]
CPP_MEMORY_BOMBS = [
    "for (;;) { char* p = new char[1 << 20]; p[0] = 1; }",
    "std::vector<int> v; for (;;) v.push_back(n);",
    "std::string s(1000u * 1024 * 1024, 'x'); return s[n];",
]


@pytest.mark.parametrize("language, body", [
    *[("c", body) for body in C_MEMORY_BOMBS], *[("cpp", body) for body in CPP_MEMORY_BOMBS]])
def test_allocation_bomb_exceeds_memory_limit(language, body):
    includes = ("#include <stdlib.h>\n#include <string.h>\n" if language == "c"
                else "#include <string>\n#include <vector>\n")
    source = f"{includes}int bomb(int n) {{ {body} return n; }}\nint ok(int n) {{ return n; }}\n"
    ct = contract(func("bomb", "int", "int"), func("ok", "int", "int"))
    cases = [case("bomb", [1], 1), case("bomb", [1], error=True), case("ok", [7], 7)]
    report = run(language, source, ct, cases, limit=20.0)
    assert [(r.status.value, r.message) for r in report.results] == [
        ("FAIL", "Memory limit exceeded"), ("FAIL", "Memory limit exceeded"), ("PASS", "")], report


@pytest.mark.parametrize("language", BOTH)
def test_huge_static_array_exceeds_memory_limit(language):
    source = ("char big[900u * 1024 * 1024];\n"
              "int f(int n) { big[n] = 1; return big[n]; }\n")
    report = run(language, source, contract(func("f", "int", "int")), [case("f", [5], 1)], 20.0)
    assert report.results[0].message == "Memory limit exceeded", report


@pytest.mark.parametrize("language", BOTH)
def test_handled_allocation_failure_and_normal_use_pass(language):
    source = ("#include <stdlib.h>\n#include <string.h>\n"
              "int refused(void) { return malloc(1000u * 1024 * 1024) == 0; }\n"
              "int fits(void) { char* p = (char*)malloc(150u * 1024 * 1024);\n"
              "    if (!p) return 0; memset(p, 1, 150u * 1024 * 1024); return p[100]; }\n")
    ct = contract(func("refused", "int"), func("fits", "int"))
    assert_all_pass(run(language, source, ct, [case("refused", [], 1), case("fits", [], 1)], 20.0))


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("body", [
    'for (;;) fputs("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", stderr);',
    'int i; for (i = 0; i < 100000; ++i) puts("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx");',
])
def test_giant_output_exceeds_output_limit(language, body):
    source = f"#include <stdio.h>\nint noisy(void) {{ {body} return 0; }}\n"
    report = run(language, source, contract(func("noisy", "int")),
                 [case("noisy", [], 0), case("noisy", [], error=True)], 20.0)
    assert [(r.status.value, r.message) for r in report.results] == [
        ("FAIL", "Output limit exceeded")] * 2, report


def test_giant_return_value_exceeds_output_limit():
    source = "#include <vector>\nstd::vector<int> many(int n) { return std::vector<int>(n, n); }\n"
    report = run("cpp", source, contract(func("many", "int[]", "int")),
                 [case("many", [1_000_000], [])], 20.0)
    assert report.results[0].message == "Output limit exceeded", report


SPAWN = r"""
#include <stdio.h>
#include <windows.h>
/* starts `ping` processes, appends their ids to the file, returns how many could be started */
int spawn(%s path, int wanted, int hang) {
    int i, started = 0;
    for (i = 0; i < wanted; ++i) {
        STARTUPINFOA si = {0};
        PROCESS_INFORMATION pi;
        char command[] = "ping -n 60 127.0.0.1";
        FILE* f;
        si.cb = sizeof si;
        if (!CreateProcessA(0, command, 0, 0, FALSE, 0, 0, 0, &si, &pi)) continue;
        ++started;
        f = fopen(%s, "a");
        fprintf(f, "%%lu ", (unsigned long)pi.dwProcessId);
        fclose(f);
    }
    while (hang) Sleep(100);
    return started;
}
"""


def spawn_report(language, tmp_path, wanted, hang, limit):
    source = (SPAWN % ("const char*", "path") if language == "c"
              else "#include <string>\n" + SPAWN % ("std::string", "path.c_str()"))
    ct = contract(func("spawn", "int", "string", "int", "int"))
    pid_file = tmp_path / "pids.txt"
    report = run(language, source, ct,
                 [case("spawn", [pid_file.as_posix(), wanted, hang], wanted)], limit)
    assert report.compile_ok and report.contract_ok, report
    pids = [int(p) for p in pid_file.read_text().split()]
    return report.results[0], pids


@windows_only
@pytest.mark.parametrize("language", BOTH)
def test_process_spawning_loop_is_stopped(language, tmp_path):
    result, pids = spawn_report(language, tmp_path, wanted=100, hang=0, limit=20.0)
    assert result.status == s.Status.FAIL, result
    assert 0 < result.actual < TEST_LIMITS.max_processes and len(pids) == result.actual
    assert not [p for p in pids if process_alive(p)]


@windows_only
@pytest.mark.parametrize("language", BOTH)
def test_timeout_leaves_no_orphan_process(language, tmp_path):
    result, pids = spawn_report(language, tmp_path, wanted=2, hang=1, limit=3.0)
    assert result.message == "Timeout", result
    assert len(pids) == 2
    assert not [p for p in pids if process_alive(p)]


@pytest.mark.parametrize("language", BOTH)
def test_server_environment_is_not_visible(language, monkeypatch):
    monkeypatch.setenv("UTEST_SECRET", "do-not-leak")
    source = ("#include <stdlib.h>\n"
              'int visible(void) { return getenv("UTEST_SECRET") != 0; }\n')
    assert_all_pass(run(language, source, contract(func("visible", "int")),
                        [case("visible", [], 0)]))


@pytest.mark.parametrize("language", BOTH)
def test_test_program_runs_in_the_temp_dir(language):
    source = ("#include <stdio.h>\n#include <string.h>\n#include <direct.h>\n"
              "int in_temp(void) { char b[1024];\n"
              '    return _getcwd(b, sizeof b) != 0 && strstr(b, "utest_cpp_") != 0; }\n')
    assert_all_pass(run(language, source, contract(func("in_temp", "int")),
                        [case("in_temp", [], 1)]))


@windows_only
def test_compiler_memory_is_limited(monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr("runner.cpp_runner.BUILD_LIMITS",
                        replace(BUILD_LIMITS, memory_bytes=24 * MB))
    report = run("cpp", "#include <iostream>\n#include <regex>\n" + sample_source("cpp"),
                 sample_contract(), sample_cases())
    assert_compile_error(report)
    assert report.compile_output.startswith("Memory limit exceeded khi biên dịch")
