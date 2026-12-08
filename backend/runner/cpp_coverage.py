"""C / C++ coverage with gcov (docs/COVERAGE_DESIGN.md §2, §5, §8.1).

A second pass with its own build and processes: the dev code is compiled with --coverage and
without optimisation, every test case writes its data to its own folder, and gcov turns each
folder into line and branch counts. The verdicts of the normal run are never touched.
"""
from __future__ import annotations

import gzip
import json
import os
import secrets
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Optional

from core.schema import LANGUAGE_EXT, Contract, CoverageReport, RunReport, TestCase
from runner import cpp_codegen as codegen
from runner import cpp_runner as build_tools
from runner import limits
from runner.coverage_common import (BUDGET_REASON, MEASURED, NOT_MEASURED, Budget,
                                    CoverageBuilder, PlannedCase, branch_id, not_measured,
                                    plan_cases, skip_reason, unavailable)
from runner.limits import BUILD_LIMITS, ProcessResult, run_limited

GCOV_TIMEOUT_S = 60.0
MAX_MESSAGE = 2000
_UNIT = "utest_unit"                  # gcov names its files after the object file
_EXE = "utest_cov.exe"
_KEEP_FLAGS = ["-fkeep-inline-functions", "-fkeep-static-functions"]
_KEEP_NOTE = ("không giữ được hàm inline / static chưa dùng nên chúng không được tính vào "
              "tổng số dòng")

Counts = tuple[dict[int, int], dict[str, int]]     # {line: count}, {branch id: count}


class CoverageError(Exception):
    """The coverage build or the analysis failed."""


@dataclass
class _Outcome:
    planned: PlannedCase
    reason: str = ""                  # why there is no data
    folder: Optional[Path] = None     # holds the data of this case
    counts: Optional[Counts] = field(default=None)


def measure(runner: "build_tools.CppRunner", source_code: str, contract: Contract,
            test_cases: list[TestCase], report: RunReport,
            time_limit_s: float, files: dict[str, str]) -> CoverageReport:
    reason = skip_reason(report)
    if reason:
        return not_measured(reason)
    budget = Budget()
    compiler = build_tools._find_compiler("gcc" if runner.language == "c" else "g++")
    if compiler is None:
        return unavailable("không tìm thấy trình biên dịch gcc / g++")
    gcov = shutil.which("gcov", path=str(Path(compiler).parent))
    if gcov is None:
        return unavailable("không tìm thấy gcov bên cạnh trình biên dịch")
    try:
        workdir = Path(build_tools._make_workdir())
        try:
            return _measure(runner, compiler, gcov, workdir, source_code, contract,
                            test_cases, report, time_limit_s, budget, files)
        finally:
            build_tools._remove_tree(str(workdir))
    except CoverageError as exc:
        return unavailable(str(exc))
    except (OSError, ValueError, KeyError, TypeError) as exc:   # disk, or unexpected gcov output
        return unavailable(f"không đo được độ phủ: {type(exc).__name__}: {exc}"[:MAX_MESSAGE])


def _measure(runner, compiler: str, gcov: str, workdir: Path, source_code: str,
             contract: Contract, test_cases: list[TestCase], report: RunReport,
             time_limit_s: float, budget: Budget, files: dict[str, str]) -> CoverageReport:
    plan = plan_cases(test_cases, report, time_limit_s)
    cases: dict[int, codegen.Case] = {}
    invalid: dict[int, str] = {}
    for planned in plan:
        if planned.time_limit_s is None:
            continue
        try:
            cases[planned.index] = runner._prepare_case(contract, planned.case)
        except codegen.InvalidInput as exc:
            invalid[planned.index] = str(exc)

    env = build_tools._environment(compiler, workdir)
    builder = CoverageBuilder(_tool_name(gcov, workdir, env))
    source_name, files = build_tools.place_source(contract.module, files, runner.language)
    exe = _build(runner.language, compiler, workdir, env, source_code, source_name, contract,
                 cases, builder, files)

    outcomes = _run_cases(exe, workdir, env, plan, invalid, budget)

    with_data = [o for o in outcomes if o.folder is not None]
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        analysed = list(pool.map(
            lambda o: _analyse(gcov, workdir, o.folder, env, source_name), with_data))
    for outcome, counts in zip(with_data, analysed):
        outcome.counts = counts
        if counts is None:
            outcome.reason = "gcov không đọc được dữ liệu của test case này"

    measured = [o.counts for o in outcomes if o.counts is not None]
    if not measured:      # nothing ran to its end: the compile notes alone give the totals
        folder = workdir / "cov_totals"
        folder.mkdir()
        totals = _analyse(gcov, workdir, folder, env, source_name)
        if totals is None:
            raise CoverageError("gcov không phân tích được file đã biên dịch")
        measured = [totals]
    for lines, branches in measured:
        builder.declare(lines, branches)

    for outcome in outcomes:
        planned = outcome.planned
        if planned.time_limit_s is None:
            builder.add_skipped(planned)
        elif outcome.counts is None:
            builder.add_case(planned.case, NOT_MEASURED, outcome.reason)
        else:
            builder.add_case(planned.case, MEASURED, "", *outcome.counts)
    return builder.build()


# ----------------------------------------------------------------------------- build and run

def _build(language: str, compiler: str, workdir: Path, env: dict[str, str], source_code: str,
           source_name: str, contract: Contract, cases: dict[int, codegen.Case],
           builder: CoverageBuilder, files: dict[str, str]) -> Path:
    ext = LANGUAGE_EXT[language]
    header, _ = codegen.generate_header(contract, language)
    io_header, io_source = codegen.generate_io(language, "utest_" + secrets.token_hex(8))
    exe = workdir / _EXE
    (workdir / "cov").mkdir()

    def compile_(flags: list[str], *arguments: str) -> ProcessResult:
        result = run_limited([compiler, *flags, *arguments], workdir,
                             build_tools.COMPILE_TIMEOUT_S, env, BUILD_LIMITS)
        if result.timed_out or result.returncode != 0:
            raise CoverageError("biên dịch để đo độ phủ không thành công: "
                                + build_tools._build_output(result)[-MAX_MESSAGE:])
        return result

    # as in the normal build, the dev code is compiled before the driver exists
    build_tools._write_files(workdir, {
        source_name: source_code.lstrip("﻿"),
        codegen.HEADER_NAME: header,
        _UNIT + ext: codegen.generate_unit(contract, language, source_name),
    })
    sources = build_tools.extra_sources(workdir, contract, files, language)
    normal = build_tools._compiler_flags(language)
    unoptimised = build_tools._compiler_flags(language, "-O0")   # for the dev code only

    def build(keep: list[str]) -> None:
        compile_(unoptimised, "--coverage", *keep, "-c", _UNIT + ext, "-o", f"cov/{_UNIT}.o")
        build_tools._write_files(workdir, {
            codegen.IO_HEADER_NAME: io_header,
            "utest_io" + ext: io_source,
            "utest_driver" + ext: codegen.generate_driver(language, cases),
        })
        compile_(normal, "-DUTEST_COVERAGE", "-c", "utest_driver" + ext, "utest_io" + ext)
        # only the module under test is measured; the other files are built as usual
        objects = [f"utest_obj{index}.o" for index in range(len(sources))]
        for source, obj in zip(sources, objects):
            compile_(normal, *build_tools.source_arguments(source, files), "-c", source, "-o", obj)
        compile_(normal, "utest_driver.o", "utest_io.o", f"cov/{_UNIT}.o",
                 *objects, "--coverage", "-o", exe.name, "-lm")

    try:
        build(_KEEP_FLAGS)
    except CoverageError:
        build([])
        builder.add_note(_KEEP_NOTE)
    build_tools._remove_all_but(workdir, exe)     # the code under test finds no generated sources
    return exe


def _data_environment(env: dict[str, str], folder: str) -> dict[str, str]:
    """Send the .gcda file to `folder` (relative to the work folder, or absolute when the
    program runs in another current folder)."""
    return {**env, "GCOV_PREFIX": folder, "GCOV_PREFIX_STRIP": "99"}


def _run_cases(exe: Path, workdir: Path, env: dict[str, str], plan: list[PlannedCase],
               invalid: dict[int, str], budget: Budget) -> list[_Outcome]:
    try:    # the first start of a new exe can be slow (virus scanner)
        run_limited([str(exe)], workdir, build_tools.WARMUP_TIMEOUT_S,
                    _data_environment(env, "cov_warmup"))
    except OSError:
        pass
    nonce = secrets.token_hex(16)
    run_env = {**env, codegen.NONCE_VARIABLE: nonce}

    outcomes = []
    for planned in plan:
        outcome = _Outcome(planned)
        outcomes.append(outcome)
        if planned.time_limit_s is None:
            continue
        if planned.index in invalid:
            outcome.reason = invalid[planned.index]
        elif budget.exhausted():
            outcome.reason = BUDGET_REASON
        else:
            relative = f"cov_cases/{planned.index}"
            folder = workdir / relative
            folder.mkdir(parents=True)
            try:
                # own current folder per case: files one case writes must not change the next
                case_dir = tempfile.mkdtemp(dir=workdir)
                try:
                    process = run_limited([str(exe), str(planned.index)], case_dir,
                                          planned.time_limit_s,
                                          _data_environment(run_env, folder.resolve().as_posix()))
                finally:
                    shutil.rmtree(case_dir, ignore_errors=True)
            except OSError as exc:
                outcome.reason = f"không chạy được chương trình đo: {exc}"
                continue
            outcome.reason = _no_data_reason(process, folder / f"{_UNIT}.gcda")
            if not outcome.reason:
                outcome.folder = folder
    return outcomes


def _no_data_reason(process: ProcessResult, data: Path) -> str:
    """Why the data of this run must not be used, or "" if it is good."""
    # a killed process did not leave its blocks normally: whatever it wrote would over-report
    if process.timed_out:
        return "quá thời gian khi đo"
    if process.output_exceeded:
        return "vượt giới hạn output khi đo"
    if data.is_file():
        return ""
    if process.memory_exceeded:
        return "vượt giới hạn bộ nhớ nên không ghi được dữ liệu"
    code = process.returncode & 0xFFFFFFFF
    how = build_tools._EXIT_REASONS.get(code) or f"exit code {process.returncode}"
    return f"chương trình kết thúc mà không ghi dữ liệu độ phủ ({how})"


# ------------------------------------------------------------------------------------ gcov

def _tool_name(gcov: str, workdir: Path, env: dict[str, str]) -> str:
    result = run_limited([gcov, "--version"], workdir, GCOV_TIMEOUT_S, env, BUILD_LIMITS)
    words = result.stdout.decode("utf-8", "replace").split("\n", 1)[0].split()
    return f"gcov {words[-1]}" if words else "gcov"


def _analyse(gcov: str, workdir: Path, folder: Path, env: dict[str, str],
             source_name: str) -> Optional[Counts]:
    """Run gcov on the data in `folder` (none: every count is 0). None if that fails."""
    shutil.copyfile(workdir / "cov" / f"{_UNIT}.gcno", folder / f"{_UNIT}.gcno")
    result = run_limited([gcov, "-i", "-b", f"{_UNIT}.gcda"], folder, GCOV_TIMEOUT_S, env,
                         BUILD_LIMITS)
    reports = list(folder.glob("*.gcov.json.gz"))
    # a damaged data file gives "stamp mismatch" and zero counts, with exit code 0
    if result.timed_out or result.returncode != 0 or b"mismatch" in result.stderr or not reports:
        return None
    try:
        with gzip.open(reports[0], "rb") as stream:
            data = json.loads(stream.read().decode("utf-8", "replace"))
        return parse_gcov(data, source_name)
    except (OSError, EOFError, ValueError, KeyError, TypeError):
        return None


def parse_gcov(data: dict, source_name: str) -> Counts:
    """Line and branch counts of the dev file from gcov's JSON (design §2.4).

    A line has one entry per function that has code on it. Template instantiations share the
    place where the function starts, so their branch counts are added position by position;
    different functions on one line keep their own branches."""
    lines: dict[int, int] = {}
    groups: dict[int, dict[tuple[int, int], list[int]]] = {}
    for file in data["files"]:
        if PureWindowsPath(file["file"]).name != PureWindowsPath(source_name).name:
            continue                                      # headers and the wrapper
        functions = {f["name"]: f for f in file.get("functions", [])}
        for entry in file.get("lines", []):
            function = functions.get(entry.get("function_name"), {})
            if function.get("demangled_name", "").startswith("utest_user_main"):
                continue                                  # the dev's own main never runs
            line = entry["line_number"]
            lines[line] = lines.get(line, 0) + entry["count"]
            outcomes = _decision_counts(entry.get("branches", []))
            if not outcomes:
                continue
            place = (function.get("start_line", 0), function.get("start_column", 0))
            merged = groups.setdefault(line, {}).setdefault(place, [])
            merged.extend([0] * (len(outcomes) - len(merged)))
            for position, count in enumerate(outcomes):
                merged[position] += count

    branches: dict[str, int] = {}
    for line, by_function in groups.items():
        counts = [count for place in sorted(by_function) for count in by_function[place]]
        for number, count in enumerate(counts):
            branches[branch_id(line, number)] = count
    return lines, branches


def _decision_counts(branches: list[dict]) -> list[int]:
    """Counts of the branches that belong to a decision: a call that may throw adds two edges
    (the exception edge and the "fallthrough" right before it), which are dropped."""
    dropped = set()
    for index, branch in enumerate(branches):
        if branch.get("throw"):
            dropped.add(index)
            if index and branches[index - 1].get("fallthrough"):
                dropped.add(index - 1)
    return [branch["count"] for index, branch in enumerate(branches) if index not in dropped]
