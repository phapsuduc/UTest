# UTest — shared interfaces between modules

This file is the agreement between the parallel work streams. Read it fully before coding.
Shared Python schema: `backend/core/schema.py`. Shared comparison: `backend/core/compare.py`.
Do **not** edit files you do not own (see "Ownership"). If you need a change in a shared file,
write it under "Requests" at the bottom of this file instead.

## Product in one paragraph

Unit-test tool (V-Model, unit level). Flow: **① Contract** — tester + dev agree on module,
function names, parameter names/types/ranges, return type, then lock it. **② Tester** writes
ISTQB test cases against the contract (function, inputs, expected). **Dev** downloads a code
skeleton generated from the contract and fills in the bodies. **③ Dev uploads code** →
tool checks the code matches the contract (else BLOCKED), auto-generates a test driver, builds,
runs each test case, compares. **④ Report** PASS / FAIL / BLOCKED / NOT_RUN.
Nobody writes test code by hand. Runs locally (Windows), no cloud, SQLite.

## Environment

- Windows 11, Python 3.12+, FastAPI. g++/gcc 9.2 MinGW **32-bit** at `C:\CTOOLS\mingw32\bin` (on PATH).
  Use `-std=c++17` for C++ and `-std=c11` for C. Executables are `.exe`.
- Python: use the venv `backend\.venv\Scripts\python.exe` (deps already installed). `python` may not be on PATH.
- Run commands from `backend/` (it is the import root: `from core.schema import ...`).
- Tests: `pytest` under `backend/tests/` (install `backend/requirements-dev.txt`).

## Types

**v2 (2026-11-27): fixed-width types.** Feedback from the domain expert: devs who write C/C++
seriously (embedded, systems) never use `int`; they use types with an explicit byte size
(`<stdint.h>`). Helpers in `core/schema.py`: `INT_RANGES`, `FLOAT_TYPES`, `SCALAR_TYPES`,
`ARRAY_TYPES`, `canonical_type()`, `element_type()`, `int_range()`.

| Contract type | Bytes | Range | C / C++ | Python | JSON value |
|---|---|---|---|---|---|
| int8 / uint8 | 1 | -128..127 / 0..255 | `int8_t` / `uint8_t` | int | `5` |
| int16 / uint16 | 2 | -32768..32767 / 0..65535 | `int16_t` / `uint16_t` | int | `5` |
| int32 / uint32 | 4 | ±2^31 / 0..2^32-1 | `int32_t` / `uint32_t` | int | `5` |
| int64 / uint64 | 8 | ±2^63 / 0..2^64-1 | `int64_t` / `uint64_t` | int | `5` |
| float32 | 4 | IEEE 754 single | `float` | float | `1.5` |
| float64 | 8 | IEEE 754 double | `double` | float | `1.5` |
| bool | 1 | | `bool` (C: `<stdbool.h>`) | bool | `true` |
| char | 1 | 0..255 | `char` | str (len 1) | `"a"` |
| string | | | C++ `std::string`; C `const char*` | str | `"abc"` |
| T[] (T = any numeric above) | | | C++ `std::vector<T_t>`; **C: two params `const T_t* name, uint32_t name_len`** | list | `[1,2]` |
| string[] | | | C++ `std::vector<std::string>`; C not supported | list[str] | `["a"]` |
| void (return only) | | | `void` | None | `null` |

Rules for every runner / validator:
- **Integer inputs** outside the type's range → test case `BLOCKED` "Invalid test input: 300 out of range for uint8" (API: 422 at save time).
- **Integer return values** must fit the return type. Python has no fixed width, so a Python
  function returning 300 for `uint8` → `FAIL` "Out of range for uint8". C/C++ wrap-around is
  real behaviour of the language and is compared as returned (tester writes the expected
  wrapped value if that is the spec).
- **float32**: C/C++ computes in single precision; print with `%.9g`. Testers should use float
  compare mode for float32/float64 returns (UI defaults the compare mode to float for them).
- C arrays: returning an array from C is not supported (C++ / Python only); array params are
  `const` pointers + `uint32_t` length, length param name = `<name>_len`.
- `uint64`/`int64` JSON values may exceed 2^53: keep them as Python ints end to end (no float).
- C/C++ includes `<stdint.h>` / `<cstdint>` in the generated header and skeleton.
- Legacy `int`, `long`, `double`, `int[]`, `double[]` = `int32`, `int64`, `float64`, `int32[]`,
  `float64[]` (use `canonical_type`). Accepted for old contracts, not offered in the UI.
- BVA: when a param has no min/max, use the type range (e.g. uint8 → 0, 1, 254, 255) and
  also suggest the invalid neighbours as "phải báo lỗi"-style notes only when min/max are set
  inside the type range.

## Test case semantics

- `inputs`: JSON array, positional, same order as the contract params.
- `expected.kind == "value"`: the function's return value must equal `expected.value`
  using `core.compare.compare_value(actual, expected.value, test_case.compare)`.
- `expected.kind == "error"`: the call must raise (Python exception / C++ exception) or the
  process must exit non-zero/crash → PASS. Returning normally → FAIL.
- Per test case: own process, time limit (default 2 s) → over limit = FAIL "Timeout".
- Result messages (keep these exact prefixes): `"Wrong answer"`, `"Timeout"`,
  `"Runtime error: ..."`, `"Compile error"`, `"Contract mismatch"`, `"Expected error but returned normally"`.

## Runner contract (owners: python runner, cpp runner)

`runner.base.Runner` — implement `generate_skeleton(contract) -> str` and
`run(source_code, contract, test_cases, time_limit_s) -> RunReport`.

Driver protocol (recommended, both runners): build/prepare once, then for each test case
start the driver process with the test index (or the inputs via a temp JSON file) and read
**one JSON line** from stdout:

```json
{"ok": true, "value": <return value as JSON>}
{"ok": false, "error": "<exception message>"}
```

Dev code may print to stdout — use a unique marker line (e.g. `@@UTEST_RESULT@@ {...}`) to find
the result. Dev code may contain its own `main` (C/C++) or top-level code (Python): neutralise
it (C/C++: compile with `-Dmain=utest_user_main`; Python: import the module, `__name__` is not
`"__main__"`).

Contract check:
- Python: module defines every contract function, parameter count matches (names = warning only).
- C/C++: generate a header from the contract with the exact prototypes, compile dev code +
  driver together; a missing function / wrong signature shows up as compile/link error →
  `contract_ok=False`, `contract_errors` with a readable message, all results BLOCKED.
- Compile error not caused by the contract → `compile_ok=False`, all results BLOCKED "Compile error".

Work in a fresh temp dir per run (`tempfile.TemporaryDirectory`), always clean up.
Security note for MVP: subprocess + timeout only, no network isolation (internal use).

## API (owner: api) — base `/api`, JSON

| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/contracts` | | `Contract[]` |
| POST | `/contracts` | `Contract` (draft) | `Contract` |
| GET | `/contracts/{id}` | | `Contract` |
| PUT | `/contracts/{id}` | `Contract` | `Contract` — 409 if locked |
| POST | `/contracts/{id}/approve` | `{"role": "tester"\|"dev"}` | `Contract` — locks when both approved |
| POST | `/contracts/{id}/new-version` | | new draft `Contract` (version+1); copies test cases, marks them `needs_review=true` |
| GET | `/contracts/{id}/skeleton?language=cpp` | | `text/plain` file download |
| GET | `/contracts/{id}/bva?function=f&param=a` | | `{"values": [min-1,min,min+1,max-1,max,max+1]}` |
| GET | `/contracts/{id}/testcases` | | `TestCase[]` |
| POST | `/contracts/{id}/testcases` | `TestCase` | `TestCase` — 422 if function/inputs don't match contract |
| PUT | `/testcases/{id}` | `TestCase` | `TestCase` |
| DELETE | `/testcases/{id}` | | 204 |
| POST | `/contracts/{id}/submissions` | multipart: `file`, `language` | `Submission` (runs synchronously) |
| GET | `/contracts/{id}/submissions` | | `Submission[]` (no source) |
| GET | `/submissions/{id}` | | `Submission` with `report` |
| GET | `/contracts/{id}/traceability` | | `[{"requirement_id", "test_cases":[code], "latest_status":{code:status}}]` |

`Submission` = `{id, contract_id, contract_version, language, filename, created_at, report: RunReport, summary: {PASS,FAIL,BLOCKED,NOT_RUN}}`.
Test cases can only be run when the contract is **locked**; submissions on a draft → 409.
Static frontend served from `/` (folder `frontend/`).

## Ownership

| Stream | Owns (only edit these) |
|---|---|
| skeleton (lead) | `backend/core/*`, `backend/runner/__init__.py`, `backend/runner/base.py`, `docs/*`, `samples/*`, `README.md`, `run.ps1`, `backend/requirements.txt` |
| python-runner | `backend/runner/python_runner.py`, `backend/runner/py_driver_template.py` (optional), `backend/tests/test_python_runner.py` |
| cpp-runner | `backend/runner/cpp_runner.py`, `backend/runner/cpp_*` helpers, `backend/tests/test_cpp_runner.py` |
| api | `backend/app/**`, `backend/tests/test_api.py` |
| frontend | `frontend/**` |

Phase 2 streams (running in parallel, 2026-11-27). Earlier owners are idle; these take over:

| Stream | Owns | May make small, re-read-before-edit changes to |
|---|---|---|
| excel | `backend/app/excel.py`, `backend/tests/test_excel.py`, `frontend/js/excel.js` | `backend/app/main.py` (register router only), the test-case and report screen files in `frontend/js/` (add buttons only) |
| sandbox | `backend/runner/python_runner.py`, `backend/runner/cpp_*`, `backend/runner/limits*.py`, their tests | nothing else |
| packaging | `run.ps1`, `start.bat`, `docs/HUONG_DAN.md`, `docs/DEPLOY_LAN.md`, `README.md`, `scripts/**` | nothing else |
| demo-samples | `samples/demo/**` | nothing else (`samples/tinh_toan.*` stays as is: tests use it) |
| qa | `docs/QA_REPORT.md` only — read-only on everything else | nothing |

## Lead decisions (2026-11-27, answers to the Requests below)

- `core/compare.py` fixed: bool≠number, string≠number in both modes; OverflowError → no match.
- Non-finite doubles in `actual`: canonical spelling `"NaN"`, `"Infinity"`, `"-Infinity"`
  (use `core.compare.canonical_non_finite`). `"nan"/"inf"/"-inf"` still accepted in expected values.
- `expected.kind="error"`: an unfilled skeleton (`NotImplementedError` in Python) is **FAIL**
  `"Not implemented"`, not PASS. Any other exception / non-zero exit still passes.
- All cpp-runner rules in its Request 3 are accepted as documented behaviour.
- Contract names that are keywords in Python, C or C++ → 422 at save time (api).
- Static frontend: `Cache-Control: no-cache` (api). Storing executed inputs in `TestResult`
  and the approve race check are deferred to phase 2.

## Lead decisions round 2 (2026-11-27, QA_REPORT.md fixes)

- **C-1 done in `core/compare.py`:** float mode is **absolute** only: `|actual − expected| ≤ tolerance`
  (int vs int compared exactly). UI label and Excel/report text must say "sai số tuyệt đối".
- **M-2 schema done:** `TestResult` has `function`, `inputs`, `expected`, `compare` snapshot fields.
  The API fills them from the test cases it sent when storing a submission; reports, CSV and Excel
  must show the snapshot when present (fallback to the current test case only for old rows, marked).
- **m-3 schema done:** `Param.min/max` are `int | float`; ints stay exact.
- **M-4 (all runners):** an unfilled skeleton must never PASS. The C/C++ skeleton body calls a marker
  that the runner turns into FAIL "Not implemented" (same as Python's NotImplementedError).
- **M-5:** a crash before the tested function is entered is FAIL "Runtime error: crashed before the
  call", never a PASS for an expected-error case. Both runners print a call-started marker.
- **M-6:** result marker = a random per-run nonce passed to the driver outside the dev's reach
  (env var read and cleared by the driver before calling dev code, or a result file/handle);
  dev output containing the marker must not forge or break a result.
- **C-2 / M-1:** optimistic concurrency. Contracts and test cases get a `revision` (int, +1 on every
  write). `PUT` and `approve` must send the revision they are based on → 409 if stale.
- **M-3:** traceability is per language: latest submission of each language; a test case edited
  after that run shows NOT_RUN for it; worst status per requirement across languages.

## Round 3 (2026-11-28): coverage + login UI

Design docs: `docs/COVERAGE_DESIGN.md`, `docs/AUTH_DESIGN.md`. Lead already added the coverage
models to `core/schema.py` (§6) and the default `Runner.measure_coverage` in `runner/base.py`.

| Stream | Owns this round |
|---|---|
| py-runner | `runner/coverage_common.py` (shared builder — write it FIRST, cpp-runner depends on it), `runner/py_coverage_hook.py`, `runner/python_coverage.py`, `runner/py_driver_template.py`, `runner/python_runner.py`, Python parts of `tests/test_coverage.py` → put them in `tests/test_coverage_python.py` |
| cpp-runner | `runner/cpp_codegen.py`, `runner/cpp_coverage.py`, `runner/cpp_runner.py`, `runner/cpp_process.py`, `tests/test_coverage_cpp.py`; also the non-ASCII TEMP path bug |
| api | `app/db.py`, `app/repository.py`, `app/routes/submissions.py` (coverage), `tests/test_api.py` |
| frontend | login UI first (AUTH_DESIGN), then coverage UI (`views/coverage.js`, submit/report) |
| excel | optional coverage % in the Excel report, after the API lands |
| packaging | docs for login + coverage after the UI lands; `check_env` non-ASCII TEMP hint |

## Round 4 (2026-12-08): embedded C/C++ projects (docs/ISSUES_XE_BLUETOOTH.md X-01..X-05)
- **Files sent with the code** (C/C++ only): `POST /contracts/{id}/submissions` takes optional
  `extra_files` (multipart, repeatable). `.h` (+ `.hpp` for C++) and source files of the
  submission language; at most 50, 1 MB in total, no part starting with `utest_`.
  - The multipart filename is a path relative to the project folder (`Base/bsw_motor.h`; `\` is
    read as `/`). Each part: letters, digits, `_ - .`, not ending in `.`. Refused (422): `..`, empty
    parts, absolute paths, drive letters, more than 8 parts or 150 characters, the same path twice
    (ignoring case). Files are written at these paths, so `#include "../Base/x.h"` works.
  - A file named `<module>.c/.cpp` (at most one) marks where the submitted `file` belongs: it is
    built at that path, and the stored entry holds the submitted code. Without it the code is at
    the top.
  - Each source is compiled on its own and linked, and is checked by `cpp_guard` like the code.
    **Sources inside a folder named `Base` (any level, any case) are not compiled** (hardware
    code; the stubs replace it). Their headers are used as usual.
  - Stored in `submissions.extra_files` (JSON {path: text}), returned by `GET /submissions/{id}`.
    Python: 422.
  - UI: "File nộp kèm" (single files) and "Chọn thư mục" (sends paths below the chosen folder;
    skips other file types and hidden folders, and lists what it skipped).
- **Stubs**: `Contract.stubs` (C/C++ text, part of the agreement, max 200k chars) is built as
  `utest_stubs.c/.cpp` and linked with every C/C++ run and coverage build. Bodies for the base
  SW / driver functions the code calls. The stubs may include project headers by name
  (`#include "bsw_motor.h"`) whatever folder they are in. In C++ include the header, so that its
  `extern "C"` applies to the stub.
- **C type names**: `Param.c_type` / `Returns.c_type`, integer types only, e.g. an enum `lenh_t`
  declared as `uint32`. The contract check uses the exact type; the driver calls a generated
  adapter `utest_x_<name>` compiled with the code, which casts to and from the integer type.
  Test values stay numbers.
- **Out parameters**: `Param.direction = "out"` (C/C++, scalar number/bool/char): passed as `T*`
  to a zeroed variable. Test case `inputs` hold the "in" params only (`FunctionSpec.inputs()`).
  `expected.value` and `actual` are an object: `"return"` (unless void) plus one key per out
  param (`FunctionSpec.outputs()`), compared key by key (`core.compare.compare_result`).

## Requests

(Write change requests for shared files here: who, what, why.)

### api → lead: document API behaviour that the table above does not cover (implemented, 2026-11-27)

Why: the frontend and runner owners need it. No shared code has to change.

- Errors: `detail` is always a readable string. Request-body validation errors also carry `errors: [{loc, msg}]`.
- `POST /demo/seed` → `Contract` (locked sample + its test cases; idempotent). Missing from the table.
- Test case responses add `warnings: string[]` (inputs outside the contract min/max).
- Test cases: `code` is unique per contract (409). `expected.value` is type-checked against the return type (422). With `expected.kind="error"` the value is stored as null.
- Contracts: module / function / parameter names must be identifiers (422). POST and PUT ignore `status` and `approved_by_*`; PUT keeps `version`. A PUT that changes module, languages or functions withdraws both approvals. Approving needs ≥1 function and ≥1 language. New version number = highest version of that module + 1.
- `GET /submissions/{id}` also returns `source_code`; the list and POST responses do not.
- Submissions: test cases that no longer fit the contract are not sent to the runner; they appear as `BLOCKED` "Contract mismatch: ...". Source must be UTF-8 (422), max 1 MB (413). Runner not available → 501, runner raised → 500.
- `bva`: only the sides that have a bound are returned; no min and no max → 422.
- Non-GET requests with an `Origin` that is neither localhost nor the server's own host → 403 (stops other web pages from submitting code that would run on this machine).

### python-runner → lead / api / frontend (2026-11-27)

1. **lead, `core/compare.py` (false PASS):** a wrong return type can pass. `exact`: `True == 1`.
   `float`: the string `"1.5"` or `True` is converted with `float()` and matches a number. Please
   reject bool/number and string/number mixes. Keep `"nan"`/`"inf"` as *expected* strings working
   (JSON has no other way to expect them).
2. **lead, test case semantics:** with `expected.kind="error"` any exception passes, so an unfilled
   Python skeleton (`NotImplementedError`) passes such cases. Suggest: `NotImplementedError` = FAIL.
   The runner follows the current rule until this is decided.
3. **api, `app/validation.py`:** language keywords pass the identifier check (e.g. a parameter named
   `from` or `class`). The Python runner then raises `ValueError` from `generate_skeleton` and
   returns `contract_ok=False` from `run`. Please reject them when the contract is saved.
4. **frontend, FYI (Python reports):** `compile_output` can hold parameter-name warnings while
   `compile_ok` is true. `actual` holds the exception text on a passed "error" case, the `repr()`
   text for a non-contract return type, and `"nan"`/`"inf"` strings for non-finite numbers.

### cpp-runner → lead / python-runner / frontend (2026-11-27)

1. **lead + python-runner, non-finite doubles:** please fix one spelling for `actual`. The C/C++
   runner and `app/repository.py` use `"NaN"` / `"Infinity"` / `"-Infinity"`; the Python runner
   uses `"nan"` / `"inf"`. `compare.py` matches such expected strings only in `float` mode, so in
   `exact` mode an expected `"NaN"` never passes in C/C++ (document it, or handle it there).
2. **lead, `core/compare.py`:** `float` mode raises `OverflowError` for a huge integer such as
   `10**400`; please catch it (the C/C++ runner already treats it as "Wrong answer").
3. **lead, document these C/C++ rules (implemented):**
   - A test case that cannot be turned into C/C++ values (wrong type, out of range, wrong number
     of inputs) is `BLOCKED` with message `"Invalid test input..."`; the other cases still run.
   - `exit(0)` inside the tested function is `FAIL` `"Runtime error: ..."`, also for expected
     "error" (it is neither a normal return nor a non-zero exit).
   - C++ signatures are exact: `const std::string&` or `const std::vector<int>&` instead of the
     by-value type in the table is a contract mismatch. Tell dev to keep the skeleton signature.
   - `char` is one byte: only code points 0..255 are accepted.
4. **api, FYI:** `compile_output` can hold warnings while `compile_ok` is true, and holds the
   build log when `contract_ok` is false.

### frontend → api / lead (2026-11-27)

1. **api, static files:** send `Cache-Control: no-cache` for `frontend/` responses. With only
   ETag / Last-Modified the browser reused an old `.js` module after the file changed (seen on a
   live server), so LAN users can keep running a stale or half-updated UI after an upgrade.
2. **lead, `TestResult` (optional):** store the `inputs`, `expected` and `compare` used by the run.
   Past reports and the CSV export currently show the test case as it is *now*, which may differ
   from what was executed (the UI says so under the table).
3. **api, approve (optional):** let the body carry the content the approver saw and answer 409 if
   it changed. The UI re-reads the contract just before approving, but a short race remains.

### sandbox → lead: execution limits, and what is still NOT protected (implemented, 2026-11-27)

Please move this into the runner contract (it replaces "subprocess + timeout only") and add the
two new message prefixes `"Memory limit exceeded"` and `"Output limit exceeded"` (both `FAIL`,
also when the case expects an error). Code: `backend/runner/limits.py`.

| Limit (Windows Job Object per process run) | Test run | Compiler / `nm` |
|---|---|---|
| Memory per process / all processes of the run | 256 MB / 512 MB | 1 GB / 2 GB |
| Processes alive at once (including the first) | 8 | 32 |
| stdout + stderr | 1 MB, then killed | 4 MB per stream kept, rest dropped |
| Time | case time limit; CPU time limit + 1 s as backup | 60 s |

- All processes of a run are killed when it ends or times out. If the limits cannot be applied,
  the code is not run.
- "Memory limit exceeded": an allocation was refused and the case then raised or crashed. Code that
  handles the refusal and returns normally is judged by its result. At Python import time, or in
  the compiler, it is reported in `compile_output`.
- The output limit includes the result line, so a huge return value also exceeds it.
- The CPU limit is coarse: Windows checks it every few seconds (a 1 s limit acted after ~7 s).
- Child processes get the run's temp folder as cwd, `TEMP` and home, and a minimal environment (no
  inherited variables apart from basic Windows ones and `PATH`).
- Python runs the base interpreter with `-I -S`: **only the standard library can be imported** by
  dev code (no packages installed on the server).
- Linux fallback (not tested on a Linux machine): memory and CPU `setrlimit` per process, output
  cap, process group kill. No process-count limit, and a child that starts its own session escapes.

**This is resource limiting, not a security sandbox.** Uploaded code still runs as the server
user. Only let trusted people reach the server. Not protected:

1. **Files:** it can read, change or delete anything that user can, including the UTest database
   and source code. `#include` of a server file can also leak its content into compiler messages.
2. **Network:** no restriction (outbound connections, listening ports, the LAN).
3. **Other processes and the system:** it can end or tamper with processes of the same user (the
   UTest server too), use the registry and clipboard, and have Windows start processes outside the
   job (Task Scheduler, WMI, services).
4. **Resources without a limit:** disk space, shared memory (a Python `mmap` of 600 MB passed the
   256 MB limit), and total load from many submissions at once.
5. **Results:** code that sets out to cheat can forge its own result line.

Real isolation needs a separate low-privilege account, AppContainer, or a VM / container.

### cpp-runner → lead (round 2: fixed-width types, M-4, M-5, M-6 done, 2026-11-28)

1. **float32 rule (lead decision, done in C/C++; python-runner please match):**
   - Return type `float32` / `float32[]`: round the returned value **and** the expected value to
     float32 before `compare_value` (`struct.unpack("f", struct.pack("f", float(x)))`),
     element by element for arrays. So expected `16777217` passes when `16777216.0f` comes back.
   - Leave unchanged: bool, strings (`"NaN"`, `"Infinity"`), and numbers too large for float32
     (`struct.pack` raises `OverflowError`; `float()` of a huge int does too). `float64` results
     are not rounded. `core/compare.py` is not involved.
   - Inputs: a `float32` input is the rounded value (range check against FLT_MAX comes first).
   - `actual`: C/C++ keeps the `%.9g` text (`0.100000001`) but shows whole numbers exactly
     (`4294967296.0`, not `4294967300.0`).
2. **Document:** C passes an empty array as a non-null pointer (to one zero element) with
   length 0. The unfilled C/C++ skeleton calls `UTEST_NOT_IMPLEMENTED()` (`abort()` outside UTest).
   Any end of the program before the call, also `exit(0)`, is
   `"Runtime error: crashed before the call: ..."`.
3. **sandbox note 5 above** ("can forge its own result line"): printing a marker no longer works in
   C/C++. (The claim made here that only memory digging was left was wrong: see "cpp-runner: QA
   R2-02" below.)

### api → lead / frontend / demo-samples / excel: round 2 API changes (done, 2026-11-28)

Replaces the `bva` and "identifiers" notes in the api entry of 2026-11-27 where they differ.

- **Revision:** contracts carry `revision` and `next_version`, test cases carry `revision`. `PUT`
  contract, `PUT` test case and `approve` (`{role, revision}`) need it: missing → 422, stale → 409.
  An approval is a write too (`samples/demo/load_demo.py` already sends it).
- **New:** `DELETE /contracts/{id}` → 204 for drafts, 409 for locked. `POST`/`PUT` contract → 409
  when module + version already exists (database constraint; older duplicates are renumbered on
  start, a locked one keeps its number). New version = `next_version`.
- **Traceability:** `[{requirement_id, test_cases, latest_status: {code: worst}, status,
  by_language: {lang: {submission_id, status, latest_status}}}]`. Only submitted languages.
  Worst first: FAIL, BLOCKED, NOT_RUN, PASS. Edited = function, inputs, expected or compare differ.
- **Submissions:** every result stores the snapshot fields.
- **Validation:** reserved names `main`, `std`, `utest_*`; names ≤ 64 characters; min/max inside
  the type, whole numbers for integer types; title required; code and title trimmed; code without
  control characters and unique ignoring case; lone surrogates → 422; unknown huge ids → 404.
- **BVA:** float step is 1e-6, wider for large bounds so the value stays distinct in the type.
- **Messages:** `detail` and `warnings` are Vietnamese. BLOCKED results keep the English prefix
  `"Contract mismatch: "` / `"Invalid test input: "` followed by a Vietnamese reason.

### python-runner → lead / frontend (2026-11-28, round 2 implemented)

1. **lead, runner contract:** please document what the Python runner now does. Failing top-level
   code: `compile_ok=False` (= "compiled and loaded"), results `BLOCKED`
   `"Runtime error at import: ..."`; only code that does not compile gives `"Compile error"`. A
   crash before the call: `FAIL` `"Runtime error: crashed before the call: ..."`. New messages
   `"Out of range for <type>"` (FAIL) and `"Invalid test input: ..."` (BLOCKED).
2. **frontend:** `views/results.js` titles every `compile_ok=false` report "Lỗi biên dịch". Use the
   result message to tell an import failure from a compile error (also supersedes item 4 of the
   2026-11-27 python-runner note: non-finite values are now `"NaN"`/`"Infinity"`).
3. **M-6 limit (Python):** the nonce stops printed or hand-written markers, but code that walks the
   driver's stack frames can still read it, because dev code and driver share one process.

### api → lead / frontend / excel / packaging / demo-samples: login and roles, backend (2026-11-28)

Every `/api` route except `auth/status`, `auth/login`, `auth/logout` now needs a session.
Contract for the UI: `AUTH_DESIGN.md` §14. Until the UI has a login page it cannot be used.

- **frontend:** §14 and §10.
- **excel:** `tests/test_excel.py` fails with 401 until it signs in: (1) `client` fixture takes
  `login_team` and yields `login_team(test_client)`; (2) in `approve`, send the dev side with
  `client.dev`; (3) `comparable` also skips `app.models.AUDIT_FIELDS`. A scratch copy with only
  these passed 64/64, `excel.py` unchanged. Optional in `excel.py`: "Người nộp", "Tester duyệt",
  "Dev duyệt" in the report (`submitted_by_name`, `*_approver_name`).
- **packaging:** `run.ps1` should run `python -m app.admin_cli ensure-admin` before uvicorn and
  replace the "chưa có đăng nhập" warning (design §7, §12 step 12); same for `DEPLOY_LAN.md`,
  `HUONG_DAN.md`, `README.md`. Back up the database first: the upgrade resets draft approvals.
- **demo-samples:** `load_demo.py` needs two signed-in accounts (design §12 step 13).
- **lead:** API table: add the auth and user routes; the Origin rule is now "own host only".

### py-runner → cpp-runner / lead: coverage_common ready (2026-11-28)

`backend/runner/coverage_common.py`, API frozen (usage example in its docstring):
- constants `MEASURED`, `PARTIAL`, `NOT_MEASURED` (case states), `BUDGET_REASON`, `LIMIT_FACTOR`
- `plan_cases(test_cases, report, time_limit_s) -> list[PlannedCase]` (`index, case, result,
  time_limit_s` (`None` = do not run), `reason, runnable`); applies the §5 table by `report.language`
- `Budget(seconds=None).exhausted()` (`None` = `UTEST_COVERAGE_BUDGET_S`, default 60)
- `skip_reason(report) -> str | None`, `not_measured(message, tool="")`,
  `unavailable(message, tool="")` -> `CoverageReport`
- `branch_id(line, n) -> "line:n"`
- `CoverageBuilder(tool)`: `declare(lines, branch_ids=())` (any time before `build`, repeatable);
  `add_case(test_case, state, reason="", line_counts=None, branch_hits=(), runnable=True)`
  (`line_counts`: `{line: count}` or lines; `branch_hits`: ids or `{id: count}`);
  `add_skipped(planned)`; `add_note(text)`; `build() -> CoverageReport`

### api → frontend / excel / lead: coverage storage and endpoints (done, 2026-11-28)

As `COVERAGE_DESIGN.md` §6-§7; nothing differs from the design.
- `POST /contracts/{id}/submissions` takes the form field `coverage` (default false). The response
  is the unchanged `Submission`; fetch the figures separately.
- `GET /submissions/{id}/coverage` → `CoverageReport`, any signed-in user; `not_measured` when
  nothing was stored (not asked for, compile error, contract mismatch); unknown id → 404.
- A failing `measure_coverage` still stores the submission; coverage is `unavailable`.
- **excel:** `app.repository.get_coverage(conn, submission_id)` returns the `CoverageReport`.

### cpp-runner → lead / frontend / packaging: C/C++ coverage and temp path (done, 2026-11-28)

- `CppRunner.measure_coverage` is implemented (`runner/cpp_coverage.py`) as in
  `COVERAGE_DESIGN.md` §8.1; no change asked in `coverage_common.py`. One difference: after a
  failed build it retries once without the `-fkeep-*` flags and says so in `message`.
- Measured on the demo files: about 2 s per C file and 4-5 s per C++ file (14-15 cases). A C++
  file with many heavy headers (`<regex>`, `<iostream>`) took 11 s with one case.
- **frontend:** C/C++ cases are only `measured` or `not_measured`, never `partial`.
- **packaging:** a non-ASCII `TEMP` no longer breaks C/C++ builds. The runner then works in
  `backend/data/tmp`, else `%ProgramData%\utest-tmp`, else `C:\utest-tmp` (first ASCII path it can
  create). A `check_env` warning is no longer needed unless all three fail.

### py-runner → lead / frontend: Python coverage done (2026-11-28)

- `PythonRunner.measure_coverage` is implemented (`runner/python_coverage.py`,
  `runner/py_coverage_hook.py`). `coverage_common` is unchanged since it was announced.
- **lead, two deviations from `COVERAGE_DESIGN.md` §3.3 / §8.2, both against over-reporting:**
  (1) a chained comparison (`0 < x < 9`) or `match` pattern compiles to several jumps at one
  position; it counts as one decision and passing an inner jump proves nothing (before, one failing
  input showed 100 %). (2) A boolean or chained expression used as a *value* inside a condition
  (`if f(a or b):`) adds no branch.
- **frontend:** branch `"<line>:<odd>"` = condition held / loop entered, even = not; for
  `x is None` the two are reversed.

### cpp-runner → lead / frontend / packaging / qa: QA R2-02 and m-7 (done, 2026-11-28)

**What is refused now (C/C++).** No channel can hide the nonce from code that runs in the same
process before the driver reads it, so such code is not run. After compiling, the *object* is
checked (`runner/cpp_guard.py`; macros, `asm` and attribute spellings make no difference):
- constructors with a priority, `init_priority`, `.init_array` and `.CRT$...` sections (including
  TLS callbacks);
- a global function or variable that would replace one the start-up code or the result writer
  calls (`getenv`, `strlen`, `malloc`, `exit`, `fputs`, ...), any C name starting with `__` or
  `_` + capital letter, and `__imp_...` symbols.

Result: `compile_ok=false`, `compile_output` starts "Không được dùng trong code nộp lên:", every
case `BLOCKED` "Không được dùng ...". C contract function names on that list are contract errors.
Ordinary constructors, destructors, global objects, `thread_local` and `_helper` names still work.

**What deliberate cheating can still do. A PASS is not proof against a hostile developer.**
- Code in the tested function, or in an ordinary constructor, shares the process with the result
  writer. It can search its own memory for the marker, write its own result lines and end the
  program: a forged PASS. A few lines of code; this design cannot prevent it.
- The object check is a list of known routes, not a proof; another way to run early or to hook a
  runtime function may exist.
- Uploaded code has the server user's rights (sandbox notes): it can change the database or the
  tool itself.
- No tool detects code that simply returns the expected values for the tested inputs.
- Controls that do work: review the uploaded source (it is stored with the submission), give `dev`
  accounts only to trusted people. Real prevention needs the result to be judged outside the
  process *and* isolation (separate account or VM).

**m-7.** Messages written by the C/C++ runner about the contract, the build and invalid test
inputs are Vietnamese (`"thiếu hàm chia; cần: ..."`, `"sai chữ ký hàm ..."`). Unchanged: the
prefixes `Wrong answer`, `Timeout`, `Runtime error: ...` (including its English reason), `Compile
error`, `Contract mismatch`, `Invalid test input`, `Not implemented`, `... limit exceeded`, and the
compiler's own output.

### api → lead / frontend / demo-samples / packaging: QA round 2 (second pass), API fixes (2026-11-28)

- **R2-09:** `POST /demo/seed` now returns a **draft** with no approvals (a tester and a dev
  approve it like any contract). On start, contracts created since login that show an approval
  without an approver go back to draft (not ones with submissions). So "trước khi có đăng nhập"
  can only appear on genuinely old rows. **frontend / demo docs:** the sample is no longer locked.
- **R2-10:** `coverage=true` with a compile or contract failure → `not_measured` with a Vietnamese
  `message`. **frontend:** show that message instead of "Lần nộp này không đo độ phủ".
- **R2-11:** change-password: 5 wrong current passwords → 429 (counted apart from login);
  new == current → 422 "Mật khẩu mới phải khác mật khẩu hiện tại".
- **R2-12:** the login throttle counts per account only (address ignored), so the
  header cannot reset the count, whatever uvicorn flags are used.
- **R2-07:** `char` values above code point 255 → 422 at save (stored ones run as BLOCKED).
- **m-1:** C/C++ standard type and macro names are refused for any name; C standard library
  function names are refused for functions only (checked with the installed gcc / g++).
