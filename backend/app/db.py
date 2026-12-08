"""SQLite connection and table definitions. Nested data is stored in JSON text columns."""
from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parents[1] / "data" / "utest.db"
log = logging.getLogger("utest.api")

_USER_REF = "INTEGER REFERENCES users(id)"

# Who did what, and when (UTC ISO text). All nullable: rows from before login keep NULL.
# Listed once here for the migration; the CREATE TABLE statements below repeat them.
AUDIT_COLUMNS: dict[str, dict[str, str]] = {
    "contracts": {
        "created_by": _USER_REF, "created_at": "TEXT",
        "updated_by": _USER_REF, "updated_at": "TEXT",
        "tester_approver_id": _USER_REF, "tester_approved_at": "TEXT",
        "dev_approver_id": _USER_REF, "dev_approved_at": "TEXT",
    },
    "test_cases": {
        "created_by": _USER_REF, "created_at": "TEXT",
        "updated_by": _USER_REF, "updated_at": "TEXT",
    },
    "submissions": {"submitted_by": _USER_REF},
}
# Later columns with a default, added to older databases the same way.
NEW_COLUMNS: dict[str, dict[str, str]] = {
    "contracts": {"stubs": "TEXT NOT NULL DEFAULT ''"},
    "submissions": {"extra_files": "TEXT NOT NULL DEFAULT '{}'"},   # JSON {name: text}
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    display_name  TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    roles         TEXT    NOT NULL,            -- JSON list
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,               -- sha256 of the cookie value
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL                   -- UTC ISO
);

CREATE TABLE IF NOT EXISTS contracts (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    module             TEXT    NOT NULL,
    version            INTEGER NOT NULL,
    status             TEXT    NOT NULL,
    languages          TEXT    NOT NULL,   -- JSON
    functions          TEXT    NOT NULL,   -- JSON
    stubs              TEXT    NOT NULL DEFAULT '',
    approved_by_tester INTEGER NOT NULL DEFAULT 0,
    approved_by_dev    INTEGER NOT NULL DEFAULT 0,
    revision           INTEGER NOT NULL DEFAULT 1,   -- +1 on every write
    created_by         INTEGER REFERENCES users(id),
    created_at         TEXT,
    updated_by         INTEGER REFERENCES users(id),
    updated_at         TEXT,
    tester_approver_id INTEGER REFERENCES users(id),
    tester_approved_at TEXT,
    dev_approver_id    INTEGER REFERENCES users(id),
    dev_approved_at    TEXT
);

CREATE TABLE IF NOT EXISTS test_cases (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id    INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    code           TEXT    NOT NULL,
    title          TEXT    NOT NULL,
    requirement_id TEXT    NOT NULL,
    technique      TEXT    NOT NULL,
    priority       TEXT    NOT NULL,
    preconditions  TEXT    NOT NULL,
    steps          TEXT    NOT NULL,
    postconditions TEXT    NOT NULL,
    function       TEXT    NOT NULL,
    inputs         TEXT    NOT NULL,       -- JSON
    expected       TEXT    NOT NULL,       -- JSON
    compare        TEXT    NOT NULL,       -- JSON
    needs_review   INTEGER NOT NULL DEFAULT 0,
    revision       INTEGER NOT NULL DEFAULT 1,  -- +1 on every write
    created_by     INTEGER REFERENCES users(id),
    created_at     TEXT,
    updated_by     INTEGER REFERENCES users(id),
    updated_at     TEXT,
    UNIQUE (contract_id, code)
);

CREATE TABLE IF NOT EXISTS submissions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id      INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    contract_version INTEGER NOT NULL,
    language         TEXT    NOT NULL,
    filename         TEXT    NOT NULL,
    created_at       TEXT    NOT NULL,
    source_code      TEXT    NOT NULL,
    extra_files      TEXT    NOT NULL DEFAULT '{}',   -- JSON {name: text}
    report           TEXT    NOT NULL,     -- JSON (RunReport)
    summary          TEXT    NOT NULL,     -- JSON
    submitted_by     INTEGER REFERENCES users(id)
);

-- Its own table: the submission list loads every report, coverage is read one at a time.
CREATE TABLE IF NOT EXISTS coverage (
    submission_id INTEGER PRIMARY KEY REFERENCES submissions(id) ON DELETE CASCADE,
    data          TEXT    NOT NULL      -- JSON (CoverageReport)
);

CREATE INDEX IF NOT EXISTS idx_submissions_contract ON submissions(contract_id);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""


def db_path() -> Path:
    """`UTEST_DB` overrides the default location (read on every call, so tests can set it)."""
    return Path(os.environ.get("UTEST_DB") or DEFAULT_DB_PATH)


def _open() -> sqlite3.Connection:
    # isolation_level=None: transactions are started and ended explicitly below.
    conn = sqlite3.connect(db_path(), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_revision_columns(conn: sqlite3.Connection) -> None:
    for table in ("contracts", "test_cases"):
        if "revision" not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
            log.info("database migration: added %s.revision", table)


def _add_audit_columns(conn: sqlite3.Connection) -> None:
    before_login = "tester_approver_id" not in _columns(conn, "contracts")
    for table, columns in [*AUDIT_COLUMNS.items(), *NEW_COLUMNS.items()]:
        present = _columns(conn, table)
        for name, definition in columns.items():
            if name not in present:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                log.info("database migration: added %s.%s", table, name)
    if before_login:
        # An anonymous approval cannot satisfy "two different people": drafts are approved
        # again. Locked contracts stay locked.
        reset = conn.execute(
            "UPDATE contracts SET approved_by_tester = 0, approved_by_dev = 0, "
            "revision = revision + 1 "
            "WHERE status = 'draft' AND (approved_by_tester = 1 OR approved_by_dev = 1)").rowcount
        if reset:
            log.warning("database migration: approvals of %d draft contract(s) were reset; "
                        "they must be approved again by signed-in users", reset)


def _withdraw_unattributed_approvals(conn: sqlite3.Connection) -> None:
    """A contract created since login existed can only carry approvals with a name. The demo
    seed used to claim some without one; those contracts go back to draft. Contracts from
    before login (no creation time) are genuine, and one with submissions is left as the
    record of what was run."""
    changed = conn.execute(
        "UPDATE contracts SET status = 'draft', approved_by_tester = 0, approved_by_dev = 0, "
        "tester_approver_id = NULL, tester_approved_at = NULL, "
        "dev_approver_id = NULL, dev_approved_at = NULL, revision = revision + 1 "
        "WHERE created_at IS NOT NULL "
        "AND ((approved_by_tester = 1 AND tester_approver_id IS NULL) "
        "  OR (approved_by_dev = 1 AND dev_approver_id IS NULL)) "
        "AND NOT EXISTS (SELECT 1 FROM submissions WHERE contract_id = contracts.id)").rowcount
    if changed:
        log.warning("database migration: %d contract(s) showed approvals nobody gave and are "
                    "drafts again", changed)


def _make_versions_unique(conn: sqlite3.Connection) -> None:
    """Older databases may hold several contracts with the same module and version. A locked
    one (else the oldest) keeps the number; the others move to the next free version."""
    rows = conn.execute("SELECT id, module, version FROM contracts "
                        "ORDER BY module, version, status != 'locked', id").fetchall()
    highest: dict[str, int] = {}
    for row in rows:
        highest[row["module"]] = max(highest.get(row["module"], 0), row["version"])
    seen: set[tuple[str, int]] = set()
    for row in rows:
        key = (row["module"], row["version"])
        if key not in seen:
            seen.add(key)
            continue
        highest[row["module"]] += 1
        version = highest[row["module"]]
        conn.execute("UPDATE contracts SET version = ?, revision = revision + 1 WHERE id = ?",
                     (version, row["id"]))
        conn.execute("UPDATE submissions SET contract_version = ? WHERE contract_id = ?",
                     (version, row["id"]))
        log.warning("database migration: contract %s (%s v%s) was a duplicate, now v%s",
                    row["id"], row["module"], row["version"], version)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_contracts_module_version "
                 "ON contracts(module, version)")


def init_db() -> None:
    """Creates missing tables and upgrades an existing database in place."""
    db_path().parent.mkdir(parents=True, exist_ok=True)
    conn = _open()
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()
    with connect(write=True) as conn:
        _add_revision_columns(conn)
        _add_audit_columns(conn)
        _withdraw_unattributed_approvals(conn)
        _make_versions_unique(conn)


@contextmanager
def connect(write: bool = False) -> Iterator[sqlite3.Connection]:
    """One transaction on its own connection; commits on success, rolls back on any error.

    `write=True` takes the write lock up front so read-then-update sequences (approve,
    new-version, duplicate-code check) cannot interleave between two requests.
    """
    conn = _open()
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        conn.close()
