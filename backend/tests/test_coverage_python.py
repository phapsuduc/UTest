"""Coverage: the shared module (runner.coverage_common) and the Python implementation."""
import dis
import json
from pathlib import Path

import pytest

from core import schema
from core.schema import CoverageStatus, RunReport, Status
from runner import coverage_common as common
from runner import limits, python_coverage
from runner import python_runner as engine
from runner.python_runner import PythonRunner

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def one_function(params=(("a", "int32"),), returns="int32", name="f"):
    return schema.Contract(module="m", functions=[schema.FunctionSpec(
        name=name, params=[schema.Param(name=n, type=t) for n, t in params],
        returns=schema.Returns(type=returns))])


def case(*inputs, code=None, kind="value", value=0, function="f", id=None):
    return schema.TestCase(
        id=id, code=code or "TC_" + "_".join(map(str, inputs)), title="t", function=function,
        inputs=list(inputs), expected=schema.Expected(kind=kind, value=value))


def measure(source, cases, contract=None, time_limit_s=2.0):
    """Normal run, then coverage; the coverage pass must leave the run report alone."""
    runner, contract = PythonRunner(), contract or one_function()
    report = runner.run(source, contract, cases, time_limit_s)
    before = report.model_dump()
    coverage = runner.measure_coverage(source, contract, cases, report, time_limit_s)
    assert report.model_dump() == before
    json.dumps(coverage.model_dump(mode="json"), allow_nan=False)
    return coverage


def covered_lines(coverage):
    return [line.line for line in coverage.lines if line.tests]


def all_lines(coverage):
    return [line.line for line in coverage.lines]


def outcomes(coverage):
    """{branch id: number of test cases that took it}"""
    return {branch.id: branch.tests for line in coverage.lines for branch in line.branches}


def totals(coverage):
    return (coverage.lines_covered, coverage.lines_total,
            coverage.branches_covered, coverage.branches_total)


IF_ELSE = """def f(a):
    if a > 0:
        r = 1
    else:
        r = -1
    return r
"""


# ----------------------------------------------------------------------- basic figures

def test_one_case_covers_one_side():
    coverage = measure(IF_ELSE, [case(5, id=7)])
    assert coverage.status == CoverageStatus.MEASURED, coverage.message
    assert coverage.tool == "python 3.12 sys.monitoring" and coverage.message == ""
    assert all_lines(coverage) == [1, 2, 3, 5, 6]
    assert covered_lines(coverage) == [1, 2, 3, 6]
    assert outcomes(coverage) == {"2:0": 0, "2:1": 1}          # 2:1 = the condition held
    assert totals(coverage) == (4, 5, 1, 2)
    assert all(line.count is None for line in coverage.lines)
    (only,) = coverage.cases
    assert (only.test_case_id, only.code, only.state, only.reason) == (7, "TC_5", "measured", "")
    assert only.lines == only.unique_lines == [1, 2, 3, 6]
    assert only.branches == only.unique_branches == ["2:1"]
    assert coverage.duration_ms > 0


def test_two_cases_reach_full_coverage_with_unique_contributions():
    coverage = measure(IF_ELSE, [case(5), case(-5), case(7)])
    assert totals(coverage) == (5, 5, 2, 2)
    assert outcomes(coverage) == {"2:0": 1, "2:1": 2}
    assert {line.line: line.tests for line in coverage.lines} == {1: 3, 2: 3, 3: 2, 5: 1, 6: 3}
    positive, negative, other = coverage.cases
    assert (negative.unique_lines, negative.unique_branches) == ([5], ["2:0"])
    assert positive.unique_lines == positive.unique_branches == []
    assert other.unique_lines == other.unique_branches == []


def test_samples(tmp_path):
    contract = schema.Contract.model_validate_json(
        (SAMPLES / "tinh_toan.contract.json").read_text(encoding="utf-8"))
    cases = [schema.TestCase.model_validate(c) for c in
             json.loads((SAMPLES / "tinh_toan.testcases.json").read_text(encoding="utf-8"))]
    source = (SAMPLES / "tinh_toan.py").read_text(encoding="utf-8")
    coverage = measure(source, cases, contract)
    assert coverage.status == CoverageStatus.MEASURED
    assert totals(coverage) == (6, 6, 2, 2)


def test_function_never_called_is_not_covered_but_its_def_line_is():
    coverage = measure("def f(a):\n    return a\n\ndef unused(a):\n    return a\n", [case(1)])
    assert all_lines(coverage) == [1, 2, 4, 5]
    assert covered_lines(coverage) == [1, 2, 4]
    assert coverage.branches_total == 0 and coverage.branches_covered == 0


# --------------------------------------------------------------------------- decisions

def branch_result(body, *inputs, params=(("a", "int32"),)):
    source = "def f(" + ", ".join(n for n, _ in params) + "):\n" + body
    rows = inputs if len(params) > 1 else [(v,) for v in inputs]
    coverage = measure(source, [case(*row) for row in rows], one_function(params))
    assert coverage.status == CoverageStatus.MEASURED, coverage.message
    return {identifier: tests > 0 for identifier, tests in outcomes(coverage).items()}


@pytest.mark.parametrize("inputs, expected", [
    ((0,), {"2:0": True, "2:1": False}),            # never entered
    ((3,), {"2:0": True, "2:1": True}),             # entered and left
])
def test_while_has_two_outcomes_although_compiled_twice(inputs, expected):
    assert branch_result("    while a > 0:\n        a -= 1\n    return a\n", *inputs) == expected


def test_while_that_is_entered_but_never_left_by_its_condition():
    body = "    while a > 0:\n        return 1\n    return 0\n"
    assert branch_result(body, 3) == {"2:0": False, "2:1": True}


@pytest.mark.parametrize("n, expected", [(0, [True, False]), (2, [True, True])])
def test_for_loop(n, expected):
    body = "    for i in range(a):\n        pass\n    return a\n"
    assert list(branch_result(body, n).values()) == expected


def test_for_loop_left_by_break_never_took_the_exit():
    body = "    for i in range(a):\n        break\n    return a\n"
    assert branch_result(body, 3) == {"2:0": False, "2:1": True}


def test_for_over_a_generator():
    source = ("def g(n):\n    yield from range(n)\n"
              "def f(a):\n    for i in g(a):\n        pass\n    return a\n")
    assert outcomes(measure(source, [case(2)])) == {"4:0": 1, "4:1": 1}


@pytest.mark.parametrize("keyword", ["and", "or"])
def test_each_operand_is_a_branch(keyword):
    body = f"    if a > 0 {keyword} b > 0:\n        return 1\n    return 0\n"
    params = (("a", "int32"), ("b", "int32"))
    every = branch_result(body, (1, 1), (1, 0), (0, 1), (0, 0), params=params)
    assert every == dict.fromkeys(["2:0", "2:1", "2:2", "2:3"], True)
    # short circuit: with this one input the second operand is not evaluated at all
    first = (0, 1) if keyword == "and" else (1, 0)
    one = branch_result(body, first, params=params)
    assert sum(one.values()) == 1 and not one["2:2"] and not one["2:3"]


def test_not_and_nested_boolean_operators():
    body = "    if not (a > 0 or a < -5):\n        return 1\n    return 0\n"
    assert all(branch_result(body, 1, -9, 0).values())
    assert sum(branch_result(body, 1).values()) == 1


@pytest.mark.parametrize("inputs, held, failed", [
    ([60], False, True),            # passes the first comparison only: the condition is false
    ([-1], False, True),
    ([10], True, False),
    ([10, 60], True, True),
])
@pytest.mark.parametrize("body", [
    "    if 0 < a < 50:\n        return 1\n    return 0\n",
    "    return 1 if 0 < a < 50 else 0\n",
    "    return len([1 for _ in [0] if 0 < a < 50])\n",
])
def test_chained_comparison_is_one_decision_and_never_over_reported(body, inputs, held, failed):
    found = branch_result(body, *inputs)
    chain = list(found)[-2:]        # the comprehension also has its loop, listed first
    assert [found[chain[0]], found[chain[1]]] == [failed, held], found


def test_longer_chain_in_a_while_loop():
    body = "    while 0 < a < 5 < 9:\n        a += 1\n    return a\n"
    assert branch_result(body, 7) == {"2:0": True, "2:1": False}
    assert branch_result(body, 3) == {"2:0": True, "2:1": True}


def test_chained_comparison_as_a_value_is_not_a_branch():
    body = "    ok = 0 < a < 50\n    if (0 < a < 50) == ok:\n        return 1\n    return 0\n"
    assert list(branch_result(body, 5)) == ["3:0", "3:1"]


@pytest.mark.parametrize("expression", [
    "len([a or a or a])", "[a > 0 and a < 9 and a][0]", "max(a or 1, 2)",
])
def test_boolean_values_inside_a_condition_are_not_branches(expression):
    body = f"    if {expression}:\n        return 1\n    return 0\n"
    assert list(branch_result(body, 5)) == ["2:0", "2:1"]       # the `if` itself, nothing else


def test_loop_over_a_boolean_expression_is_still_a_loop():
    body = "    for i in a and [1, 2]:\n        pass\n    return a\n"
    assert branch_result(body, 5) == {"2:0": True, "2:1": True}


@pytest.mark.parametrize("test, given, held", [
    ("x is None", "None", True), ("x is None", "1", False),
    ("x is not None", "1", True), ("x is not None", "None", False),
])
def test_none_tests(test, given, held):
    body = f"    x = None if a else 1\n    if {test}:\n        return 1\n    return 0\n"
    found = branch_result(body, 1 if given == "None" else 0)
    # documented: for `is None` the odd outcome means "the condition did not hold"
    odd = held if "not" in test else not held
    assert (found["3:0"], found["3:1"]) == (not odd, odd)


def test_ternary_and_comprehension_condition():
    body = "    xs = [i for i in range(a) if i % 2]\n    return 1 if xs else 0\n"
    full = branch_result(body, 0, 4)
    assert list(full) == ["2:0", "2:1", "2:2", "2:3", "3:0", "3:1"] and all(full.values())


@pytest.mark.parametrize("subject, taken", [
    ("[1, 2]", {"3:1"}),                    # matches the shape
    ("[1, 2, 3]", {"3:0"}),                 # a sequence of the wrong length: only "no match"
    ("5", {"3:0"}),
])
def test_match_sequence_pattern_is_not_over_reported(subject, taken):
    source = (f"def f(a):\n    match {subject}:\n        case [x, y]:\n            return 1\n"
              "        case _:\n            return 0\n")
    coverage = measure(source, [case(0)])
    assert {i for i, tests in outcomes(coverage).items() if tests} == taken


def test_match_literals_and_guard():
    source = ("def f(a):\n    match a:\n        case 1 | 2:\n            return 1\n"
              "        case x if x > 10:\n            return 2\n        case _:\n"
              "            return 3\n")
    partial = measure(source, [case(1), case(20)])
    assert covered_lines(partial) == [1, 2, 3, 4, 5, 6]
    assert partial.branches_total == 6 and partial.branches_covered < 6
    full = measure(source, [case(1), case(2), case(20), case(5)])
    assert totals(full) == (8, 8, 6, 6)


@pytest.mark.parametrize("body", [
    "    with open(__file__):\n        pass\n    return a\n",
    "    try:\n        return a\n    except (ValueError, TypeError):\n        return 0\n",
    "    assert a > 0, 'x'\n    return a\n",
    "    b = a > 0 and a < 9\n    c = b or a\n    return c\n",
    "    return 0 < a < 9\n",
    "    while True:\n        return a\n",
])
def test_constructs_without_a_decision_have_no_branch(body):
    assert branch_result(body, 1) == {}


def test_long_jumps_are_still_recognised():
    """Jumps over more than 255 instructions get an EXTENDED_ARG prefix."""
    filler = "".join(f"        x{i} = x + {i}\n" for i in range(300))
    source = ("def f(a):\n    x = 0\n    for i in range(a):\n      if x > 1:\n"
              f"{filler}      x += 1\n    return x\n")
    function = compile(source, "m", "exec").co_consts[0]
    names = {instruction.opname for instruction in dis.get_instructions(function)}
    assert "EXTENDED_ARG" in names                  # otherwise this test proves nothing
    coverage = measure(source, [case(0), case(3)])
    assert coverage.status == CoverageStatus.MEASURED
    assert coverage.lines_covered == coverage.lines_total
    assert (coverage.branches_covered, coverage.branches_total) == (4, 4)


def test_threads_are_covered():
    source = ("import threading\ndef work(out, a):\n    if a:\n        out.append(a)\n"
              "def f(a):\n    out = []\n    t = threading.Thread(target=work, args=(out, a))\n"
              "    t.start()\n    t.join()\n    return len(out)\n")
    coverage = measure(source, [case(1, value=1)])
    assert coverage.lines_covered == coverage.lines_total
    assert outcomes(coverage) == {"3:0": 0, "3:1": 1}


def test_crlf_bom_and_other_files_are_not_mixed_in():
    source = "\ufeffimport dataclasses\r\ndef f(a):\r\n    dataclasses.asdict\r\n    return a\r\n"
    coverage = measure(source, [case(1)])
    assert all_lines(coverage) == covered_lines(coverage) == [1, 2, 3, 4]


def test_file_too_big_for_the_output_limit_is_still_analysed():
    functions, per_function = 200, 50      # many small functions: one huge one compiles slowly
    body = "    if a and a and a and a: a += 0\n" * per_function + "    return a\n"
    source = "".join(f"def g{i}(a):\n{body}" for i in range(functions)) + "f = g0\n"
    coverage = measure(source, [case(1, value=1)], time_limit_s=10.0)
    assert coverage.status == CoverageStatus.MEASURED, coverage.message
    spans = 4 * per_function * functions
    assert coverage.branches_total == 2 * spans
    assert len(json.dumps([[1000, 20, 1000, 21, False]] * spans)) > limits.TEST_LIMITS.output_bytes


# ------------------------------------------------------------------- how cases ended

LOOPS = """def f(a):
    if a == 0:
        while True:
            pass
    return a
"""


def test_timeout_keeps_what_ran_and_is_partial():
    coverage = measure(LOOPS, [case(0), case(1, value=1)], time_limit_s=1.0)
    assert coverage.status == CoverageStatus.PARTIAL
    assert coverage.message.startswith("1/2 test case không đo được đầy đủ")
    looping, fine = coverage.cases
    assert (looping.state, fine.state) == ("partial", "measured")
    assert "quá thời gian" in looping.reason
    assert looping.lines[:3] == [1, 2, 3] and 5 not in looping.lines
    assert totals(coverage)[:2] == (len(covered_lines(coverage)), 5)
    assert 5 in fine.lines


@pytest.mark.parametrize("body, reason", [
    ("while True: print('x' * 1000)", "vượt giới hạn output"),
    ("keep = []\n    while True: keep.append(bytearray(1 << 20))", "vượt giới hạn bộ nhớ"),
])
def test_other_limits_are_partial_with_data(body, reason):
    coverage = measure(f"def f(a):\n    {body}\n", [case(1)])
    (only,) = coverage.cases
    assert (coverage.status, only.state) == (CoverageStatus.PARTIAL, "partial"), coverage.message
    assert reason in only.reason and 2 in only.lines


@pytest.mark.parametrize("crash", ["os.abort()", "os._exit(3)", "raise ValueError('x')"])
def test_crash_keeps_the_records_up_to_it(crash):
    source = f"import os\ndef f(a):\n    if a:\n        {crash}\n    return a\n"
    coverage = measure(source, [case(1, kind="error")])
    assert coverage.status == CoverageStatus.MEASURED
    assert covered_lines(coverage) == [1, 2, 3, 4]
    assert outcomes(coverage) == {"3:0": 0, "3:1": 1}


def test_time_limits_follow_the_table(monkeypatch):
    seen = {}
    real = engine._run_driver

    def spy(root, tag, job, timeout_s):
        seen[tag] = timeout_s
        return real(root, tag, job, timeout_s)

    runner, contract = PythonRunner(), one_function()
    cases = [case(0), case(1, value=1)]
    report = runner.run(LOOPS, contract, cases, 0.8)
    monkeypatch.setattr(engine, "_run_driver", spy)
    runner.measure_coverage(LOOPS, contract, cases, report, 0.8)
    assert (seen["case0"], seen["case1"]) == (0.8, 8.0)


def test_blocked_cases_are_listed_but_do_not_lower_the_status():
    contract = one_function((("a", "uint8"),))
    coverage = measure(IF_ELSE, [case(5), case(300), case(1, function="g")], contract)
    assert coverage.status == CoverageStatus.MEASURED, coverage.message
    assert [c.state for c in coverage.cases] == ["measured", "not_measured", "not_measured"]
    assert "BLOCKED" in coverage.cases[1].reason and coverage.cases[1].lines == []


@pytest.mark.parametrize("cases", [[], [case(300)]])
def test_nothing_runnable_is_not_measured(cases):
    coverage = measure(IF_ELSE, cases, one_function((("a", "uint8"),)))
    assert coverage.status == CoverageStatus.NOT_MEASURED
    assert coverage.lines_total == 5 and coverage.lines_covered == 0


@pytest.mark.parametrize("source", ["def f(a)\n    pass", "x = 1 / 0", "def g(a): return a"])
def test_code_that_did_not_load_is_not_measured(source):
    coverage = measure(source, [case(1)])
    assert coverage.status == CoverageStatus.NOT_MEASURED and coverage.message
    assert coverage.cases == [] and coverage.lines == []


def test_budget_zero_measures_nothing(monkeypatch):
    monkeypatch.setenv(common.BUDGET_VARIABLE, "0")
    coverage = measure(IF_ELSE, [case(5), case(-5)])
    assert coverage.status == CoverageStatus.PARTIAL
    assert [(c.state, c.reason) for c in coverage.cases] == [
        ("not_measured", common.BUDGET_REASON)] * 2
    assert totals(coverage) == (0, 5, 0, 2)       # the totals are still complete


def test_other_python_versions_are_refused(monkeypatch):
    monkeypatch.setattr(python_coverage, "SUPPORTED_VERSION", (3, 99))
    coverage = measure(IF_ELSE, [case(5)])
    assert coverage.status == CoverageStatus.UNAVAILABLE and "3.99" in coverage.message


def test_failure_of_the_analysis_is_reported_not_raised(monkeypatch):
    runner, contract, cases = PythonRunner(), one_function(), [case(5)]
    report = runner.run(IF_ELSE, contract, cases)

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(engine, "_run_driver", broken)
    coverage = runner.measure_coverage(IF_ELSE, contract, cases, report)
    assert coverage.status == CoverageStatus.UNAVAILABLE and "disk full" in coverage.message


def test_one_case_that_cannot_be_measured_does_not_lose_the_others(monkeypatch):
    real = engine._run_driver

    def broken(root, tag, job, timeout_s):
        if tag == "case0":
            raise OSError("boom")
        return real(root, tag, job, timeout_s)

    runner, contract, cases = PythonRunner(), one_function(), [case(5), case(-5)]
    report = runner.run(IF_ELSE, contract, cases)
    monkeypatch.setattr(engine, "_run_driver", broken)
    coverage = runner.measure_coverage(IF_ELSE, contract, cases, report)
    assert coverage.status == CoverageStatus.PARTIAL
    assert [c.state for c in coverage.cases] == ["not_measured", "measured"]
    assert "boom" in coverage.cases[0].reason


def test_dev_code_closing_every_file_does_not_disturb_the_run():
    source = "import os\ndef f(a):\n    os.closerange(3, 64)\n    return a\n"
    coverage = measure(source, [case(1, value=1)])
    assert coverage.status == CoverageStatus.MEASURED      # lines up to the close are kept
    assert {1, 2, 3} <= set(covered_lines(coverage))


# ------------------------------------------------------------- verdicts are untouched

def test_verdicts_are_identical_with_and_without_coverage():
    source = """import os, time
def f(a):
    if a == 1: raise ValueError('x')
    if a == 2:
        while True: pass
    if a == 3: os._exit(4)
    if a == 4: return 10 ** 20
    if a == 5: raise NotImplementedError
    return a
"""
    cases = [case(0), case(1, kind="error"), case(2), case(3, kind="error"), case(4),
             case(5, kind="error"), case(6, value=0), case(7, value=7)]
    runner, contract = PythonRunner(), one_function()

    def verdicts(report):
        return [(r.code, r.status, r.message, r.actual) for r in report.results]

    first = runner.run(source, contract, cases, 1.0)
    runner.measure_coverage(source, contract, cases, first, 1.0)
    second = runner.run(source, contract, cases, 1.0)
    assert verdicts(first) == verdicts(second)
    assert {r.status for r in first.results} == {Status.PASS, Status.FAIL}


# ---------------------------------------------------------------------- record files

def test_records_cut_off_or_garbled_are_ignored(tmp_path):
    ids = python_coverage._outcome_ids([[2, 4, 2, 9, False], [2, 4, 2, 9, True],
                                        [2, 1, 2, 3, False]])
    assert ids[(2, 1, 2, 3, False)] == ("2:0", "2:1")
    assert ids[(2, 4, 2, 9, False)] == ("2:2", "2:3")
    assert ids[(2, 4, 2, 9, True)] == ("2:4", "2:5")
    record = tmp_path / "r.cov"
    record.write_bytes(
        b"L 1\nL x\nrubbish\n\xff\xfe\nL 2 3\nB 2 4 2 9 POP_JUMP_IF_FALSE n\n"
        b"B 2 4 2 9 FOR_ITER j\nB 9 9 9 9 FOR_ITER j\nB 2 4 2 9 NOP n\nB 2 4\nL 3\nL 4")
    assert python_coverage._read_records(record, ids) == ({1, 3}, {"2:3", "2:4"})
    assert python_coverage._read_records(tmp_path / "missing", ids) == (set(), set())


# ---------------------------------------------------------------------- coverage_common

def run_report(language, *rows):
    return RunReport(language=language, results=[
        schema.TestResult(code=code, status=status, message=message)
        for code, status, message in rows])


@pytest.mark.parametrize("language", ["python", "c", "cpp"])
def test_plan_follows_the_table(language):
    rows = [("A", Status.PASS, ""), ("B", Status.FAIL, "Timeout"),
            ("C", Status.FAIL, limits.OUTPUT_MESSAGE), ("D", Status.FAIL, limits.MEMORY_MESSAGE),
            ("E", Status.FAIL, "Runtime error: x"), ("F", Status.BLOCKED, "Invalid test input: x"),
            ("G", Status.NOT_RUN, "")]
    cases = [case(1, code=row[0]) for row in rows] + [case(1, code="NO_RESULT")]
    plan = common.plan_cases(cases, run_report(language, *rows), 2.0)
    assert [p.index for p in plan] == list(range(8))
    assert [p.case.code for p in plan] == [c.code for c in cases]
    limited = 2.0 if language == "python" else None
    assert [p.time_limit_s for p in plan] == [20.0, limited, limited, 20.0, 20.0, None, None, None]
    assert [p.runnable for p in plan] == [True] * 5 + [False] * 3
    assert all(bool(p.reason) == (p.time_limit_s is None) for p in plan)


def test_plan_matches_results_by_code_when_the_order_differs():
    report = run_report("cpp", ("B", Status.BLOCKED, "x"), ("A", Status.PASS, ""))
    plan = common.plan_cases([case(1, code="A"), case(1, code="B")], report, 1.0)
    assert [(p.case.code, p.result.code, p.runnable) for p in plan] == [
        ("A", "A", True), ("B", "B", False)]


@pytest.mark.parametrize("text, seconds", [
    ("5", 5.0), ("0", 0.0), ("2.5", 2.5), ("-1", 60.0), ("nan", 60.0), ("inf", 60.0), ("x", 60.0),
])
def test_budget_variable(monkeypatch, text, seconds):
    monkeypatch.setenv(common.BUDGET_VARIABLE, text)
    assert common.budget_seconds() == seconds


def test_budget(monkeypatch):
    monkeypatch.delenv(common.BUDGET_VARIABLE, raising=False)
    assert common.Budget().seconds == 60.0 and not common.Budget().exhausted()
    assert common.Budget(0).exhausted()


def test_builder_with_execution_counts():
    builder = common.CoverageBuilder("gcov 9.2.0")
    # data first, totals afterwards: the order must not matter
    builder.add_case(case(1, code="A", id=1), common.MEASURED,
                     line_counts={1: 3, 2: 1, 3: 0, 99: 5},
                     branch_hits={"2:0": 3, "2:1": 0, "99:0": 1})
    builder.add_case(case(1, code="B"), common.MEASURED, line_counts={1: 2, 3: 4},
                     branch_hits=["2:0", common.branch_id(2, 10)])
    builder.add_case(case(1, code="C"), common.NOT_MEASURED, "crash", {4: 7}, ["2:2"])
    builder.declare([4, 3, 2, 1], ["2:10", "2:2", "2:0", "2:1"])
    builder.declare([5, 1], ["2:0"])
    builder.add_note("ghi chú")
    report = builder.build()

    assert report.status == CoverageStatus.PARTIAL and report.tool == "gcov 9.2.0"
    assert report.message.startswith("ghi chú; 1/3 test case")
    assert [(line.line, line.tests, line.count) for line in report.lines] == [
        (1, 2, 5), (2, 1, 1), (3, 1, 4), (4, 0, 0), (5, 0, 0)]
    assert [(b.id, b.tests) for b in report.lines[1].branches] == [
        ("2:0", 2), ("2:1", 0), ("2:2", 0), ("2:10", 1)]
    assert totals(report) == (3, 5, 2, 4)
    a, b, c = report.cases
    assert (a.test_case_id, a.lines, a.unique_lines) == (1, [1, 2], [2])
    assert (a.branches, a.unique_branches) == (["2:0"], [])
    assert (b.lines, b.unique_lines) == ([1, 3], [3])
    assert (b.branches, b.unique_branches) == (["2:0", "2:10"], ["2:10"])
    assert (c.state, c.reason, c.lines, c.branches) == ("not_measured", "crash", [], [])


def test_builder_status_and_helpers():
    builder = common.CoverageBuilder()
    builder.declare([1])
    builder.add_case(case(1), common.MEASURED, line_counts=[1])
    builder.add_case(case(2), common.NOT_MEASURED, "blocked", runnable=False)
    assert builder.build().status == CoverageStatus.MEASURED
    assert builder.build().lines[0].count is None
    assert common.CoverageBuilder().build().status == CoverageStatus.NOT_MEASURED
    with pytest.raises(ValueError):
        builder.add_case(case(1), "done")
    with pytest.raises(ValueError):
        builder.declare([], ["12"])
    assert common.unavailable("x", "t").status == CoverageStatus.UNAVAILABLE
    assert common.not_measured("y").message == "y"
    assert common.skip_reason(RunReport(language="c")) is None
    assert common.skip_reason(RunReport(language="c", compile_ok=False))
    assert common.skip_reason(RunReport(language="c", contract_ok=False))
