"""Runner interface. Each language runner implements this; the API only talks to `get_runner()`."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any, Optional

from core.compare import clean_text
from core.schema import (Contract, CoverageReport, CoverageStatus, Language, RunReport, Status,
                         TestCase, TestResult)

DEFAULT_TIME_LIMIT_S = 2.0


def result(case: TestCase, status: Status, *, actual: Any = None, message: str = "",
           time_ms: float = 0.0) -> TestResult:
    return TestResult(test_case_id=case.id, code=case.code, status=status, actual=actual,
                      message=message, time_ms=round(time_ms, 3))


def contract_mismatch(report: RunReport, errors: list[str], cases: list[TestCase]) -> RunReport:
    report.contract_ok = False
    report.contract_errors = errors
    report.results = [result(c, Status.BLOCKED, message="Contract mismatch") for c in cases]
    return report


def compile_error(report: RunReport, output: str, cases: list[TestCase],
                  message: str = "Compile error") -> RunReport:
    """The code could not be built or loaded. `compile_ok` means exactly that."""
    missing = [name for name in dict.fromkeys(re.findall(
        r"fatal error: ([^:\n]+): No such file or directory", output))
        if not name.rsplit("/", 1)[-1].startswith("utest_")]    # UTest's own files cannot be sent
    if missing:
        names = ", ".join(missing)
        message = f"{message}: thiếu file {names}"
        output = (f"Thiếu file {names}: nộp kèm (ô \"File kèm\" hoặc \"Chọn thư mục\") "
                  f"hoặc bỏ #include đó.\n{output}")
    report.compile_ok = False
    report.compile_output = clean_text(output)
    report.results = [result(c, Status.BLOCKED, message=clean_text(message)) for c in cases]
    return report


class Runner(ABC):
    language: Language

    @abstractmethod
    def generate_skeleton(self, contract: Contract) -> str:
        """Return a code file dev can fill in: every contract function with the exact
        signature and an empty / TODO body. Must compile (C/C++) / import (Python) as-is."""

    @abstractmethod
    def run(self, source_code: str, contract: Contract, test_cases: list[TestCase],
            time_limit_s: float = DEFAULT_TIME_LIMIT_S,
            files: Optional[dict[str, str]] = None) -> RunReport:
        """1. Check the source matches the contract (functions + signatures).
              Mismatch -> contract_ok=False, every result BLOCKED.
           2. Generate the test driver, build (C/C++), run each test case in its own process
              with a time limit, compare with core.compare.compare_value.
           3. Never raise for bad user code — always return a RunReport.
           `files`: other files of the project by name (headers, modules), C/C++ only."""

    def measure_coverage(self, source_code: str, contract: Contract, test_cases: list[TestCase],
                         report: RunReport,
                         time_limit_s: float = DEFAULT_TIME_LIMIT_S,
                         files: Optional[dict[str, str]] = None) -> CoverageReport:
        """Separate pass after `run` (docs/COVERAGE_DESIGN.md §8). Never changes verdicts."""
        return CoverageReport(status=CoverageStatus.UNAVAILABLE, message="not supported")
