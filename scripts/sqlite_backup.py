"""Consistent copy of a SQLite database, safe while UTest is running.

Usage: python sqlite_backup.py <source.db> <destination.db>
"""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def main(source: str, destination: str) -> int:
    target = Path(destination)
    if target.exists():
        print(f"File đích đã tồn tại: {target}", file=sys.stderr)
        return 1
    # mode=rw: never create an empty database when the source path is wrong.
    uri = Path(source).resolve().as_uri() + "?mode=rw"
    # Write to .part and rename only after the check: a corrupt or killed backup must never
    # look like a good utest-*.db, since restore takes the newest one.
    part = Path(str(target) + ".part")
    part.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as src, \
                closing(sqlite3.connect(part)) as dst:
            src.backup(dst)
            verdict = dst.execute("PRAGMA quick_check").fetchone()[0]
            count = dst.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]
    except sqlite3.Error as exc:
        part.unlink(missing_ok=True)
        print(f"Không sao lưu được: {exc}", file=sys.stderr)
        return 1
    if verdict != "ok":
        part.unlink(missing_ok=True)
        print(f"Bản sao bị lỗi, đã xoá: {verdict}", file=sys.stderr)
        return 1
    part.replace(target)
    print(count)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: sqlite_backup.py <source.db> <destination.db>")
    sys.exit(main(sys.argv[1], sys.argv[2]))
