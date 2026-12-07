"""Refuse code that could take over the test program before the driver is ready (QA R2-02).

The driver learns the per-run secret that marks its result lines when it starts. Code that runs
earlier, or that replaces a function the start-up or the result writer calls, could read that
secret and write a result of its own. Both are visible in the compiled object, however the
source spells them (macros, asm, attributes), so the object is checked, not the text.

This stops the easy routes only. It is not a sandbox: see docs/CONTRACTS.md.
"""
from __future__ import annotations

import re
from typing import Optional

# C functions called by the start-up code before the driver is ready, or by the result writer
_LIBRARY_NAMES = frozenset("""
getenv _putenv putenv malloc memcpy strlen atoi exit _Exit setlocale
snprintf vsnprintf fprintf vfprintf fputs fputc fwrite fflush _dup _fdopen
_amsg_exit _cexit _commode _dowildcard _fmode _fpreset _initterm _matherr _newmode _onexit
_pei386_runtime_relocator _set_invalid_parameter_handler _setargv _tls_index _tls_used
mingw_app_type mingw_initcharmax mingw_initltsdrot_force mingw_initltsdyn_force
mingw_initltssuo_force
""".split())
# symbols the compiler itself defines in the code of an ordinary file
_COMPILER_PREFIXES = ("__emutls_",)


def forbidden_c_name(name: str) -> Optional[str]:
    """Why a function or global variable must not have this C name, or None."""
    if name in _LIBRARY_NAMES:
        return "trùng tên với thư viện C mà test driver dùng"
    if re.match(r"__|_[A-Z]", name) and not name.startswith(_COMPILER_PREFIXES):
        return "tên bắt đầu bằng __ hoặc _ và chữ hoa được dành riêng cho trình biên dịch"
    return None


def early_sections(objdump_output: str) -> list[str]:
    """Sections (from `objdump -h`) whose code runs before an ordinary constructor: constructors
    with a priority (.ctors.NNNNN), .init_array and the C runtime's .CRT tables."""
    names = re.findall(r"^\s*\d+\s+(\S+)", objdump_output, re.MULTILINE)
    return sorted({name for name in names
                   if (name.startswith(".ctor") and name != ".ctors")
                   or name.startswith((".init_array", ".preinit_array", ".CRT"))})


def taken_names(nm_output: str) -> list[tuple[str, str]]:
    """[(name, why)] for the forbidden external symbols in `nm -g --defined-only` output."""
    found = {}
    for kind, symbol in re.findall(r"^[0-9a-fA-F]*\s+(\S)\s+(\S+)\s*$", nm_output,
                                   re.MULTILINE):
        # a weak definition of NAME is listed as ".weak.NAME.<anchor>" (type A: only declared)
        if symbol.startswith(".weak.") and kind != "A":
            symbol = symbol[len(".weak."):].rsplit(".", 1)[0]
        if symbol.startswith("__Z") or symbol.startswith("."):
            continue                      # a C++ name replaces no C function
        if symbol.startswith("__imp_"):
            found[symbol] = "thay thế hàm của Windows mà chương trình test dùng"
            continue
        name = symbol[1:] if symbol.startswith("_") else symbol    # 32-bit MinGW prefix
        reason = forbidden_c_name(name)
        if reason:
            found[name] = reason
    return sorted(found.items())


def violations(objdump_output: str, nm_output: str) -> list[str]:
    """What the code uses that is not allowed, in Vietnamese; empty when it is fine."""
    problems = []
    sections = early_sections(objdump_output)
    if sections:
        problems.append("mã chạy trước test driver: constructor có độ ưu tiên, init_priority "
                        f"hoặc mục .CRT ({', '.join(sections)})")
    problems.extend(f"hàm hoặc biến toàn cục tên '{name}': {why}"
                    for name, why in taken_names(nm_output))
    return problems
