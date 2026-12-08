"""C and C++ runner: build the dev file together with a generated driver once, then run every
test case in its own process. Rules are in docs/CONTRACTS.md.

Helpers: cpp_codegen.py (generated C/C++ sources). Compiler and test processes run with the
resource limits of runner.limits.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from core.compare import compare_result, json_safe, to_float32
from core.schema import (LANGUAGE_EXT, Contract, CoverageReport, FunctionSpec, RunReport, Status, TestCase,
                         TestResult, canonical_type)
from runner import cpp_codegen as codegen
from runner import cpp_guard
from runner import limits
from runner.base import DEFAULT_TIME_LIMIT_S, Runner, compile_error, contract_mismatch, result
from runner.limits import BUILD_LIMITS, ProcessResult, run_limited

COMPILE_TIMEOUT_S = 60.0
WARMUP_TIMEOUT_S = 10.0
MAX_COMPILE_OUTPUT = 20_000
FALLBACK_COMPILER_DIR = r"C:\CTOOLS\mingw32\bin"
# used when the system temp folder cannot be given to gcc (see _make_workdir)
DATA_TEMP_ROOT = Path(__file__).resolve().parents[1] / "data" / "tmp"

_EXIT_REASONS = {
    3: "exit code 3 (abort() hoặc exit(3))",
    0xC0000005: "access violation (segmentation fault)",
    0xC000001D: "illegal instruction",
    0xC000008C: "array bounds exceeded",
    0xC000008E: "floating-point division by zero",
    0xC0000094: "integer division by zero",
    0xC0000095: "integer overflow",
    0xC00000FD: "stack overflow",
    0xC0000374: "heap corruption",
    0xC0000409: "stack buffer overrun or fail-fast abort",
}


class CppRunner(Runner):
    def __init__(self, language: str):
        if language not in ("c", "cpp"):
            raise ValueError(f"CppRunner supports 'c' and 'cpp', not {language!r}")
        self.language = language

    def generate_skeleton(self, contract: Contract) -> str:
        return codegen.generate_skeleton(contract, self.language)

    def run(self, source_code: str, contract: Contract, test_cases: list[TestCase],
            time_limit_s: float = DEFAULT_TIME_LIMIT_S,
            files: Optional[dict[str, str]] = None) -> RunReport:
        report = RunReport(language=self.language)

        problems = codegen.contract_problems(contract, self.language)
        if problems:
            return contract_mismatch(report, problems, test_cases)

        compiler = _find_compiler("gcc" if self.language == "c" else "g++")
        if compiler is None:
            return compile_error(report, "Không tìm thấy trình biên dịch: cài MinGW gcc/g++ và "
                                          "thêm vào PATH.", test_cases)

        try:
            workdir = _make_workdir()
        except OSError as exc:
            return compile_error(report, f"UTest không tạo được thư mục làm việc: {exc}",
                                  test_cases)
        try:
            return self._build_and_run(Path(workdir), compiler, report, source_code, contract,
                                       test_cases, time_limit_s, files or {})
        except OSError as exc:      # disk or compiler problem, not something the dev code did
            return compile_error(report, f"UTest không biên dịch được code: {exc}", test_cases)
        finally:
            _remove_tree(workdir)

    def measure_coverage(self, source_code: str, contract: Contract, test_cases: list[TestCase],
                         report: RunReport,
                         time_limit_s: float = DEFAULT_TIME_LIMIT_S,
                         files: Optional[dict[str, str]] = None) -> CoverageReport:
        from runner import cpp_coverage          # it builds on this module
        return cpp_coverage.measure(self, source_code, contract, test_cases, report,
                                    time_limit_s, files or {})

    # ----------------------------------------------------------------------------- build

    def _build_and_run(self, workdir: Path, compiler: str, report: RunReport, source_code: str,
                       contract: Contract, test_cases: list[TestCase],
                       time_limit_s: float, files: dict[str, str]) -> RunReport:
        ext = LANGUAGE_EXT[self.language]
        source_name, files = place_source(contract.module, files, self.language)
        header, line_map = codegen.generate_header(contract, self.language)

        cases: dict[int, codegen.Case] = {}
        invalid: dict[int, str] = {}
        for index, tc in enumerate(test_cases):
            try:
                cases[index] = self._prepare_case(contract, tc)
            except codegen.InvalidInput as exc:
                invalid[index] = str(exc)

        env = _environment(compiler, workdir)
        flags = _compiler_flags(self.language)
        exe = workdir / "utest_run.exe"

        def compile_(*arguments: str) -> ProcessResult:
            return run_limited([compiler, *flags, *arguments], workdir, COMPILE_TIMEOUT_S, env,
                               BUILD_LIMITS)

        def failed(build: ProcessResult, output: str) -> RunReport:
            if build.timed_out or build.memory_exceeded:
                return compile_error(report, output, test_cases)
            return self._explain_failed_build(workdir, compiler, compile_, env, report, contract,
                                              source_name, line_map, output, test_cases)

        # 1. The dev code with the contract header. The driver does not exist yet, so the code
        #    cannot include it.
        _write_files(workdir, {
            source_name: source_code.lstrip("\ufeff"),
            codegen.HEADER_NAME: header,
            "utest_unit" + ext: codegen.generate_unit(contract, self.language, source_name),
        })
        sources = extra_sources(workdir, contract, files, self.language)
        unit = compile_("-c", "utest_unit" + ext, "-o", "utest_unit.o")
        output = _build_output(unit)
        if unit.timed_out or unit.returncode != 0:
            return failed(unit, output)
        skipped = [name for name in files if name.endswith(ext) and _in_base(name)]
        if skipped:
            output = _truncate("Tầng Base không biên dịch (stub của contract thay thế): "
                               f"{', '.join(skipped)}\n{output}")
        objects = ["utest_unit.o"]
        for index, source in enumerate(sources):
            objects.append(f"utest_obj{index}.o")
            build = compile_(*source_arguments(source, files), "-c", source, "-o", objects[-1])
            output = _truncate(output + _build_output(build))
            if build.timed_out or build.returncode != 0:
                return compile_error(report, output, test_cases)
        problems = [p for obj in objects for p in self._forbidden(workdir, compiler, env, obj)]
        if problems:
            return _forbidden_code(report, problems, test_cases)

        # 2. The generated driver, linked with it.
        io_header, io_source = codegen.generate_io(self.language,
                                                   "utest_" + secrets.token_hex(8))
        _write_files(workdir, {
            codegen.IO_HEADER_NAME: io_header,
            "utest_io" + ext: io_source,
            "utest_driver" + ext: codegen.generate_driver(self.language, cases),
        })
        link = compile_("utest_driver" + ext, "utest_io" + ext, *objects,
                        "-o", exe.name, "-lm")
        output = _truncate(output + _build_output(link))
        if link.timed_out or link.returncode != 0:
            return failed(link, output)

        report.compile_output = output
        _remove_all_but(workdir, exe)    # the code under test finds no generated sources
        if cases:
            # the first start of a new exe can be slow (virus scanner); keep that out of the tests
            try:
                run_limited([str(exe)], workdir, WARMUP_TIMEOUT_S, env)
            except OSError:
                pass                       # reported per test case below
        nonce = secrets.token_hex(16)      # marks the lines the driver writes, new for every run
        run_env = {**env, codegen.NONCE_VARIABLE: nonce}
        for index, tc in enumerate(test_cases):
            if index in invalid:
                report.results.append(result(tc, Status.BLOCKED, message=invalid[index]))
                continue
            try:
                # A fresh folder per case: files one test case writes must not change the next one.
                case_dir = tempfile.mkdtemp(dir=workdir)
                try:
                    proc = run_limited([str(exe), str(index)], case_dir, time_limit_s, run_env)
                finally:
                    shutil.rmtree(case_dir, ignore_errors=True)
            except OSError as exc:
                report.results.append(result(
                    tc, Status.BLOCKED,
                    message=f"Runtime error: cannot start the test program: {exc}"))
                continue
            report.results.append(_judge(tc, proc, f"@@UTEST_{nonce}@@".encode(),
                                         cases[index][0]))
        return report

    def _prepare_case(self, contract: Contract, tc: TestCase) -> codegen.Case:
        function = contract.get_function(tc.function)
        if function is None:
            raise codegen.InvalidInput(
                f"Contract mismatch: hàm '{tc.function}' không có trong contract")
        inputs = function.inputs()
        if len(tc.inputs) != len(inputs):
            raise codegen.InvalidInput(
                f"Invalid test input: hàm {function.name} cần {len(inputs)} đầu vào, "
                f"nhận {len(tc.inputs)}")
        declarations: list[str] = []
        args: list[str] = []
        values = iter(tc.inputs)
        for index, param in enumerate(function.params):
            if param.direction == "out":     # a zeroed variable the function writes into
                declarations.append(f"{codegen.type_name(param.type, self.language)} "
                                    f"utest_o{index} = 0;")
                args.append(f"&utest_o{index}")
                continue
            value = next(values)
            try:
                lines, passed = codegen.declare(index, value, param.type, self.language)
            except codegen.InvalidInput as exc:
                raise codegen.InvalidInput(
                    f"Invalid test input: đầu vào {index + 1} '{param.name}': {exc}") from None
            declarations += lines
            args += passed
        return function, declarations, args

    def _forbidden(self, workdir: Path, compiler: str, env: dict[str, str],
                   obj: str = "utest_unit.o") -> list[str]:
        """What compiled dev code uses that is not allowed (cpp_guard).
        Raises OSError when it cannot be checked: unchecked code is not run."""
        outputs = []
        for tool, options in (("objdump", ["-h"]), ("nm", ["-g", "--defined-only"])):
            program = Path(compiler).with_name(tool + (".exe" if os.name == "nt" else ""))
            proc = run_limited([str(program), *options, obj], workdir,
                               COMPILE_TIMEOUT_S, env, BUILD_LIMITS)
            if proc.timed_out or proc.returncode != 0:
                raise OSError(f"{tool} không kiểm tra được file đã biên dịch")
            outputs.append(proc.stdout.decode("utf-8", errors="replace"))
        return cpp_guard.violations(*outputs)

    # --------------------------------------------------------------------------- diagnosis

    def _explain_failed_build(self, workdir: Path, compiler: str,
                              compile_: Callable[..., ProcessResult], env: dict[str, str],
                              report: RunReport, contract: Contract, source_name: str,
                              line_map: dict[int, str], output: str,
                              test_cases: list[TestCase]) -> RunReport:
        """Decide between "the code does not compile" and "the code breaks the contract"."""
        # 1. Does the dev file compile on its own? The object also tells what it defines.
        ext = LANGUAGE_EXT[self.language]
        _write_files(workdir, {"utest_alone" + ext: codegen.generate_unit(
            contract, self.language, source_name, check_contract=False)})
        alone = compile_("-fkeep-inline-functions", "-fkeep-static-functions",
                         "-c", "utest_alone" + ext, "-o", "utest_dev.o")
        if alone.timed_out or alone.returncode != 0:
            return compile_error(report, _build_output(alone), test_cases)

        # 2. It does, so look for contract functions among the build errors.
        names = [f.name for f in contract.functions]
        conflicts = {line_map[int(n)] for n in re.findall(
            re.escape(codegen.HEADER_NAME) + r":(\d+):\d+: (?:fatal )?error:", output)
            if int(n) in line_map}
        undefined = set()
        for symbol in re.findall(r"undefined reference to [`'\u2018]([^'`\u2019\n]+)['\u2019]",
                                 output):
            name = _plain_symbol(symbol).split("(")[0]
            if name not in names and self.language == "c":
                name = name.removeprefix("_")
            if name in names:
                undefined.add(name)
        if not conflicts and not undefined:
            return compile_error(report, output, test_cases)

        defined = self._defined_symbols(workdir, compiler, env)
        errors = []
        for f in contract.functions:
            expected = codegen.signature(f, self.language)
            matches = [(kind, symbol) for kind, symbol in defined or []
                       if self._symbol_is(symbol, f.name)]
            exported = [symbol for kind, symbol in matches if kind.isupper()]
            if f.name in conflicts:
                found = _found_declaration(output, f.name)
                if found:
                    errors.append(f"sai chữ ký hàm {f.name}: trong code là {found}, contract cần "
                                  f"{expected}. Kiểu enum/typedef thì điền ô \"Kiểu C\" của "
                                  "contract đúng tên kiểu trong code")
                else:
                    errors.append(f"sai chữ ký hàm {f.name}; cần: {expected} (xung đột với một "
                                  "khai báo trong code hoặc trong thư viện chuẩn)")
            elif f.name in undefined:
                if exported and self.language == "cpp":
                    errors.append(f"sai chữ ký hàm {f.name}; cần: {expected}; "
                                  f"tìm thấy: {', '.join(exported)}")
                elif matches and not exported:
                    errors.append(f"hàm {f.name} không được khai báo static vì test driver "
                                  f"không gọi được; cần: {expected}")
                else:
                    errors.append(f"thiếu hàm {f.name}; cần: {expected}")
            elif conflicts and defined is not None and not matches:
                # the build stopped before linking, so absent functions were not reported yet
                errors.append(f"thiếu hàm {f.name}; cần: {expected}")
        report.compile_output = output
        return contract_mismatch(report, errors, test_cases)

    def _defined_symbols(self, workdir: Path, compiler: str,
                         env: dict[str, str]) -> Optional[list[tuple[str, str]]]:
        """[(nm type letter, demangled name)] of the dev object, or None if nm is unavailable."""
        nm = Path(compiler).with_name("nm.exe" if os.name == "nt" else "nm")
        try:
            proc = run_limited([str(nm), "-C", "--defined-only", "utest_dev.o"],
                               workdir, COMPILE_TIMEOUT_S, env, BUILD_LIMITS)
        except OSError:
            return None
        if proc.returncode != 0:
            return None
        symbols = []
        for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
            m = re.match(r"[0-9a-fA-F]+\s+(\S)\s+(.+?)\s*$", line)
            if m:
                symbols.append((m.group(1), _plain_symbol(m.group(2))))
        return symbols

    def _symbol_is(self, symbol: str, name: str) -> bool:
        if self.language == "c":
            return symbol in (name, "_" + name)       # 32-bit MinGW prefixes an underscore
        return symbol == name or symbol.startswith(name + "(")


# ------------------------------------------------------------------------------ results

def _judge(tc: TestCase, proc: ProcessResult, marker: bytes, function: FunctionSpec) -> TestResult:
    def verdict(status: Status, actual: Any = None, message: str = "") -> TestResult:
        return result(tc, status, actual=actual, message=message, time_ms=round(proc.time_ms, 2))

    # Breaking a resource limit is a failure, also when the test case expects an error.
    if proc.output_exceeded:
        return verdict(Status.FAIL, message=limits.OUTPUT_MESSAGE)
    if proc.timed_out:
        return verdict(Status.FAIL, message="Timeout")

    expects_error = tc.expected.kind == "error"
    payload = _parse_payload(proc.stdout, marker) if proc.returncode == 0 else None
    returned = payload is not None and payload.get("ok")
    thrown = str((payload or {}).get("error", "")) or proc.stderr.decode("utf-8", "replace")
    if not returned and limits.ran_out_of_memory(proc, thrown):
        return verdict(Status.FAIL, message=limits.MEMORY_MESSAGE)
    if payload is not None and payload.get("not_implemented"):
        return verdict(Status.FAIL, message="Not implemented")

    # An error before the function was entered says nothing about the function.
    if marker + codegen.CALL_SUFFIX.encode() not in proc.stdout:
        reason = (_describe_exit(proc) if proc.returncode != 0
                  else "the program ended with code 0")
        return verdict(Status.FAIL, message=f"Runtime error: crashed before the call: {reason}")

    error = None
    if proc.returncode != 0:
        error = _describe_exit(proc)
    elif payload is None:
        # exit(0) inside the function: neither a normal return nor an error
        return verdict(Status.FAIL, message="Runtime error: the program ended with code 0 "
                                           "without returning a result")
    elif not payload.get("ok"):
        error = str(payload.get("error", "unknown error"))

    if error is not None:
        if expects_error:
            return verdict(Status.PASS)
        return verdict(Status.FAIL, message=f"Runtime error: {error}")

    value, expected = payload.get("value"), tc.expected.value
    shown = value
    outputs = function.outputs()
    if outputs and isinstance(value, dict) and isinstance(expected, dict):
        value, expected, shown = dict(value), dict(expected), dict(value)
        for key, type_ in outputs.items():
            if canonical_type(type_) == "float32" and key in value:
                value[key] = to_float32(value[key])
                expected[key] = to_float32(expected.get(key))
                shown[key] = _shown_float32(shown[key], value[key])
    elif canonical_type(function.returns.type) in ("float32", "float32[]"):
        # the returned value IS a float32, so the expected value is rounded to one as well
        value, expected = to_float32(value), to_float32(expected)
        shown = _shown_float32(shown, value)
    shown = json_safe(shown)
    if expects_error:
        return verdict(Status.FAIL, actual=shown, message="Expected error but returned normally")
    if compare_result(value, expected, tc.compare, function):
        return verdict(Status.PASS, actual=shown)
    return verdict(Status.FAIL, actual=shown, message="Wrong answer")


def _parse_payload(stdout: bytes, marker: bytes) -> Optional[dict]:
    start = stdout.rfind(marker + b" ")
    if start < 0:
        return None
    line = stdout[start + len(marker) + 1:].split(b"\n", 1)[0]
    try:
        payload = json.loads(line.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _shown_float32(printed: Any, exact: Any) -> Any:
    """`actual` of a float32 result: the short %.9g text (0.100000001), except for whole numbers,
    where that text can be off (4294967296 is printed as 4.2949673e+09)."""
    if isinstance(printed, list):
        return [_shown_float32(p, e) for p, e in zip(printed, exact)]
    if isinstance(exact, float) and exact.is_integer():
        return exact
    return printed


def _describe_exit(proc: ProcessResult) -> str:
    code = proc.returncode & 0xFFFFFFFF
    reason = _EXIT_REASONS.get(code)
    if reason:
        text = reason if code == 3 else (
            f"{reason}, exit code {code:#x}" if code > 255 else f"{reason}, exit code {code}")
    else:
        text = f"process exited with code {proc.returncode}"
    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
    if stderr:
        text += f": {stderr[-500:]}"
    return text


def _forbidden_code(report: RunReport, problems: list[str],
                    test_cases: list[TestCase]) -> RunReport:
    """The code compiles but is refused: nothing is run."""
    report.compile_ok = False
    report.compile_output = "Không được dùng trong code nộp lên:" + "".join(
        f"\n- {problem}" for problem in problems)
    message = "Không được dùng " + "; ".join(problems)
    report.results = [result(tc, Status.BLOCKED, message=message) for tc in test_cases]
    return report


def _find_compiler(name: str) -> Optional[str]:
    return shutil.which(name) or shutil.which(name, path=FALLBACK_COMPILER_DIR)


def _compiler_flags(language: str, optimisation: str = "-O1") -> list[str]:
    return [
        "-std=c11" if language == "c" else "-std=c++17",
        optimisation, "-msse2", "-mfpmath=sse",    # IEEE double arithmetic on 32-bit x86
        "-static",                                 # the test program needs no MinGW DLLs
        "-fdiagnostics-color=never",
        "-Dmain=utest_user_main",
    ]


def _make_workdir() -> str:
    """A fresh work folder. MinGW gcc cannot create its temporary files under a path with
    non-ASCII characters (e.g. a Vietnamese Windows user name), so another place is used then."""
    if os.name == "nt" and not tempfile.gettempdir().isascii():
        roots = [DATA_TEMP_ROOT,
                 Path(os.environ.get("ProgramData", "C:/ProgramData")) / "utest-tmp",
                 Path(os.environ.get("SystemDrive", "C:") + "/utest-tmp")]
        for root in roots:
            if not str(root).isascii():
                continue
            try:
                root.mkdir(parents=True, exist_ok=True)
                return tempfile.mkdtemp(prefix="utest_cpp_", dir=root)
            except OSError:
                continue
    return tempfile.mkdtemp(prefix="utest_cpp_")


def _environment(compiler: str, workdir: Path) -> dict[str, str]:
    # temp files of the compiler go to the work folder and get cleaned with it
    env = limits.minimal_environment(workdir, [str(Path(compiler).parent)])
    env["LC_ALL"] = env["LANG"] = "C"                      # untranslated compiler messages
    return env


def _source_name(module: str) -> str:
    """File name (without extension) for the dev code, as it appears in compiler messages."""
    name = re.sub(r"[^A-Za-z0-9_]", "_", module)[:60]
    reserved = r"(?i)(con|prn|aux|nul|com\d|lpt\d|utest_.*)"
    return "user_code" if not name or re.fullmatch(reserved, name) else name


def _build_output(proc: ProcessResult) -> str:
    text = (proc.stderr + proc.stdout).decode("utf-8", errors="replace").replace("\r\n", "\n")
    if proc.timed_out:
        text = f"Biên dịch quá {COMPILE_TIMEOUT_S:g} giây nên bị dừng.\n{text}"
    elif proc.returncode != 0 and proc.memory_exceeded:
        text = (f"{limits.MEMORY_MESSAGE} khi biên dịch (giới hạn "
                f"{BUILD_LIMITS.memory_bytes // limits.MB} MB mỗi tiến trình).\n{text}")
    return _truncate(text)


def _truncate(text: str) -> str:
    if len(text) > MAX_COMPILE_OUTPUT:
        text = text[:MAX_COMPILE_OUTPUT] + "\n... (đã cắt bớt)"
    return text


STUBS_NAME = "utest_stubs"


def place_source(module: str, files: dict[str, str],
                 language: str) -> tuple[str, dict[str, str]]:
    """Where the submitted code goes, and the other files. A project file named like the module
    gives the path, so that the code's relative includes ("../Base/x.h") resolve."""
    ext = LANGUAGE_EXT[language]
    for name in files:
        if name.rsplit("/", 1)[-1].lower() == (module + ext).lower():
            return name, {other: text for other, text in files.items() if other != name}
    return _source_name(module) + ext, files


def _found_declaration(output: str, name: str) -> Optional[str]:
    """The code's own declaration of `name`: the source line gcc quotes under its note."""
    for note, code in re.findall(r"note: ((?:old|previous) (?:declaration|definition)[^\n]*)\n"
                                 r"\s*\d+ \| ([^\n]*)", output):
        if re.search(rf"\b{re.escape(name)}\b", note):
            return re.split(r"[{;]", code)[0].strip() or None
    return None


def _in_base(name: str) -> bool:
    """In a folder called Base: hardware code, which does not build on a PC."""
    return "base" in name.lower().split("/")[:-1]


def source_arguments(source: str, files: dict[str, str]) -> list[str]:
    """Extra compiler arguments for one source: the stubs are written by the tester, who does
    not know the folders, so they may include project headers by name."""
    if not source.startswith(STUBS_NAME):
        return []
    folders = sorted({name.rsplit("/", 1)[0] for name in files if "/" in name})
    return [argument for folder in folders for argument in ("-iquote", folder)]


def extra_sources(workdir: Path, contract: Contract, files: dict[str, str],
                  language: str) -> list[str]:
    """Write the files sent with the dev code (headers, other modules) at their paths and the
    contract's stubs at the top; return the ones to compile, each on its own as in a real
    project. Sources under a Base folder are not compiled."""
    ext = LANGUAGE_EXT[language]
    written = dict(files)
    if contract.stubs.strip():
        written[STUBS_NAME + ext] = contract.stubs
    _write_files(workdir, written)
    return [name for name in written if name.endswith(ext) and not _in_base(name)]


def _write_files(workdir: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (workdir / name).parent.mkdir(parents=True, exist_ok=True)
        (workdir / name).write_bytes(text.encode("utf-8", errors="replace"))


def _remove_all_but(workdir: Path, keep: Path) -> None:
    for path in workdir.iterdir():
        if path.is_dir() and path.name != "cov":    # project folders; "cov" holds gcov's notes
            shutil.rmtree(path, ignore_errors=True)
        elif path != keep and path.is_file():
            try:
                path.unlink()
            except OSError:         # the whole folder is removed after the run anyway
                pass


def _plain_symbol(symbol: str) -> str:
    """Make a demangled C++ name readable."""
    symbol = symbol.replace("[abi:cxx11]", "")
    symbol = re.sub(r"std::(?:__cxx11::)?basic_string<char, std::char_traits<char>, "
                    r"std::allocator<char>\s*>", "std::string", symbol)
    symbol = re.sub(r"std::vector<([\w: ]+?), std::allocator<\1\s*>\s*>", r"std::vector<\1>",
                    symbol)
    return symbol


def _remove_tree(path: str) -> None:
    # Windows may hold a just-finished exe for a moment (virus scanner)
    for attempt in range(10):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.1 * (attempt + 1))
    shutil.rmtree(path, ignore_errors=True)
