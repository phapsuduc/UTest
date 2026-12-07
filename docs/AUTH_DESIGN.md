# UTest — login and roles (backend implemented 2026-11-28, UI not yet)

**Frontend: read section 14 first** — the API as built, and where it differs from the design.

Written 2026-11-28 against the code as it was then; other sessions were still editing tests,
`CONTRACTS.md` and the demo files, so re-read every file before changing it. No code was changed.

## 1. Goal and limits

Today anyone on the LAN can run code, edit test cases and press both "approve" buttons
(`QA_REPORT.md` §5, §6). After this change:

- every API call needs a signed-in user;
- what a user may do depends on their roles;
- a contract is locked only by **two different people**;
- records say who created, changed, approved and submitted them.

What login does **not** fix: submitted code still runs as the server's Windows user
(`CONTRACTS.md`, sandbox notes). A malicious user with the `dev` role can read or rewrite
`utest.db`, including accounts and reports. Login keeps strangers out and keeps honest people in
their role; it is not a defence against a hostile dev. The documentation must keep saying so.
Passwords travel in clear text on plain HTTP (see §6.4).

Not in scope: e-mail, self-registration, password recovery by mail, LDAP/SSO, per-project
membership, an audit-history table.

## 2. Roles

| Role | Meaning |
|---|---|
| `admin` | Manages accounts, deletes drafts, loads sample data. **Does not** imply `tester` or `dev`. |
| `tester` | Writes contracts and test cases, approves as Tester. |
| `dev` | Writes contracts, approves as Dev, submits code. |

A user holds one or more roles (at least one). Roles are global.

**Membership: none.** Every signed-in user sees every contract. For a small team on one server a
member list per contract adds screens, rules and support questions without protecting much
(see §1). If it is ever needed, add `contract_members(contract_id, user_id)` and one check in
`repo.get_contract`'s callers; nothing below blocks that.

## 3. Permissions

`any` = any signed-in user. No session → **401**. Session without the needed role → **403**.
Both are checked before 404 / 409 / 422 (checked on the installed FastAPI; the one exception is
a body that is not valid JSON, which gets 422 first — harmless).

### 3.1 Existing routes (all 22)

| Method and path (`/api` + …) | Source | admin | tester | dev | Extra rule |
|---|---|:-:|:-:|:-:|---|
| GET `/contracts` | contracts.py | ✔ | ✔ | ✔ | |
| POST `/contracts` | contracts.py | | ✔ | ✔ | |
| GET `/contracts/{id}` | contracts.py | ✔ | ✔ | ✔ | |
| PUT `/contracts/{id}` | contracts.py | | ✔ | ✔ | drafts only (unchanged) |
| DELETE `/contracts/{id}` | contracts.py | ✔ | ✔ | | drafts only. Not `dev`: it also deletes the test cases |
| POST `/contracts/{id}/approve` | contracts.py | | role=`tester` | role=`dev` | §3.3 |
| POST `/contracts/{id}/new-version` | contracts.py | | ✔ | ✔ | |
| GET `/contracts/{id}/skeleton` | contracts.py | ✔ | ✔ | ✔ | |
| GET `/contracts/{id}/bva` | contracts.py | ✔ | ✔ | ✔ | |
| GET `/contracts/{id}/traceability` | contracts.py | ✔ | ✔ | ✔ | |
| GET `/contracts/{id}/testcases` | testcases.py | ✔ | ✔ | ✔ | |
| POST `/contracts/{id}/testcases` | testcases.py | | ✔ | | |
| PUT `/testcases/{id}` | testcases.py | | ✔ | | includes "Đã xem" |
| DELETE `/testcases/{id}` | testcases.py | | ✔ | | |
| POST `/contracts/{id}/submissions` | submissions.py | | | ✔ | runs code |
| GET `/contracts/{id}/submissions` | submissions.py | ✔ | ✔ | ✔ | |
| GET `/submissions/{id}` | submissions.py | ✔ | ✔ | ✔ | includes source code |
| GET `/contracts/{id}/testcases.xlsx` | excel.py | ✔ | ✔ | ✔ | |
| GET `/contracts/{id}/testcases-template.xlsx` | excel.py | ✔ | ✔ | ✔ | |
| POST `/contracts/{id}/testcases/import` | excel.py | | ✔ | | both `preview` and `commit` |
| GET `/submissions/{id}/report.xlsx` | excel.py | ✔ | ✔ | ✔ | |
| POST `/demo/seed` | demo.py | ✔ | | | creates a locked contract without approvals |

Dev sees test cases, including expected values: they are the agreed specification.

### 3.2 New routes

| Method and path | Who | Body → result |
|---|---|---|
| GET `/api/auth/status` | public | → `{"setup_required": bool}` (true while no user exists) |
| POST `/api/auth/login` | public | `{username, password}` → `User` + cookie. 401 wrong, 429 throttled |
| POST `/api/auth/logout` | public | → 204, deletes the session if any, clears the cookie |
| GET `/api/auth/me` | any | → `User` |
| POST `/api/auth/password` | any | `{current_password, new_password}` → 204 + new cookie. Wrong current password is **422** (not 401) |
| GET `/api/users` | admin | → `User[]` |
| POST `/api/users` | admin | `{username, display_name, roles, password}` → `User`. 409 name taken |
| PUT `/api/users/{id}` | admin | `{display_name, roles, disabled, password?}` → `User` |

`User` = `{id, username, display_name, roles: [..], disabled}`. The password hash never leaves
the repository layer. There is no user delete: disable instead, so audit names stay valid. The
server answers 409 if a change would leave no enabled admin.

Public, unchanged: the static frontend, `/openapi.json` (`run.ps1` probes it), `/docs`.

### 3.3 Approval rule

Inside the existing write transaction of `approve_contract`, in this order:

1. `body.role` not in `user.roles` → 403 `"Tài khoản của bạn không có vai Tester/Dev"`.
2. `require_revision` (unchanged).
3. Locked → return as is (unchanged).
4. Needs ≥1 function and ≥1 language (unchanged).
5. The **other** side's approver id equals `user.id` → 403
   `"Người duyệt Tester và người duyệt Dev phải là hai người khác nhau"`.
6. This side already approved → return as is (the first approver is kept).
7. Set the flag, approver id and time. Both flags → `locked`.

A PUT that changes `module`, `languages` or `functions` clears flags, ids and times. Disabling a
user or removing a role later does not undo approvals already given. A user with both roles may
edit test cases *and* submit code, but can still only approve one side of a contract.

## 4. Passwords (stdlib only)

`hashlib.scrypt`, no new dependency. Measured on the target machine (Python 3.12.10,
OpenSSL 3.0.16): `n=2**14, r=8, p=5` ≈ 450 ms, 16 MiB — an OWASP-listed setting that stays under
the default `maxmem` (do not raise `n` to 2**15 without raising `maxmem`).

- Stored as `scrypt$16384$8$5$<base64 salt>$<base64 hash>`; salt `secrets.token_bytes(16)`,
  `dklen=32`. Parameters are read from the string, so they can be raised later.
- Compare with `hmac.compare_digest`. A malformed stored value verifies as false.
- Unknown or disabled user: still verify against a dummy hash (same timing), same message
  `"Sai tên đăng nhập hoặc mật khẩu"`.
- Password: 8–128 characters, must differ from the username. No composition rules.
- Username: `[a-z0-9._-]{3,32}`, lower-cased on input. Display name: 1–80 characters, checked
  like other text (no lone surrogates).
- Throttle (in memory, one process): 5 failures for `(username, client IP)` → 429 for 60 s.
  Cap the dictionary (e.g. 1000 keys, drop the oldest).
- Never log passwords or tokens. `errors.py` already logs only `loc` and `msg`.

## 5. Sessions

- Login creates `token = secrets.token_urlsafe(32)`. The table stores `sha256(token)`, never the
  token.
- Cookie `utest_session_<port>` (port in the name so two servers on one PC do not overwrite each
  other): `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age` 7 days, `Secure` only when
  `UTEST_COOKIE_SECURE=1`.
- Absolute lifetime 7 days, no sliding renewal (so reads never need a database write).
- Every request loads the user row: role changes and disabling act immediately.
- Delete sessions: on logout (that one); on password change, admin reset or disable (all of that
  user's); expired ones at each login.

## 6. CSRF and transport

### 6.1 Tighten the existing Origin check

`main.py` currently lets **any** `localhost` / `127.0.0.1` origin write. That was harmless without
cookies. With cookies it is a hole: another web app on `localhost:5173` is *same-site* with
`localhost:8000`, so `SameSite=Strict` does not stop its multipart POST, which would run code as
the signed-in user. Change to same-origin only:

```python
if (request.method not in ("GET", "HEAD", "OPTIONS") and origin
        and urlsplit(origin).netloc != request.headers.get("host")):
    ...  # 403 as today
```

Delete `LOCAL_ORIGIN` and `CORSMiddleware`: the frontend is served by the same app. A request
without `Origin` (scripts, curl) stays allowed; browsers send it on every non-GET.

### 6.2 No CSRF token

`SameSite=Strict` + the same-origin check + all GET routes being read-only is enough here. Keep
it that way: **a GET route must never change data.**

### 6.3 Reverse proxy

If one is ever added it must pass the original `Host` header, or every write gets 403.

### 6.4 HTTPS

Out of scope. Document in `DEPLOY_LAN.md`: HTTP means passwords can be sniffed on the LAN; use
passwords used nowhere else, or run uvicorn with `--ssl-certfile/--ssl-keyfile` and set
`UTEST_COOKIE_SECURE=1`.

## 7. First administrator

**A command on the server, not a first-visit web page.** The server listens on the LAN by
default, so a setup page would give admin to whoever opens it first; limiting it to loopback
breaks with `-LanOnly`.

New `backend/app/admin_cli.py`, run from `backend/`:

```
python -m app.admin_cli ensure-admin                 # prompts only if there is no user yet
python -m app.admin_cli create-user NAME --roles admin,tester [--display "..."] [--password-stdin]
python -m app.admin_cli reset-password NAME [--password-stdin]   # also re-enables, ends sessions
python -m app.admin_cli list-users
```

- It calls `init_db()` first and honours `UTEST_DB`. Passwords come from `getpass` (typed twice)
  or stdin, never from a command-line argument.
- `run.ps1` calls `ensure-admin` after the virtualenv step, before uvicorn.
  The first admin gets `admin` plus whatever roles the person types (default `admin` only).
- Unattended start: the **first** prompt must use `input()` and treat `EOFError` as "skip with a
  warning, exit 0" (on Windows `isatty()` is true for `NUL`, and `getpass` reads the console
  directly, so neither is a safe test). `run.ps1` also skips the call when
  `[Console]::IsInputRedirected`. `DEPLOY_LAN.md`: create the admin before setting up auto-start.
- With no users, the login page shows: "Chưa có tài khoản. Trên máy chủ chạy:
  `.venv\Scripts\python.exe -m app.admin_cli ensure-admin` (trong thư mục backend)".

## 8. Data model and migration

### 8.1 New tables (add to `SCHEMA` in `db.py`)

```sql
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
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL                   -- UTC ISO, same format as submissions.created_at
);
```

### 8.2 New columns (all nullable, in `CREATE TABLE` **and** in the migration)

| Table | `INTEGER REFERENCES users(id)` | `TEXT` (UTC ISO) |
|---|---|---|
| contracts | `created_by`, `updated_by`, `tester_approver_id`, `dev_approver_id` | `created_at`, `updated_at`, `tester_approved_at`, `dev_approved_at` |
| test_cases | `created_by`, `updated_by` | `created_at`, `updated_at` |
| submissions | `submitted_by` | (has `created_at`) |

The existing `approved_by_tester` / `approved_by_dev` booleans stay (they are in
`core.schema.Contract`, the frontend and the sample files). `core/` does not change.

### 8.3 Migration

Extend `init_db()` the way `_add_revision_columns` works (inside the same write transaction):
add each missing column. When `contracts.tester_approver_id` is being added for the first time:

```sql
UPDATE contracts SET approved_by_tester = 0, approved_by_dev = 0, revision = revision + 1
 WHERE status = 'draft' AND (approved_by_tester = 1 OR approved_by_dev = 1);
```

Anonymous draft approvals cannot satisfy the two-person rule, so they are given again (log a
warning with the count). Locked contracts stay locked. All other old rows keep `NULL`; the UI
shows `NULL` as "—" and an approved side without an approver as "đã duyệt (trước khi có đăng
nhập)". Running twice changes nothing. Old code ignores the new columns, so rolling back works;
still back up first (`scripts/backup_db.ps1`). Backups now contain password hashes.

### 8.4 Who writes what

| Event | Written |
|---|---|
| contract created / new version / seed | `created_by/at`, `updated_by/at` |
| contract PUT | `updated_by/at`; approval columns cleared if agreed content changed |
| approve | that side's approver id and time (not `updated_*`) |
| test case create | `created_by/at`, `updated_by/at` |
| test case update, Excel "update" row | `updated_by/at` (Excel "unchanged" rows are not written) |
| new version copies of test cases | keep original `created_by/at`; `updated_*` = who made the version |
| submission | `submitted_by` |

Deletes and account changes: one `log.warning` line with user id, action and object id (logger
`utest.audit`).

## 9. Backend design

### 9.1 `app/auth.py` (new)

`hash_password`, `verify_password`, session create / resolve / delete, the throttle, and:

```python
def current_user(request: Request) -> User:          # 401 "Bạn chưa đăng nhập hoặc phiên đã hết hạn"
def require(*roles: str) -> Callable[..., User]:     # depends on current_user; 403 unless one role matches
```

Use per route: `user: User = Depends(require("tester"))`. `approve` uses
`Depends(current_user)` and the rule in §3.3.

**Fail closed:** `routes/__init__.py` exports `public_router` (the three public auth routes) and
`router` (everything else). `main.py`:

```python
app.include_router(public_router)
app.include_router(router, dependencies=[Depends(current_user)])
app.include_router(excel.router, dependencies=[Depends(current_user)])
```

A new route is then protected even if its author forgets; the matrix test (§11) fails until its
roles are declared. There is no switch to turn authentication off.

### 9.2 Models and repository

- `app/models.py`: `User`, request bodies. Add to `StoredContract` the eight columns plus
  `created_by_name`, `updated_by_name`, `tester_approver_name`, `dev_approver_name`; to
  `StoredTestCase` `created_by/at`, `updated_by/at` and both names; to `Submission`
  `submitted_by`, `submitted_by_name`. All `Optional`, default `None`. Define
  `AUDIT_FIELDS` for test cases there.
- Clients cannot forge them: bodies are parsed as `Contract` / `TestCase` (extras ignored),
  `_checked` copies only `TestCase.model_fields`, and writes list their columns explicitly.
- `repository.py`: names come from sub-selects, e.g.
  `(SELECT display_name FROM users WHERE users.id = contracts.created_by) AS created_by_name`.
  Add them to `_CONTRACT_SELECT`, both test case selects, `list_submissions`
  (`_SUBMISSION_COLUMNS` + `submitted_by`) and `get_submission`.
- Signatures (keyword argument, required, so a forgotten call site fails loudly):
  `insert_contract(..., user_id)`, `update_contract(..., edited_by=None)` (always writes the four
  approval columns from the object it gets), `insert_test_case(..., user_id, created=None)`,
  `update_test_case(..., user_id)`, `insert_submission(..., user_id)`.

### 9.3 Trap in `excel.py`

`_content()` compares whole test case dumps to tell "unchanged" from "update". The incoming case
has empty audit fields, the stored one does not, so **every unchanged row would become
"update"** and clear `needs_review`. Exclude them:
`exclude={"needs_review", "revision", *AUDIT_FIELDS}`. `_plan` is otherwise unchanged; the commit
loop in `import_test_cases` must pass `user_id`. In the Excel report add "Người nộp",
"Tester duyệt", "Dev duyệt" to the summary sheet.

## 10. Frontend

Hiding buttons is only convenience; the server decides.

### 10.1 Plumbing

- `js/session.js` (new): current user, `can(...roles)`.
- `js/api.js`: add the auth and user calls; titles "Chưa đăng nhập (401)" and
  "Không có quyền (403)"; export `send` and an `onUnauthorized` hook called on any 401 except
  from `login` and the initial `me`.
- `js/excel.js`: replace its private `call()` fetch with `send`, so 401 is handled once.
- `js/views/login.js` (new): `loginForm({onSuccess})`, used by the `#/login` page and by a
  dialog; also the "Đổi mật khẩu" dialog.
- `js/views/users.js` (new): `#/users`, admin only — list, add, edit roles, disable, reset
  password.
- `js/app.js`: before the first render call `me()`; without a user go to `#/login?next=…`
  (accept `next` only if it starts with `#/`). On window `focus`, call `me()` again and reload if
  the user or roles changed (another tab may have switched accounts).

### 10.2 401 in the middle of work

Never throw away a form. If `guard()` is true or a dialog is open, show the login form in a
dialog **on top** (one at a time). Same user signs in → close it, toast "Đã đăng nhập lại — bấm
lại nút vừa rồi". Different user → drop the guard and reload. Otherwise navigate to
`#/login?next=<current hash>`.

403: show it in the usual error box (`detail` is already readable) and refresh `me()`, since
roles may have changed.

### 10.3 Per screen

| Screen | Change |
|---|---|
| `index.html` top bar | display name, role chips, "Đổi mật khẩu", "Đăng xuất" (ask first if unsaved), "Người dùng" for admin. Empty when signed out |
| `contracts.js` | "Nạp dữ liệu mẫu" admin; "+ Tạo contract" tester/dev |
| `editor.js` | form read-only when locked **or** user is neither tester nor dev (keep the two reasons apart: today `locked` drives both the text and the disabling); save and "Tạo phiên bản mới" tester/dev; show only the approve buttons for the user's roles; disable one with a tooltip when the user approved the other side; show approver name and time. `#/contracts/new` without a role → message |
| `testcases.js` | add, BVA, "Đã xem", "Sửa", "Nhân bản", "Xóa" tester only; tooltip with last editor |
| `excel.js` | "Nhập từ Excel" tester only; downloads for everyone |
| `submit.js` | upload card for dev only, otherwise "Chỉ Dev được nộp code"; history for all, column "Người nộp" |
| `report.js` | submitter in the run picker and a CSV column |
| `style.css` | login card, user box |

## 11. Tests

New `backend/tests/conftest.py`: cheap scrypt parameters for tests (monkeypatch the module
constant), `make_user(name, roles)`, `signed_in_client(name)`.

New `backend/tests/test_auth.py`:

1. Hashing: round trip, two hashes of one password differ, wrong and malformed values fail.
2. Login: cookie has `HttpOnly` and `SameSite=strict`; unknown, wrong and disabled give the same
   401; sixth attempt 429; only the token hash is stored.
3. Session ends on logout, expiry, password change, admin reset, disable; a role change acts on
   the next request.
4. **Every** `/api` operation except the three public ones answers 401 without a cookie. List
   them from `app.openapi()["paths"]`: with the installed FastAPI (0.165), `app.routes` holds
   wrapper objects for included routers, so walking it would silently test nothing. Assert the
   list is not empty.
5. **Matrix:** a table in the test mirrors §3; every operation must appear in it; for each role
   alone the answer is 403 exactly when not allowed (use unknown ids, so allowed calls give
   404/422).
6. Approval: role not held; admin only; same person twice → 403; two people lock and ids, names,
   times are stored; a second tester does not replace the first; content edit clears everything.
7. Audit fields: create, update, new version, submission, Excel import; values sent by a client
   are ignored.
8. Excel: export → import of audited cases is all "unchanged" (§9.3).
9. Users: CRUD, duplicate 409, last-admin 409, no hash in any response.
10. Origin: own host 200; `http://localhost:<other port>`, foreign and `null` → 403.
11. Migration: build an old database (follow the existing old-database test in `test_api.py`),
    run `init_db()` twice: columns exist, draft approvals reset, locked kept.
12. CLI: `create-user --password-stdin`; `ensure-admin` does nothing when a user exists and exits
    cleanly on EOF.

Changes to existing tests:

- `client` fixtures sign in a user with all three roles. Give it a second signed-in client for a
  `dev`-only user (`client.dev`); the `approve` / `lock` helpers use it for the dev side. Replace
  direct `.../approve` posts (also in `test_excel.py`) and sign in the `TestClient`s that tests
  create themselves.
- Origin tests: other localhost ports now expect 403; remove the CORS preflight test.
- `test_excel.comparable` also skips the audit fields and names.

## 12. Implementation checklist

0. Wait until other sessions are idle. Run the full suite for a baseline; back up the database.
   Check whether another design (e.g. coverage) also adds columns to `submissions`.
1. `backend/app/db.py` — tables, columns, migration.
2. `backend/app/auth.py` (new).
3. `backend/app/models.py`.
4. `backend/app/repository.py` — user and session queries, audit columns, names.
5. `backend/app/routes/auth.py`, `routes/users.py` (new), `routes/__init__.py`.
6. `routes/contracts.py`, `routes/testcases.py`, `routes/submissions.py`, `routes/demo.py`,
   `app/excel.py` — roles, approval rule, `user_id` everywhere, §9.3.
7. `backend/app/main.py` — routers with dependencies, Origin check, remove CORS.
8. `backend/app/admin_cli.py` (new).
9. `backend/tests/conftest.py`, `test_auth.py` (new), `test_api.py`, `test_excel.py` → green.
10. `frontend/js/session.js`, `views/login.js`, `views/users.js` (new); `js/api.js`, `js/app.js`,
    `js/excel.js`; `index.html`, `css/style.css`.
11. `frontend/js/views/contracts.js`, `editor.js`, `testcases.js`, `submit.js`, `report.js`.
12. `run.ps1` — call `ensure-admin`; replace the "UTest chưa có đăng nhập" warning with one that
    says devs can run code on this machine over unencrypted HTTP (file stays UTF-8 **with BOM**).
13. `samples/demo/load_demo.py` — it approves both sides itself, so it needs two accounts:
    `--tester NAME --dev NAME`, passwords from `UTEST_TESTER_PASSWORD` / `UTEST_DEV_PASSWORD` or
    `getpass`, one cookie jar (`HTTPCookieProcessor`) per account; contract and cases as tester.
    Update `samples/demo/README.md`.
14. Docs: `CONTRACTS.md` (API table, approval, Origin rule), `HUONG_DAN.md`, `DEPLOY_LAN.md`,
    `README.md`, `TIEN_DO.md`.
15. Verify on a scratch `UTEST_DB` in a browser: first admin; create tester and dev; full flow
    contract → two approvals → test cases → submit → report; each role's hidden buttons; sign out
    in a second tab during an edit; start on a copy of a real old database.

## 13. Choices the owner may want to change

| Choice made here | Alternative |
|---|---|
| `admin` does not imply `tester` / `dev` | admin may do everything (weakens the two-role record) |
| Draft approvals are reset by the migration | keep them and allow one anonymous side |
| No forced password change after an admin reset | add `users.must_change_password` |
| Session lasts 7 days | shorter, or until the browser closes (no `Max-Age`) |
| Dev cannot delete drafts | let the creator delete a draft that has no test cases |

## Summary

Three global roles, no membership. Every API route requires a session by default; writes are
limited by role (tester: test cases and import; dev: submissions; admin: accounts and seed), and a
contract locks only with a tester and a dev who are different people. Passwords use stdlib
`scrypt`; sessions are hashed random tokens in SQLite behind an `HttpOnly`, `SameSite=Strict`
cookie; CSRF is covered by tightening the Origin check to same-origin. The first admin is created
by a command on the server. The migration only adds tables and nullable columns, and resets
approvals on drafts. This protects against strangers and role mix-ups, **not** against a dev
whose code runs on the server.

## 14. Backend as implemented (2026-11-28) — contract for the UI

### 14.1 Cookie and session

`utest_session_<port>`; `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age=604800`, `Secure` only
with `UTEST_COOKIE_SECURE=1`. Same-origin `fetch` sends it by itself; the UI never reads it.
Writes whose `Origin` is not the page's own host get 403; there is no CORS any more.

### 14.2 Endpoints

| Call | Body | Success | Errors |
|---|---|---|---|
| GET `/api/auth/status` (public) | | `{"setup_required": bool}` | |
| POST `/api/auth/login` (public) | `{username, password}` | 200 `User` + cookie | 401, 429 |
| POST `/api/auth/logout` (public) | | 204, cookie cleared | |
| GET `/api/auth/me` | | 200 `User` | 401 |
| POST `/api/auth/password` | `{current_password, new_password}` | 204 + new cookie | 422 |
| GET `/api/users` (admin) | | `User[]` | |
| POST `/api/users` (admin) | `{username, display_name, roles, password}` | 200 `User` | 409, 422 |
| PUT `/api/users/{id}` (admin) | `{display_name, roles, disabled, password?}` | 200 `User` | 404, 409, 422 |

`User` = `{id, username, display_name, roles: ["admin"|"tester"|"dev"], disabled}`.
Roles per route: section 3.1, as written.

### 14.3 401 / 403 / 429 bodies (always `{"detail": "<Vietnamese text>"}`)

| Status | When | `detail` |
|---|---|---|
| 401 | any non-public route without a valid session | `Bạn chưa đăng nhập hoặc phiên đã hết hạn` |
| 401 | login: unknown, wrong password or disabled | `Sai tên đăng nhập hoặc mật khẩu` |
| 403 | role missing | `Bạn không có quyền thực hiện thao tác này (cần vai Tester)` (roles joined by ` hoặc `; admin is `Quản trị`) |
| 403 | approve a side you do not hold | `Tài khoản của bạn không có vai Tester` / `… Dev` |
| 403 | approve both sides | `Người duyệt Tester và người duyệt Dev phải là hai người khác nhau` |
| 403 | write from another origin | `Không chấp nhận yêu cầu ghi dữ liệu từ trang web khác` |
| 429 | 5 failed logins for (username, address) | `Đăng nhập sai quá nhiều lần. Thử lại sau N giây.` + header `Retry-After` |

Change-password (added 2026-11-28): after 5 wrong current passwords → 429
`Nhập sai mật khẩu hiện tại quá nhiều lần. Thử lại sau N giây.`; new equal to current → 422
`Mật khẩu mới phải khác mật khẩu hiện tại`. The throttle counts per account only (any
address, with or without `X-Forwarded-For`, shares one bucket).

401 / 403 come before 404 / 409 / 422. Exceptions: a body that is not valid JSON, and an invalid
`role` value in approve, give 422. Wrong current password on change is 422, not 401.

### 14.4 New fields

- Contract: `created_by, created_by_name, created_at, updated_by, updated_by_name, updated_at,
  tester_approver_id, tester_approver_name, tester_approved_at, dev_approver_id,
  dev_approver_name, dev_approved_at`.
- Test case: `created_by, created_by_name, created_at, updated_by, updated_by_name, updated_at`.
- Submission (list and detail): `submitted_by, submitted_by_name`.

All are `null` on older records. Approving a side that is already approved returns the contract
unchanged (same `revision`).

### 14.5 Differences from the design above

1. `user_id` is optional on `insert_test_case`, `update_test_case` and `insert_submission`; it
   falls back to the signed-in user of the request. So `excel.py` needs no change to be audited
   (`insert_contract` still requires it).
2. The router guard is `auth.signed_in` (it depends on `current_user`). `main.py` also puts
   `require_for_writes("tester")` on `excel.router`, so the import is protected without code in
   `excel.py`.
3. §9.3: `_checked` returns the stored audit fields, so unchanged Excel rows stay "unchanged"
   without editing `_content`.
4. Account rules live in `app/accounts.py` (used by the API and `admin_cli`). A login attempt is
   counted before the password is checked; the username is trimmed and lower-cased.
5. `tests/conftest.py` offers `login(client, name, roles)` and `login_team(client)`.

Not done (other owners): checklist steps 10-14 and the new Excel report columns of §9.3.
