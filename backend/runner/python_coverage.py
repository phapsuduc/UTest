"""Coverage of Python submissions: a second pass after the normal run, with its own processes
(docs/COVERAGE_DESIGN.md §8.2). It reads the verdicts but never changes them.

Branch ids are "<line>:<n>". Every decision on a line has two outcomes, numbered in column
order: the first decision has 0 and 1, the next 2 and 3, and so on. The even one means the
condition did not hold (the loop was left), the odd one that it held (the loop body was entered).
For `if x is None` the compiler tests "not None", and the two are the other way round.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from core.schema import Contract, CoverageReport, RunReport, TestCase
from runner import limits
from runner import python_runner as engine
from runner.coverage_common import (BUDGET_REASON, LIMIT_FACTOR, MEASURED, NOT_MEASURED, PARTIAL,
                                    Budget, CoverageBuilder, PlannedCase, branch_id, not_measured,
                                    plan_cases, skip_reason, unavailable)

SUPPORTED_VERSION = (3, 12)     # the mapping from bytecode to branches depends on it
TOOL = f"python {sys.version_info[0]}.{sys.version_info[1]} sys.monitoring"

# (opname, "n" fell through / "j" jumped) -> outcome of the decision, 0 or 1
_OUTCOMES = {
    ("POP_JUMP_IF_FALSE", "n"): 1, ("POP_JUMP_IF_FALSE", "j"): 0,
    ("POP_JUMP_IF_TRUE", "n"): 0, ("POP_JUMP_IF_TRUE", "j"): 1,
    ("POP_JUMP_IF_NONE", "n"): 1, ("POP_JUMP_IF_NONE", "j"): 0,
    ("POP_JUMP_IF_NOT_NONE", "n"): 0, ("POP_JUMP_IF_NOT_NONE", "j"): 1,
    ("FOR_ITER", "n"): 1, ("FOR_ITER", "j"): 0,
}


def measure(source_code: str, contract: Contract, test_cases: list[TestCase], report: RunReport,
            time_limit_s: float) -> CoverageReport:
    """Never raises: any failure is an "unavailable" report."""
    reason = skip_reason(report)
    if reason:
        return not_measured(reason, TOOL)
    if sys.version_info[:2] != SUPPORTED_VERSION:
        wanted = ".".join(map(str, SUPPORTED_VERSION))
        return unavailable(f"chỉ đo được độ phủ trên Python {wanted}", TOOL)
    try:
        return _measure(source_code, contract, test_cases, report, time_limit_s)
    except Exception as exc:
        return unavailable(engine._clean(f"lỗi khi đo độ phủ: {type(exc).__name__}: {exc}"), TOOL)


def _measure(source_code: str, contract: Contract, test_cases: list[TestCase], report: RunReport,
             time_limit_s: float) -> CoverageReport:
    budget = Budget()
    builder = CoverageBuilder(TOOL)
    with tempfile.TemporaryDirectory(prefix="utest_py_", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        (root / "code").mkdir()
        module_path = root / "code" / f"{contract.module}.py"
        module_path.write_bytes(source_code.encode("utf-8", "surrogatepass"))
        job = {"module": contract.module, "path": str(module_path)}

        table_path = root / "static.json"
        static = engine._run_driver(
            root, "static", {**job, "mode": "coverage_static", "out": str(table_path)},
            max(time_limit_s * LIMIT_FACTOR, engine.MIN_IMPORT_TIMEOUT_S))
        if not (static.answer and static.answer["ok"]):
            detail = static.answer["error"] if static.answer else static.stderr[-500:]
            return unavailable(engine._clean(f"không phân tích được file: {detail}"), TOOL)
        table = json.loads(table_path.read_text(encoding="utf-8"))
        outcome_ids = _outcome_ids(table["branches"])
        builder.declare(table["lines"],
                        [identifier for pair in outcome_ids.values() for identifier in pair])

        for planned in plan_cases(test_cases, report, time_limit_s):
            if planned.time_limit_s is None:
                builder.add_skipped(planned)
            elif budget.exhausted():
                builder.add_case(planned.case, NOT_MEASURED, BUDGET_REASON)
            else:
                _run_case(root, job, contract, planned, outcome_ids, builder)
    return builder.build()


def _run_case(root: Path, job: dict, contract: Contract, planned: PlannedCase,
              outcome_ids: dict, builder: CoverageBuilder) -> None:
    case = planned.case
    record = root / f"case{planned.index}.cov"      # outside the folder the dev code runs in
    try:
        spec = contract.get_function(case.function)
        inputs = [engine._prepare_input(v, p.type) for v, p in zip(case.inputs, spec.params)]
        outcome = engine._run_driver(root, f"case{planned.index}", {
            **job, "mode": "call", "function": spec.name, "inputs": inputs,
            "coverage": str(record)}, planned.time_limit_s)
        lines, branches = _read_records(record, outcome_ids)
    except Exception as exc:    # one case that cannot be measured must not lose the others
        builder.add_case(case, NOT_MEASURED, engine._clean(f"lỗi khi đo: {exc}"))
        return

    # The process was cut short: what was recorded did run, but there may have been more.
    if outcome.output_exceeded:
        cut = "vượt giới hạn output"
    elif outcome.timed_out:
        cut = "quá thời gian"
    elif outcome.memory_exceeded:
        cut = "vượt giới hạn bộ nhớ"
    else:
        cut = ""
    if not lines:
        why = cut or f"tiến trình kết thúc với mã {outcome.returncode}"
        builder.add_case(case, NOT_MEASURED, f"không ghi được dữ liệu ({why})")
    elif cut:
        builder.add_case(case, PARTIAL, f"chỉ đo được đến lúc bị dừng: {cut}", lines, branches)
    else:
        builder.add_case(case, MEASURED, "", lines, branches)


def _outcome_ids(spans: list) -> dict:
    """(lineno, col, end_lineno, end_col, is_loop) -> ids of its outcomes 0 and 1."""
    ids, used = {}, {}
    for span in sorted(tuple(span) for span in spans):
        line = span[0]
        first = used.get(line, 0)
        used[line] = first + 2
        ids[span] = (branch_id(line, first), branch_id(line, first + 1))
    return ids


def _read_records(path: Path, outcome_ids: dict) -> tuple[set, set]:
    """(lines, branch ids) of a record file. Anything unreadable or unknown is ignored, as is
    a last line cut off by a kill."""
    lines, branches = set(), set()
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return lines, branches
    for record in data.split(b"\n")[:-1]:       # what follows the last newline is incomplete
        try:
            kind, *fields = record.decode("ascii").split(" ")
            if kind == "L":
                (line,) = fields
                lines.add(int(line))
            elif kind == "B":
                *numbers, opname, direction = fields
                span = (*map(int, numbers), opname == "FOR_ITER")
                branches.add(outcome_ids[span][_OUTCOMES[opname, direction]])
        except (ValueError, KeyError):
            continue
    return lines, branches
