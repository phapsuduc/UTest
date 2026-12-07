"""The language-independent part of code coverage (docs/COVERAGE_DESIGN.md §5, §6, §8).
Used by both runners.

A language module does this:

    reason = skip_reason(report)                  # compile error / contract mismatch
    if reason: return not_measured(reason)
    budget = Budget()                             # start the clock before building anything
    builder = CoverageBuilder("gcov 9.2.0")
    for planned in plan_cases(test_cases, report, time_limit_s):
        if planned.time_limit_s is None:
            builder.add_skipped(planned)
        elif budget.exhausted():
            builder.add_case(planned.case, NOT_MEASURED, BUDGET_REASON)
        else:
            ...run it with planned.time_limit_s...
            builder.add_case(planned.case, state, reason, line_counts, branch_hits)
    builder.declare(executable_lines, branch_ids)     # at any time before build()
    return builder.build()

and returns `unavailable(message)` when the coverage build or the analysis fails.
Texts meant for the user are Vietnamese.
"""
from __future__ import annotations

import math
import os
import time
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Optional, Union

from core.schema import (BranchOutcome, CaseCoverage, CoverageReport, CoverageStatus, LineCoverage,
                         RunReport, Status, TestCase, TestResult)
from runner import limits

# CaseCoverage.state
MEASURED = "measured"
PARTIAL = "partial"
NOT_MEASURED = "not_measured"
_STATES = (MEASURED, PARTIAL, NOT_MEASURED)

BUDGET_VARIABLE = "UTEST_COVERAGE_BUDGET_S"
DEFAULT_BUDGET_S = 60.0
LIMIT_FACTOR = 10           # instrumented code is slower than in the verdict run
BUDGET_REASON = "hết thời gian đo"


# ------------------------------------------------------------------- which cases, how long

@dataclass(frozen=True)
class PlannedCase:
    index: int                          # position in `test_cases`
    case: TestCase
    result: Optional[TestResult]        # the verdict of the normal run
    time_limit_s: Optional[float]       # None: do not run it for coverage
    reason: str = ""                    # why it is not run
    runnable: bool = True               # False (BLOCKED / NOT_RUN): does not lower the status


def plan_cases(test_cases: list[TestCase], report: RunReport,
               time_limit_s: float) -> list[PlannedCase]:
    """The table of §5, one entry per test case, in order. `report` is the normal run of the
    same cases; its language decides what happens to cases that broke the time or output limit."""
    results = report.results
    aligned = (len(results) == len(test_cases)
               and all(r.code == c.code for r, c in zip(results, test_cases)))
    by_code = {r.code: r for r in results}

    planned = []
    for index, case in enumerate(test_cases):
        result = results[index] if aligned else by_code.get(case.code)
        limit, reason, runnable = time_limit_s * LIMIT_FACTOR, "", True
        if result is None or result.status == Status.NOT_RUN:
            limit, reason, runnable = None, "test case chưa chạy", False
        elif result.status == Status.BLOCKED:
            limit, reason, runnable = None, "test case bị BLOCKED nên không chạy", False
        elif result.message in ("Timeout", limits.OUTPUT_MESSAGE):
            if report.language == "python":
                limit = time_limit_s    # what it records until it is killed is still valid
            else:
                what = ("quá thời gian" if result.message == "Timeout"
                        else "vượt giới hạn output")
                limit, reason = None, f"{what} ở lượt chạy chính nên không đo"
        planned.append(PlannedCase(index, case, result, limit, reason, runnable))
    return planned


class Budget:
    """Total time for one coverage pass. No new case is started once it is used up."""

    def __init__(self, seconds: Optional[float] = None):
        self.seconds = budget_seconds() if seconds is None else seconds
        self._started = time.monotonic()

    def exhausted(self) -> bool:
        return time.monotonic() - self._started >= self.seconds


def budget_seconds() -> float:
    """`UTEST_COVERAGE_BUDGET_S` if it is a number >= 0, else the default."""
    try:
        seconds = float(os.environ[BUDGET_VARIABLE])
    except (KeyError, ValueError):
        return DEFAULT_BUDGET_S
    return seconds if math.isfinite(seconds) and seconds >= 0 else DEFAULT_BUDGET_S


# ------------------------------------------------------------------------ whole reports

def skip_reason(report: RunReport) -> Optional[str]:
    """Why nothing can be measured at all, or None."""
    if not report.contract_ok:
        return "code không khớp contract nên không đo độ phủ"
    if not report.compile_ok:
        return "code không biên dịch / nạp được nên không đo độ phủ"
    return None


def not_measured(message: str, tool: str = "") -> CoverageReport:
    return CoverageReport(status=CoverageStatus.NOT_MEASURED, message=message, tool=tool)


def unavailable(message: str, tool: str = "") -> CoverageReport:
    """The coverage build or the analysis failed."""
    return CoverageReport(status=CoverageStatus.UNAVAILABLE, message=message, tool=tool)


# ------------------------------------------------------------------------------ builder

def branch_id(line: int, number: int) -> str:
    """Id of outcome `number` (0, 1, ...) among the branch outcomes of a line."""
    return f"{line}:{number}"


def _branch_key(identifier: str) -> tuple[int, int]:
    line, number = identifier.split(":")       # ValueError for a malformed id
    return int(line), int(number)


@dataclass
class _Case:
    case: TestCase
    state: str
    reason: str
    lines: set
    counts: dict
    branches: set
    runnable: bool


class CoverageBuilder:
    """Collects what each test case covered and turns it into a CoverageReport."""

    def __init__(self, tool: str = ""):
        self.tool = tool
        self._lines: set[int] = set()
        self._branches: set[str] = set()
        self._cases: list[_Case] = []
        self._notes: list[str] = []
        self._has_counts = False
        self._started = time.monotonic()

    def declare(self, lines: Iterable[int], branches: Iterable[str] = ()) -> None:
        """Everything that could be covered: executable lines and branch outcome ids
        ("<line>:<n>"). May be called more than once. Data about anything else is dropped."""
        self._lines.update(lines)
        for identifier in branches:
            self._lines.add(_branch_key(identifier)[0])
            self._branches.add(identifier)

    def add_case(self, test_case: TestCase, state: str, reason: str = "",
                 line_counts: Union[Mapping[int, int], Iterable[int], None] = None,
                 branch_hits: Union[Mapping[str, int], Iterable[str]] = (),
                 runnable: bool = True) -> None:
        """Call once per test case, in execution order.

        `line_counts`: {line: execution count} (C/C++), or just the executed lines (Python);
        `branch_hits`: ids of the outcomes taken, or {id: count}. Zero counts mean "not
        covered". Data given with state "not_measured" is ignored."""
        if state not in _STATES:
            raise ValueError(f"unknown coverage state {state!r}")
        lines, counts, branches = set(), {}, set()
        if state != NOT_MEASURED:
            if isinstance(line_counts, Mapping):
                self._has_counts = True
                counts = {line: n for line, n in line_counts.items() if n > 0}
                lines = set(counts)
            else:
                lines = set(line_counts or ())
            if isinstance(branch_hits, Mapping):
                branches = {identifier for identifier, n in branch_hits.items() if n > 0}
            else:
                branches = set(branch_hits)
        self._cases.append(_Case(test_case, state, reason, lines, counts, branches, runnable))

    def add_skipped(self, planned: PlannedCase) -> None:
        self.add_case(planned.case, NOT_MEASURED, planned.reason, runnable=planned.runnable)

    def add_note(self, text: str) -> None:
        """A remark that belongs in the report message."""
        self._notes.append(text)

    def build(self) -> CoverageReport:
        line_tests: Counter = Counter()
        branch_tests: Counter = Counter()
        counts: Counter = Counter()
        for item in self._cases:
            line_tests.update(item.lines & self._lines)
            branch_tests.update(item.branches & self._branches)
            counts.update(item.counts)

        branches = sorted(self._branches, key=_branch_key)
        by_line: dict[int, list[BranchOutcome]] = {}
        for identifier in branches:
            by_line.setdefault(_branch_key(identifier)[0], []).append(
                BranchOutcome(id=identifier, tests=branch_tests[identifier]))
        lines = [LineCoverage(line=line, tests=line_tests[line],
                              count=counts[line] if self._has_counts else None,
                              branches=by_line.get(line, []))
                 for line in sorted(self._lines)]

        cases = []
        for item in self._cases:
            covered = sorted(item.lines & self._lines)
            taken = sorted(item.branches & self._branches, key=_branch_key)
            cases.append(CaseCoverage(
                test_case_id=item.case.id, code=item.case.code, state=item.state,
                reason=item.reason, lines=covered, branches=taken,
                unique_lines=[line for line in covered if line_tests[line] == 1],
                unique_branches=[b for b in taken if branch_tests[b] == 1]))

        status, summary = self._status()
        return CoverageReport(
            status=status, message="; ".join(self._notes + summary), tool=self.tool,
            lines_total=len(lines), lines_covered=sum(1 for line in lines if line.tests),
            branches_total=len(branches),
            branches_covered=sum(1 for b in branches if branch_tests[b]),
            lines=lines, cases=cases,
            duration_ms=round((time.monotonic() - self._started) * 1000, 3))

    def _status(self) -> tuple[CoverageStatus, list[str]]:
        runnable = [item for item in self._cases if item.runnable]
        if not runnable:
            return CoverageStatus.NOT_MEASURED, ["không có test case nào chạy được để đo"]
        incomplete = sum(1 for item in runnable if item.state != MEASURED)
        if not incomplete:
            return CoverageStatus.MEASURED, []
        return CoverageStatus.PARTIAL, [
            f"{incomplete}/{len(runnable)} test case không đo được đầy đủ, "
            "độ phủ thực tế có thể cao hơn"]
