"""Hidden evaluation tests for the cron_matcher fixture."""

from __future__ import annotations

import importlib.util
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest


def _load_module_under_test(name: str):
    """Load `{name}.py` by file path: next to this test, else $SKILLCHECK_FIXTURE_DIR."""
    here = Path(__file__).resolve().parent
    path = here / f"{name}.py"
    if not path.is_file() and os.environ.get("SKILLCHECK_FIXTURE_DIR"):
        path = Path(os.environ["SKILLCHECK_FIXTURE_DIR"]).resolve() / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses need the module registered
    spec.loader.exec_module(mod)
    return mod


_mod = _load_module_under_test("cron")
matches, next_match = _mod.matches, _mod.next_match


def test_basic_wildcards_and_exact_values() -> None:
    dt = datetime(2025, 6, 15, 14, 30, 45)  # Sunday
    assert matches("* * * * *", dt) is True
    assert matches("30 14 15 6 *", dt) is True
    assert matches("31 14 15 6 *", dt) is False
    assert matches("30 15 15 6 *", dt) is False


def test_lists_and_ranges() -> None:
    # 2025-06-16 is Monday (dow=1), 2025-06-15 is Sunday (dow=0/7)
    mon_work = datetime(2025, 6, 16, 9, 15)
    mon_late = datetime(2025, 6, 16, 18, 0)
    sun_work = datetime(2025, 6, 15, 10, 0)
    expr = "0,15,30,45 9-17 * * 1-5"
    assert matches(expr, mon_work) is True
    assert matches(expr, datetime(2025, 6, 16, 17, 45)) is True
    assert matches(expr, datetime(2025, 6, 16, 9, 10)) is False
    assert matches(expr, mon_late) is False
    assert matches(expr, sun_work) is False


def test_steps_wildcard_and_bounded_range() -> None:
    assert matches("*/15 * * * *", datetime(2025, 1, 1, 0, 0)) is True
    assert matches("*/15 * * * *", datetime(2025, 1, 1, 0, 45)) is True
    assert matches("*/15 * * * *", datetime(2025, 1, 1, 0, 20)) is False

    # 1-10/3 expands to {1, 4, 7, 10}
    for m in (1, 4, 7, 10):
        assert matches("1-10/3 * * * *", datetime(2025, 1, 1, 0, m)) is True
    for m in (0, 2, 3, 5, 6, 8, 9, 11, 13):
        assert matches("1-10/3 * * * *", datetime(2025, 1, 1, 0, m)) is False


def test_sunday_zero_and_seven_and_range_ending_seven() -> None:
    fri = datetime(2025, 6, 13, 8, 0)
    sat = datetime(2025, 6, 14, 8, 0)
    sun = datetime(2025, 6, 15, 8, 0)
    mon = datetime(2025, 6, 16, 8, 0)

    assert matches("0 8 * * 0", sun) is True
    assert matches("0 8 * * 7", sun) is True
    assert matches("0 8 * * 0", mon) is False
    assert matches("0 8 * * 7", sat) is False

    # Range 5-7 covers Friday (5), Saturday (6), Sunday (7/0)
    assert matches("0 8 * * 5-7", fri) is True
    assert matches("0 8 * * 5-7", sat) is True
    assert matches("0 8 * * 5-7", sun) is True
    assert matches("0 8 * * 5-7", mon) is False


def test_vixie_or_semantics_when_both_dom_and_dow_restricted() -> None:
    # Both dom=15 and dow=1 (Monday) are restricted -> match if dom==15 OR dow==1
    expr = "0 9 15 * 1"
    # 2025-07-15 is Tuesday (dom matches, dow does not) -> True
    assert matches(expr, datetime(2025, 7, 15, 9, 0)) is True
    # 2025-07-14 is Monday (dow matches, dom does not) -> True
    assert matches(expr, datetime(2025, 7, 14, 9, 0)) is True
    # 2025-09-15 is Monday (both match) -> True
    assert matches(expr, datetime(2025, 9, 15, 9, 0)) is True
    # 2025-07-16 is Wednesday (neither matches) -> False
    assert matches(expr, datetime(2025, 7, 16, 9, 0)) is False


def test_and_semantics_when_one_of_dom_or_dow_is_wildcard() -> None:
    # dom restricted, dow wildcard -> only 15th matches
    assert matches("0 9 15 * *", datetime(2025, 7, 15, 9, 0)) is True
    assert matches("0 9 15 * *", datetime(2025, 7, 14, 9, 0)) is False
    # dow restricted, dom wildcard -> only Monday matches
    assert matches("0 9 * * 1", datetime(2025, 7, 14, 9, 0)) is True
    assert matches("0 9 * * 1", datetime(2025, 7, 15, 9, 0)) is False


def test_next_match_strictly_after_and_zeroes_seconds() -> None:
    # Exact match must advance to the NEXT matching minute
    exact = datetime(2025, 6, 15, 12, 0, 0)
    assert next_match("*/15 12 * * *", exact) == datetime(2025, 6, 15, 12, 15, 0)

    # Mid-minute timestamp must advance to next minute with seconds/microseconds zeroed
    mid = datetime(2025, 6, 15, 12, 0, 42, 500000)
    assert next_match("* * * * *", mid) == datetime(2025, 6, 15, 12, 1, 0)


def test_next_match_crosses_month_year_and_leap_day() -> None:
    # Crosses year boundary
    assert next_match("0 0 1 1 *", datetime(2025, 12, 31, 23, 59)) == datetime(2026, 1, 1, 0, 0)
    # Finds next leap day (2028-02-29)
    assert next_match("0 0 29 2 *", datetime(2025, 1, 1, 0, 0)) == datetime(2028, 2, 29, 0, 0)


def test_invalid_expressions_raise_value_error() -> None:
    bad_exprs = [
        "* * * *",           # too few fields
        "* * * * * *",       # too many fields
        "60 * * * *",        # minute out of range
        "* 24 * * *",        # hour out of range
        "* * 0 * *",         # dom out of range
        "* * 32 * *",        # dom out of range
        "* * * 13 *",        # month out of range
        "* * * * 8",         # dow out of range
        "10-5 * * * *",      # reversed range
        "*/0 * * * *",       # zero step
        "1,,2 * * * *",      # empty list item
        "foo * * * *",       # non-numeric
    ]
    dt = datetime(2025, 6, 15, 12, 0)
    for expr in bad_exprs:
        with pytest.raises(ValueError):
            matches(expr, dt)
        with pytest.raises(ValueError):
            next_match(expr, dt)

    # Feb 31 can never match any real date
    with pytest.raises(ValueError):
        next_match("0 0 31 2 *", dt)
