"""Language runners. Use `get_runner(language)`."""
from __future__ import annotations

from runner.base import Runner


def get_runner(language: str) -> Runner:
    if language == "python":
        from runner.python_runner import PythonRunner
        return PythonRunner()
    if language in ("c", "cpp"):
        from runner.cpp_runner import CppRunner
        return CppRunner(language)
    raise ValueError(f"Unsupported language: {language}")
