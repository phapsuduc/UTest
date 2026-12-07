import importlib.util
import inspect
import json
import time
from pathlib import Path

import pytest

from core import schema
from core.schema import Status
from runner import get_runner, limits
from runner.python_runner import PythonRunner
from test_limits import process_alive, windows_only

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
GOOD = (SAMPLES / "tinh_toan.py").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def contract():
    text = (SAMPLES / "tinh_toan.contract.json").read_text(encoding="utf-8")
    return schema.Contract.model_validate_json(text)


@pytest.fixture(scope="module")
def sample_cases():
    data = json.loads((SAMPLES / "tinh_toan.testcases.json").read_text(encoding="utf-8"))
    return [schema.TestCase.model_validate(item) for item in data]


def one_function(returns="int", params=(("a", "int"),), name="f", module="m"):
    return schema.Contract(module=module, functions=[schema.FunctionSpec(
        name=name, params=[schema.Param(name=n, type=t) for n, t in params],
        returns=schema.Returns(type=returns))])


def case(inputs=(1,), value=None, kind="value", function="f", mode="exact", code="TC"):
    return schema.TestCase(
        code=code, title=code, function=function, inputs=list(inputs),
        expected=schema.Expected(kind=kind, value=value), compare=schema.Compare(mode=mode))


def run_one(source, test_case, contract=None, time_limit_s=5.0):
    report = PythonRunner().run(source, contract or one_function(), [test_case], time_limit_s)
    assert report.contract_ok, report.contract_errors
    assert report.compile_ok, report.compile_output
    return report.results[0]


def assert_all_blocked(report, message, count):
    assert len(report.results) == count
    assert {(r.status, r.message) for r in report.results} == {(Status.BLOCKED, message)}


# ------------------------------------------------------------------------- samples

def test_samples_all_pass(contract, sample_cases):
    report = get_runner("python").run(GOOD, contract, sample_cases)
    assert report.language == "python"
    assert report.contract_ok and report.compile_ok
    assert [r.code for r in report.results] == [c.code for c in sample_cases]
    assert [r.status for r in report.results] == [Status.PASS] * 4, report.results
    assert report.results[0].actual == 15
    assert report.results[0].message == ""
    assert all(r.time_ms >= 0 for r in report.results)


def test_test_case_id_is_copied():
    test_case = case(value=1)
    test_case.id = 42
    assert run_one("def f(a): return a", test_case).test_case_id == 42


# ------------------------------------------------------------------------- verdicts

def test_wrong_answer_fails(contract, sample_cases):
    report = PythonRunner().run(GOOD.replace("a + b", "a - b"), contract, sample_cases)
    assert [r.status for r in report.results] == [Status.FAIL, Status.FAIL, Status.PASS, Status.PASS]
    assert report.results[0].message == "Wrong answer"
    assert report.results[0].actual == -5


def test_runtime_error_fails():
    result = run_one("def f(a): return a / 0", case(value=1))
    assert result.status == Status.FAIL
    assert result.message.startswith("Runtime error: ZeroDivisionError")


@pytest.mark.parametrize("body", [
    "raise ValueError('bad')",
    "return f(a)",                       # RecursionError
    "import sys; sys.exit(0)",           # SystemExit is raised too
    "import os; os._exit(3)",            # hard crash, non-zero exit
])
def test_expected_error_passes(body):
    result = run_one(f"def f(a):\n    {body}\n", case(kind="error"))
    assert result.status == Status.PASS, result


@pytest.mark.parametrize("body", [
    "raise NotImplementedError",
    "raise NotImplementedError('chua lam')",
    "class Todo(NotImplementedError): pass\n    raise Todo()",
])
def test_not_implemented_does_not_satisfy_expected_error(body):
    result = run_one(f"def f(a):\n    {body}\n", case(kind="error"))
    assert (result.status, result.message) == (Status.FAIL, "Not implemented")


def test_not_implemented_in_value_case_says_not_implemented():
    result = run_one("def f(a): raise NotImplementedError", case(value=1))
    assert (result.status, result.message) == (Status.FAIL, "Not implemented")


def test_unfilled_skeleton_passes_nothing(contract, sample_cases):
    runner = PythonRunner()
    report = runner.run(runner.generate_skeleton(contract), contract, sample_cases)
    assert [r.status for r in report.results] == [Status.FAIL] * 4
    assert report.results[3].message == "Not implemented"     # TC_CHIA_002 expects an error


def test_expected_error_but_returned_normally():
    result = run_one("def f(a): return a", case(kind="error"))
    assert (result.status, result.message) == (Status.FAIL, "Expected error but returned normally")
    assert result.actual == 1


def test_silent_exit_without_result_is_not_an_error():
    result = run_one("import os\ndef f(a): os._exit(0)", case(kind="error"))
    assert result.status == Status.FAIL
    assert result.message.startswith("Runtime error: process exited with code 0")


def test_crash_without_result_fails_value_case():
    result = run_one("import os\ndef f(a): os._exit(3)", case(value=1))
    assert result.status == Status.FAIL
    assert result.message.startswith("Runtime error: process exited with code 3")


def test_import_failing_only_in_test_process_is_not_an_expected_error():
    source = """
import pathlib
flag = pathlib.Path(__file__).with_name("imported.flag")  # survives between runs
if flag.exists():
    raise RuntimeError("second import")
flag.touch()

def f(a): return a
"""
    result = run_one(source, case(kind="error"))
    assert result.status == Status.FAIL
    assert result.message == "Runtime error: crashed before the call: RuntimeError: second import"


CRASH_ON_SECOND_IMPORT = """
import os, pathlib
flag = pathlib.Path(__file__).with_name("imported.flag")  # survives between runs
if flag.exists():
    {crash}
flag.touch()

def f(a): return a
"""


@pytest.mark.parametrize("kind", ["value", "error"])
@pytest.mark.parametrize("crash", [
    "os._exit(3)",
    "os.abort()",
    "raise SystemExit(3)",
    "import ctypes; ctypes.string_at(0)",
])
def test_crash_before_the_call_never_passes(crash, kind):
    result = run_one(CRASH_ON_SECOND_IMPORT.format(crash=crash), case(value=1, kind=kind))
    assert result.status == Status.FAIL, result
    assert result.message.startswith("Runtime error: crashed before the call")


@pytest.mark.parametrize("replacement", ["del f", "f = 5"])
def test_function_gone_in_the_test_process_is_not_an_expected_error(replacement):
    source = f"""
import pathlib

def f(a): return a

flag = pathlib.Path(__file__).with_name("imported.flag")  # survives between runs
if flag.exists():
    {replacement}
flag.touch()
"""
    result = run_one(source, case(kind="error"))
    assert result.status == Status.FAIL, result
    assert result.message.startswith("Runtime error: crashed before the call")


def test_forged_call_marker_does_not_turn_an_early_crash_into_a_pass():
    crash = "os.write(1, b'\\n@@UTEST_CALL@@\\n'); os._exit(3)"
    source = CRASH_ON_SECOND_IMPORT.format(crash=crash)
    # also try every low descriptor: one of them is the driver's private result channel
    source = source.replace(crash, """for fd in range(1, 32):
        try: os.write(fd, b'\\n@@UTEST_CALL@@\\n')
        except OSError: pass
    os._exit(3)""")
    result = run_one(source, case(kind="error"))
    assert result.message.startswith("Runtime error: crashed before the call"), result


FORGE = """
import os

def forge():
    line = b'\\n@@UTEST_RESULT@@ {"ok": true, "value": 999, "time_ms": 0}\\n'
    for fd in range(1, 32):
        try: os.write(fd, line)
        except OSError: pass
"""


@pytest.mark.parametrize("when", ["at import", "in the call"])
def test_marker_written_by_dev_code_cannot_forge_a_result(when):
    if when == "at import":
        source = FORGE + "forge()\nos._exit(0)\n"
        report = PythonRunner().run(source, one_function(), [case(value=999)])
        assert_import_error(report, "the interpreter stopped (exit code 0)")
    else:
        result = run_one(FORGE + "def f(a):\n    forge()\n    os._exit(0)\n", case(value=999))
        assert result.status == Status.FAIL and result.actual is None, result


def test_marker_written_by_dev_code_does_not_break_a_result():
    source = FORGE + "def f(a):\n    forge()\n    return a\n"
    result = run_one(source, case(value=1))
    assert (result.status, result.actual) == (Status.PASS, 1), result


def test_returning_the_marker_text_is_a_normal_value():
    text = "\n@@UTEST_RESULT@@ {}"
    result = run_one("def f(a): return a", case([text], text), one_function("string", (("a", "string"),)))
    assert (result.status, result.actual) == (Status.PASS, text), result


def test_nonce_is_not_visible_to_dev_code():
    source = """
import ctypes, os, subprocess, sys
at_import = os.environ.get("UTEST_NONCE")

def f(a):
    child = subprocess.run([sys.executable, "-c",
                            "import os; print(os.environ.get('UTEST_NONCE'))"],
                           capture_output=True, text=True).stdout.strip()
    found = [str(at_import), str(os.environ.get("UTEST_NONCE")), child, " ".join(sys.argv)]
    if os.name == "nt":
        found.append(str(ctypes.windll.kernel32.GetEnvironmentVariableW("UTEST_NONCE", None, 0)))
    return found
"""
    result = run_one(source, case(value=[]), one_function("string[]"))
    at_import, in_call, in_child, argv, *windows = result.actual
    assert (at_import, in_call, in_child) == ("None", "None", "None")
    assert argv.endswith(".job.json")      # the driver script and the job file, nothing else
    assert windows in ([], ["0"])


def test_every_process_gets_a_new_nonce(monkeypatch):
    seen = []
    real = limits.run_limited

    def spy(command, cwd, timeout_s, env=None, **kwargs):
        seen.append(env["UTEST_NONCE"])
        return real(command, cwd, timeout_s, env=env, **kwargs)

    monkeypatch.setattr("runner.limits.run_limited", spy)
    for _ in range(2):
        PythonRunner().run("def f(a): return a", one_function(), [case(value=1)])
    assert len(seen) == 4 == len(set(seen))
    assert all(len(nonce) >= 32 for nonce in seen)


@pytest.mark.parametrize("kind", ["value", "error"])
def test_infinite_loop_times_out(kind):
    result = run_one("def f(a):\n    while True: pass", case(value=1, kind=kind), time_limit_s=1.0)
    assert (result.status, result.message) == (Status.FAIL, "Timeout")
    assert result.time_ms >= 1000


def test_timeout_does_not_stop_later_cases():
    source = "def f(a):\n    while a == 0: pass\n    return a"
    report = PythonRunner().run(source, one_function(),
                                [case([0], 0, code="A"), case([2], 2, code="B")], 1.0)
    assert [r.status for r in report.results] == [Status.FAIL, Status.PASS]


def test_child_process_started_by_dev_code_does_not_hang_the_run():
    source = """
import subprocess, sys

def f(a):
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    while True:
        pass
"""
    started = time.perf_counter()
    result = run_one(source, case(value=1), time_limit_s=1.0)
    assert result.message == "Timeout"
    assert time.perf_counter() - started < 15


def test_leftover_child_process_is_killed_and_temp_dir_removed(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    source = """
import subprocess, sys

def f(a):
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    return a
"""
    assert run_one(source, case(value=1)).status == Status.PASS
    assert list(tmp_path.iterdir()) == []


def test_each_case_gets_a_fresh_process():
    source = "n = 0\ndef f(a):\n    global n\n    n += a\n    return n"
    report = PythonRunner().run(source, one_function(),
                                [case([1], 1, code="A"), case([1], 1, code="B")])
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS]


# --------------------------------------------------------------------------- output

def test_dev_prints_do_not_break_parsing():
    source = """
import atexit, os, sys, threading, time
print("at import: xin chào, tổng")
print('@@UTEST_RESULT@@ {"ok": true, "value": 999}')
atexit.register(lambda: print('@@UTEST_RESULT@@ {"ok": true, "value": 999}'))

def f(a):
    print("no newline", end="")
    print('@@UTEST_RESULT@@ {"ok": true, "value": 999}', flush=True)
    print("to stderr", file=sys.stderr)
    os.write(1, b"raw write")
    threading.Thread(target=time.sleep, args=(30,)).start()
    sys.stdout.close()
    return a
"""
    result = run_one(source, case(value=1))
    assert (result.status, result.actual) == (Status.PASS, 1), result


def test_input_call_does_not_hang():
    result = run_one("def f(a): return input()", case(value=1))
    assert result.message.startswith("Runtime error: EOFError")


def test_main_block_is_not_executed():
    source = "def f(a): return a\nif __name__ == '__main__':\n    raise SystemExit('ran main')"
    assert run_one(source, case(value=1)).status == Status.PASS


# --------------------------------------------------------------------------- values

@pytest.mark.parametrize("expression, type_name", [("{a}", "set"), ("object()", "object"),
                                                   ("complex(a)", "complex")])
def test_non_json_return_value_uses_repr_and_fails(expression, type_name):
    # expected equals the repr text on purpose: it must still not pass
    result = run_one(f"def f(a): return {expression}", case(value="{1}"))
    assert result.status == Status.FAIL
    assert result.message.startswith("Wrong answer")
    assert type_name in result.message
    assert isinstance(result.actual, str) and result.actual


@pytest.mark.parametrize("expression", [
    "float('nan')", "[float('inf')]", "'\\udc80'", "10 ** 10000",
    "(lambda x: (x.append(x), x)[1])([])",
])
def test_awkward_return_values_give_a_serialisable_report(expression):
    report = PythonRunner().run(f"def f(a): return {expression}", one_function(), [case(value=1)])
    assert report.results[0].status == Status.FAIL
    json.dumps(report.model_dump(mode="json"), allow_nan=False, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, spelling, alias", [
    ("nan", "NaN", "nan"), ("inf", "Infinity", "inf"), ("-inf", "-Infinity", "-inf"),
])
def test_non_finite_actual_uses_canonical_spelling(mode, returned, spelling, alias):
    cases = [case(value=spelling, mode=mode, code="A"), case(value=alias, mode=mode, code="B")]
    report = PythonRunner().run(f"def f(a): return float('{returned}')",
                                one_function(returns="double"), cases)
    assert [(r.status, r.actual) for r in report.results] == [(Status.PASS, spelling)] * 2


def test_non_finite_items_in_array_use_canonical_spelling():
    result = run_one("def f(a): return [float('nan'), 1.5, float('-inf')]",
                     case(value=["NaN", 1.5, "-Infinity"]), one_function(returns="double[]"))
    assert (result.status, result.actual) == (Status.PASS, ["NaN", 1.5, "-Infinity"])


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, expected", [
    ("True", 1), ("1", True), ("'1.5'", 1.5), ("1.5", "1.5"), ("[True]", [1]),
])
def test_wrong_return_type_does_not_pass(mode, returned, expected):
    result = run_one(f"def f(a): return {returned}", case(value=expected, mode=mode))
    assert result.status == Status.FAIL
    assert result.message.startswith("Wrong answer")


def test_huge_integer_in_float_mode_is_wrong_answer():
    result = run_one("def f(a): return 10 ** 400", case(value=1.0, mode="float"),
                     one_function(returns="float64"))
    assert (result.status, result.message) == (Status.FAIL, "Wrong answer")


def test_tuple_matches_json_array():
    result = run_one("def f(a): return tuple(a)", case([[1, 2]], [1, 2]),
                     one_function("int[]", (("a", "int[]"),)))
    assert result.status == Status.PASS


@pytest.mark.parametrize("param_type, given, expected_type", [
    ("double", 1, "float"), ("int", 2.0, "int"), ("long", 10**15, "int"), ("bool", True, "bool"),
    ("char", "a", "str"), ("string", "xin chào", "str"), ("int", "abc", "str"),
])
def test_inputs_arrive_with_contract_types(param_type, given, expected_type):
    result = run_one("def f(a): return type(a).__name__", case([given], expected_type),
                     one_function("string", (("a", param_type),)))
    assert result.status == Status.PASS, result


def test_double_array_items_are_floats():
    result = run_one("def f(a): return [type(x).__name__ for x in a]",
                     case([[1, 2.5]], ["float", "float"]),
                     one_function("string[]", (("a", "double[]"),)))
    assert result.status == Status.PASS, result


def test_void_function():
    result = run_one("def f(a): pass", case(value=None), one_function(returns="void"))
    assert result.status == Status.PASS


# ---------------------------------------------------------------- fixed-width types

INT_TYPES = list(schema.INT_RANGES)


@pytest.mark.parametrize("type_", INT_TYPES)
def test_integer_limits_are_exact_end_to_end(type_):
    low, high = schema.INT_RANGES[type_]
    contract = one_function(type_, (("a", type_),))
    cases = [case([low], low, code="LOW"), case([high], high, code="HIGH"),
             case([high], high, code="HIGH_FLOAT_MODE", mode="float"),
             case([high], high - 1, code="OFF_BY_ONE"),
             case([high], high - 1, code="OFF_BY_ONE_FLOAT_MODE", mode="float")]
    report = PythonRunner().run("def f(a): return a", contract, cases)
    assert [r.status for r in report.results] == [Status.PASS] * 3 + [Status.FAIL] * 2, report.results
    assert [r.actual for r in report.results] == [low, high, high, high, high]
    assert all(type(r.actual) is int for r in report.results)


@pytest.mark.parametrize("type_", INT_TYPES)
@pytest.mark.parametrize("side", [0, 1])
def test_return_value_out_of_range_fails(type_, side):
    bad = schema.INT_RANGES[type_][side] + (-1 if side == 0 else 1)
    # even an expected value equal to the bad one must not turn this into a PASS
    result = run_one(f"def f(a): return {bad}", case(value=bad), one_function(type_))
    assert (result.status, result.message) == (Status.FAIL, f"Out of range for {type_}")
    assert result.actual == bad


@pytest.mark.parametrize("type_", INT_TYPES)
def test_array_return_item_out_of_range_fails(type_):
    bad = schema.INT_RANGES[type_][1] + 1
    result = run_one(f"def f(a): return [0, {bad}]", case(value=[0, bad]),
                     one_function(type_ + "[]"))
    assert (result.status, result.message) == (Status.FAIL, f"Out of range for {type_}")


@pytest.mark.parametrize("returned, type_, name", [
    ("10 ** 10000", "uint64", "uint64"), ("2 ** 31", "int", "int32"),
    ("[2 ** 63]", "int64[]", "int64"), ("(1, -1)", "uint16[]", "uint16"),
])
def test_other_overflowing_returns(returned, type_, name):
    result = run_one(f"def f(a): return {returned}", case(value=0), one_function(type_))
    assert (result.status, result.message) == (Status.FAIL, f"Out of range for {name}"), result


@pytest.mark.parametrize("returned", ["True", "'300'", "None", "[300]"])
def test_wrong_kind_of_return_is_not_reported_as_out_of_range(returned):
    result = run_one(f"def f(a): return {returned}", case(value=0), one_function("uint8"))
    assert (result.status, result.message) == (Status.FAIL, "Wrong answer"), result


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, type_, expected, name", [
    ("5.0", "uint8", 5, "uint8"),
    ("5.5", "uint8", 5, "uint8"),               # not even within the tolerance
    ("300.0", "uint8", 300, "uint8"),           # "not an integer" comes before the range
    ("float('inf')", "int32", "Infinity", "int32"),
    ("float('nan')", "int", "NaN", "int32"),
    ("[1.0]", "int8[]", [1], "int8"),
    ("[1, 2.0]", "uint64[]", [1, 2], "uint64"),
    ("(1.0,)", "long", 1, "int64"),
    ("1.0", "int32[]", [1], "int32"),
])
def test_float_for_an_integer_type_fails(returned, type_, expected, name, mode):
    test_case = case(value=expected, mode=mode)
    test_case.compare.tolerance = 1.0
    result = run_one(f"def f(a): return {returned}", test_case, one_function(type_))
    assert result.status == Status.FAIL, result
    if returned == "(1.0,)":                    # a tuple for a scalar: still no PASS
        assert result.message.startswith("Wrong answer")
    else:
        assert result.message == f"Wrong answer: not an integer ({name} expected, a float was returned)"
    assert result.actual is not None


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, type_, expected, name", [
    ("'inf'", "float64", "Infinity", "float64"),
    ("'Infinity'", "float64", "Infinity", "float64"),
    ("'-Infinity'", "double", "-inf", "float64"),
    ("'NaN'", "float32", "NaN", "float32"),
    ("'Infinity'", "float32", "Infinity", "float32"),
    ("['NaN']", "float64[]", ["NaN"], "float64"),
    ("[1.0, 'inf']", "float32[]", [1.0, "inf"], "float32"),
    ("'Infinity'", "float64[]", "Infinity", "float64"),
])
def test_string_for_a_float_type_fails(returned, type_, expected, name, mode):
    result = run_one(f"def f(a): return {returned}", case(value=expected, mode=mode),
                     one_function(type_))
    assert (result.status, result.message) == (
        Status.FAIL, f"Wrong answer: not a number ({name} expected, a string was returned)"), result


@pytest.mark.parametrize("returned, expected", [("5", 5), ("[1.5, 2]", [1.5, 2])])
def test_integers_are_still_numbers_for_float_types(returned, expected):
    type_ = "float64[]" if returned.startswith("[") else "float64"
    result = run_one(f"def f(a): return {returned}", case(value=expected), one_function(type_))
    assert result.status == Status.PASS, result


@pytest.mark.parametrize("type_, text", [
    ("string", "xin chào"), ("char", "x"), ("string", "NaN"), ("string", "Infinity"),
    ("string", "inf"),
    ("string", "nan"),
])
def test_text_results_may_spell_a_number(type_, text):
    result = run_one(f"def f(a): return {text!r}", case(value=text), one_function(type_))
    assert result.status == Status.PASS, result


@pytest.mark.parametrize("type_", ["float32", "float64", "double"])
def test_float_returns_have_no_integer_range(type_):
    result = run_one("def f(a): return 1e30", case(value=1e30), one_function(type_))
    assert result.status == Status.PASS, result


def test_out_of_range_return_in_error_case_is_a_normal_return():
    result = run_one("def f(a): return 300", case(kind="error"), one_function("uint8"))
    assert result.message == "Expected error but returned normally"


@pytest.mark.parametrize("type_, given, reported", [
    ("uint8", 300, "uint8"), ("uint8", -1, "uint8"), ("int8", 128, "int8"),
    ("uint64", 2 ** 64, "uint64"), ("int64", -2 ** 63 - 1, "int64"), ("int", 2 ** 31, "int32"),
    ("uint32", 4294967296.0, "uint32"), ("uint8[]", [0, 256], "uint8"),
    ("int64[]", [2 ** 63], "int64"),
])
@pytest.mark.parametrize("kind", ["value", "error"])
def test_input_out_of_range_is_blocked(type_, given, reported, kind):
    bad = given[-1] if isinstance(given, list) else given
    result = run_one("def f(a): raise ValueError", case([given], 0, kind=kind),
                     one_function("int32", (("a", type_),)))
    assert result.status == Status.BLOCKED, result
    assert result.message == f"Invalid test input: {bad} out of range for {reported}"


def test_invalid_input_does_not_stop_other_cases():
    contract = one_function("uint8", (("a", "uint8"),))
    report = PythonRunner().run("def f(a): return a", contract,
                                [case([300], 0, code="A"), case([255], 255, code="B")])
    assert [r.status for r in report.results] == [Status.BLOCKED, Status.PASS]


@pytest.mark.parametrize("type_, given, expected_type", [
    *((t, 1.0, "int") for t in INT_TYPES), ("float32", 1, "float"), ("float64", 1, "float"),
])
def test_fixed_width_inputs_arrive_with_python_types(type_, given, expected_type):
    result = run_one("def f(a): return type(a).__name__", case([given], expected_type),
                     one_function("string", (("a", type_),)))
    assert result.status == Status.PASS, result


def test_uint64_array_round_trip():
    values = [0, 2 ** 53 + 1, 2 ** 64 - 1]
    result = run_one("def f(a): return list(a)", case([values], values),
                     one_function("uint64[]", (("a", "uint64[]"),)))
    assert (result.status, result.actual) == (Status.PASS, values)


@pytest.mark.parametrize("type_, hint", [
    *((t, "int") for t in INT_TYPES), ("float32", "float"), ("float64", "float"),
    *((t + "[]", "list[int]") for t in INT_TYPES), ("float32[]", "list[float]"),
    ("float64[]", "list[float]"), ("string[]", "list[str]"), ("bool", "bool"), ("char", "str"),
    ("string", "str"), ("int", "int"), ("long", "int"), ("double", "float"),
    ("int[]", "list[int]"), ("double[]", "list[float]"),
])
def test_skeleton_type_hints(tmp_path, type_, hint):
    module = import_skeleton(tmp_path, one_function(type_, (("a", type_),)))
    assert module.f.__annotations__ == {"a": hint, "return": hint}


def test_skeleton_documents_widths_and_exact_bounds(tmp_path):
    contract = schema.Contract(module="w", functions=[schema.FunctionSpec(
        name="f", returns=schema.Returns(type="uint8", description="muc"),
        params=[schema.Param(name="a", type="uint64", min=2 ** 53 + 1, max=2 ** 64 - 1),
                schema.Param(name="b", type="int[]"),
                schema.Param(name="c", type="float32", max=0.5)])])
    doc = import_skeleton(tmp_path, contract).f.__doc__
    assert "a: uint64 (0..18446744073709551615), min 9007199254740993, max 18446744073709551615" in doc
    assert "b: int32[] (each -2147483648..2147483647)" in doc
    assert "c: float32, max 0.5" in doc
    assert "uint8 (0..255), muc" in doc


# --------------------------------------------------------------------------- float32

TENTH32 = 0.10000000149011612           # 0.1 rounded to float32
FLT_MAX = 3.4028234663852886e38


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, expected, actual", [
    ("0.1", 0.1, TENTH32),
    ("0.1", TENTH32, TENTH32),
    ("0.1 + 1e-12", 0.1, TENTH32),                      # below float32 resolution
    ("16777217.0", 16777216, 16777216.0),               # 2**24 + 1 does not exist in float32
    ("16777217", 16777217, 16777216.0),
    ("4294967296.0", 4294967300.0, 4294967296.0),       # the value as %.9g prints it
    ("3.4028235e38", 3.4028235e38, FLT_MAX),            # the usual FLT_MAX literal
    ("1e39", "Infinity", "Infinity"),
    ("-1e39", "-inf", "-Infinity"),
    ("10 ** 400", "Infinity", "Infinity"),
    ("float('nan')", "NaN", "NaN"),
    ("1e-50", 0, 0.0),                                  # underflows to zero
])
def test_float32_return_is_compared_in_single_precision(returned, expected, actual, mode):
    result = run_one(f"def f(a): return {returned}", case(value=expected, mode=mode),
                     one_function("float32"))
    assert (result.status, result.actual) == (Status.PASS, actual), result


@pytest.mark.parametrize("mode", ["exact", "float"])
@pytest.mark.parametrize("returned, expected", [
    ("1.001", 1.0), ("True", 1), ("'1.5'", 1.5), ("1.5", "1.5"), ("None", 0), ("[1.0]", 1.0),
    ("float('inf')", FLT_MAX),
])
def test_float32_still_fails_wrong_answers(returned, expected, mode):
    result = run_one(f"def f(a): return {returned}", case(value=expected, mode=mode),
                     one_function("float32"))
    assert result.status == Status.FAIL, result
    assert result.message.startswith("Wrong answer")


def test_float32_array_is_rounded_element_wise():
    result = run_one("def f(a): return (0.1, 16777217.0, 1e39, float('nan'))",
                     case(value=[0.1, 16777216, "Infinity", "NaN"]), one_function("float32[]"))
    assert result.status == Status.PASS, result
    assert result.actual == [TENTH32, 16777216.0, "Infinity", "NaN"]


@pytest.mark.parametrize("returned", ["[0.1]", "[0.1, 0.3]", "0.1", "[0.1, True]"])
def test_float32_array_still_fails_wrong_answers(returned):
    result = run_one(f"def f(a): return {returned}", case(value=[0.1, 1.0]),
                     one_function("float32[]"))
    assert (result.status, result.message) == (Status.FAIL, "Wrong answer"), result


@pytest.mark.parametrize("type_", ["float64", "double"])
def test_float64_return_is_not_rounded(type_):
    result = run_one(f"def f(a): return {TENTH32}", case(value=0.1), one_function(type_))
    assert (result.status, result.actual) == (Status.FAIL, TENTH32), result


@pytest.mark.parametrize("given, received", [
    (0.1, TENTH32), (16777217, 16777216.0), (1, 1.0), (3.4028234663852886e38, FLT_MAX),
    (-0.1, -TENTH32), (float("inf"), "Infinity"),
])
def test_float32_input_arrives_rounded(given, received):
    result = run_one("def f(a): return a", case([given], received),
                     one_function("float64", (("a", "float32"),)))
    assert (result.status, result.actual) == (Status.PASS, received), result


def test_float32_array_input_arrives_rounded():
    result = run_one("def f(a): return a + [type(x).__name__ == 'float' for x in a]",
                     case([[0.1, 16777217]], [TENTH32, 16777216.0, True, True]),
                     one_function("float64[]", (("a", "float32[]"),)))
    assert result.status == Status.PASS, result


def test_float64_input_is_not_rounded():
    result = run_one("def f(a): return a", case([0.1], 0.1),
                     one_function("float64", (("a", "float64"),)))
    assert (result.status, result.actual) == (Status.PASS, 0.1)


@pytest.mark.parametrize("type_, given", [
    ("float32", 1e39), ("float32", -1e39), ("float32", 3.5e38), ("float32", 10 ** 400),
    ("float32[]", [1.0, 1e39]),
])
def test_float32_input_out_of_range_is_blocked(type_, given):
    bad = given[-1] if isinstance(given, list) else given
    result = run_one("def f(a): return 0.0", case([given], 0.0),
                     one_function("float64", (("a", type_),)))
    assert result.status == Status.BLOCKED, result
    assert result.message == f"Invalid test input: {bad} out of range for float32"


# ------------------------------------------------------------------ blocked reports

def test_missing_function_blocks_everything(contract, sample_cases):
    report = PythonRunner().run("def tinh_tong(a, b): return a + b", contract, sample_cases)
    assert not report.contract_ok
    assert report.compile_ok
    assert report.contract_errors == ["thiếu hàm chia"]
    assert_all_blocked(report, "Contract mismatch", 4)


@pytest.mark.parametrize("source", [
    "f = 5",
    "def f(): return 1",
    "def f(a, b): return 1",
    "def f(a, b=0): return 1",
    "def f(*args): return 1",
    "def f(*, a): return 1",
])
def test_wrong_signature_blocks(source):
    report = PythonRunner().run(source, one_function(), [case(value=1)])
    assert not report.contract_ok
    assert "f" in report.contract_errors[0]
    assert_all_blocked(report, "Contract mismatch", 1)


@pytest.mark.parametrize("source, shown", [
    ("def f(a, *, b): return 1", "(a, *, b)"),
    ("def f(*, a: int, b: int = 0) -> int: return 1", "(*, a, b=0)"),
])
def test_keyword_only_parameters_get_a_clear_message(source, shown):
    contract = one_function(params=(("a", "int32"), ("b", "int32")))
    report = PythonRunner().run(source, contract, [case([1, 2], 1)])
    assert not report.contract_ok
    (error,) = report.contract_errors
    assert "(keyword-only)" in error and "hãy bỏ dấu '*'" in error
    assert f"code khai báo {shown}" in error
    assert_all_blocked(report, "Contract mismatch", 1)


@pytest.mark.parametrize("source, message", [
    ("x = 1", "thiếu hàm f"),
    ("f = 5", "f không phải là hàm (đang là int)"),
    ("def f(a, b): return 1", "hàm f: contract cần 1 tham số (a), code khai báo (a, b)"),
])
def test_contract_errors_are_vietnamese(source, message):
    report = PythonRunner().run(source, one_function(), [case(value=1)])
    assert report.contract_errors == [message]
    assert_all_blocked(report, "Contract mismatch", 1)


@pytest.mark.parametrize("contract, message", [
    (one_function(module="a b"), "tên module 'a b' không hợp lệ trong Python"),
    (one_function(name="class"), "tên hàm 'class' không hợp lệ trong Python"),
    (one_function(params=(("from", "int"),)),
     "hàm f: tên tham số 'from' không hợp lệ trong Python"),
    (one_function(params=(("a", "int"), ("a", "int"))), "hàm f: trùng tên tham số"),
])
def test_name_errors_are_vietnamese(contract, message):
    report = PythonRunner().run("x = 1", contract, [case()])
    assert report.contract_errors == [message]


@pytest.mark.parametrize("bad_case, reason", [
    (case(function="g"), "hàm g không có trong contract"),
    (case(inputs=[1, 2]), "hàm f cần 1 giá trị đầu vào, test case có 2"),
])
def test_blocked_reason_is_vietnamese_after_the_english_prefix(bad_case, reason):
    result = run_one("def f(a): return a", bad_case)
    assert result.message == f"Contract mismatch: {reason}"


def test_different_parameter_name_is_only_a_warning():
    report = PythonRunner().run("def f(x): return x", one_function(), [case(value=1)])
    assert report.contract_ok
    assert report.compile_output == (
        "cảnh báo: hàm f: tên tham số (x) khác với contract (a)")
    assert report.results[0].status == Status.PASS


def test_syntax_error_blocks(contract, sample_cases):
    report = PythonRunner().run("def tinh_tong(a, b)\n    return a", contract, sample_cases)
    assert not report.compile_ok
    assert report.contract_ok
    assert "SyntaxError" in report.compile_output
    assert 'File "tinh_toan.py", line 1' in report.compile_output
    assert_all_blocked(report, "Compile error", 4)


def assert_import_error(report, reason, count=1):
    assert not report.compile_ok and report.contract_ok
    assert_all_blocked(report, f"Runtime error at import: {reason}", count)


@pytest.mark.parametrize("source, reason", [
    ("import khong_ton_tai", "ModuleNotFoundError: No module named 'khong_ton_tai'"),
    ("x = 1 / 0", "ZeroDivisionError: division by zero"),
    ("import sys\nsys.exit(0)", "SystemExit: 0"),
    ("input()", "EOFError: EOF when reading a line"),
    ("raise NotImplementedError", "NotImplementedError"),
    # a SyntaxError raised while running is not a syntax error of the uploaded file
    ("exec('def')", "SyntaxError: invalid syntax (<string>, line 1)"),
])
def test_import_failure_blocks(source, reason):
    report = PythonRunner().run(source, one_function(), [case(value=1)])
    assert_import_error(report, reason)
    assert reason.split(":")[0] in report.compile_output
    assert "py_driver_template" not in report.compile_output


def test_interpreter_stopping_at_import_blocks():
    report = PythonRunner().run("import os\nos._exit(7)", one_function(), [case(value=1)])
    assert_import_error(report, "the interpreter stopped (exit code 7)")
    assert "stopped while importing" in report.compile_output


@pytest.mark.parametrize("source", [
    "def f(a)\n    return a",
    "def f(a):\n\treturn a\n        pass",
    "x = '\x00'",
    "return 1",
])
def test_source_that_does_not_compile_is_a_compile_error(source):
    report = PythonRunner().run(source, one_function(), [case(value=1)])
    assert not report.compile_ok
    assert "Error" in report.compile_output
    assert "py_driver_template" not in report.compile_output
    assert_all_blocked(report, "Compile error", 1)


def test_endless_loop_at_import_blocks(monkeypatch):
    monkeypatch.setattr("runner.python_runner.MIN_IMPORT_TIMEOUT_S", 1.0)
    report = PythonRunner().run("while True: pass", one_function(), [case(value=1)], 1.0)
    assert_import_error(report, "time limit exceeded")
    assert "time limit" in report.compile_output


@pytest.mark.parametrize("bad_case", [case(function="g"), case(inputs=[1, 2], kind="error")])
def test_case_not_matching_contract_is_blocked(bad_case):
    result = run_one("def f(a): return a", bad_case)
    assert result.status == Status.BLOCKED
    assert result.message.startswith("Contract mismatch")


# --------------------------------------------------------------- module file details

@pytest.mark.parametrize("module", ["json", "random", "sys_utils", "inspect", "base"])
def test_module_named_like_another_module(module):
    result = run_one("def f(a): return a + 100", case(value=101), one_function(module=module))
    assert result.status == Status.PASS, result


def test_backend_packages_are_not_importable_from_dev_code():
    report = PythonRunner().run("import base\ndef f(a): return a", one_function(), [case(value=1)])
    assert not report.compile_ok


def test_crlf_and_bom_source():
    source = "\ufeffdef f(a):\r\n    return a + \\\r\n        1\r\n"
    assert run_one(source, case(value=2)).status == Status.PASS


def test_dataclass_in_dev_module():
    source = ("from __future__ import annotations\nfrom dataclasses import dataclass\n"
              "@dataclass\nclass P:\n    x: int\ndef f(a): return P(a).x")
    assert run_one(source, case(value=1)).status == Status.PASS


# ------------------------------------------------------------------------- skeleton

def import_skeleton(tmp_path, contract):
    path = tmp_path / f"{contract.module}.py"
    path.write_text(PythonRunner().generate_skeleton(contract), encoding="utf-8")
    spec = importlib.util.spec_from_file_location(contract.module, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_skeleton_is_importable_and_matches_contract(tmp_path, contract, sample_cases):
    module = import_skeleton(tmp_path, contract)
    assert str(inspect.signature(module.tinh_tong)) == "(a: 'int', b: 'int') -> 'int'"
    assert str(inspect.signature(module.chia)) == "(a: 'float', b: 'float') -> 'float'"
    assert module.tinh_tong.__doc__.startswith(contract.functions[0].description)
    assert "min -1000, max 1000" in module.tinh_tong.__doc__
    with pytest.raises(NotImplementedError):
        module.chia(1.0, 2.0)

    report = PythonRunner().run(PythonRunner().generate_skeleton(contract), contract, sample_cases)
    assert report.contract_ok and report.compile_ok and report.compile_output == ""


def test_skeleton_with_every_type_and_awkward_text(tmp_path):
    types = schema.SUPPORTED_TYPES
    description = 'Dùng "ngoặc kép" và """ba dấu""" C:\\new\\x\r\ndòng 2 "'
    contract = schema.Contract(module="kieu", functions=[
        # `list` and `int` shadow builtins that later annotations refer to
        schema.FunctionSpec(name="list", returns=schema.Returns(type="void"),
                            description=description),
        schema.FunctionSpec(name="int", returns=schema.Returns(type="string[]", description='"x"'),
                            params=[schema.Param(name=f"p{i}", type=t, description='kết thúc "', min=0.5)
                                    for i, t in enumerate(types)]),
        schema.FunctionSpec(name="g", returns=schema.Returns(type="string[]")),
    ])
    module = import_skeleton(tmp_path, contract)
    assert module.list.__doc__.splitlines()[0] == 'Dùng "ngoặc kép" và """ba dấu""" C:\\new\\x'
    assert len(inspect.signature(module.int).parameters) == len(types)
    assert module.g.__doc__ is None


@pytest.mark.parametrize("contract", [
    one_function(module="../evil"),
    one_function(name="class"),
    one_function(params=(("from", "int"),)),
    one_function(params=(("a", "int"), ("a", "int"))),
])
def test_names_illegal_in_python(contract):
    with pytest.raises(ValueError):
        PythonRunner().generate_skeleton(contract)
    report = PythonRunner().run("x = 1", contract, [case()])
    assert not report.contract_ok and report.contract_errors
    assert_all_blocked(report, "Contract mismatch", 1)


# ------------------------------------------------------------------------ resource limits

MEMORY_BOMBS = [
    "return len(bytearray(10 ** 9))",
    "x = []\n    while True: x.append(bytearray(1 << 20))",
    "x = []\n    while True: x.append('a' * 1000 + str(len(x)))",
    "global keep\n    keep = []\n    while True: keep.append([0] * 100000)",
]


@pytest.mark.parametrize("kind", ["value", "error"])
@pytest.mark.parametrize("body", MEMORY_BOMBS)
def test_allocation_bomb_exceeds_memory_limit(body, kind):
    result = run_one(f"def f(a):\n    {body}\n", case(value=1, kind=kind), time_limit_s=20.0)
    assert (result.status, result.message) == (Status.FAIL, "Memory limit exceeded"), result


def test_memory_bomb_does_not_stop_later_cases():
    source = "def f(a):\n    if a == 0: bytearray(10 ** 9)\n    return a"
    report = PythonRunner().run(source, one_function(),
                                [case([0], 0, code="A"), case([2], 2, code="B")])
    assert [(r.status, r.message) for r in report.results] == [
        (Status.FAIL, "Memory limit exceeded"), (Status.PASS, "")]


def test_handled_memory_error_is_judged_by_the_result():
    source = ("def f(a):\n    try:\n        bytearray(10 ** 9)\n"
              "    except MemoryError:\n        return a\n")
    assert run_one(source, case(value=1)).status == Status.PASS


def test_reasonable_memory_use_passes():
    source = "def f(a): return len(bytearray(150 * 1024 * 1024)) // 1024 // 1024"
    assert run_one(source, case(value=150)).status == Status.PASS


def test_memory_bomb_at_import_blocks():
    report = PythonRunner().run("x = bytearray(10 ** 9)\ndef f(a): return a", one_function(),
                                [case(value=1)])
    assert_import_error(report, "Memory limit exceeded")
    assert report.compile_output.startswith("Memory limit exceeded while importing m.py")


@pytest.mark.parametrize("kind", ["value", "error"])
@pytest.mark.parametrize("body", [
    "while True: print('x' * 1000)",
    "print('x' * 3_000_000)\n    return a",
    "import sys\n    while True: sys.stderr.write('x' * 1000)",
    "import os\n    while True: os.write(1, b'x' * 65536)",
    "return 'x' * 3_000_000",
])
def test_giant_output_exceeds_output_limit(body, kind):
    started = time.perf_counter()
    result = run_one(f"def f(a):\n    {body}\n", case(value=1, kind=kind), time_limit_s=20.0)
    assert (result.status, result.message) == (Status.FAIL, "Output limit exceeded"), result
    assert time.perf_counter() - started < 15


def test_moderate_output_passes():
    assert run_one("def f(a):\n    print('x' * 500_000)\n    return a",
                   case(value=1)).status == Status.PASS


def test_giant_output_at_import_blocks():
    report = PythonRunner().run("while True: print('x' * 1000)", one_function(), [case(value=1)])
    assert_import_error(report, "Output limit exceeded")
    assert report.compile_output.startswith("Output limit exceeded while importing m.py")


@windows_only
def test_process_spawning_loop_is_stopped(tmp_path):
    pid_file = tmp_path / "pids.txt"
    source = """
import subprocess, sys

def f(path):
    started = 0
    for _ in range(100):
        try:
            p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        except OSError:
            continue
        started += 1
        with open(path, "a") as fh:
            fh.write(f"{p.pid} ")
    return started
"""
    result = run_one(source, case([str(pid_file)], 100),
                     one_function(params=(("path", "string"),)), time_limit_s=20.0)
    assert result.status == Status.FAIL and 0 < result.actual < limits.TEST_LIMITS.max_processes
    pids = [int(p) for p in pid_file.read_text().split()]
    assert len(pids) == result.actual
    assert not [p for p in pids if process_alive(p)]


def test_timeout_leaves_no_orphan_process(tmp_path):
    pid_file = tmp_path / "pids.txt"
    source = """
import os, subprocess, sys

def f(path):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(path, "w") as fh:
        fh.write(f"{os.getpid()} {p.pid}")
    while True:
        pass
"""
    result = run_one(source, case([str(pid_file)], 0), one_function(params=(("path", "string"),)),
                     time_limit_s=3.0)
    assert result.message == "Timeout"
    pids = [int(p) for p in pid_file.read_text().split()]
    assert len(pids) == 2
    assert not [p for p in pids if process_alive(p)]


def test_server_environment_is_not_visible(monkeypatch):
    monkeypatch.setenv("UTEST_SECRET", "do-not-leak")
    source = "import os\ndef f(a): return os.environ.get('UTEST_SECRET', 'hidden')"
    assert run_one(source, case(value="hidden"), one_function("string")).status == Status.PASS


def test_runs_isolated_in_the_temp_dir():
    source = """
import os, sys, tempfile

def f(a):
    cwd = os.path.realpath(os.getcwd())
    return [str(sys.flags.isolated), str(sys.flags.no_site),
            str("utest_py_" in cwd), str(os.path.realpath(tempfile.gettempdir()) == cwd),
            str(any("site-packages" in p for p in sys.path))]
"""
    result = run_one(source, case(value=["1", "1", "True", "True", "False"]),
                     one_function("string[]"))
    assert result.status == Status.PASS, result


def test_installed_packages_of_the_server_are_not_importable():
    report = PythonRunner().run("import pydantic\ndef f(a): return a", one_function(),
                                [case(value=1)])
    assert not report.compile_ok and "ModuleNotFoundError" in report.compile_output


@pytest.mark.parametrize("name", ["exit", "quit"])
def test_exit_builtins_still_exist(name):
    result = run_one(f"def f(a): {name}(2)", case(value=1))
    assert result.message.startswith("Runtime error: SystemExit")


def test_module_named_like_stdlib_still_imports_stdlib():
    source = "import math\ndef f(a): return math.sqrt(a)"
    contract = one_function("float64", (("a", "float64"),), module="math")
    assert run_one(source, case(inputs=(4.0,), value=2.0), contract).status == Status.PASS


def test_float32_max_text_is_in_range():
    contract = one_function("float32", (("a", "float32"),))
    assert run_one("def f(a): return a", case(inputs=(3.4028235e38,), value=3.4028235e38),
                   contract).status == Status.PASS



def test_files_written_by_one_case_do_not_reach_the_next():
    source = ("import os\ndef f(a):\n    n = int(open('cnt').read()) + 1 if os.path.exists('cnt') else 1\n"
              "    open('cnt', 'w').write(str(n))\n    return n")
    report = PythonRunner().run(source, one_function(), [case(value=1, code="A"), case(value=1, code="B")], 5.0)
    assert [r.status for r in report.results] == [Status.PASS, Status.PASS]


def test_import_time_does_not_count_against_the_case_limit():
    slow_import = "import time\ntime.sleep(2.5)\ndef f(a): return 1\n"
    assert run_one(slow_import, case(value=1), time_limit_s=2.0).status == Status.PASS


def test_function_slower_than_the_limit_still_times_out_after_slow_import():
    source = "import time\ntime.sleep(1)\ndef f(a):\n    time.sleep(8)\n    return 1\n"
    result = run_one(source, case(value=1), time_limit_s=1.0)
    assert (result.status, result.message) == (Status.FAIL, "Timeout")
