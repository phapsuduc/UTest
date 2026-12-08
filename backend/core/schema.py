"""Shared data schema — the single source of truth used by the API, the runners and the frontend.

Do NOT change field names here without updating docs/CONTRACTS.md and telling every module owner.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- types

# Data types a contract may use. Mapping to each language is defined in docs/CONTRACTS.md.
# Fixed-width types (byte size explicit) are the primary set — the way embedded / system devs
# write C and C++ (<stdint.h>). The old "int"/"long"/"double" names stay accepted as legacy
# aliases so existing contracts keep working, but the UI no longer offers them.

INT_RANGES: dict[str, tuple[int, int]] = {
    "int8": (-2**7, 2**7 - 1),    "uint8": (0, 2**8 - 1),
    "int16": (-2**15, 2**15 - 1), "uint16": (0, 2**16 - 1),
    "int32": (-2**31, 2**31 - 1), "uint32": (0, 2**32 - 1),
    "int64": (-2**63, 2**63 - 1), "uint64": (0, 2**64 - 1),
}
FLOAT_TYPES = ["float32", "float64"]
SCALAR_TYPES = list(INT_RANGES) + FLOAT_TYPES + ["bool", "char", "string"]
ARRAY_TYPES = [t + "[]" for t in list(INT_RANGES) + FLOAT_TYPES] + ["string[]"]
SUPPORTED_TYPES = SCALAR_TYPES + ARRAY_TYPES
FLOAT32_MAX = float.fromhex("0x1.fffffep+127")
# Smallest number that rounds to inf as float32; "3.4028235e38" (FLT_MAX text) is still in range.
FLOAT32_OVERFLOW = FLOAT32_MAX + 2.0 ** 103

LEGACY_ALIASES = {"int": "int32", "long": "int64", "double": "float64",
                  "int[]": "int32[]", "double[]": "float64[]"}

DataType = Literal[
    "int8", "uint8", "int16", "uint16", "int32", "uint32", "int64", "uint64",
    "float32", "float64", "bool", "char", "string",
    "int8[]", "uint8[]", "int16[]", "uint16[]", "int32[]", "uint32[]", "int64[]", "uint64[]",
    "float32[]", "float64[]", "string[]",
    "void",
    # legacy aliases
    "int", "long", "double", "int[]", "double[]",
]


def canonical_type(t: str) -> str:
    """Legacy alias -> fixed-width name ("int" -> "int32"); other names unchanged."""
    return LEGACY_ALIASES.get(t, t)


def element_type(t: str) -> str | None:
    """"uint8[]" -> "uint8"; scalars -> None."""
    t = canonical_type(t)
    return t[:-2] if t.endswith("[]") else None


def int_range(t: str) -> tuple[int, int] | None:
    """Value range of an integer type (scalar or the element of an array), else None."""
    t = canonical_type(t)
    return INT_RANGES.get(element_type(t) or t)

Language = Literal["python", "c", "cpp"]
LANGUAGE_EXT = {"python": ".py", "c": ".c", "cpp": ".cpp"}


# ------------------------------------------------------------------------ contract

class Param(BaseModel):
    name: str
    type: DataType
    # numeric range, used for validation + boundary-value suggestions. int kept exact (int64/uint64).
    min: Optional[Union[int, float]] = None
    max: Optional[Union[int, float]] = None
    description: str = ""
    # C/C++ only. "out": the function writes the value through a pointer (`int16_t* trai`);
    # test cases give no input for it and expect its value in the result.
    direction: Literal["in", "out"] = "in"
    # C/C++ only: the type name the code uses instead of the mapped one, e.g. an enum `lenh_t`.
    # Integer types only; values in test cases stay numbers.
    c_type: str = ""


class Returns(BaseModel):
    type: DataType
    description: str = ""
    c_type: str = ""          # as Param.c_type


class FunctionSpec(BaseModel):
    name: str
    description: str = ""
    params: list[Param] = Field(default_factory=list)
    returns: Returns

    def inputs(self) -> list[Param]:
        """The parameters a test case gives a value for, in order."""
        return [p for p in self.params if p.direction == "in"]

    def outputs(self) -> dict[str, str]:
        """Result key -> type when the function has out parameters, else empty. The result is
        then an object: "return" (unless void) and one key per out parameter."""
        outs = {p.name: p.type for p in self.params if p.direction == "out"}
        if not outs:
            return {}
        returned = {} if canonical_type(self.returns.type) == "void" else {"return": self.returns.type}
        return {**returned, **outs}


class ContractStatus(str, Enum):
    DRAFT = "draft"      # still being negotiated by tester + dev, editable
    LOCKED = "locked"    # agreed; read-only. Changes require a new version.


class Contract(BaseModel):
    id: Optional[int] = None
    module: str                          # e.g. "tinh_toan" -> dev file tinh_toan.py / .c / .cpp
    version: int = 1
    status: ContractStatus = ContractStatus.DRAFT
    languages: list[Language] = Field(default_factory=lambda: ["python", "c", "cpp"])
    functions: list[FunctionSpec] = Field(default_factory=list)
    # C/C++ source the tester writes for the functions the code calls but does not own
    # (base SW, drivers). Built and linked with every C/C++ submission.
    stubs: str = ""
    approved_by_tester: bool = False
    approved_by_dev: bool = False

    def get_function(self, name: str) -> Optional[FunctionSpec]:
        return next((f for f in self.functions if f.name == name), None)


# ----------------------------------------------------------------------- test case

class Technique(str, Enum):  # ISTQB test design techniques
    EP = "equivalence_partitioning"
    BVA = "boundary_value_analysis"
    DT = "decision_table"
    ST = "state_transition"
    EG = "error_guessing"
    OTHER = "other"


class Priority(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Expected(BaseModel):
    kind: Literal["value", "error"] = "value"   # "error" = function must raise / fail
    value: Any = None


class Compare(BaseModel):
    mode: Literal["exact", "float"] = "exact"
    tolerance: float = 1e-6


class TestCase(BaseModel):
    """ISTQB-style test case. `function`, `inputs`, `expected`, `compare` drive execution;
    the other fields are documentation / traceability."""
    id: Optional[int] = None
    contract_id: Optional[int] = None
    code: str                                  # e.g. "TC_TINHTONG_001"
    title: str
    requirement_id: str = ""
    technique: Technique = Technique.OTHER
    priority: Priority = Priority.MEDIUM
    preconditions: str = ""
    steps: str = ""
    postconditions: str = ""
    function: str                              # must exist in the contract
    inputs: list[Any] = Field(default_factory=list)   # positional: the contract's "in" params
    # expected.value: the return value, or for a function with out params an object
    # {"return": ..., "<out param>": ...} (see FunctionSpec.outputs)
    expected: Expected = Field(default_factory=Expected)
    compare: Compare = Field(default_factory=Compare)
    needs_review: bool = False                 # set when the contract version changes


# -------------------------------------------------------------------------- result

class Status(str, Enum):  # ISTQB execution status
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    NOT_RUN = "NOT_RUN"


class TestResult(BaseModel):
    test_case_id: Optional[int] = None
    code: str
    status: Status
    actual: Any = None
    message: str = ""        # "Wrong answer", "Timeout", "Runtime error: ...", "Compile error"...
    time_ms: float = 0.0
    # Snapshot of what was executed (filled by the API when storing a submission), so old
    # reports stay true after the test case is edited. None for results stored before this field.
    function: Optional[str] = None
    inputs: Optional[list[Any]] = None
    expected: Optional[Expected] = None
    compare: Optional[Compare] = None


# ------------------------------------------------------------------------ coverage
# Design: docs/COVERAGE_DESIGN.md §6. Stored separately from RunReport (table `coverage`).

class CoverageStatus(str, Enum):
    MEASURED = "measured"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    NOT_MEASURED = "not_measured"


class BranchOutcome(BaseModel):
    id: str                       # "12:0", unique in the report
    tests: int = 0                # number of test cases that took it


class LineCoverage(BaseModel):
    line: int                     # 1-based, in the stored source_code
    tests: int = 0                # number of test cases that executed it (0 = not covered)
    count: Optional[int] = None   # executions, C/C++ only
    branches: list[BranchOutcome] = Field(default_factory=list)


class CaseCoverage(BaseModel):
    test_case_id: Optional[int] = None
    code: str
    state: Literal["measured", "partial", "not_measured"]
    reason: str = ""
    lines: list[int] = Field(default_factory=list)          # covered by this case
    branches: list[str] = Field(default_factory=list)       # outcome ids taken by this case
    unique_lines: list[int] = Field(default_factory=list)   # covered by this case only
    unique_branches: list[str] = Field(default_factory=list)


class CoverageReport(BaseModel):
    version: int = 1
    status: CoverageStatus = CoverageStatus.NOT_MEASURED
    message: str = ""             # why unavailable / partial; compiler output tail
    tool: str = ""                # "gcov 9.2.0", "python 3.12 sys.monitoring"
    lines_total: int = 0
    lines_covered: int = 0
    branches_total: int = 0
    branches_covered: int = 0
    lines: list[LineCoverage] = Field(default_factory=list)
    cases: list[CaseCoverage] = Field(default_factory=list)
    duration_ms: float = 0.0


class RunReport(BaseModel):
    language: Language
    contract_ok: bool = True
    contract_errors: list[str] = Field(default_factory=list)   # e.g. "missing function tinh_tong"
    compile_ok: bool = True
    compile_output: str = ""
    results: list[TestResult] = Field(default_factory=list)

    @property
    def summary(self) -> dict[str, int]:
        out = {s.value: 0 for s in Status}
        for r in self.results:
            out[r.status.value] += 1
        return out
