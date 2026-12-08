"""Shared comparison between the value a function returned and the expected value.

Rules:
- bool never equals a number, a string never equals a number (no False PASS from type mixing).
- Non-finite doubles: runners write them in `actual` as the canonical strings "NaN", "Infinity",
  "-Infinity" (`canonical_non_finite`). In the *expected* value the aliases "nan"/"inf"/"-inf"
  are also accepted, but only where `actual` is a non-finite double. So a function that returns
  the string "inf" never matches an expected Infinity (QA R2-05), yet does match an expected "inf".
- Float mode: absolute tolerance, |actual - expected| <= tolerance, with a tiny allowance for
  binary rounding so that 1.1 vs 1.0 with tolerance 0.1 passes (QA R2-06).
"""
from __future__ import annotations

import math
import struct
from decimal import Decimal, InvalidOperation
from typing import Any

from core.schema import Compare, FunctionSpec, canonical_type

_NON_FINITE = {
    "nan": "NaN", "NaN": "NaN",
    "inf": "Infinity", "+inf": "Infinity", "Infinity": "Infinity", "+Infinity": "Infinity",
    "-inf": "-Infinity", "-Infinity": "-Infinity",
}
_CANONICAL = {"NaN", "Infinity", "-Infinity"}


def canonical_non_finite(v: float) -> str:
    """Spelling every runner must use for a non-finite double in `actual`."""
    if math.isnan(v):
        return "NaN"
    return "Infinity" if v > 0 else "-Infinity"


def to_float32(value: Any) -> Any:
    """The nearest float32 of a number (infinity beyond its range), as C holds it; lists element
    by element. Anything else (bool, text such as "NaN") is returned unchanged."""
    if isinstance(value, list):
        return [to_float32(v) for v in value]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    try:
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def clean_text(text: str) -> str:
    """Make text safe to encode as UTF-8 (lone surrogates would break the API response)."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def json_safe(value: Any) -> Any:
    """The returned value as strict JSON: non-finite doubles become canonical strings."""
    if isinstance(value, float) and not math.isfinite(value):
        return canonical_non_finite(value)
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, dict):
        return {clean_text(k): json_safe(v) for k, v in value.items()}
    return value


def is_float_type(t: str) -> bool:
    """float32/float64 (or an array of them): the only types whose results may be non-finite."""
    return canonical_type(t).removesuffix("[]") in ("float32", "float64")


def compare_result(actual: Any, expected: Any, cmp: Compare, function: FunctionSpec) -> bool:
    """The whole result of a call: the return value, or the object of a function with out
    parameters, compared key by key with the type of each key."""
    outputs = function.outputs()
    if not outputs:
        return compare_value(actual, expected, cmp, is_float_type(function.returns.type))
    return (isinstance(actual, dict) and isinstance(expected, dict)
            and set(actual) == set(expected) == set(outputs)
            and all(compare_value(actual[k], expected[k], cmp, is_float_type(t))
                    for k, t in outputs.items()))


def compare_value(actual: Any, expected: Any, cmp: Compare, aliases: bool = True) -> bool:
    """`aliases=False` (declared return type is not a float): "nan"/"inf" in expected are plain text."""
    try:
        a = _normalize(actual)
        e = _normalize_expected(expected, a) if aliases else _normalize(expected)
        if cmp.mode == "float":
            return _close(a, e, cmp.tolerance)
        return _exact(a, e)
    except (OverflowError, ValueError, TypeError):
        return False


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _exact(a: Any, b: Any) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_exact(x, y) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_num(a) and _is_num(b):
        return a == b
    if type(a) is not type(b):
        return False
    return a == b


def _close(a: Any, b: Any, tol: float) -> bool:
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b  # non-finite or plain strings
    if not (_is_num(a) and _is_num(b)):
        return _exact(a, b)
    if isinstance(a, int) and isinstance(b, int):
        return abs(a - b) <= tol          # exact for big int64/uint64
    # Decimal of the shortest repr: 1.1 - 1.0 == 0.1 exactly, so the boundary is inclusive as the
    # UI promises; binary float subtraction would give 0.10000000000000009.
    try:
        diff = abs(Decimal(repr(float(a))) - Decimal(repr(float(b))))
        return diff <= Decimal(repr(float(tol)))
    except InvalidOperation:
        return abs(float(a) - float(b)) <= tol


def _normalize(v: Any) -> Any:
    if isinstance(v, (list, tuple)):
        return [_normalize(x) for x in v]
    if isinstance(v, float) and not math.isfinite(v):
        return canonical_non_finite(v)
    return v


def _normalize_expected(v: Any, actual: Any) -> Any:
    # Aliases apply only where the function really returned a non-finite double, so a text
    # result "inf" still matches an expected "inf".
    if isinstance(v, (list, tuple)):
        return [_normalize_expected(x, actual[i] if isinstance(actual, list) and i < len(actual) else None)
                for i, x in enumerate(v)]
    if isinstance(v, str) and v in _NON_FINITE and actual in _CANONICAL:
        return _NON_FINITE[v]
    return _normalize(v)
