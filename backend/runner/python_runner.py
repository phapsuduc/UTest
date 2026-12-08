"""Python runner: skeleton generation, contract check and per-test-case execution.

Dev code is only ever executed in child processes (see py_driver_template.py), with the
resource limits of runner.limits and an isolated interpreter. This is not a security sandbox
(docs/CONTRACTS.md).
"""
from __future__ import annotations

import json
import keyword
import math
import secrets
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from core.compare import clean_text as _clean, compare_value, is_float_type, json_safe, to_float32
from core.schema import (FLOAT32_OVERFLOW, FLOAT_TYPES, Contract, CoverageReport, FunctionSpec, Param, RunReport,
                         Status, TestCase, TestResult, canonical_type, element_type, int_range)
from runner import limits
from runner.base import DEFAULT_TIME_LIMIT_S, Runner, compile_error, contract_mismatch, result

DRIVER = Path(__file__).resolve().with_name("py_driver_template.py")
# Driver lines carry a random nonce, so nothing the dev code writes can pass for one.
RESULT_MARKER = "@@UTEST_RESULT@@"
CALL_MARKER = "@@UTEST_CALL@@"
NONCE_VARIABLE = "UTEST_NONCE"      # the driver removes it before it loads the dev code
# Importing the module (contract check) gets at least this long: heavy imports are legitimate.
MIN_IMPORT_TIMEOUT_S = 10.0

# Starts the driver in an interpreter run with -I -S.
_BOOTSTRAP = """\
import builtins, importlib.util, sys
builtins.exit = builtins.quit = sys.exit    # normally added by `site`, which -S skips
sys.argv = sys.argv[1:]
spec = importlib.util.spec_from_file_location("utest_driver", sys.argv[0])
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)

driver.main()
"""

# Python types of the contract types that are not a fixed-width number.
_PLAIN_TYPES = {"bool": "bool", "char": "str", "string": "str", "void": "None"}


class _InvalidInput(ValueError):
    """A test input that the contract type cannot hold."""


@dataclass
class _Outcome:
    """What one driver process produced."""
    answer: Optional[dict]      # parsed result line, None if there was none
    called: bool                # the dev function was entered
    timed_out: bool
    returncode: Optional[int]
    stderr: str
    wall_ms: float
    memory_exceeded: bool = False
    output_exceeded: bool = False


class PythonRunner(Runner):
    language = "python"

    # ------------------------------------------------------------------- skeleton

    def generate_skeleton(self, contract: Contract) -> str:
        """Raises ValueError if the contract uses names that are not legal in Python."""
        errors = _name_errors(contract)
        if errors:
            raise ValueError("; ".join(errors))
        header = _docstring([
            f"Module {contract.module} - contract version {contract.version}.",
            "",
            "Fill in the body of every function. Keep the function names and parameters.",
        ], indent="")
        # Lazy annotations: a contract function named e.g. `list` must not break later hints.
        blocks = [f"{header}\nfrom __future__ import annotations\n"]
        blocks += [_function_skeleton(f) for f in contract.functions]
        return "\n\n".join(blocks)

    # ------------------------------------------------------------------------ run

    def run(self, source_code: str, contract: Contract, test_cases: list[TestCase],
            time_limit_s: float = DEFAULT_TIME_LIMIT_S,
            files: Optional[dict[str, str]] = None) -> RunReport:
        if files:
            raise ValueError("Python runner takes one file")   # the API refuses it earlier
        report = RunReport(language="python")
        errors = _name_errors(contract)
        if errors:
            return contract_mismatch(report, errors, test_cases)

        with tempfile.TemporaryDirectory(prefix="utest_py_", ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            code_dir = root / "code"
            module_path = code_dir / f"{contract.module}.py"
            try:
                code_dir.mkdir()
                # Bytes, not text mode: keep the dev's line endings exactly as uploaded.
                module_path.write_bytes(source_code.encode("utf-8", "surrogatepass"))
                check = _run_driver(root, "check", {
                    "mode": "check", "module": contract.module, "path": str(module_path),
                    "functions": [{"name": f.name, "params": [p.name for p in f.params]}
                                  for f in contract.functions],
                }, max(time_limit_s, MIN_IMPORT_TIMEOUT_S))
            except OSError as exc:
                return compile_error(report, f"Could not prepare the module: {exc}", test_cases)

            answer = check.answer
            if check.output_exceeded:
                return _import_error(
                    report, limits.OUTPUT_MESSAGE,
                    f"{limits.OUTPUT_MESSAGE} while importing {module_path.name} "
                    "(printing in a loop at top level?)", test_cases)
            if check.memory_exceeded and not (answer and answer["ok"]):
                return _import_error(
                    report, limits.MEMORY_MESSAGE,
                    f"{limits.MEMORY_MESSAGE} while importing {module_path.name} "
                    f"(limit {limits.TEST_LIMITS.memory_bytes // limits.MB} MB)", test_cases)
            if check.timed_out:
                return _import_error(
                    report, "time limit exceeded",
                    f"Importing {module_path.name} exceeded the time limit "
                    "(endless loop or blocking call at top level?)", test_cases)
            if answer is None:
                stopped = f"the interpreter stopped (exit code {check.returncode})"
                return _import_error(
                    report, stopped,
                    f"The interpreter stopped while importing {module_path.name} "
                    f"(exit code {check.returncode}).\n{check.stderr}".rstrip(), test_cases)
            if not answer["ok"]:
                if answer["stage"] == "compile":
                    return compile_error(report, answer["traceback"], test_cases)
                return _import_error(report, answer["error"], answer["traceback"], test_cases)
            if answer["errors"]:
                return contract_mismatch(report, [_clean(e) for e in answer["errors"]], test_cases)
            report.compile_output = _clean("\n".join(answer["warnings"]))

            # Every case re-imports the module: add what the import took to the case's time limit
            # (capped by the check's own limit).
            import_s = min(check.wall_ms / 1000, max(time_limit_s, MIN_IMPORT_TIMEOUT_S))
            for index, case in enumerate(test_cases):
                try:
                    outcome = self._run_case(root, index, module_path, contract, case,
                                            time_limit_s + import_s)
                except Exception as exc:  # a broken case must not take down the whole run
                    outcome = result(case, Status.BLOCKED,
                                     message=_clean(f"Runtime error: runner failure: {exc}"))
                report.results.append(outcome)
        return report

    # ------------------------------------------------------------------- coverage

    def measure_coverage(self, source_code: str, contract: Contract, test_cases: list[TestCase],
                         report: RunReport,
                         time_limit_s: float = DEFAULT_TIME_LIMIT_S,
                         files: Optional[dict[str, str]] = None) -> CoverageReport:
        from runner import python_coverage      # it builds on this module
        return python_coverage.measure(source_code, contract, test_cases, report, time_limit_s)

    def _run_case(self, root: Path, index: int, module_path: Path, contract: Contract,
                  case: TestCase, time_limit_s: float) -> TestResult:
        spec = contract.get_function(case.function)
        if spec is None:
            return result(case, Status.BLOCKED,
                           message=f"Contract mismatch: hàm {case.function} không có trong contract")
        if len(case.inputs) != len(spec.params):
            return result(case, Status.BLOCKED,
                           message=f"Contract mismatch: hàm {spec.name} cần {len(spec.params)} "
                                   f"giá trị đầu vào, test case có {len(case.inputs)}")

        try:
            inputs = [_prepare_input(v, p.type) for v, p in zip(case.inputs, spec.params)]
        except _InvalidInput as exc:
            return result(case, Status.BLOCKED, message=f"Invalid test input: {exc}")

        outcome = _run_driver(root, f"case{index}", {
            "mode": "call", "module": contract.module, "path": str(module_path),
            "function": spec.name, "inputs": inputs,
        }, time_limit_s)
        return _judge(case, spec, outcome)


# --------------------------------------------------------------------------- judging

def _judge(case: TestCase, spec: FunctionSpec, outcome: _Outcome) -> TestResult:
    wants_error = case.expected.kind == "error"
    answer = outcome.answer

    # Breaking a resource limit is a failure, also when the test case expects an error.
    if outcome.output_exceeded:
        return result(case, Status.FAIL, message=limits.OUTPUT_MESSAGE, time_ms=outcome.wall_ms)
    if outcome.timed_out:
        return result(case, Status.FAIL, message="Timeout", time_ms=outcome.wall_ms)
    returned = bool(answer) and answer["ok"] and "unserializable" not in answer
    if outcome.memory_exceeded and not returned:
        return result(case, Status.FAIL, message=limits.MEMORY_MESSAGE, time_ms=outcome.wall_ms)

    # Whatever happens before the function is entered says nothing about the function, so it
    # can never satisfy "the function has to raise".
    before_call = "Runtime error: crashed before the call"

    if answer is None:  # the process died without answering
        died = f"process exited with code {outcome.returncode} without returning a result"
        if wants_error and outcome.called and outcome.returncode != 0:
            return result(case, Status.PASS, actual=died, time_ms=outcome.wall_ms)
        last_line = outcome.stderr.strip().splitlines()[-1:]
        detail = f": {last_line[0]}" if last_line else ""
        prefix = "Runtime error" if outcome.called else before_call
        return result(case, Status.FAIL, message=_clean(f"{prefix}: {died}{detail}"),
                       time_ms=outcome.wall_ms)

    time_ms = answer.get("time_ms", outcome.wall_ms)

    if not answer["ok"]:
        error = _clean(answer["error"])
        if answer["stage"] != "call":
            return result(case, Status.FAIL, message=f"{before_call}: {error}", time_ms=time_ms)
        # An unfilled skeleton is reported as such, and never satisfies "has to raise".
        if answer["not_implemented"]:
            return result(case, Status.FAIL, message="Not implemented", time_ms=time_ms)
        if wants_error:
            return result(case, Status.PASS, actual=error, time_ms=time_ms)
        return result(case, Status.FAIL, message=f"Runtime error: {error}", time_ms=time_ms)

    return_type = spec.returns.type
    value, expected = answer["value"], case.expected.value
    # Python computes in double precision: judge what a float32 function would have returned.
    if _is_float32(return_type):
        value, expected = _as_float32(value, return_type), _as_float32(expected, return_type)
    actual = json_safe(value)
    if wants_error:
        return result(case, Status.FAIL, actual=actual,
                       message="Expected error but returned normally", time_ms=time_ms)
    if "unserializable" in answer:
        # `actual` is only the repr() text, so it must never be compared with the expected value.
        message = (f"Wrong answer: returned a {answer['unserializable']}, "
                   "which is not a contract type")
        # An int too long to be written as JSON (thousands of digits).
        if answer["unserializable"] == "int" and int_range(return_type):
            message = f"Out of range for {canonical_type(return_type)}"
        return result(case, Status.FAIL, actual=actual, time_ms=time_ms, message=message)
    mistyped = _mistyped(value, return_type)
    if mistyped:
        return result(case, Status.FAIL, actual=actual, time_ms=time_ms,
                       message=f"Wrong answer: {mistyped}")
    # Python integers have no width: check what the contract type could actually hold.
    overflow = _overflowing_type(value, return_type)
    if overflow:
        return result(case, Status.FAIL, actual=actual, time_ms=time_ms,
                       message=f"Out of range for {overflow}")
    passed = compare_value(value, expected, case.compare, is_float_type(return_type))
    return result(case, Status.PASS if passed else Status.FAIL, actual=actual,
                   message="" if passed else "Wrong answer", time_ms=time_ms)


def _import_error(report: RunReport, reason: str, output: str,
                  cases: list[TestCase]) -> RunReport:
    """The file compiles, but running its top-level code failed."""
    return compile_error(report, output, cases, message=f"Runtime error at import: {reason}")


# ------------------------------------------------------------------------- processes

def _run_driver(root: Path, tag: str, job: dict, timeout_s: float) -> _Outcome:
    job_path = root / f"{tag}.job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")

    # The base interpreter, not the venv's launcher (which would start a second process).
    # -I -S: no PYTHON* variables, no site-packages, nothing from the current or driver folder.
    python = getattr(sys, "_base_executable", None) or sys.executable
    command = [python, "-I", "-S", "-X", "utf8", "-B", "-c", _BOOTSTRAP,
               str(DRIVER), str(job_path)]
    nonce = secrets.token_hex(16)
    # A fresh folder per run: files one test case writes must not change the next one.
    case_dir = tempfile.mkdtemp(dir=root)
    environment = limits.minimal_environment(case_dir)
    environment[NONCE_VARIABLE] = nonce
    try:
        process = limits.run_limited(command, case_dir, timeout_s, env=environment)
    finally:
        shutil.rmtree(case_dir, ignore_errors=True)

    answer, called = None, False
    call_line, result_start = CALL_MARKER + nonce, f"{RESULT_MARKER}{nonce} "
    for line in process.stdout.decode("utf-8", "replace").splitlines():
        if line == call_line:
            called = True
        elif line.startswith(result_start):
            try:
                answer = json.loads(line[len(result_start):])
            except (ValueError, RecursionError):
                answer = None
    error = answer.get("error", "") if answer and not answer["ok"] else ""
    return _Outcome(answer, called, process.timed_out, process.returncode,
                    _clean(process.stderr[-4000:].decode("utf-8", "replace")), process.time_ms,
                    limits.ran_out_of_memory(process, error), process.output_exceeded)


# ---------------------------------------------------------------------------- values

def _outside(value: Any, bounds: tuple[int, int]) -> bool:
    """A number (not a bool) beyond the range. int / float comparison is exact in Python."""
    return _is_number(value) and (value < bounds[0] or value > bounds[1])


def _mistyped(value: Any, type_: str) -> Optional[str]:
    """What makes `value` (or one of its items) impossible as a number of the contract type,
    although the comparison could accept it: 5.0 equals 5, and the text "Infinity" is how an
    expected result spells infinity. None if there is nothing of the kind."""
    kind = element_type(type_) or canonical_type(type_)
    items = value if isinstance(value, list) else [value]
    if int_range(kind) and any(isinstance(item, float) for item in items):
        return f"not an integer ({kind} expected, a float was returned)"
    if kind in FLOAT_TYPES and any(isinstance(item, str) for item in items):
        return f"not a number ({kind} expected, a string was returned)"
    return None


def _overflowing_type(value: Any, type_: str) -> Optional[str]:
    """Name of the integer type that `value` (or one of its items) does not fit, else None."""
    bounds = int_range(type_)
    if bounds is None:
        return None
    element = element_type(type_)
    if element is None:
        return canonical_type(type_) if _outside(value, bounds) else None
    if isinstance(value, list) and any(_outside(item, bounds) for item in value):
        return element
    return None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_float32(type_: str) -> bool:
    return (element_type(type_) or canonical_type(type_)) == "float32"


def _as_float32(value: Any, type_: str) -> Any:
    """`_to_float32` for a value of a float32 or float32[] type (element-wise)."""
    if element_type(type_) is None:
        return to_float32(value)
    return [to_float32(item) for item in value] if isinstance(value, list) else value


def _prepare_input(value: Any, type_: str) -> Any:
    """Check numeric ranges, round to float32 where that is the type, and match the contract
    type where JSON is ambiguous (1 vs 1.0). Anything else is passed through untouched, so a
    tester can feed wrong types on purpose."""
    element = element_type(type_)
    if element:
        if not isinstance(value, list):
            return value
        return [_prepare_input(item, element) for item in value]
    kind = canonical_type(type_)
    bounds = int_range(kind)
    if bounds:
        if _outside(value, bounds):
            raise _InvalidInput(f"{value} out of range for {kind}")
        if type(value) is float and value.is_integer():
            return int(value)
    elif kind == "float32" and _is_number(value):
        # Infinity itself is a float32 value; a finite number beyond the largest one is not.
        if FLOAT32_OVERFLOW <= abs(value) < math.inf:
            raise _InvalidInput(f"{value} out of range for float32")
        return to_float32(value)
    elif kind == "float64" and type(value) is int:
        try:
            return float(value)
        except OverflowError:
            return value
    return value


# ------------------------------------------------------------------ skeleton helpers

def _name_errors(contract: Contract) -> list[str]:
    def bad(name: str) -> bool:
        return not name.isidentifier() or keyword.iskeyword(name)

    errors = []
    if bad(contract.module):
        errors.append(f"tên module {contract.module!r} không hợp lệ trong Python")
    seen: set[str] = set()
    for func in contract.functions:
        if bad(func.name):
            errors.append(f"tên hàm {func.name!r} không hợp lệ trong Python")
        if func.name in seen:
            errors.append(f"hàm {func.name} được khai báo hai lần trong contract")
        seen.add(func.name)
        names = [p.name for p in func.params]
        errors += [f"hàm {func.name}: tên tham số {n!r} không hợp lệ trong Python"
                   for n in names if bad(n)]
        if len(set(names)) != len(names):
            errors.append(f"hàm {func.name}: trùng tên tham số")
    return errors


def _py_type(type_: str) -> str:
    element = element_type(type_)
    if element:
        return f"list[{_py_type(element)}]"
    if int_range(type_):
        return "int"
    kind = canonical_type(type_)
    return "float" if kind in FLOAT_TYPES else _PLAIN_TYPES[kind]


def _width_note(type_: str) -> str:
    """The fixed-width type, which the Python hint (int / float) cannot express."""
    kind = canonical_type(type_)
    bounds = int_range(kind)
    if bounds:
        each = "each " if element_type(kind) else ""
        return f"{kind} ({each}{bounds[0]}..{bounds[1]})"
    return kind if (element_type(kind) or kind) in FLOAT_TYPES else ""


def _function_skeleton(func: FunctionSpec) -> str:
    params = ", ".join(f"{p.name}: {_py_type(p.type)}" for p in func.params)
    lines = [f"def {func.name}({params}) -> {_py_type(func.returns.type)}:"]

    doc = func.description.strip().splitlines()
    notes = [(p.name, _param_note(p)) for p in func.params]
    notes = [f"    {name}: {note}" for name, note in notes if note]
    if notes:
        doc += ([""] if doc else []) + ["Args:"] + notes
    returns = ", ".join(part for part in (_width_note(func.returns.type),
                                          " ".join(func.returns.description.split())) if part)
    if returns:
        doc += ([""] if doc else []) + ["Returns:", f"    {returns}"]
    if doc:
        lines.append(_docstring(doc, indent="    "))

    lines.append("    raise NotImplementedError")
    return "\n".join(lines) + "\n"


def _param_note(param: Param) -> str:
    parts = [_width_note(param.type), " ".join(param.description.split())]
    if param.min is not None:
        parts.append(f"min {_number(param.min)}")
    if param.max is not None:
        parts.append(f"max {_number(param.max)}")
    return ", ".join(p for p in parts if p)


def _number(value: int | float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def _docstring(lines: list[str], indent: str) -> str:
    def escape(line: str) -> str:
        return _clean(line.replace("\x00", "")).replace("\\", "\\\\").replace('"', '\\"').rstrip()

    first, *rest = [escape(line) for line in lines]
    if not rest:
        return f'{indent}"""{first}"""'
    body = [f"{indent}{line}" if line else "" for line in rest]
    return "\n".join([f'{indent}"""{first}', *body, f'{indent}"""'])
