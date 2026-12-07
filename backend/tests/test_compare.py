import math

import pytest

from core.compare import compare_value, is_float_type
from core.schema import Compare

EXACT, FLOAT = Compare(), Compare(mode="float", tolerance=0.1)


@pytest.mark.parametrize("actual, expected, cmp, ok", [
    (1.1, 1.0, FLOAT, True),                     # R2-06: inclusive absolute tolerance
    (1.2, 1.0, FLOAT, False),
    (1000.0, 1001.0, Compare(mode="float", tolerance=1e-6), False),  # C-1: not relative
    (True, 1, EXACT, False),                     # bool never equals a number
    ("1", 1, EXACT, False),
    (math.inf, "inf", EXACT, True),              # alias on expected
    (math.nan, "nan", FLOAT, True),
    ("inf", math.inf, EXACT, False),             # R2-05: text is not a double
    ("inf", "inf", EXACT, True),                 # text result spelled like a number
    ("nan", "nan", FLOAT, True),
    ([1, math.inf], [1, "inf"], EXACT, True),
    (["inf"], ["inf"], EXACT, True),
    ([1, 2], [1, 2, 3], EXACT, False),
    (2**63 - 1, 2**63 - 2, EXACT, False),        # big int64 stays exact
    (2**63 - 1, 2**63 - 2, Compare(mode="float", tolerance=0), False),
])
def test_compare_value(actual, expected, cmp, ok):
    assert compare_value(actual, expected, cmp) is ok


def test_aliases_only_for_float_return_type():
    assert compare_value("NaN", "nan", EXACT) is True
    assert compare_value("NaN", "nan", EXACT, aliases=False) is False   # string result is plain text
    assert compare_value(math.nan, "nan", EXACT, aliases=is_float_type("float64")) is True
    assert is_float_type("float32[]") and not is_float_type("string")
