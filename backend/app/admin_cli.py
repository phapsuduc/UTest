"""Account administration on the server itself. Run from `backend/`:

    python -m app.admin_cli ensure-admin       # asks only when there is no account yet
    python -m app.admin_cli create-user NAME --roles admin,tester [--display "..."] [--password-stdin]
    python -m app.admin_cli reset-password NAME [--password-stdin]   # also re-enables, signs out
    python -m app.admin_cli list-users

Passwords are typed twice or read from standard input, never taken from the command line.
The database is the server's (`UTEST_DB` overrides it).
"""
from __future__ import annotations

import argparse
import getpass
import logging
import sys
from typing import Optional

from fastapi import HTTPException

from app import accounts
from app import repository as repo
from app.db import connect, db_path, init_db
from app.models import ROLES, User


class CliError(Exception):
    pass


def _password_from_stdin() -> str:
    """The first line. PowerShell pipes may start it with a byte order mark."""
    line = sys.stdin.buffer.readline()
    try:
        text = line.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CliError("Mật khẩu đưa vào phải là văn bản UTF-8") from exc
    return text.rstrip("\r\n")


def _ask_password(from_stdin: bool) -> str:
    if from_stdin:
        return _password_from_stdin()
    first = getpass.getpass("Mật khẩu (ít nhất 8 ký tự): ")
    if getpass.getpass("Nhập lại mật khẩu: ") != first:
        raise CliError("Hai lần nhập mật khẩu không giống nhau")
    return first


def _split_roles(text: str) -> list[str]:
    return [part.strip().lower() for part in text.split(",") if part.strip()]


def _describe(user: User) -> str:
    state = " (đã khóa)" if user.disabled else ""
    return f"{user.id:>3}  {user.username:<32} {','.join(user.roles):<18} {user.display_name}{state}"


def _find(username: str) -> User:
    with connect() as conn:
        found = repo.find_login(conn, accounts.normalise_username(username))
    if found is None:
        raise CliError(f"Không có tài khoản '{username}'")
    return found[0]


def ensure_admin() -> None:
    """For the start script: creates the first administrator, or does nothing."""
    with connect() as conn:
        if repo.has_users(conn):
            return
    print("UTest chưa có tài khoản nào. Tạo tài khoản quản trị đầu tiên.")
    for attempt in range(3):
        try:
            # input() raises EOFError when nobody can type (an unattended start). getpass
            # reads the Windows console directly, so it cannot be the first question.
            username = input("Tên đăng nhập [admin]: ").strip() or "admin"
            extra = input("Vai làm việc thêm cho tài khoản này (tester, dev; Enter = chỉ quản trị): ")
            display = input("Tên hiển thị [như tên đăng nhập]: ").strip() or username
            password = _ask_password(from_stdin=False)
        except EOFError:
            print("\nCẢNH BÁO: không nhập được từ bàn phím, chưa tạo tài khoản. Trên máy chủ chạy:\n"
                  "  .venv\\Scripts\\python.exe -m app.admin_cli ensure-admin", file=sys.stderr)
            return
        except CliError as exc:
            print(exc, file=sys.stderr)
            continue
        try:
            user = accounts.create_user(username, display, ["admin", *_split_roles(extra)],
                                        password)
        except HTTPException as exc:
            print(exc.detail, file=sys.stderr)
            continue
        print(f"Đã tạo tài khoản '{user.username}' ({', '.join(user.roles)}).")
        return
    raise CliError("Chưa tạo được tài khoản quản trị sau 3 lần thử")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.admin_cli",
                                     description="Quản lý tài khoản UTest trên máy chủ.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ensure-admin", help="tạo quản trị viên đầu tiên nếu chưa có tài khoản")
    create = commands.add_parser("create-user", help="tạo tài khoản")
    create.add_argument("username")
    create.add_argument("--roles", required=True, help=f"cách nhau dấu phẩy: {', '.join(ROLES)}")
    create.add_argument("--display", help="tên hiển thị (mặc định: tên đăng nhập)")
    create.add_argument("--password-stdin", action="store_true")
    reset = commands.add_parser("reset-password", help="đặt lại mật khẩu và mở khóa tài khoản")
    reset.add_argument("username")
    reset.add_argument("--password-stdin", action="store_true")
    commands.add_parser("list-users", help="liệt kê tài khoản")
    return parser


def run(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        init_db()
        if args.command == "ensure-admin":
            ensure_admin()
        elif args.command == "create-user":
            user = accounts.create_user(
                args.username, args.display or args.username, _split_roles(args.roles),
                _ask_password(args.password_stdin))
            accounts.audit.warning("command line created account %s with roles %s",
                                   user.id, ",".join(user.roles))
            print(f"Đã tạo tài khoản '{user.username}' ({', '.join(user.roles)}).")
        elif args.command == "reset-password":
            user = _find(args.username)
            accounts.update_user(user.id, user.display_name, list(user.roles), False,
                                 _ask_password(args.password_stdin))
            accounts.audit.warning("command line reset the password of account %s", user.id)
            print(f"Đã đặt lại mật khẩu cho '{user.username}'; các phiên đăng nhập cũ đã bị hủy.")
        else:
            with connect() as conn:
                users = repo.list_users(conn)
            print("\n".join(map(_describe, users)) if users
                  else f"Chưa có tài khoản nào ({db_path()}).")
    except CliError as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    except HTTPException as exc:
        print(f"LỖI: {exc.detail}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nĐã hủy.", file=sys.stderr)
        return 1
    return 0


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    logging.basicConfig(level=logging.CRITICAL)  # the printed messages say what happened
    sys.exit(run())


if __name__ == "__main__":
    main()
