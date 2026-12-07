import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import sqlite_backup  # noqa: E402


def _db(path, table="contracts"):
    with sqlite3.connect(path) as conn:
        conn.execute(f"CREATE TABLE {table} (id INTEGER)")
        conn.execute(f"INSERT INTO {table} VALUES (1)")
    conn.close()


def test_backup_good_db(tmp_path):
    _db(tmp_path / "src.db")
    assert sqlite_backup.main(tmp_path / "src.db", tmp_path / "out.db") == 0
    assert (tmp_path / "out.db").exists() and not (tmp_path / "out.db.part").exists()


def test_failed_backup_leaves_no_db(tmp_path):
    _db(tmp_path / "src.db", table="other")          # no contracts table -> error
    assert sqlite_backup.main(tmp_path / "src.db", tmp_path / "out.db") == 1
    assert list(tmp_path.glob("out.db*")) == []


# ------------------------------------------------------------------------ check_deps

import check_deps  # noqa: E402

demo_dir = Path(__file__).resolve().parents[2] / "samples" / "demo"
sys.path.insert(0, str(demo_dir))
import load_demo  # noqa: E402


def _deps(tmp_path, line):
    path = tmp_path / "requirements.txt"
    path.write_text(line + "\n", encoding="utf-8")
    return check_deps.main(str(path))


def test_check_deps_satisfied_missing_too_old(tmp_path, capsys):
    from importlib.metadata import version
    pytest_version = version("pytest")
    assert _deps(tmp_path, f"pytest>={pytest_version}  # comment") == 0
    assert _deps(tmp_path, "no-such-package-utest>=1") == 1
    assert "chưa cài" in capsys.readouterr().out
    assert _deps(tmp_path, "pytest>=999") == 1
    assert pytest_version in capsys.readouterr().out


# ------------------------------------------------------------------------- load_demo

def _contract(**changes):
    base = {"module": "m", "version": 1, "languages": ["python", "c"], "status": "locked",
            "functions": [{"name": "f", "description": "d", "returns": {"type": "int"},
                           "params": [{"name": "a", "type": "int", "min": 0}]}]}
    return {**base, **changes}


def test_agreed_content_ignores_order_and_bookkeeping():
    other = _contract(languages=["c", "python"], version=7, status="draft")
    assert load_demo.agreed_content(other) == load_demo.agreed_content(_contract())


def test_agreed_content_differs_when_a_param_changes():
    changed = _contract()
    changed["functions"][0]["params"][0]["max"] = 5
    assert load_demo.agreed_content(changed) != load_demo.agreed_content(_contract())


class _FakeTester:
    def __init__(self, existing):
        self.existing, self.posted = existing, []

    def call(self, method, path, body=None):
        if method == "GET":
            return self.existing
        self.posted.append(body)
        return body


def test_find_or_create_reuses_same_content_and_versions_up_otherwise():
    same = _contract(version=3)
    tester = _FakeTester([same])
    assert load_demo.find_or_create(tester, _contract()) == (same, "đã có")
    assert tester.posted == []
    different = _contract()
    different["functions"][0]["description"] = "other"
    created, note = load_demo.find_or_create(tester, different)
    assert note == "tạo mới" and created["version"] == 4
