"""Run a child process (compiler or code under test) with resource limits. Used by both runners.

Windows: each run gets its own Job Object - memory per process and in total, CPU time, number of
live processes, kill-on-close. The process is created suspended and joins the job before its first
instruction, so nothing it starts can be outside the job.

Other systems: setrlimit (address space and CPU time, per process) plus a process group that is
killed afterwards. There is no limit on the number of processes there.

Output (stdout + stderr) is capped everywhere.

This limits resources only. It is NOT a security sandbox: the code still runs as the server user
with that user's file and network access (docs/CONTRACTS.md).
"""
from __future__ import annotations

import math
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

MB = 1024 * 1024
CPU_MARGIN_S = 1.0      # CPU time is only the backup for the wall clock, so it gets some slack
_WINDOWS = os.name == "nt"

# True: ProcessResult.memory_exceeded is reliable. False: the runner also has to look at the error.
REPORTS_MEMORY = _WINDOWS
_OUT_OF_MEMORY_ERRORS = ("MemoryError", "std::bad_alloc")

MEMORY_MESSAGE = "Memory limit exceeded"
OUTPUT_MESSAGE = "Output limit exceeded"


@dataclass(frozen=True)
class Limits:
    memory_bytes: int = 256 * MB            # committed memory of one process
    total_memory_bytes: int = 512 * MB      # all processes of one run together (Windows)
    max_processes: int = 8                  # alive at the same time (Windows)
    output_bytes: int = 1 * MB              # stdout + stderr
    kill_on_output_limit: bool = True       # False: keep the first output_bytes and carry on
    cpu_time_s: Optional[float] = None      # per process; None = time limit + CPU_MARGIN_S


TEST_LIMITS = Limits()
# The compiler needs more of everything, and long diagnostics must not stop the build.
BUILD_LIMITS = Limits(memory_bytes=1024 * MB, total_memory_bytes=2048 * MB, max_processes=32,
                      output_bytes=4 * MB, kill_on_output_limit=False)


@dataclass
class ProcessResult:
    returncode: int
    stdout: bytes                   # at most Limits.output_bytes
    stderr: bytes                   # at most Limits.output_bytes
    timed_out: bool                 # wall-clock or CPU time limit
    time_ms: float
    memory_exceeded: bool = False   # an allocation was refused (see REPORTS_MEMORY)
    output_exceeded: bool = False   # wrote more than Limits.output_bytes


def sweep_stale_temp(roots: Iterable[str | os.PathLike], max_age_s: float = 3600) -> None:
    """Removes utest_* folders a killed server left behind; errors are ignored."""
    import glob, shutil
    for root in roots:
        for path in glob.glob(os.path.join(glob.escape(str(root)), "utest_*")):
            try:
                if os.path.isdir(path) and time.time() - os.path.getmtime(path) > max_age_s:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass


def ran_out_of_memory(result: ProcessResult, error: str = "") -> bool:
    """Whether a run that failed with `error` failed because of the memory limit."""
    if result.memory_exceeded:
        return True
    return not REPORTS_MEMORY and error.startswith(_OUT_OF_MEMORY_ERRORS)


def minimal_environment(workdir: str | os.PathLike,
                        extra_path: Iterable[str] = ()) -> dict[str, str]:
    """The environment of a child process. Nothing else is inherited, so tokens, passwords and
    other settings of the server are not visible to the code under test. Temp and home folders
    point into `workdir`."""
    workdir = os.fspath(workdir)
    env: dict[str, str] = {}
    if _WINDOWS:
        for name in ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS",
                     "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"):
            if name in os.environ:
                env[name] = os.environ[name]
        root = os.environ.get("SystemRoot", r"C:\Windows")
        system_path = [os.path.join(root, "System32"), root]
    else:
        system_path = ["/usr/local/bin", "/usr/bin", "/bin"]
        env["LANG"] = "C.UTF-8"
    env["PATH"] = os.pathsep.join([*extra_path, *system_path])
    for name in ("TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE"):
        env[name] = workdir
    return env


def run_limited(cmd: list[str], cwd: str | os.PathLike, timeout_s: float,
                env: Optional[dict[str, str]] = None,
                limits: Limits = TEST_LIMITS) -> ProcessResult:
    """Start `cmd` in `cwd`, wait at most `timeout_s`, always leave no process behind.
    `env` defaults to minimal_environment(cwd).
    Raises OSError when the program cannot be started or the limits cannot be applied: code is
    never run without them."""
    timeout_s = max(timeout_s, 0)
    cpu_s = limits.cpu_time_s if limits.cpu_time_s is not None else timeout_s + CPU_MARGIN_S
    containment = _Containment(limits, cpu_s)
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, env=minimal_environment(cwd) if env is None else env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            **containment.popen_options())
        out, err = bytearray(), bytearray()
        output = _Output(limits, containment.kill)
        readers = [
            threading.Thread(target=output.drain, args=(proc.stdout, out), daemon=True),
            threading.Thread(target=output.drain, args=(proc.stderr, err), daemon=True),
        ]
        timed_out = False
        try:
            containment.start(proc)
            started = time.perf_counter()
            for reader in readers:
                reader.start()
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
            elapsed_ms = (time.perf_counter() - started) * 1000
        finally:
            containment.kill()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            for reader, pipe in zip(readers, (proc.stdout, proc.stderr)):
                if reader.ident is None:
                    pipe.close()
                else:
                    reader.join(timeout=5)
        memory_exceeded, cpu_exceeded = containment.exceeded(proc.returncode)
    finally:
        containment.close()
    return ProcessResult(proc.returncode, bytes(out), bytes(err), timed_out or cpu_exceeded,
                         elapsed_ms, memory_exceeded, output.exceeded)


class _Output:
    """Reads both pipes of a process, keeping and counting at most the allowed amount."""

    def __init__(self, limits: Limits, kill: Callable[[], None]):
        self.limit = limits.output_bytes
        self.kill = kill if limits.kill_on_output_limit else None
        self.total = 0
        self.exceeded = False
        self.lock = threading.Lock()

    def drain(self, pipe, buf: bytearray) -> None:
        try:
            while True:
                chunk = pipe.read1(65536)
                if not chunk:
                    break
                with self.lock:
                    self.total += len(chunk)
                    first_overflow = not self.exceeded and self.total > self.limit
                    self.exceeded = self.exceeded or first_overflow
                buf += chunk[:max(self.limit - len(buf), 0)]
                if first_overflow and self.kill:
                    self.kill()
        except (OSError, ValueError):
            pass
        finally:
            pipe.close()


# --------------------------------------------------------------------- Windows: Job Object

if _WINDOWS:
    import ctypes
    from ctypes import wintypes

    _LIMIT_PROCESS_TIME = 0x0002
    _LIMIT_ACTIVE_PROCESS = 0x0008
    _LIMIT_PROCESS_MEMORY = 0x0100
    _LIMIT_JOB_MEMORY = 0x0200
    _LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x0400   # no "program has stopped working" dialog
    _LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _BASIC_PROCESS_ID_LIST = 3
    _SYNCHRONIZE = 0x00100000
    _KILL_WAIT_S = 5.0
    _ASSOCIATE_COMPLETION_PORT = 7
    _EXTENDED_LIMIT_INFORMATION = 9
    _MSG_END_OF_PROCESS_TIME = 2
    _MSG_PROCESS_MEMORY_LIMIT = 9
    _MSG_JOB_MEMORY_LIMIT = 10
    _CREATE_SUSPENDED = 0x0004

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _CompletionPort(ctypes.Structure):
        _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wintypes.HANDLE)]

    class _ProcessIds(ctypes.Structure):
        _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD),
                    ("NumberOfProcessIdsInList", wintypes.DWORD),
                    ("ProcessIdList", ctypes.c_size_t * 256)]

    def _bind(function, restype, *argtypes):
        function.restype = restype
        function.argtypes = list(argtypes)
        return function

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _CreateJobObject = _bind(_k32.CreateJobObjectW, wintypes.HANDLE,
                             ctypes.c_void_p, wintypes.LPCWSTR)
    _SetInformation = _bind(_k32.SetInformationJobObject, wintypes.BOOL,
                            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _QueryInformation = _bind(_k32.QueryInformationJobObject, wintypes.BOOL,
                              wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                              ctypes.c_void_p)
    _AssignProcess = _bind(_k32.AssignProcessToJobObject, wintypes.BOOL,
                           wintypes.HANDLE, wintypes.HANDLE)
    _TerminateJob = _bind(_k32.TerminateJobObject, wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
    _CloseHandle = _bind(_k32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    _OpenProcess = _bind(_k32.OpenProcess, wintypes.HANDLE,
                         wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _WaitFor = _bind(_k32.WaitForSingleObject, wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _CreatePort = _bind(_k32.CreateIoCompletionPort, wintypes.HANDLE,
                        wintypes.HANDLE, wintypes.HANDLE, ctypes.c_size_t, wintypes.DWORD)
    _GetStatus = _bind(_k32.GetQueuedCompletionStatus, wintypes.BOOL,
                       wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                       ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_void_p),
                       wintypes.DWORD)
    # Popen closes the handle of the first thread, so the whole process is resumed instead.
    _ResumeProcess = _bind(ctypes.WinDLL("ntdll").NtResumeProcess, ctypes.c_long, wintypes.HANDLE)

    def _check(ok, what: str) -> None:
        if not ok:
            code = ctypes.get_last_error()
            raise OSError(f"cannot limit the process: {what} failed (Windows error {code})")

    class _Containment:
        def __init__(self, limits: Limits, cpu_s: float):
            self.lock = threading.Lock()
            self.port = None
            self.job = _CreateJobObject(None, None)
            _check(self.job, "CreateJobObject")
            try:
                self.port = _CreatePort(wintypes.HANDLE(-1).value, None, 0, 1)
                _check(self.port, "CreateIoCompletionPort")
                port = _CompletionPort(None, self.port)
                _check(_SetInformation(self.job, _ASSOCIATE_COMPLETION_PORT, ctypes.byref(port),
                                       ctypes.sizeof(port)), "SetInformationJobObject(port)")
                info = _ExtendedLimits()
                basic = info.BasicLimitInformation
                basic.LimitFlags = (_LIMIT_KILL_ON_JOB_CLOSE | _LIMIT_DIE_ON_UNHANDLED_EXCEPTION
                                    | _LIMIT_PROCESS_MEMORY | _LIMIT_JOB_MEMORY
                                    | _LIMIT_ACTIVE_PROCESS | _LIMIT_PROCESS_TIME)
                basic.PerProcessUserTimeLimit = math.ceil(cpu_s * 10_000_000)     # 100 ns units
                basic.ActiveProcessLimit = limits.max_processes
                info.ProcessMemoryLimit = limits.memory_bytes
                info.JobMemoryLimit = limits.total_memory_bytes
                _check(_SetInformation(self.job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
                                       ctypes.sizeof(info)), "SetInformationJobObject(limits)")
            except BaseException:
                self.close()
                raise

        def popen_options(self) -> dict:
            return {"creationflags": subprocess.CREATE_NO_WINDOW | _CREATE_SUSPENDED}

        def start(self, proc: subprocess.Popen) -> None:
            handle = int(proc._handle)
            _check(_AssignProcess(self.job, handle), "AssignProcessToJobObject")
            status = _ResumeProcess(handle)
            if status < 0:
                raise OSError(f"cannot start the process (NTSTATUS {status & 0xFFFFFFFF:#x})")

        def kill(self) -> None:
            """Terminate every process of the job and wait until they are really gone, so that
            none of them still holds a file in the work folder."""
            with self.lock:      # also called from the output reader threads
                if not self.job:
                    return
                members = self._open_members()
                _TerminateJob(self.job, 1)
                deadline = time.monotonic() + _KILL_WAIT_S
                for handle in members:      # termination is asynchronous
                    _WaitFor(handle, max(int((deadline - time.monotonic()) * 1000), 0))
                    _CloseHandle(handle)

        def _open_members(self) -> list:
            ids = _ProcessIds()
            if not _QueryInformation(self.job, _BASIC_PROCESS_ID_LIST, ctypes.byref(ids),
                                     ctypes.sizeof(ids), None):
                return []
            handles = (_OpenProcess(_SYNCHRONIZE, False, pid)
                       for pid in ids.ProcessIdList[:ids.NumberOfProcessIdsInList])
            return [handle for handle in handles if handle]

        def exceeded(self, returncode: int) -> tuple[bool, bool]:
            """(memory limit hit, CPU time limit hit), from the notifications of the job."""
            messages = set()
            message, key = wintypes.DWORD(), ctypes.c_size_t()
            overlapped = ctypes.c_void_p()
            while _GetStatus(self.port, ctypes.byref(message), ctypes.byref(key),
                             ctypes.byref(overlapped), 0):
                messages.add(message.value)
            memory = bool(messages & {_MSG_PROCESS_MEMORY_LIMIT, _MSG_JOB_MEMORY_LIMIT})
            return memory, _MSG_END_OF_PROCESS_TIME in messages

        def close(self) -> None:
            with self.lock:
                if self.job:
                    _CloseHandle(self.job)      # kill-on-close: the last safety net
                    self.job = None
                if self.port:
                    _CloseHandle(self.port)
                    self.port = None


# --------------------------------------------------------- other systems: rlimits + process group

def _rlimit_setter(limits: Limits, cpu_s: float, resource) -> Callable[[], None]:
    """A preexec_fn that applies the limits in the child. `resource` is the stdlib module."""
    cpu = max(math.ceil(cpu_s), 1)
    wanted = [
        (resource.RLIMIT_AS, limits.memory_bytes, limits.memory_bytes),
        (resource.RLIMIT_CPU, cpu, cpu + 1),     # SIGXCPU first, SIGKILL one second later
        (resource.RLIMIT_CORE, 0, 0),
    ]

    def apply() -> None:
        for which, soft, hard in wanted:
            ceiling = resource.getrlimit(which)[1]
            if ceiling != resource.RLIM_INFINITY:      # an unprivileged process cannot raise it
                soft, hard = min(soft, ceiling), min(hard, ceiling)
            resource.setrlimit(which, (soft, hard))

    return apply


if not _WINDOWS:
    import resource

    class _Containment:  # type: ignore[no-redef]
        def __init__(self, limits: Limits, cpu_s: float):
            self.preexec = _rlimit_setter(limits, cpu_s, resource)
            self.pid: Optional[int] = None

        def popen_options(self) -> dict:
            return {"start_new_session": True, "preexec_fn": self.preexec}

        def start(self, proc: subprocess.Popen) -> None:
            self.pid = proc.pid

        def kill(self) -> None:
            if self.pid is None:
                return
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:         # the group is already empty
                pass

        def exceeded(self, returncode: int) -> tuple[bool, bool]:
            return False, returncode == -signal.SIGXCPU

        def close(self) -> None:
            self.kill()
