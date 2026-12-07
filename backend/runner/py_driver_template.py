"""Test driver for the Python runner. Loaded and started by runner.python_runner (see its
bootstrap), one process per job, with the path of job.json as the only argument.

job.json = {"mode": "check" | "call" | "coverage_static", "module": str, "path": str, ...}
  check: "functions": [{"name": str, "params": [str]}]
  call:  "function": str, "inputs": [...], optional "coverage": file to record coverage in
  coverage_static: "out": file for the executable lines and branches (nothing is run)

The answer is one line on the original stdout: `@@UTEST_RESULT@@<nonce> {json}`. In "call" mode
a `@@UTEST_CALL@@<nonce>` line is written right before the function is called, so the runner can
tell a crash inside the dev's function from a crash before it. The nonce arrives in the
environment variable UTEST_NONCE, which is removed before any dev code is loaded. (Code that
digs through the driver's stack frames can still find it: this is one process, not a sandbox.)

A failed answer names its "stage": "compile", "import" (anything else before the call) or "call".

Standard library only: this file runs in a bare interpreter, outside the backend package.
"""
import importlib.util
import inspect
import json
import os
import sys
import time
import traceback

RESULT_MARKER = "@@UTEST_RESULT@@"
CALL_MARKER = "@@UTEST_CALL@@"
NONCE_VARIABLE = "UTEST_NONCE"
MAX_TEXT = 2000


def _take_over_stdout() -> int:
    """Keep a private handle on stdout for the answer. What the dev code prints goes to stderr, not
    to the null device: the output limit sees it and it cannot be mistaken for the answer."""
    private_fd = os.dup(1)
    os.dup2(2, 1)
    return private_fd


def _contain_child_processes() -> None:
    """Windows: join a job object that closes when this process ends, however it ends. Processes
    started by dev code then die with it instead of living on and locking the temp folder.
    (On other systems the runner kills the process group.)"""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits),
                    ("IoInfo", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kill_on_job_close, extended_limit_information = 0x2000, 9
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                 ctypes.c_void_p, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    limits = ExtendedLimits()
    limits.BasicLimitInformation.LimitFlags = kill_on_job_close
    job = kernel32.CreateJobObjectW(None, None)
    # Best effort: if any call fails the tests still run. The handle is deliberately never closed.
    if job and kernel32.SetInformationJobObject(job, extended_limit_information,
                                                ctypes.byref(limits), ctypes.sizeof(limits)):
        kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())


def _write(fd: int, line: str) -> None:
    data = ("\n" + line + "\n").encode("ascii", "backslashreplace")
    while data:
        data = data[os.write(fd, data):]


def _finish(fd: int, nonce: str, payload: str) -> None:
    _write(fd, f"{RESULT_MARKER}{nonce} {payload}")
    # Skip interpreter shutdown: dev threads / atexit hooks must not delay or alter the result.
    os._exit(0)


def _describe(exc: BaseException) -> str:
    try:
        text = str(exc)
    except BaseException:
        text = "<message unavailable>"
    name = type(exc).__name__
    return (f"{name}: {text}" if text else name)[:MAX_TEXT]


def _import_traceback(exc: BaseException, path: str) -> str:
    """Traceback starting at the dev's own file, without driver / importlib frames."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_frame.f_code.co_filename != path:
        tb = tb.tb_next
    try:
        text = "".join(traceback.format_exception(type(exc), exc, tb))
    except BaseException:
        text = _describe(exc)
    return text.replace(path, os.path.basename(path))


def _failure(stage: str, exc: BaseException, path: str) -> str:
    return json.dumps({"ok": False, "stage": stage, "error": _describe(exc),
                       "traceback": _import_traceback(exc, path)})


def _coverage_hook():
    """py_coverage_hook.py, loaded by path: this interpreter cannot import it by name."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "py_coverage_hook.py")
    spec = importlib.util.spec_from_file_location("utest_coverage_hook", path)
    hook = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hook)
    return hook


def _analyze(path: str, out: str) -> str:
    try:
        table = _coverage_hook().analyze(path)
        with open(out, "w", encoding="utf-8") as fh:       # may be larger than the output limit
            json.dump(table, fh)
    except BaseException as exc:
        return _failure("compile", exc, path)
    return json.dumps({"ok": True})


def _load(spec, path: str):
    """Import the dev file by path, so a module name like `random` cannot pick up the stdlib one."""
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module     # dataclasses and pickle look the module up here
    spec.loader.exec_module(module)
    return module


def _check_signature(func, name: str, expected: list):
    """Return (error, warning); either may be None."""
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return None, None  # not introspectable; the test run will show whether it works
    params = list(signature.parameters.values())
    # Names, defaults and `*` / `**` as written, without the type hints.
    empty = inspect.Parameter.empty
    found = str(signature.replace(parameters=[p.replace(annotation=empty) for p in params],
                                  return_annotation=empty))
    # These texts are shown to the dev as they are (Vietnamese, like the rest of the UI).
    wanted = (f"contract cần {len(expected)} tham số ({', '.join(expected)}), "
              f"code khai báo {found}")
    keyword_only = [p.name for p in params if p.kind == inspect.Parameter.KEYWORD_ONLY]
    if keyword_only:
        return (f"hàm {name}: tham số {', '.join(keyword_only)} chỉ truyền được theo tên "
                "(keyword-only), còn test case truyền mọi đối số theo vị trí; hãy bỏ dấu '*' "
                f"đứng trước ({wanted})"), None
    positional = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    if len(params) != len(expected) or any(p.kind not in positional for p in params):
        return f"hàm {name}: {wanted}", None
    names = [p.name for p in params]
    if names != expected:
        return None, (f"cảnh báo: hàm {name}: tên tham số ({', '.join(names)}) khác với "
                      f"contract ({', '.join(expected)})")
    return None, None


def _check(module, functions: list) -> dict:
    errors, warnings = [], []
    for spec in functions:
        name = spec["name"]
        missing = object()
        func = getattr(module, name, missing)
        if func is missing:
            errors.append(f"thiếu hàm {name}")
        elif not callable(func):
            errors.append(f"{name} không phải là hàm (đang là {type(func).__name__})")
        else:
            error, warning = _check_signature(func, name, spec["params"])
            if error:
                errors.append(error)
            if warning:
                warnings.append(warning)
    return {"ok": True, "errors": errors, "warnings": warnings}


def _encode_return(value, elapsed_ms: float) -> str:
    try:
        return json.dumps({"ok": True, "value": value, "time_ms": elapsed_ms})
    except BaseException:
        try:
            text = repr(value)[:MAX_TEXT]
        except BaseException:
            text = "<value cannot be displayed>"
        return json.dumps({"ok": True, "value": text, "time_ms": elapsed_ms,
                           "unserializable": type(value).__name__})


def main() -> None:
    nonce = os.environ.pop(NONCE_VARIABLE)
    with open(sys.argv[1], encoding="utf-8") as fh:
        job = json.load(fh)
    path = job["path"]
    out = _take_over_stdout()
    _contain_child_processes()

    if job["mode"] == "coverage_static":
        _finish(out, nonce, _analyze(path, job["out"]))

    spec = importlib.util.spec_from_file_location("utest_dev_" + job["module"], path)
    try:
        spec.loader.get_code(spec.name)     # compiles without running anything
    except BaseException as exc:
        _finish(out, nonce, _failure("compile", exc, path))
    if job.get("coverage"):
        _coverage_hook().start(path, job["coverage"])
    try:
        module = _load(spec, path)
    except BaseException as exc:
        _finish(out, nonce, _failure("import", exc, path))

    if job["mode"] == "check":
        try:
            answer = json.dumps(_check(module, job["functions"]))
        except BaseException as exc:  # e.g. a module-level __getattr__ that raises
            answer = _failure("import", exc, path)
        _finish(out, nonce, answer)

    try:
        func = getattr(module, job["function"])
        if not callable(func):
            raise TypeError(f"{job['function']} is not a function")
    except BaseException as exc:
        _finish(out, nonce, _failure("import", exc, path))

    _write(out, CALL_MARKER + nonce)
    started = time.perf_counter()
    try:
        value = func(*job["inputs"])
    except BaseException as exc:
        elapsed = (time.perf_counter() - started) * 1000
        _finish(out, nonce, json.dumps({
            "ok": False, "stage": "call", "error": _describe(exc),
            "not_implemented": isinstance(exc, NotImplementedError), "time_ms": elapsed}))
    elapsed = (time.perf_counter() - started) * 1000
    _finish(out, nonce, _encode_return(value, elapsed))


if __name__ == "__main__":
    main()
