"""Dev code upload and execution.

The endpoints are plain `def`, so FastAPI runs them (including the blocking runner) in its
threadpool and the event loop stays free.
"""
from __future__ import annotations

import logging
import threading
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app import repository as repo
from app.auth import require
from app.db import connect
from app.models import Submission, SubmissionDetail, User
from app.runners import load_runner
from app.traceability import EXECUTED_FIELDS
from app.validation import check_test_case
from core.schema import (LANGUAGE_EXT, Contract, ContractStatus, CoverageReport, CoverageStatus,
                         Language, RunReport, Status, TestCase, TestResult)

router = APIRouter(tags=["submissions"])
log = logging.getLogger("utest.api")

MAX_SOURCE_BYTES = 1_000_000
# Few parallel builds: five g++ at once starve each other into false Timeout FAILs.
_RUN_SLOTS = threading.BoundedSemaphore(2)


def _read_source(file: UploadFile) -> str:
    raw = file.file.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        raise HTTPException(413, f"File code lớn hơn {MAX_SOURCE_BYTES} byte")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "File code phải là văn bản mã hóa UTF-8") from exc


def _execute(source: str, contract: Contract, test_cases: list[TestCase],
             language: str) -> tuple[RunReport, list[TestCase]]:
    """Run the test cases. Ones that no longer fit the contract are reported BLOCKED
    without being handed to the runner.

    Also returns the cases that were handed over, as they were before the run.
    """
    sent = [tc.model_copy(deep=True) for tc in test_cases]  # as they were before the run
    runnable: list[TestCase] = []
    blocked: list[TestResult] = []
    for tc in test_cases:
        errors, _ = check_test_case(tc, contract)
        if errors:
            function = contract.get_function(tc.function)
            fits_signature = function is not None and len(tc.inputs) == len(function.params)
            prefix = "Invalid test input" if fits_signature else "Contract mismatch"
            blocked.append(TestResult(test_case_id=tc.id, code=tc.code, status=Status.BLOCKED,
                                      message=f"{prefix}: " + "; ".join(errors)))
        else:
            runnable.append(tc)

    runner = load_runner(language)
    executed = {tc.id for tc in runnable}
    try:
        with _RUN_SLOTS:
            report = runner.run(source, contract, runnable)
    except NotImplementedError as exc:
        log.warning("runner for %s is not available: %s", language, exc)
        raise HTTPException(501, f"Chưa có bộ chạy cho ngôn ngữ '{language}'") from exc
    except Exception as exc:
        log.exception("runner failed for contract %s (%s)", contract.id, language)
        raise HTTPException(500, f"Lỗi khi chạy test ({type(exc).__name__}). "
                                 "Chi tiết trong log máy chủ.") from exc

    if blocked:
        order = {tc.code: index for index, tc in enumerate(test_cases)}
        report.results = sorted([*report.results, *blocked],
                                key=lambda r: order.get(r.code, len(order)))
    _record_snapshots(report, sent)
    return report, [tc for tc in sent if tc.id in executed]


def _record_snapshots(report: RunReport, test_cases: list[TestCase]) -> None:
    """Keep what was executed with every result, so the report stays true after edits."""
    by_id = {tc.id: tc for tc in test_cases}
    by_code = {tc.code: tc for tc in test_cases}
    for result in report.results:
        tc = by_id.get(result.test_case_id) or by_code.get(result.code)
        if tc is not None:
            result.test_case_id = tc.id
        for field in EXECUTED_FIELDS:
            setattr(result, field, None if tc is None else getattr(tc, field))


def _measure_coverage(submission_id: int, source: str, contract: Contract,
                      test_cases: list[TestCase], report: RunReport, language: str) -> None:
    """The optional second pass. The submission is already stored, and nothing that goes
    wrong here may turn the request into a failure."""
    try:
        with _RUN_SLOTS:
            coverage = load_runner(language).measure_coverage(source, contract, test_cases, report)
        with connect(write=True) as conn:
            repo.save_coverage(conn, submission_id, coverage)
    except Exception as exc:
        log.exception("coverage failed for submission %s (%s)", submission_id, language)
        unavailable = CoverageReport(
            status=CoverageStatus.UNAVAILABLE,
            message=f"Không đo được độ phủ ({type(exc).__name__}). Chi tiết trong log máy chủ.")
        try:
            with connect(write=True) as conn:
                repo.save_coverage(conn, submission_id, unavailable)
        except Exception:
            log.exception("could not record the coverage failure of submission %s", submission_id)


def _record_not_measured(submission_id: int, report: RunReport) -> None:
    """Coverage was asked for but the code never ran: say why, so it does not look as if
    nobody asked."""
    reason = ("code không khớp contract" if not report.contract_ok
              else "code không biên dịch hoặc không nạp được")
    try:
        with connect(write=True) as conn:
            repo.save_coverage(conn, submission_id, CoverageReport(
                status=CoverageStatus.NOT_MEASURED,
                message=f"Không đo được độ phủ vì {reason}."))
    except Exception:
        log.exception("could not record why submission %s has no coverage", submission_id)


@router.post("/contracts/{contract_id}/submissions", response_model=Submission)
def create_submission(contract_id: int, file: UploadFile = File(...),
                      language: Language = Form(...),
                      coverage: bool = Form(False),
                      user: User = Depends(require("dev"))):
    with connect() as conn:
        contract = repo.get_contract(conn, contract_id)
        test_cases = repo.list_test_cases(conn, contract_id)
    if contract.status != ContractStatus.LOCKED:
        raise HTTPException(409, "Contract còn là bản nháp. Tester và Dev phải duyệt "
                                 "trước khi nộp code.")
    if language not in contract.languages:
        raise HTTPException(422, f"Contract này không cho phép ngôn ngữ '{language}' "
                                 f"({', '.join(contract.languages)})")

    source = _read_source(file)
    # Keep only the base name, whatever path style the client sent.
    filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
    filename = filename or contract.module + LANGUAGE_EXT[language]

    report, executed = _execute(source, contract, test_cases, language)  # no DB lock held

    with connect(write=True) as conn:
        saved = repo.insert_submission(conn, contract, language, filename, source, report,
                                       user_id=user.id)
    if coverage:
        if report.compile_ok and report.contract_ok:
            _measure_coverage(saved.id, source, contract, executed, report, language)
        else:
            _record_not_measured(saved.id, report)
    return Submission(**saved.model_dump(exclude={"source_code"}))


@router.get("/contracts/{contract_id}/submissions", response_model=list[Submission])
def list_submissions(contract_id: int):
    with connect() as conn:
        repo.get_contract(conn, contract_id)
        return repo.list_submissions(conn, contract_id)


@router.get("/submissions/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: int):
    with connect() as conn:
        return repo.get_submission(conn, submission_id)


@router.get("/submissions/{submission_id}/coverage", response_model=CoverageReport)
def get_coverage(submission_id: int):
    with connect() as conn:
        return repo.get_coverage(conn, submission_id)
