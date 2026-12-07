# UTest — code coverage (design, not yet implemented)

Written 2026-11-28 after a spike on this machine (Windows 11, MinGW gcc/gcov 9.2.0 32-bit,
CPython 3.12.10). No project code was changed. Runner files read: last modified 2026-11-27 23:18.
Other sessions are editing `backend/app/**` and designing login (`AUTH_DESIGN.md`), so re-read
every file before changing it.

## 1. Decisions

| Topic | Decision |
|---|---|
| What is measured | **Statement coverage (by line)** and **branch coverage (decision / condition outcomes)** of the uploaded file, achieved by the tester's test cases |
| Verdicts | Never affected. Coverage is a **second pass** after the normal run, with its own build / processes |
| C / C++ | gcov 9.2 (ships with the compiler). One `.gcda` folder per test case, `gcov -i -b` per case, merged in Python |
| Python | Standard library `sys.monitoring` (3.12). Every first hit is written to a file at once. No coverage.py |
| Ended abnormally | C/C++: data is used only if the process flushed it itself; timeouts and hardware faults give **none** (partial data is wrong, §2.3). Python: data up to the kill is kept |
| Opt-in | Form field `coverage` on submit, API default `false`, UI checkbox default on |
| Storage | New table `coverage`, one JSON document per submission |
| Out of scope | MC/DC, path coverage, merging coverage across submissions, coverage of files other than the upload |

## 2. Spike: C / C++ with gcov

### 2.1 Commands that work

Run in the work folder, with `runner.limits.run_limited` and the runner's minimal environment:

```
gcc -std=c11 -static -msse2 -mfpmath=sse -O0 --coverage -fkeep-inline-functions \
    -fkeep-static-functions -c utest_unit.c -o cov/utest_unit.o      # only the dev code
gcc ... -O1 -c utest_driver.c -o utest_driver.o                      # no --coverage
gcc ... -O1 -DUTEST_COVERAGE -c utest_io.c -o utest_io.o             # no --coverage
gcc -static utest_driver.o utest_io.o cov/utest_unit.o --coverage -o run.exe -lm

# per test case, cwd = work folder
GCOV_PREFIX=cov_cases/3  GCOV_PREFIX_STRIP=99  run.exe 3     # -> cov_cases/3/utest_unit.gcda
copy cov/utest_unit.gcno cov_cases/3/
gcov -i -b utest_unit.gcda                                   # cwd = cov_cases/3
#   -> utest_unit.gcda.gcov.json.gz
```

- `gcov -i` / `--json-format` **is available in 9.2** (gzip JSON). `-j` is `--human-readable`,
  not JSON. No source file is needed to produce the JSON.
- JSON shape: `files[].{file, functions[].{name, demangled_name, start_line, start_column,
  execution_count}, lines[].{line_number, count, function_name, unexecuted_block,
  branches[].{count, fallthrough, throw}}}`.
- The dev code is `#include`d by `utest_unit`, so it is its own entry in `files`; keep only the
  entry whose base name is the dev source name. The C++ run listed 18 files (50 with the
  `-fkeep-*` flags); everything else is headers.
- The driver and result writer are not instrumented, so they never appear.

### 2.2 Accumulation and the separate processes

- Without `GCOV_PREFIX`, the processes merge into one `.gcda` (`Runs: 3` after three cases).
- `GCOV_PREFIX` + `GCOV_PREFIX_STRIP=99` redirects each case to its own folder. This gives
  per-case contribution, and a damaged file cannot spoil the others. A relative prefix works.
- `utest_finish()` ends with `_Exit(0)`, which skips `atexit`: **no `.gcda` at all** unless the
  coverage build calls `__gcov_flush()` first (verified). GCC ≥ 11 removed `__gcov_flush`; use
  `__gcov_dump()` there.
- `exit(n)` from dev code writes the data by itself.
- A truncated `.gcda` makes `gcov` print "stamp mismatch" and still exit 0 with zero counts.

### 2.3 Abnormal ends, and why partial data is thrown away

First experiment: flush also from an unhandled-exception filter and from a watchdog thread that
fires just before the time limit. Both produce files, but **gcov then reports lines that never
ran**. gcov counts only some edges and computes the rest assuming every entered block was left
normally.

| End of the process | Forced flush: lines wrongly reported as covered |
|---|---|
| access violation at line 6 | lines 7–14 (everything after the fault) |
| integer divide by zero at line 7 | lines 8–14 |
| endless loop at line 12, watchdog flush | lines 13, 14 |
| `__builtin_trap`, `exit`, `abort`, `longjmp` | none |

A coverage tool must not over-report, so the design has **no exception filter and no watchdog**:
only `atexit` (built in), `utest_finish()` and a `SIGABRT` handler flush. Measured with exactly
that set:

| End of the process | `.gcda` written | Counted | Correct lines |
|---|---|---|---|
| normal return, C++ exception caught by the driver | yes | yes | yes |
| `exit(5)` | yes | yes | yes |
| `assert`, `abort`, exception leaving a `noexcept` function | yes | yes | yes |
| access violation | no | no | – |
| other hardware faults (divide by zero, stack overflow, trap) | no (not handled) | no | – |
| time limit, output limit (job is killed) | no | no | – |
| `_Exit` / `_exit` called by dev code | no | no | – |

Integer divide by zero, stack overflow and trap were not re-run with the final handler set; they
raise no `SIGABRT`, and the access-violation case confirms that nothing else flushes.

### 2.4 Branch data

`-b` includes exception edges. Filter, per line entry: drop every branch with `throw: true`
**and the `fallthrough` branch right before it** (the two edges of one call that may throw).

| Source line | raw | filtered | expected |
|---|---|---|---|
| `if (k == 1) throw std::invalid_argument("bad");` | 4 | 2 | 2 |
| `if (a && b) sink = 2;` | 4 | 4 | 4 |
| `int t = a ? 1 : 2;` | 2 | 2 | 2 |
| `switch` with 3 cases + default | 4 | 4 | 4 |
| range-`for`, `while`, `do … while` | 2 | 2 | 2 |
| string concatenation, `make_unique`, `try { f(); }` | 2–8 | 0 | 0 |
| `if (name(k).size() > 1 && a)` (temporary in the condition) | 12 | **10** | 4 |

The last row is a known limit: destructor clean-up of temporaries adds branches that no filter
here removes. Say so in the UI help.

Other findings:

- Template instantiations repeat a line once per instantiation; two functions on one line also
  give two entries. Merge by `(line, function start_line, start_column)`: instantiations share
  that key (sum their counts position by position), different functions do not.
- `-fkeep-inline-functions -fkeep-static-functions`: without them an unused `inline` function is
  missing from the totals (the percentage looks too high). With them it shows as not covered.
  A template that is never instantiated stays invisible either way.
- The dev's own `main` is renamed `utest_user_main` and never runs: exclude entries whose
  function `demangled_name` starts with `utest_user_main`.
- Global-variable initialisers produced no line entries (spike with `std::string`,
  `std::vector` globals), so nothing else needs excluding.

### 2.5 Cost

| | C (small file) | C++ (uses STL) |
|---|---|---|
| Build: normal → coverage | 0.64 s → 1.2 s | 1.45 s → 3.5 s |
| Per test case run: normal → coverage | 40 → 45 ms | 41 → 45 ms |
| `gcov` + read JSON, per case | 68 ms | 163 ms (688 KB of JSON) |
| CPU-bound C loop, 100 M iterations: O1 / O0 / O0 + coverage | 450 / 412 / 391 ms | – |
| 1 M element STL sort + loops: O1 / O0 / O0 + coverage | – | 152 / 488 / 638 ms (**×4.2**) |

The STL case is why coverage cannot share the verdict run: `-O0` can turn a PASS into a timeout.

### 2.6 Non-ASCII work folder (also affects today's runner)

With the work folder (and so `TEMP`) under a path such as `thử Đỗ`, gcc 9.2 fails **with or
without coverage**: "Cannot create temporary file … Invalid argument". With an ASCII `TEMP` it
builds; writing `.gcda` to the embedded absolute path then fails ("Cannot create directory"), but
a relative `GCOV_PREFIX` works. A Windows user name with Vietnamese letters would probably break
all C/C++ runs. That is a separate existing bug: fix it in the runner, not as part of coverage.

## 3. Spike: Python

### 3.1 coverage.py or standard library

coverage.py is not installed (neither in the venv nor the base Python) and was **not measured**:
getting it needs a download. The stdlib route is chosen because:

- dev code runs with `-I -S`; a third-party package would need `site-packages` (or a vendored
  copy) put on the child's path;
- the driver ends with `os._exit` and the runner kills on limits: writing each hit immediately
  survives both. A tool that saves at exit needs extra work for that;
- UTest needs only lines and two-way branches of one file.

Revisit if the maintenance of §3.3 becomes a burden or Python is upgraded often.

### 3.2 Measurements

Real driver, real bootstrap, `runner.limits`; hits written on first occurrence. Process wall
time (time inside the called function in brackets):

| Workload | no coverage | monitoring LINE | monitoring LINE + BRANCH | `settrace` (lines only) |
|---|---|---|---|---|
| trivial function | 222 ms | ×1.02 | ×1.01 | ×0.99 |
| loop 3 M iterations, one condition never true | 528 ms | ×1.08 | **×5.4** (call ×8.4) | ×6.9 (call ×10.9) |
| 1 M small function calls | 329 ms | ×1.04 | ×2.2 (call ×4.5) | ×4.7 (call ×11.5) |

- LINE events are disabled after the first hit (`return sys.monitoring.DISABLE`).
- BRANCH can only be disabled per instruction (both directions), so it is disabled once both
  were seen; a condition that always goes one way keeps calling back.
- Make the repeat path cheap: one set lookup keyed by `id(code)`. A first version that looked up
  dictionaries by code object on every call measured ×20 on the loop above.

Abnormal ends (LINE + BRANCH); the records written so far were present every time:

| End | detected as | records kept |
|---|---|---|
| endless loop | `timed_out` | yes |
| allocation until the memory limit | `memory_exceeded` | yes |
| `os.abort()` | exit code 0xC0000409 | yes |
| endless `print` | `output_exceeded` | yes |

`sys.monitoring` is interpreter-wide, so threads should be covered, and child processes are not;
neither was tested.

### 3.3 Mapping bytecode to branches

- Executable lines: `co_lines()` of the compiled module and all nested code objects, lines > 0.
  Hit lines were always a subset of this set.
- BRANCH fires for `POP_JUMP_IF_{FALSE,TRUE,NONE,NOT_NONE}` and `FOR_ITER`. The destination is
  either the next instruction (as `dis` lists it) or something else (the jump; `FOR_ITER` lands
  2 bytes past its argument, so compare with the **next instruction**, not the argument).
- The compiler also emits jumps for `with`, `except`, `assert`, `x = a and b`, `0 < s < 50`.
  Keep only jumps whose source span lies inside an `if` / `while` / ternary test, a `for` or
  comprehension iterable, a comprehension `if`, a `match` pattern or guard. On a 47-line sample
  this kept exactly the 13 real decision jumps and dropped the others.
- `while cond:` compiles to **two** jumps with the same source span (top and bottom): merge by
  `(lineno, col, end_lineno, end_col)`.
- `while True` and `if False` produce no branch.
- These rules depend on the CPython version. The tests in §10 must pin them.

## 4. What the numbers mean (ISTQB wording)

| UI text | Definition used by UTest |
|---|---|
| **Độ phủ câu lệnh (statement coverage)** — "tính theo dòng" | executed executable lines ÷ executable lines of the uploaded file |
| **Độ phủ nhánh (branch coverage)** | branch outcomes taken ÷ branch outcomes. Each simple condition has two (true / false), each loop two (enter / leave), each `switch` case one |

Show this help text under the figures:

- Measured by lines: several statements on one line count once; a statement spread over several
  lines counts once per line.
- Every operand of `and` / `or` (`&&` / `||`) is a branch of its own, so this is stricter than
  decision coverage. **It is not MC/DC.**
- Only conditional branches are counted. Therefore "100 % branch" here does not by itself prove
  100 % statement coverage, as ISTQB's definition would. Code without any condition shows "—"
  (không có nhánh).
- Python: `def` and other top-level lines count as covered once the module is imported, also for
  functions no test calls. `assert`, `except` matching and boolean expressions outside a
  condition are not branches.
- C/C++: compiled without optimisation; code removed by the preprocessor and unused templates
  are not counted; C++ temporaries inside a condition can add branches.
- Python and C/C++ figures for "the same" algorithm are not comparable.
- 100 % coverage does not show that the code is correct, or that the requirements are met.

MC/DC is not in scope. Later options: GCC ≥ 14 `-fcondition-coverage` (needs a newer compiler);
no ready equivalent for Python.

## 5. Interaction with timeouts, crashes and limits

Coverage pass, per test case (verdict = result of the first pass):

| Verdict of the case | C / C++ | Python |
|---|---|---|
| BLOCKED / NOT_RUN | not run: `not_measured` | same |
| Timeout or Output limit exceeded | not run: `not_measured` | run with the **normal** time limit: `partial` |
| anything else (incl. crash, Memory limit) | run with limit × 10 | run with limit × 10 |

Then, from the coverage process itself:

- C/C++: `timed_out` or `output_exceeded` → discard any file. No `.gcda` → `not_measured`, reason
  from the exit code. Otherwise `measured`.
- Python: `timed_out`, `memory_exceeded` or `output_exceeded` → `partial`; otherwise `measured`.
  No records at all → `not_measured`.

Report status: `measured` (every runnable case measured), `partial` (some `partial` /
`not_measured`, or budget exhausted), `unavailable` (coverage build or analysis failed),
`not_measured` (not requested, compile error, contract mismatch). `partial` figures are a lower
bound: the UI says "độ phủ thực tế có thể cao hơn" and lists the cases and reasons. Typical
example the tester must see: an expected-error case that segfaults in C passes, but adds no
coverage.

Total budget: 60 s per submission (`UTEST_COVERAGE_BUDGET_S`). Start no new case after it;
the rest are `not_measured` "hết thời gian đo".

A coverage failure of any kind must leave the submission and its verdicts untouched.

## 6. Data model (`backend/core/schema.py`)

```python
class CoverageStatus(str, Enum):
    MEASURED = "measured"; PARTIAL = "partial"
    UNAVAILABLE = "unavailable"; NOT_MEASURED = "not_measured"

class BranchOutcome(BaseModel):
    id: str                       # "12:0", unique in the report
    tests: int = 0                # number of test cases that took it

class LineCoverage(BaseModel):
    line: int                     # 1-based, in the stored source_code
    tests: int = 0                # number of test cases that executed it (0 = not covered)
    count: Optional[int] = None   # executions, C/C++ only
    branches: list[BranchOutcome] = []

class CaseCoverage(BaseModel):
    test_case_id: Optional[int] = None
    code: str
    state: Literal["measured", "partial", "not_measured"]
    reason: str = ""
    lines: list[int] = []         # covered by this case
    branches: list[str] = []      # outcome ids taken by this case
    unique_lines: list[int] = []      # covered by this case only
    unique_branches: list[str] = []

class CoverageReport(BaseModel):
    version: int = 1
    status: CoverageStatus = CoverageStatus.NOT_MEASURED
    message: str = ""             # why unavailable / partial; compiler output tail
    tool: str = ""                # "gcov 9.2.0", "python 3.12 sys.monitoring"
    lines_total: int = 0
    lines_covered: int = 0
    branches_total: int = 0
    branches_covered: int = 0
    lines: list[LineCoverage] = []    # every executable line, sorted
    cases: list[CaseCoverage] = []    # in execution order
    duration_ms: float = 0.0
```

Percentages are not stored. Display them **rounded down** to one decimal (99.96 % must not read
100 %); total 0 → "—". "Hit count" shown to users is `tests`, which means the same in both
languages (Python records only first hits).

Storage (`app/db.py`, created by `init_db`, no migration code needed):

```sql
CREATE TABLE IF NOT EXISTS coverage (
    submission_id INTEGER PRIMARY KEY REFERENCES submissions(id) ON DELETE CASCADE,
    data          TEXT    NOT NULL      -- JSON (CoverageReport)
);
```

Not inside `RunReport`: the submission list loads every report.

## 7. API

- `POST /api/contracts/{id}/submissions`: new optional form field `coverage` (bool, default
  `false`, so existing clients and tests keep today's speed). The request stays synchronous.
- `GET /api/submissions/{id}/coverage` → `200 CoverageReport`; no stored row → `200` with
  `status="not_measured"`; unknown submission → `404`. Source code comes from the existing
  `GET /submissions/{id}`. Same permission as that call once login exists.

Route flow: run as today → store the submission → if requested and `compile_ok` and
`contract_ok`, call `runner.measure_coverage(...)` with the **same runnable test cases** outside
any DB transaction → insert the row. Wrap the call and the insert in `try/except`, log, and store
`status="unavailable"`. Storing the submission first means a failure or a closed browser cannot
lose the verdicts.

## 8. Runner design

`runner/base.py` (non-abstract, so nothing else has to change at once):

```python
def measure_coverage(self, source_code, contract, test_cases, report: RunReport,
                     time_limit_s=DEFAULT_TIME_LIMIT_S) -> CoverageReport:
    return CoverageReport(status=CoverageStatus.UNAVAILABLE, message="not supported")
```

`runner/coverage_common.py` (new): the table of §5 (which cases to run, with which limit, the
budget) and a builder: `add_case(test_case, state, reason, line_counts, branch_hits)` →
`build()` computes `tests`, totals, `unique_*` and the status. Executable lines and branch ids
are declared by the language module, so a case without data still leaves complete totals.

### 8.1 C / C++ (`runner/cpp_coverage.py`)

1. Same preparation as `CppRunner._build_and_run` (reuse `_prepare_case`, the code generators,
   `_environment`, `_find_compiler`); own temp folder.
2. Build as in §2.1: replace `-O1` by `-O0` for the unit only. If the unit fails with the
   `-fkeep-*` flags, retry without and add a message. Build failure → `unavailable`.
3. `cpp_codegen.generate_io`: add to `_IO_BODY`, compiled only with `-DUTEST_COVERAGE`:

```c
#ifdef UTEST_COVERAGE
#include <signal.h>                       /* put with the other includes */
#ifdef __cplusplus
extern "C"
#endif
void __gcov_flush(void);                  /* GCC >= 11: __gcov_dump */
static void utest_on_abort(int sig) { signal(sig, SIG_DFL); __gcov_flush(); }
__attribute__((constructor(102))) static void utest_cov_init(void) { signal(SIGABRT, utest_on_abort); }
#endif
```
   and call `__gcov_flush()` inside `utest_finish`, after `fflush`, before `_Exit(0)`.
4. Warm-up run with `GCOV_PREFIX=cov_warmup` (otherwise it leaves data in the build folder).
5. Run cases one by one, each with its own `GCOV_PREFIX=cov_cases/<index>` (relative),
   `GCOV_PREFIX_STRIP=99`, and the nonce as today.
6. For every case with data: copy the `.gcno`, run `gcov.exe` (the one next to the compiler,
   `BUILD_LIMITS`, cwd = case folder), read `*.gcov.json.gz`. This step runs no dev code and may
   use a pool of `min(4, cpu_count)` threads (not measured in parallel).
7. Parse per §2.4. All lines and branches appear in every case's JSON (count 0 when unused), so
   the first parsed case declares the totals. If no case has data, run `gcov` once on the
   `.gcno` alone to get them.

### 8.2 Python (`runner/py_coverage_hook.py`, `runner/python_coverage.py`)

Hook file, standard library only, loaded by the driver by path (next to itself):

```python
def start(path, out):                          # call right before the dev module is loaded
    fd = os.open(out, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
    M, tool = sys.monitoring, sys.monitoring.COVERAGE_ID
    tables, seen, known = {}, {}, set()

    def on_line(code, line):
        if code.co_filename == path:
            os.write(fd, b"L %d\n" % line)
        return M.DISABLE

    def on_branch(code, offset, destination):
        key = (id(code), offset, destination)
        if key in known: return None
        if code.co_filename != path: return M.DISABLE
        table = tables.get(id(code))
        if table is None:                      # keeps `code` alive, so id() stays unique
            ins = list(dis.get_instructions(code))
            table = tables[id(code)] = (code, {a.offset: (a, b.offset) for a, b in zip(ins, ins[1:])})
        instruction, following = table[1][offset]
        known.add(key)
        p = instruction.positions
        os.write(fd, b"B %d %d %d %d %s %s\n" % (p.lineno, p.col_offset, p.end_lineno,
                 p.end_col_offset, instruction.opname.encode(),
                 b"n" if destination == following else b"j"))
        if seen.setdefault((id(code), offset), destination) != destination:
            return M.DISABLE

    M.use_tool_id(tool, "utest")
    M.register_callback(tool, M.events.LINE, on_line)
    M.register_callback(tool, M.events.BRANCH, on_branch)
    M.set_events(tool, M.events.LINE | M.events.BRANCH)

CONDITIONAL = {"POP_JUMP_IF_FALSE", "POP_JUMP_IF_TRUE", "POP_JUMP_IF_NONE",
               "POP_JUMP_IF_NOT_NONE", "FOR_ITER"}

def _walk(code):
    yield code
    for const in code.co_consts:
        if hasattr(const, "co_code"):
            yield from _walk(const)

def analyze(path):                             # runs in the child; compiles, never executes
    source = open(path, "rb").read()
    code = compile(source, path, "exec", dont_inherit=True, optimize=0)
    spans = [_span(n) for n in _decision_nodes(ast.parse(source))]
    lines, branches = set(), set()
    for c in _walk(code):
        lines.update(l for _, _, l in c.co_lines() if l)
        for i in dis.get_instructions(c):
            if i.opname in CONDITIONAL:
                a, b = _span(i.positions)
                if any(s <= a and b <= e for s, e in spans):
                    branches.add((*a, *b))
    return {"lines": sorted(lines), "branches": sorted(branches)}

def _span(x):
    return (x.lineno, x.col_offset), (x.end_lineno, x.end_col_offset)

def _decision_nodes(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.While, ast.IfExp)):
            yield node.test
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            yield node.iter
            yield from getattr(node, "ifs", [])
        elif isinstance(node, ast.match_case):
            yield node.pattern
            if node.guard:
                yield node.guard
```

(`async for` was not tried; it uses different instructions and may yield no branch.)

- Driver: new job mode `"coverage_static"` (answer = `analyze(path)`, before any module is
  loaded), and in `"call"` mode `if job.get("coverage"): hook.start(path, job["coverage"])`
  right before `_load`. The analysis runs in a child so a hostile file cannot crash the server.
- `python_coverage.py`: reuse `_prepare_input` and `_run_driver`; the record file is
  `root / "case<i>.cov"` (outside the code folder). Ignore a malformed last line.
- Two outcomes per branch span. Normalise a record to outcome 0 / 1 so the duplicated `while`
  jumps agree: `IF_FALSE` n→1, j→0; `IF_TRUE` j→1, n→0; `IF_NONE` j→0, n→1; `IF_NOT_NONE`
  j→1, n→0; `FOR_ITER` n→1, j→0. Records whose span is not in `branches` are ignored.
  Several spans on one line become outcomes `"<line>:0"`, `"<line>:1"`, … in column order.

## 9. UI (frontend, Vietnamese)

- Submit screen: checkbox **"Đo độ phủ (statement + branch) — chạy thêm một lượt"**, default
  on; waiting text mentions the second pass; send `coverage` with the upload.
- New `js/views/coverage.js`, used below `reportBody` on the submit and report screens:
  1. Two stat cards: "Phủ câu lệnh (theo dòng) 35/43 · 81,3 %" and "Phủ nhánh 18/26 · 69,2 %";
     status badge; for `partial` / `unavailable` a warning with the reason; link to the help of §4.
  2. Source view: line number, mark, number of test cases, branches "1/2", code. Marks use colour
     **and** a symbol and tooltip: `✓` đã phủ (green), `✗` chưa phủ (red), `◐` đã chạy nhưng
     thiếu nhánh (yellow), blank = không phải dòng thực thi. Split the source on
     `/\r\n|\r|\n/`; insert it as text, never as HTML.
  3. Selector "Tất cả test case / TC…": highlights only that case's lines and branches.
  4. Table "Đóng góp của từng test case": Mã, trạng thái đo (đã đo / đo một phần / không đo
     được + lý do), số dòng, số nhánh, dòng chỉ riêng TC này phủ.
  5. "Chỉ hiện dòng chưa phủ" toggle (with a few lines of context) for long files.
- No row → one line: "Lần nộp này không đo độ phủ."
- Excel report (optional, later step): two summary rows and a sheet "Độ phủ"
  (line, covered, test case codes, branches, source). Escape cells like the other sheets.

## 10. Cost on run time

Estimates from §2.5 / §3.2 for 50 short test cases, added **only** when coverage is on:

| Language | Extra time |
|---|---|
| Python | ≈ 11 s (51 processes × ≈ 220 ms) |
| C | ≈ 7 s (1.2 s build + 50 × 113 ms) |
| C++ with STL | ≈ 14 s with sequential `gcov`; roughly 7–8 s with 4 parallel (not measured) |

CPU-heavy cases add up to about ×8 of their own run time; the 60 s budget caps the total.
If this proves too slow, measuring on demand (a button on the report) is the next step; the
stored snapshot (`source_code`, executed inputs, locked contract version) makes it possible.

## 11. Implementation checklist (one session, after the runner edits are finished)

0. Run the full suite in `backend/` and note the baseline. Re-read the files below.
1. `backend/core/schema.py` — models of §6.
2. `backend/runner/base.py` — `measure_coverage` default.
3. `backend/runner/coverage_common.py` (new) — case selection, budget, builder.
4. `backend/runner/py_coverage_hook.py` (new) — §8.2.
5. `backend/runner/py_driver_template.py` — `coverage_static` mode, hook start.
6. `backend/runner/python_coverage.py` (new) and a short `PythonRunner.measure_coverage` in
   `python_runner.py` that delegates to it.
7. `backend/runner/cpp_codegen.py` — the `UTEST_COVERAGE` block and the flush in
   `utest_finish`. The normal build must be unchanged in behaviour (existing tests).
8. `backend/runner/cpp_coverage.py` (new) and `CppRunner.measure_coverage` in `cpp_runner.py`.
9. `backend/tests/test_coverage.py` (new), per language:
   - one `if/else` module, one case → exact covered / total lines and branches; second case →
     100 %; per-case and unique lists;
   - `while` and `for` (branch spans merged), `a and b`, `switch` / `match`;
   - Python: `with`, `try/except`, `assert`, boolean assignment add no branch;
   - C: segfault case → `not_measured`, **no line after the fault is ever covered**; `abort`
     and `exit` → measured; timeout → `not_measured`; Python timeout → `partial` with lines;
   - C++: throwing case measured; unused `inline` function counted as not covered; template
     instantiated twice appears once; dev `main` excluded;
   - compile error / contract mismatch → `not_measured`; budget 0 → all `not_measured`;
   - verdicts identical with and without coverage.
10. `backend/app/db.py` — table; `backend/app/repository.py` — `save_coverage`, `get_coverage`.
11. `backend/app/routes/submissions.py` — form field, flow of §7, GET endpoint (let `_execute`
    also return the runnable cases). `backend/tests/test_api.py` — both endpoints, 404,
    failure in `measure_coverage` still stores the submission.
12. `frontend/js/api.js` — `submit(..., coverage)`, `getCoverage(id)`.
13. `frontend/js/views/coverage.js` (new); `views/submit.js`, `views/report.js`,
    `css/style.css`. Check in the browser with one submission per language.
14. Optional: `backend/app/excel.py`, `backend/tests/test_excel.py`.
15. `docs/CONTRACTS.md` (API table, runner contract, message of §4), `docs/HUONG_DAN.md`.

## 12. Open risks

- Python mapping rules (§3.3) are tied to CPython 3.12; refuse to measure (`unavailable`) on
  other minor versions until the tests pass there.
- Not tried: Linux, a newer GCC, threads in either language, `async` code, and files near the
  1 MB source limit (size of the gcov JSON and of the stored report).
- The code blocks of §8.2 were run as written on the sample (35/43 lines, 18/26 outcomes). The C
  block of §8.1 was tested as a standalone result writer, not inside `generate_io`.
- Uploaded code can write into the coverage files or call the gcov functions and so falsify its
  own coverage, as it can its result line today (`CONTRACTS.md`, sandbox notes).
- A `SIGABRT` handler installed by dev code replaces ours: such a case is `not_measured`.

## 13. Summary

Measure line ("statement") and branch coverage in an optional second pass that cannot change
verdicts. C/C++ uses the installed gcov 9.2 with one data folder per test case; it needs an
explicit `__gcov_flush`, a filter for exception branches, and must **ignore timeouts and
hardware faults**, because forced partial data over-reports. Python uses `sys.monitoring` with
immediate writes, which keeps data even when a case is killed; typical cost is process start-up,
worst measured ×5.4. Results are stored per submission with per-test-case contribution, served
by `GET /api/submissions/{id}/coverage`, and shown as highlighted source. MC/DC is left for later.
