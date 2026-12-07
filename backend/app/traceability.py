"""Requirement traceability: what the latest run of every language says about each test case."""
from __future__ import annotations

import json
from typing import Iterable

from app.models import LanguageTrace, StoredTestCase, Submission, TraceabilityRow
from app.repository import json_safe
from core.schema import Status, TestResult

# What decides the outcome of a run (the snapshot fields of TestResult).
EXECUTED_FIELDS = ("function", "inputs", "expected", "compare")
_WORST_FIRST = (Status.FAIL, Status.BLOCKED, Status.NOT_RUN, Status.PASS)


def _worst(statuses: Iterable[Status]) -> Status:
    return min(statuses, key=_WORST_FIRST.index, default=Status.NOT_RUN)


def _executed(item: StoredTestCase | TestResult) -> str:
    # Compared as JSON text: in Python 1 == 1.0 == True, but a driver sees different values.
    data = item.model_dump(include=set(EXECUTED_FIELDS))
    return json.dumps(json_safe(data), sort_keys=True)


def _status_of(tc: StoredTestCase, results: dict) -> Status:
    """NOT_RUN when the run did not include the test case, or ran an older form of it."""
    result = results.get(tc.id, results.get(tc.code))
    if result is None:
        return Status.NOT_RUN
    if result.function is None:  # stored before snapshots: trust it only if never edited
        return result.status if tc.revision == 1 else Status.NOT_RUN
    return result.status if _executed(result) == _executed(tc) else Status.NOT_RUN


def build(test_cases: list[StoredTestCase],
          submissions: list[Submission]) -> list[TraceabilityRow]:
    """`submissions` oldest first. Only languages that have been submitted take part."""
    latest = {submission.language: submission for submission in submissions}
    runs: dict[str, tuple[int, dict]] = {}
    for language, submission in sorted(latest.items()):
        # Matched by id (survives a code rename), else by code.
        results = {r.code if r.test_case_id is None else r.test_case_id: r
                   for r in submission.report.results}
        runs[language] = (submission.id, results)

    by_requirement: dict[str, list[StoredTestCase]] = {}
    for tc in test_cases:
        by_requirement.setdefault(tc.requirement_id, []).append(tc)

    rows: list[TraceabilityRow] = []
    for requirement_id, members in by_requirement.items():
        by_language: dict[str, LanguageTrace] = {}
        for language, (submission_id, results) in runs.items():
            statuses = {tc.code: _status_of(tc, results) for tc in members}
            by_language[language] = LanguageTrace(
                submission_id=submission_id, status=_worst(statuses.values()),
                latest_status=statuses)
        combined = {tc.code: _worst(t.latest_status[tc.code] for t in by_language.values())
                    for tc in members}
        rows.append(TraceabilityRow(
            requirement_id=requirement_id, test_cases=[tc.code for tc in members],
            latest_status=combined, status=_worst(combined.values()), by_language=by_language))
    # Sorted by requirement id; test cases without one come last.
    return sorted(rows, key=lambda r: (r.requirement_id == "", r.requirement_id))
