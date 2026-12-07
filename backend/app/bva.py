"""Boundary-value suggestions for one numeric parameter."""
from __future__ import annotations

import math
import sys
from typing import Optional

from app.validation import number_type
from core.schema import FLOAT32_MAX, Param, int_range

# The default absolute tolerance of float comparison: the smallest step worth testing.
_FLOAT_STEP = 1e-6


def _float_neighbours(edge: float, single: bool) -> tuple[float, float]:
    """Values just below and just above a floating-point boundary.

    The step is 1e-6, widened for large boundaries to four units in the last place of the
    type, because a smaller one would round back to the boundary itself.
    """
    magnitude = abs(float(edge))
    if single:  # float32 has 24 bits of precision
        spacing = 2.0 ** (math.frexp(magnitude)[1] - 24) if magnitude else 0.0
        digits = 9
    else:
        spacing = math.ulp(magnitude)
        digits = 15
    step = max(_FLOAT_STEP, 4 * spacing)

    def tidy(value: float) -> float:  # 2.499999, not 2.4999990000000003
        short = float(f"{value:.{digits}g}")
        return short if short != edge else value

    return tidy(edge - step), tidy(edge + step)


def boundary_values(param: Param) -> Optional[list[int | float]]:
    """Values around each boundary of a numeric parameter, never outside what its type holds.

    A side with a contract bound gives the value just below, the bound, and just above: a
    step of 1 for integers, a small step for floats. An integer side without a bound uses
    the type limit, which leaves two values (uint8: 0, 1 and 254, 255). Returns None when
    there is nothing to suggest: a float parameter with neither min nor max.
    """
    limits = int_range(param.type)  # exact Python ints; None for float types
    single = number_type(param.type) == "float32"
    if limits:
        low, high = limits
    else:
        high = FLOAT32_MAX if single else sys.float_info.max
        low = -high

    def clamp(value):
        return min(max(value, low), high)

    values: list[int | float] = []
    for bound, type_limit, round_inward in ((param.min, low, math.ceil),
                                            (param.max, high, math.floor)):
        if bound is not None:
            # Whole-number types: the boundary is the nearest integer inside the range.
            edge = clamp(round_inward(bound) if limits else bound)
        elif limits:
            edge = type_limit
        else:
            continue
        below, above = (edge - 1, edge + 1) if limits else _float_neighbours(edge, single)
        values += [clamp(below), edge, clamp(above)]
    # Clamping repeats the type limits; keep each value once, in order.
    return list(dict.fromkeys(values)) or None
