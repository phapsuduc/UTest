"""Nạp bộ dữ liệu demo vào một server UTest đang chạy, qua HTTP API.

    python load_demo.py [BASE_URL] [--tester TÊN] [--dev TÊN]
    python load_demo.py [BASE_URL] --create-users [--admin TÊN] [--tester TÊN] [--dev TÊN]

BASE_URL mặc định là http://localhost:8000. Cần hai tài khoản của hai người dùng khác nhau:
một có vai Tester, một có vai Dev (contract chỉ được chốt khi hai người khác nhau cùng duyệt).
Với --create-users, tài khoản quản trị tạo hai tài khoản đó nếu chưa có.

Tên đăng nhập: tham số, biến môi trường UTEST_TESTER / UTEST_DEV / UTEST_ADMIN, hoặc nhập khi
được hỏi. Mật khẩu: biến môi trường UTEST_TESTER_PASSWORD / UTEST_DEV_PASSWORD /
UTEST_ADMIN_PASSWORD, hoặc gõ khi được hỏi (không nhận qua tham số dòng lệnh).

Với mỗi thư mục con có contract.json: Tester tạo contract và thêm các test case trong
testcases.json, rồi Tester và Dev lần lượt duyệt để chốt. Chạy lại nhiều lần không tạo bản
trùng. Chỉ dùng thư viện chuẩn của Python.
"""
from __future__ import annotations

import argparse
import getpass
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

DEMO_DIR = Path(__file__).resolve().parent
ROLE_NAMES = {"admin": "Quản trị", "tester": "Tester", "dev": "Dev"}


class DemoError(Exception):
    pass


class Client:
    """Một phiên làm việc với server: mỗi tài khoản giữ cookie đăng nhập riêng."""

    def __init__(self, base: str):
        self.base = base
        self.user: dict | None = None
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),  # gọi thẳng tới server, không qua proxy của máy
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method: str, path: str, body=None):
        request = urllib.request.Request(
            f"{self.base}/api{path}",
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method=method,
        )
        who = f" [tài khoản {self.user['username']}]" if self.user else ""
        try:
            with self._opener.open(request, timeout=30) as response:
                raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8", "replace")
            try:
                text = json.loads(text)["detail"]
            except (ValueError, KeyError, TypeError):
                pass
            raise DemoError(f"{method} /api{path}{who} -> HTTP {exc.code}: {text}") from exc
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise DemoError(
                f"Không kết nối được tới {self.base} ({reason}). Server đã chạy chưa?") from exc
        except ValueError as exc:
            raise DemoError(
                f"{self.base} không trả về JSON. Đây có phải server UTest không?") from exc

    def login(self, username: str, password: str) -> None:
        self.user = self.call("POST", "/auth/login",
                              {"username": username, "password": password})
        # Cookie không gửi lại được (ví dụ server đặt cookie Secure mà dùng http) thì báo ngay
        self.call("GET", "/auth/me")

    def logout(self) -> None:
        if self.user:
            try:
                self.call("POST", "/auth/logout")
            except DemoError:
                pass  # phiên tự hết hạn; không che lỗi chính
            self.user = None


# --------------------------------------------------------------------------- credentials

def can_prompt() -> bool:
    """Có người gõ được từ bàn phím hay không (chạy tự động thì không được hỏi)."""
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    if os.name == "nt":
        # Windows coi cả NUL là "tty", còn getpass sẽ chờ mãi: hỏi thẳng xem có console không
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.GetStdHandle(-10))
        mode = ctypes.c_uint32()
        return bool(kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    return True


def ask_username(role: str, given: str | None, default: str) -> str:
    variable = f"UTEST_{role.upper()}"
    name = given or os.environ.get(variable)
    if not name:
        if not can_prompt():
            raise DemoError(f"Thiếu tên đăng nhập {ROLE_NAMES[role]}: "
                            f"dùng --{role} TÊN hoặc đặt biến {variable}")
        name = input(f"Tên đăng nhập {ROLE_NAMES[role]} [{default}]: ").strip() or default
    return name.strip().lower()


def ask_password(role: str, username: str, new: bool = False) -> str:
    variable = f"UTEST_{role.upper()}_PASSWORD"
    password = os.environ.get(variable)
    if password:
        return password
    if not can_prompt():
        raise DemoError(f"Thiếu mật khẩu của '{username}': đặt biến môi trường {variable}")
    if not new:
        return getpass.getpass(f"Mật khẩu của {ROLE_NAMES[role]} '{username}': ")
    first = getpass.getpass(f"Mật khẩu mới cho '{username}' (ít nhất 8 ký tự): ")
    if getpass.getpass("Nhập lại mật khẩu: ") != first:
        raise DemoError("Hai lần nhập mật khẩu không giống nhau")
    return first


def create_users(base: str, admin_name: str | None, wanted: dict[str, str]) -> dict[str, str]:
    """Tạo các tài khoản còn thiếu; trả về mật khẩu của những tài khoản vừa tạo.
    Tài khoản đã có được giữ nguyên (không đổi vai, không đổi mật khẩu)."""
    admin = Client(base)
    name = ask_username("admin", admin_name, "admin")
    admin.login(name, ask_password("admin", name))
    try:
        if "admin" not in admin.user["roles"]:
            raise DemoError(f"Tài khoản '{name}' không có vai Quản trị")
        existing = {u["username"]: u for u in admin.call("GET", "/users")}
        created: dict[str, str] = {}
        for role, username in wanted.items():
            user = existing.get(username)
            if user:
                if user["disabled"] or role not in user["roles"]:
                    raise DemoError(
                        f"Tài khoản '{username}' đã có nhưng bị khóa hoặc không có vai "
                        f"{ROLE_NAMES[role]}. Sửa ở trang Người dùng, hoặc dùng tên khác.")
                print(f"  Tài khoản '{username}' đã có, giữ nguyên")
                continue
            password = ask_password(role, username, new=True)
            admin.call("POST", "/users", {
                "username": username, "display_name": f"{ROLE_NAMES[role]} demo",
                "roles": [role], "password": password})
            created[role] = password
            print(f"  Đã tạo tài khoản '{username}' (vai {ROLE_NAMES[role]})")
        return created
    finally:
        admin.logout()


def sign_in(client: Client, role: str, username: str, password: str | None) -> None:
    client.login(username, password or ask_password(role, username))
    if role not in client.user["roles"]:
        raise DemoError(f"Tài khoản '{username}' không có vai {ROLE_NAMES[role]}")


# --------------------------------------------------------------------------------- data

def agreed_content(contract: dict) -> tuple:
    """Phần mà tester và dev thống nhất, đưa về cùng một dạng để so sánh."""
    functions = [
        (
            f["name"],
            f.get("description", ""),
            [
                (p["name"], p["type"], p.get("min"), p.get("max"), p.get("description", ""))
                for p in f.get("params", [])
            ],
            (f["returns"]["type"], f["returns"].get("description", "")),
        )
        for f in contract["functions"]
    ]
    return sorted(contract["languages"]), functions


def find_or_create(tester: Client, wanted: dict) -> tuple[dict, str]:
    """Trả về contract có đúng nội dung demo; Tester tạo mới nếu chưa có."""
    same_module = [c for c in tester.call("GET", "/contracts") if c["module"] == wanted["module"]]
    matches = [c for c in same_module if agreed_content(c) == agreed_content(wanted)]
    if matches:
        return max(matches, key=lambda c: c["version"]), "đã có"
    # Server đã có module cùng tên nhưng nội dung khác: tạo phiên bản kế tiếp, không sửa bản cũ
    version = max((c["version"] for c in same_module), default=0) + 1
    return tester.call("POST", "/contracts", {**wanted, "version": version}), "tạo mới"


def approve(contract: dict, tester: Client, dev: Client) -> dict:
    for role, client in (("tester", tester), ("dev", dev)):
        if contract["status"] != "locked" and not contract[f"approved_by_{role}"]:
            # Gửi kèm revision đang xem: server trả 409 nếu người khác vừa sửa contract
            contract = client.call("POST", f"/contracts/{contract['id']}/approve",
                                   {"role": role, "revision": contract["revision"]})
    if contract["status"] != "locked":
        raise DemoError(f"Contract {contract['module']} chưa được chốt sau khi duyệt")
    return contract


def load_module(folder: Path, tester: Client, dev: Client) -> None:
    wanted = json.loads((folder / "contract.json").read_text(encoding="utf-8"))
    test_cases = json.loads((folder / "testcases.json").read_text(encoding="utf-8"))

    contract, note = find_or_create(tester, wanted)
    path = f"/contracts/{contract['id']}/testcases"
    existing = {tc["code"] for tc in tester.call("GET", path)}
    added = 0
    for tc in test_cases:
        if tc["code"] not in existing:
            tester.call("POST", path, tc)
            added += 1
    contract = approve(contract, tester, dev)
    print(f"  {contract['module']}: contract #{contract['id']} v{contract['version']} "
          f"({note}, đã chốt), thêm {added} test case, "
          f"giữ nguyên {len(test_cases) - added} test case đã có")


# --------------------------------------------------------------------------------- main

def run(args: argparse.Namespace) -> None:
    base = args.base_url.rstrip("/")
    if "://" not in base:
        base = "http://" + base
    if Client(base).call("GET", "/auth/status")["setup_required"]:
        raise DemoError(
            "Server chưa có tài khoản nào. Trên máy chủ, trong thư mục backend, chạy:\n"
            "  .venv\\Scripts\\python.exe -m app.admin_cli ensure-admin")
    parts = urlsplit(base)
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        print("Lưu ý: HTTP không mã hóa, mật khẩu đi qua mạng ở dạng đọc được.")

    names = {role: ask_username(role, getattr(args, role), role) for role in ("tester", "dev")}
    if names["tester"] == names["dev"]:
        raise DemoError("Tester và Dev phải là hai tài khoản khác nhau")
    new_passwords = create_users(base, args.admin, names) if args.create_users else {}

    tester, dev = Client(base), Client(base)
    try:
        sign_in(tester, "tester", names["tester"], new_passwords.get("tester"))
        sign_in(dev, "dev", names["dev"], new_passwords.get("dev"))
        folders = sorted(p.parent for p in DEMO_DIR.glob("*/contract.json"))
        print(f"Nạp {len(folders)} module demo vào {base}")
        for folder in folders:
            load_module(folder, tester, dev)
    finally:
        tester.logout()
        dev.logout()
    print(f"Xong. Mở {base} và đăng nhập để xem.")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Nạp dữ liệu demo vào server UTest.", allow_abbrev=False,
        epilog="Mật khẩu: gõ khi được hỏi, hoặc đặt UTEST_TESTER_PASSWORD, "
               "UTEST_DEV_PASSWORD, UTEST_ADMIN_PASSWORD.")
    parser.add_argument("base_url", nargs="?", default="http://localhost:8000",
                        help="địa chỉ server (mặc định: %(default)s)")
    parser.add_argument("--tester", help="tên đăng nhập có vai Tester (hoặc biến UTEST_TESTER)")
    parser.add_argument("--dev", help="tên đăng nhập có vai Dev (hoặc biến UTEST_DEV)")
    parser.add_argument("--create-users", action="store_true",
                        help="dùng tài khoản quản trị để tạo hai tài khoản trên nếu chưa có")
    parser.add_argument("--admin", help="tên đăng nhập quản trị (hoặc biến UTEST_ADMIN)")
    args = parser.parse_args()
    try:
        run(args)
    except DemoError as exc:
        print(f"LỖI: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nĐã hủy.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
