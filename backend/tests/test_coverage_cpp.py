"""Tests for the C / C++ coverage pass. They compile real code with gcc / g++ and run gcov.

Run from backend/:  .venv\\Scripts\\python.exe -m pytest tests/test_coverage_cpp.py
"""
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core import schema as s  # noqa: E402
from runner import cpp_coverage  # noqa: E402
from runner.cpp_runner import CppRunner  # noqa: E402

BOTH = ["c", "cpp"]


# --------------------------------------------------------------------------------- helpers

def func(name: str, returns: str = "int32", *params: str) -> s.FunctionSpec:
    return s.FunctionSpec(
        name=name, returns=s.Returns(type=returns),
        params=[s.Param(name=f"p{i}", type=t) for i, t in enumerate(params)])


def contract(*functions: s.FunctionSpec) -> s.Contract:
    return s.Contract(module="mod", functions=list(functions), status="locked")


def int_contract(*names: str) -> s.Contract:
    """Every function is `int32 name(int32)`."""
    return contract(*[func(name, "int32", "int32") for name in names])


def case(code: str, function: str, inputs: list, value=None, *, error=False) -> s.TestCase:
    expected = s.Expected(kind="error") if error else s.Expected(value=value)
    return s.TestCase(code=code, title=code, function=function, inputs=inputs,
                      expected=expected)


def measure(language: str, source: str, ct: s.Contract, cases: list, limit: float = 2.0):
    """(normal run, coverage), also checking that coverage leaves the verdicts alone."""
    runner = CppRunner(language)
    report = runner.run(source, ct, cases, limit)
    before = report.model_dump()
    coverage = runner.measure_coverage(source, ct, cases, report, limit)
    assert report.model_dump() == before
    return report, coverage


def covered(coverage) -> list[int]:
    return [line.line for line in coverage.lines if line.tests]


def all_lines(coverage) -> list[int]:
    return [line.line for line in coverage.lines]


def branches(coverage) -> dict[str, int]:
    return {b.id: b.tests for line in coverage.lines for b in line.branches}


def by_code(coverage) -> dict:
    return {c.code: c for c in coverage.cases}


def assert_measured(coverage):
    assert coverage.status == s.CoverageStatus.MEASURED, (coverage.message, coverage.cases)


def line_of(source: str, text: str) -> int:
    numbers = [n for n, line in enumerate(source.splitlines(), 1) if text in line]
    assert len(numbers) == 1, (text, numbers)
    return numbers[0]


# ------------------------------------------------------------------------- exact numbers

IF_ELSE = """\
int absolute(int x) {
    if (x < 0) {
        return -x;
    } else {
        return x;
    }
}
"""


@pytest.mark.parametrize("language", BOTH)
def test_if_else_one_case_then_two(language):
    ct = int_contract("absolute")
    _, one = measure(language, IF_ELSE, ct, [case("pos", "absolute", [5], 5)])
    assert_measured(one)
    assert one.tool.startswith("gcov ")
    assert all_lines(one) == [1, 2, 3, 5]
    assert covered(one) == [1, 2, 5]
    assert (one.lines_covered, one.lines_total) == (3, 4)
    assert (one.branches_covered, one.branches_total) == (1, 2)

    cases = [case("pos", "absolute", [5], 5), case("neg", "absolute", [-5], 5),
             case("neg2", "absolute", [-6], 6)]
    _, both = measure(language, IF_ELSE, ct, cases)
    assert_measured(both)
    assert (both.lines_covered, both.lines_total) == (4, 4)
    assert (both.branches_covered, both.branches_total) == (2, 2)
    tests = {line.line: (line.tests, line.count) for line in both.lines}
    assert tests == {1: (3, 3), 2: (3, 3), 3: (2, 2), 5: (1, 1)}
    found = by_code(both)
    assert found["pos"].lines == [1, 2, 5] and found["pos"].unique_lines == [5]
    assert found["neg"].lines == [1, 2, 3] and found["neg"].unique_lines == []
    assert len(found["pos"].branches) == 1
    assert found["pos"].unique_branches == found["pos"].branches
    assert found["neg"].branches == found["neg2"].branches != found["pos"].branches
    assert found["neg"].unique_branches == []
    assert [c.code for c in both.cases] == ["pos", "neg", "neg2"]


LOOPS = """\
int count(int n) {
    int total = 0;
    for (int i = 0; i < n; i++) total++;
    while (n > 10) n--;
    return total;
}
int both(int a, int b) {
    if (a && b) return 1;
    return 0;
}
int pick(int k) {
    switch (k) {
    case 1: return 10;
    case 2: return 20;
    case 3: return 30;
    default: return 0;
    }
}
"""


@pytest.mark.parametrize("language", BOTH)
def test_loops_conditions_and_switch(language):
    ct = contract(func("count", "int32", "int32"), func("both", "int32", "int32", "int32"),
                  func("pick", "int32", "int32"))
    cases = [case("c", "count", [3], 3), case("b", "both", [0, 1], 0),
             case("p", "pick", [2], 20)]
    _, coverage = measure(language, LOOPS, ct, cases)
    assert_measured(coverage)
    per_line = {line.line: [b.tests for b in line.branches]
                for line in coverage.lines if line.branches}
    assert sorted(per_line) == [3, 4, 8, 12]
    assert sorted(per_line[3]) == [1, 1]            # for: entered and left
    assert sorted(per_line[4]) == [0, 1]            # while: never entered
    assert sorted(per_line[8]) == [0, 0, 0, 1]      # a && b: only "a is false"
    assert sorted(per_line[12]) == [0, 0, 0, 1]     # three cases and default
    assert (coverage.branches_covered, coverage.branches_total) == (5, 12)


def test_cpp_exception_edges_are_not_branches():
    source = ("#include <memory>\n#include <string>\n"
              "int work(int n) {\n"
              '    std::string s = std::string("a") + std::to_string(n);\n'
              "    auto p = std::make_unique<std::string>(s);\n"
              "    for (char c : *p) n += c > 0;\n"
              "    return n;\n"
              "}\n")
    _, coverage = measure("cpp", source, int_contract("work"), [case("w", "work", [1], 3)])
    assert_measured(coverage)
    with_branches = [line.line for line in coverage.lines if line.branches]
    assert with_branches == [6]                      # only the range-for
    assert coverage.branches_total == 2


# ---------------------------------------------------------------------------- C++ specials

SPECIALS = """\
#include <stdexcept>
template <class T> T twice(T v) { if (v > 0) return v + v; return v; }
inline int never(int a) { return a; }
static int unused(int a) { return a + 1; }
int check(int x) {
    if (x == 1) throw std::invalid_argument("bad");
    return twice(x) + (int)twice(1.5);
}
int main() {
    return check(2);
}
"""


def test_cpp_throw_templates_unused_functions_and_main():
    cases = [case("ok", "check", [2], 7), case("throws", "check", [1], error=True)]
    report, coverage = measure("cpp", SPECIALS, int_contract("check"), cases)
    assert [r.status.value for r in report.results] == ["PASS", "PASS"], report
    assert_measured(coverage)
    numbers = all_lines(coverage)
    assert len(numbers) == len(set(numbers))
    assert {3, 4} <= set(numbers) and not {3, 4} & set(covered(coverage))   # unused counted
    assert not {9, 10, 11} & set(numbers)                                   # dev main
    template = next(line for line in coverage.lines if line.line == 2)
    assert len(template.branches) == 2                  # int and double instantiation merged
    assert [b.tests for b in template.branches] == [1, 0]
    assert 6 in by_code(coverage)["throws"].lines
    assert 7 not in by_code(coverage)["throws"].lines


def test_two_functions_on_one_line_keep_their_own_branches():
    source = ("int a(int x) { return x ? 1 : 2; } int b(int x) { if (x) return 3; return 4; }\n")
    _, coverage = measure("c", source, int_contract("a", "b"), [case("a", "a", [1], 1)])
    assert_measured(coverage)
    assert coverage.lines_total == 1
    # gcc may compile the ternary of `a` without a jump, `b` keeps its two outcomes
    assert coverage.branches_total >= 2
    assert len(set(branches(coverage))) == coverage.branches_total


# --------------------------------------------------------------------------- abnormal ends

ENDS = """\
#include <assert.h>
#include <stdlib.h>
int crash(int x) {
    volatile int *p = 0;
    if (x) {
        *p = 1;
        x += 2;
    }
    return x;
}
int divide(int x) {
    volatile int zero = 0;
    x = x / zero;
    return x + 1;
}
int aborts(int x) {
    if (x) abort();
    return 0;
}
int asserts(int x) {
    assert(x == 0);
    return 0;
}
int exits(int x) {
    if (x) exit(3);
    return 0;
}
int quits(int x) {
    if (x) _Exit(3);
    return 0;
}
int spins(int x) {
    volatile int forever = x;
    while (forever) { }
    return x;
}
int noisy(int x) {
    while (x) puts("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx");
    return x;
}
"""
ENDS = "#include <stdio.h>\n" + ENDS
NAMES = ["crash", "divide", "aborts", "asserts", "exits", "quits", "spins", "noisy"]


@pytest.mark.parametrize("language", BOTH)
def test_abnormal_ends(language):
    cases = [case(name, name, [1], error=True) for name in NAMES]
    report, coverage = measure(language, ENDS, int_contract(*NAMES), cases, limit=1.0)
    assert coverage.status == s.CoverageStatus.PARTIAL, coverage
    found = by_code(coverage)
    states = {name: found[name].state for name in NAMES}
    assert states == {
        "crash": "not_measured", "divide": "not_measured", "quits": "not_measured",
        "spins": "not_measured", "noisy": "not_measured",
        "aborts": "measured", "asserts": "measured", "exits": "measured",
    }, [(c.code, c.state, c.reason) for c in coverage.cases]
    assert all(found[name].reason for name in NAMES if states[name] == "not_measured")
    assert all(not found[name].lines for name in NAMES if states[name] == "not_measured")
    for name, text in [("aborts", "abort();"), ("asserts", "assert(x == 0);"),
                       ("exits", "exit(3);")]:
        assert line_of(ENDS, text) in found[name].lines
    # nothing after a fault, and nothing a killed or crashed case ran, is ever reported
    start, end = line_of(ENDS, "int crash(int x)"), line_of(ENDS, "int aborts(int x)")
    assert not [n for n in covered(coverage) if start <= n < end]
    assert line_of(ENDS, "return x + 1;") in all_lines(coverage)


def test_cpp_exception_leaving_noexcept_is_measured():
    source = ("#include <stdexcept>\n"
              "static void fail() noexcept { throw std::runtime_error(\"x\"); }\n"
              "int f(int x) {\n"
              "    if (x) fail();\n"
              "    return 0;\n"
              "}\n")
    _, coverage = measure("cpp", source, int_contract("f"), [case("t", "f", [1], error=True)])
    assert_measured(coverage)
    assert 4 in covered(coverage) and 5 not in covered(coverage)


@pytest.mark.parametrize("language", BOTH)
def test_totals_are_complete_when_nothing_could_be_measured(language):
    source = ("int crash(int x) {\n"
              "    volatile int *p = 0;\n"
              "    if (x) *p = 1;\n"
              "    return x;\n"
              "}\n")
    _, coverage = measure(language, source, int_contract("crash"),
                          [case("segv", "crash", [1], error=True)])
    assert coverage.status == s.CoverageStatus.PARTIAL
    assert all_lines(coverage) == [1, 2, 3, 4]
    assert (coverage.lines_covered, coverage.branches_covered) == (0, 0)
    assert coverage.branches_total == 2


@pytest.mark.parametrize("language", BOTH)
def test_unfilled_skeleton_is_measured(language):
    ct = int_contract("todo")
    source = CppRunner(language).generate_skeleton(ct)
    report, coverage = measure(language, source, ct, [case("t", "todo", [1], 0)])
    assert report.results[0].message == "Not implemented"
    assert_measured(coverage)
    assert line_of(source, "UTEST_NOT_IMPLEMENTED(); /* TODO */") in covered(coverage)
    assert line_of(source, "return 0;") not in covered(coverage)


# ----------------------------------------------------------------------- whole-report cases

@pytest.mark.parametrize("language", BOTH)
def test_blocked_cases_do_not_lower_the_status(language):
    cases = [case("ok", "absolute", [1], 1), case("bad", "absolute", ["x"], 1),
             case("gone", "nope", [], 1)]
    _, coverage = measure(language, IF_ELSE, int_contract("absolute"), cases)
    assert_measured(coverage)
    assert [c.state for c in coverage.cases] == ["measured", "not_measured", "not_measured"]


@pytest.mark.parametrize("language", BOTH)
@pytest.mark.parametrize("source", ["int absolute(int x) { return x }", "int other;"])
def test_no_coverage_without_a_successful_build(language, source):
    _, coverage = measure(language, source, int_contract("absolute"),
                          [case("a", "absolute", [1], 1)])
    assert coverage.status == s.CoverageStatus.NOT_MEASURED
    assert coverage.message and not coverage.lines and not coverage.cases


@pytest.mark.parametrize("language", BOTH)
def test_budget_zero_measures_nothing_but_knows_the_totals(language, monkeypatch):
    monkeypatch.setenv("UTEST_COVERAGE_BUDGET_S", "0")
    cases = [case("a", "absolute", [1], 1), case("b", "absolute", [-1], 1)]
    _, coverage = measure(language, IF_ELSE, int_contract("absolute"), cases)
    assert coverage.status == s.CoverageStatus.PARTIAL
    assert [(c.state, c.reason) for c in coverage.cases] == [
        ("not_measured", "hết thời gian đo")] * 2
    assert (coverage.lines_total, coverage.lines_covered) == (4, 0)


def test_no_test_cases():
    _, coverage = measure("c", IF_ELSE, int_contract("absolute"), [])
    assert coverage.status == s.CoverageStatus.NOT_MEASURED
    assert coverage.lines_total == 4


def test_state_does_not_leak_between_cases_or_runs():
    cases = [case("neg", "absolute", [-1], 1), case("pos", "absolute", [1], 1)]
    ct = int_contract("absolute")
    for _ in range(2):
        _, coverage = measure("c", IF_ELSE, ct, cases)
        assert {line.line: line.count for line in coverage.lines} == {1: 2, 2: 2, 3: 1, 5: 1}


def test_source_with_bom_crlf_and_odd_module_name():
    ct = int_contract("absolute")
    ct.module = "Tính toán"
    source = "\ufeff" + IF_ELSE.replace("\n", "\r\n")
    _, coverage = measure("cpp", source, ct, [case("a", "absolute", [1], 1)])
    assert_measured(coverage)
    assert all_lines(coverage) == [1, 2, 3, 5]


# ------------------------------------------------------------------- failures and cleanup

@pytest.mark.parametrize("source", [IF_ELSE, "int absolute(int x) { while (x) { } return x; }"])
def test_temp_dir_is_removed(source, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    measure("c", source, int_contract("absolute"), [case("a", "absolute", [1], 1)], limit=0.5)
    assert list(tmp_path.iterdir()) == []


def test_non_ascii_temp_folder(tmp_path, monkeypatch):
    unicode_temp = tmp_path / "thử Đỗ"
    unicode_temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(unicode_temp))
    monkeypatch.setattr("runner.cpp_runner.DATA_TEMP_ROOT", tmp_path / "ascii")
    report, coverage = measure("cpp", IF_ELSE, int_contract("absolute"),
                               [case("a", "absolute", [1], 1)])
    assert report.compile_ok, report.compile_output
    assert_measured(coverage)
    assert list((tmp_path / "ascii").iterdir()) == []


def passing_run(language="c"):
    runner = CppRunner(language)
    ct = int_contract("absolute")
    cases = [case("a", "absolute", [1], 1)]
    return runner, ct, cases, runner.run(IF_ELSE, ct, cases)


def test_unsupported_keep_flags_are_dropped_with_a_note(monkeypatch):
    monkeypatch.setattr(cpp_coverage, "_KEEP_FLAGS", ["-fno-such-option"])
    runner, ct, cases, report = passing_run()
    coverage = runner.measure_coverage(IF_ELSE, ct, cases, report)
    assert_measured(coverage)
    assert cpp_coverage._KEEP_NOTE in coverage.message


def test_failing_build_is_unavailable(monkeypatch):
    runner, ct, cases, report = passing_run()
    coverage = runner.measure_coverage("int absolute(int x) { return x }", ct, cases, report)
    assert coverage.status == s.CoverageStatus.UNAVAILABLE
    assert "error" in coverage.message


@pytest.mark.parametrize("target, replacement", [
    ("runner.cpp_runner._find_compiler", lambda name: None),
    ("runner.cpp_coverage.shutil.which", lambda *args, **kwargs: None),
    ("runner.cpp_coverage.parse_gcov", lambda data, name: data["missing"]),
])
def test_tool_problems_are_unavailable(target, replacement, monkeypatch):
    runner, ct, cases, report = passing_run()
    monkeypatch.setattr(target, replacement)
    coverage = runner.measure_coverage(IF_ELSE, ct, cases, report)
    assert coverage.status == s.CoverageStatus.UNAVAILABLE, coverage
    assert coverage.message


# --------------------------------------------------------------------------------- parsing

def entry(line, count, function, *branches_):
    return {"line_number": line, "count": count, "function_name": function,
            "branches": list(branches_)}


def edge(count, fallthrough=False, throw=False):
    return {"count": count, "fallthrough": fallthrough, "throw": throw}


def function_record(name, start_line, column, demangled=None):
    return {"name": name, "demangled_name": demangled or name, "start_line": start_line,
            "start_column": column}


def test_parse_gcov():
    data = {"files": [
        {"file": "other.h", "functions": [], "lines": [entry(1, 9, "x")]},
        {"file": "mod.cpp", "functions": [
            function_record("int_t", 1, 5), function_record("double_t", 1, 5),
            function_record("second", 1, 40),
            function_record("utest_user_main", 9, 5),
            function_record("lambda", 9, 20, "utest_user_main::{lambda()#1}::operator()() const"),
        ], "lines": [
            entry(1, 2, "second", edge(7, True), edge(8)),
            entry(1, 1, "int_t", edge(1, True), edge(0)),
            entry(1, 3, "double_t", edge(2, True), edge(4)),
            # a decision, then a call that may throw (both of its edges go)
            entry(2, 5, "second", edge(3, True), edge(2), edge(5, True), edge(0, throw=True),
                  edge(0, throw=True)),
            entry(9, 1, "utest_user_main", edge(1)),
            entry(10, 1, "lambda"),
        ]},
    ]}
    lines, taken = cpp_coverage.parse_gcov(data, "mod.cpp")
    assert lines == {1: 6, 2: 5}
    assert taken == {"1:0": 3, "1:1": 4, "1:2": 7, "1:3": 8, "2:0": 3, "2:1": 2}


def test_parse_gcov_accepts_windows_paths_and_ignores_other_files():
    data = {"files": [{"file": "C:\\tmp\\mod.c", "functions": [], "lines": [entry(3, 0, "f")]},
                      {"file": "utest_unit.c", "functions": [], "lines": [entry(8, 1, "g")]}]}
    assert cpp_coverage.parse_gcov(data, "mod.c") == ({3: 0}, {})


def test_coverage_cases_do_not_share_a_working_folder():
    source = ('#include <stdio.h>\n#include <stdint.h>\n'
              'int32_t f(void){\n  FILE* x = fopen("x.txt","r");\n  if (x) { fclose(x); return 1; }\n'
              '  x = fopen("x.txt","w"); fputs("a", x); fclose(x);\n  return 0;\n}\n')
    ct = contract(func("f"))
    cases = [case("A", "f", [], 0), case("B", "f", [], 0)]
    report, coverage = measure("c", source, ct, cases)
    assert [r.status.value for r in report.results] == ["PASS", "PASS"]
    assert {line.line: line.tests for line in coverage.lines}[6] == 2   # both cases create the file
