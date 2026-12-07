"""Tests for runner.limits: the resource limits shared by the runners."""
import json
import os
import sys
import time
from dataclasses import replace

import pytest

from runner import limits
from runner.limits import MB, TEST_LIMITS, Limits, run_limited

PYTHON = getattr(sys, "_base_executable", None) or sys.executable
windows_only = pytest.mark.skipif(os.name != "nt", reason="enforced by the Windows job object")


def process_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    synchronize, wait_timeout = 0x00100000, 0x102
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == wait_timeout
    finally:
        kernel32.CloseHandle(handle)


def python(tmp_path, code: str, timeout_s: float = 20.0, limit: Limits = TEST_LIMITS, **kwargs):
    return run_limited([PYTHON, "-I", "-S", "-c", code], tmp_path, timeout_s, limits=limit,
                       **kwargs)


# Starts a child which starts a grandchild; both pids end up in pids.txt, all three then sleep.
FAMILY = """
import os, subprocess, sys, time
sleep = "import time; time.sleep(60)"
child = ("import subprocess, sys, time\\n"
         f"p = subprocess.Popen([sys.executable, '-S', '-c', {sleep!r}])\\n"
         "open('pids.tmp', 'w').write(str(p.pid)); time.sleep(60)")
p = subprocess.Popen([sys.executable, "-S", "-c", child])
while not (os.path.exists("pids.tmp") and open("pids.tmp").read()):
    time.sleep(0.01)
open("pids.txt", "w").write(f"{p.pid} {open('pids.tmp').read()}")
"""


def family_pids(tmp_path) -> list[int]:
    pids = [int(p) for p in (tmp_path / "pids.txt").read_text().split()]
    assert len(pids) == 2
    return pids


def test_normal_run(tmp_path):
    result = python(tmp_path, "import sys; print('out'); print('err', file=sys.stderr)")
    assert result.returncode == 0
    assert (result.stdout.strip(), result.stderr.strip()) == (b"out", b"err")
    assert not (result.timed_out or result.memory_exceeded or result.output_exceeded)


def test_default_limits():
    assert TEST_LIMITS.memory_bytes == 256 * MB
    assert TEST_LIMITS.output_bytes == 1 * MB
    assert TEST_LIMITS.kill_on_output_limit


# ----------------------------------------------------------------------------------- memory

@pytest.mark.parametrize("code", [
    "bytearray(10**9)",
    "x = []\nwhile True: x.append(bytearray(1 << 20))",
])
def test_allocation_bomb_is_stopped(tmp_path, code):
    result = python(tmp_path, code)
    assert result.returncode != 0 and not result.timed_out
    assert limits.ran_out_of_memory(result, result.stderr.decode().strip().splitlines()[-1])


def test_memory_below_the_limit_is_available(tmp_path):
    result = python(tmp_path, "bytearray(150 * 1024 * 1024); print('ok')")
    assert result.stdout.strip() == b"ok" and not result.memory_exceeded


@windows_only
def test_memory_limit_covers_all_processes_together(tmp_path):
    code = """
import subprocess, sys
hold = "x = bytearray(60 << 20); print('ok', flush=True); import time; time.sleep(60)"
got = []
for i in range(3):
    p = subprocess.Popen([sys.executable, "-S", "-c", hold], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL)
    got.append(p.stdout.readline().strip())
print(got.count(b"ok"))
"""
    result = python(tmp_path, code, limit=replace(TEST_LIMITS, total_memory_bytes=170 * MB))
    assert result.stdout.strip() == b"2", result
    assert result.memory_exceeded


def test_memory_error_text_only_counts_where_the_system_does_not_report(monkeypatch):
    result = limits.ProcessResult(1, b"", b"", False, 1.0)
    monkeypatch.setattr(limits, "REPORTS_MEMORY", True)
    assert not limits.ran_out_of_memory(result, "MemoryError")
    monkeypatch.setattr(limits, "REPORTS_MEMORY", False)
    assert limits.ran_out_of_memory(result, "MemoryError")
    assert limits.ran_out_of_memory(result, "std::bad_alloc")
    assert not limits.ran_out_of_memory(result, "ValueError: MemoryError")


# --------------------------------------------------------------------------------------- CPU

@windows_only
def test_cpu_time_limit_backs_up_the_wall_clock(tmp_path):
    started = time.perf_counter()
    result = python(tmp_path, "while True: pass", 60, replace(TEST_LIMITS, cpu_time_s=1))
    assert result.timed_out
    assert time.perf_counter() - started < 40   # Windows checks CPU time only every few seconds


# --------------------------------------------------------------------------------- processes

@windows_only
def test_number_of_processes_is_limited(tmp_path):
    code = """
import json, subprocess, sys
pids = []
for i in range(40):
    try:
        pids.append(subprocess.Popen(
            [sys.executable, "-S", "-c", "import time; time.sleep(60)"]).pid)
    except OSError:
        pass
print(json.dumps(pids))
"""
    result = python(tmp_path, code)
    pids = json.loads(result.stdout)
    assert 0 < len(pids) < TEST_LIMITS.max_processes
    assert not [p for p in pids if process_alive(p)]


def test_timeout_leaves_no_orphan_process(tmp_path):
    started = time.perf_counter()
    result = python(tmp_path, FAMILY + "time.sleep(60)", timeout_s=4)
    assert result.timed_out
    assert time.perf_counter() - started < 30
    assert not [p for p in family_pids(tmp_path) if process_alive(p)]


def test_leftover_processes_of_a_finished_run_are_killed(tmp_path):
    result = python(tmp_path, FAMILY + "os._exit(0)")
    assert result.returncode == 0 and not result.timed_out, result
    assert not [p for p in family_pids(tmp_path) if process_alive(p)]


@windows_only
def test_code_is_never_run_when_it_cannot_be_limited(tmp_path, monkeypatch):
    monkeypatch.setattr(limits, "_AssignProcess", lambda job, process: 0)
    with pytest.raises(OSError, match="cannot limit"):
        python(tmp_path, "open('ran.txt', 'w').close()")
    time.sleep(0.5)
    assert not (tmp_path / "ran.txt").exists()


def test_missing_program_raises_oserror(tmp_path):
    with pytest.raises(OSError):
        run_limited([str(tmp_path / "nope.exe")], tmp_path, 1)


# ------------------------------------------------------------------------------------ output

@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_endless_output_is_stopped_at_the_limit(tmp_path, stream):
    started = time.perf_counter()
    result = python(tmp_path, f"import sys\nwhile True: sys.{stream}.write('x' * 65536)", 60)
    assert result.output_exceeded and not result.timed_out
    assert len(getattr(result, stream)) <= TEST_LIMITS.output_bytes
    assert time.perf_counter() - started < 30


def test_output_limit_counts_both_streams(tmp_path):
    code = "import sys; sys.stdout.write('x' * 700_000); sys.stderr.write('y' * 700_000)"
    assert python(tmp_path, code).output_exceeded


def test_output_below_the_limit_is_complete(tmp_path):
    result = python(tmp_path, "import sys; sys.stdout.write('x' * 1_000_000)")
    assert not result.output_exceeded and len(result.stdout) == 1_000_000


def test_truncating_mode_keeps_the_start_and_lets_the_process_finish(tmp_path):
    limit = replace(TEST_LIMITS, output_bytes=1000, kill_on_output_limit=False)
    code = ("import sys; sys.stdout.write('first' + 'x' * 500_000); sys.stdout.flush();"
            "open('done', 'w').close()")
    result = python(tmp_path, code, limit=limit)
    assert result.returncode == 0 and (tmp_path / "done").exists()
    assert result.output_exceeded
    assert len(result.stdout) == 1000 and result.stdout.startswith(b"first")


# ----------------------------------------------------------------------- folder, environment

def test_runs_in_the_given_folder_without_the_server_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("UTEST_SECRET", "do-not-leak")
    code = ("import json, os; print(json.dumps([os.getcwd(), dict(os.environ),"
            " os.path.expanduser('~')]))")
    cwd, env, home = json.loads(python(tmp_path, code).stdout)
    assert os.path.samefile(cwd, tmp_path)
    assert os.path.samefile(home, tmp_path)
    assert "do-not-leak" not in env.values()
    assert os.path.samefile(env["TEMP"], tmp_path)


def test_minimal_environment(tmp_path, monkeypatch):
    for name in ("UTEST_SECRET", "AWS_SECRET_ACCESS_KEY", "APPDATA", "PYTHONPATH"):
        monkeypatch.setenv(name, "x")
    env = limits.minimal_environment(tmp_path, ["extra-dir"])
    assert not {"UTEST_SECRET", "AWS_SECRET_ACCESS_KEY", "APPDATA", "PYTHONPATH"} & set(env)
    assert env["PATH"].split(os.pathsep)[0] == "extra-dir"
    assert env["HOME"] == env["TMP"] == str(tmp_path)


# ------------------------------------------------------------------------------ rlimit fallback

class FakeResource:
    RLIMIT_AS, RLIMIT_CPU, RLIMIT_CORE, RLIM_INFINITY = "as", "cpu", "core", -1

    def __init__(self, ceiling=-1):
        self.ceiling, self.applied = ceiling, {}

    def getrlimit(self, which):
        return self.ceiling, self.ceiling

    def setrlimit(self, which, value):
        self.applied[which] = value


def test_rlimit_fallback_values():
    resource = FakeResource()
    limits._rlimit_setter(TEST_LIMITS, 2.5, resource)()
    assert resource.applied == {"as": (256 * MB, 256 * MB), "cpu": (3, 4), "core": (0, 0)}


def test_rlimit_fallback_respects_a_lower_hard_limit():
    resource = FakeResource(ceiling=2)
    limits._rlimit_setter(TEST_LIMITS, 5, resource)()
    assert resource.applied == {"as": (2, 2), "cpu": (2, 2), "core": (0, 0)}
