"""Hidden evaluation tests for the interval_merger fixture."""

from __future__ import annotations

import importlib.util
import os
import sys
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


_mod = _load_module_under_test("intervals")
free_slots, merge, subtract = _mod.free_slots, _mod.merge, _mod.subtract


def test_merge_overlapping_and_unsorted() -> None:
    assert merge([(5, 10), (1, 4), (3, 6)]) == [(1, 10)]
    assert merge([(10, 12), (1, 2), (4, 7), (6, 8)]) == [(1, 2), (4, 8), (10, 12)]


def test_merge_touching_empty_and_negative() -> None:
    assert merge([]) == []
    assert merge([(1, 3), (3, 5)]) == [(1, 5)]
    assert merge([(-5, 0), (-10, -5), (0, 2)]) == [(-10, 2)]


def test_merge_contained_intervals_and_no_input_mutation() -> None:
    src = [(1, 10), (2, 4), (5, 8), (1, 10)]
    snapshot = list(src)
    assert merge(src) == [(1, 10)]
    assert src == snapshot


def test_subtract_splits_interval_and_multiple_holes() -> None:
    base = [(0, 20)]
    excl = [(10, 12), (3, 5), (4, 6)]
    assert subtract(base, excl) == [(0, 3), (6, 10), (12, 20)]


def test_subtract_wider_and_touching_exclusions() -> None:
    # Wider exclusion removes entire base
    assert subtract([(2, 5), (7, 9)], [(0, 20)]) == []
    # Touching exclusion does not eat into half-open interval
    assert subtract([(0, 5)], [(5, 10), (-3, 0)]) == [(0, 5)]
    # Empty base or empty exclusions
    assert subtract([], [(0, 5)]) == []
    assert subtract([(3, 6), (0, 2)], []) == [(0, 2), (3, 6)]


def test_subtract_canonicalizes_touching_base_intervals() -> None:
    # Touching base intervals form [0, 10) before subtraction
    assert subtract([(5, 10), (0, 5)], []) == [(0, 10)]
    assert subtract([(0, 5), (5, 10)], [(4, 6)]) == [(0, 4), (6, 10)]


def test_free_slots_basic_and_busy_outside_window() -> None:
    busy = [(-5, 2), (4, 6), (8, 12), (20, 25)]
    assert free_slots(busy, window=(0, 10), min_duration=1) == [(2, 4), (6, 8)]
    # Busy fully covers window
    assert free_slots([(-10, 100)], window=(0, 10), min_duration=1) == []
    # No busy intervals
    assert free_slots([], window=(0, 10), min_duration=1) == [(0, 10)]


def test_free_slots_min_duration_exact_boundary() -> None:
    # Free gaps in (0, 15): (0, 2) len=2, (3, 6) len=3, (8, 12) len=4, (14, 15) len=1
    busy = [(2, 3), (6, 8), (12, 14)]
    assert free_slots(busy, window=(0, 15), min_duration=3) == [(3, 6), (8, 12)]
    assert free_slots(busy, window=(0, 15), min_duration=4) == [(8, 12)]
    assert free_slots(busy, window=(0, 15), min_duration=5) == []


def test_invalid_intervals_and_min_duration_raise_value_error() -> None:
    for bad in ((5, 5), (6, 2)):
        with pytest.raises(ValueError):
            merge([bad])
        with pytest.raises(ValueError):
            subtract([bad], [])
        with pytest.raises(ValueError):
            subtract([(0, 10)], [bad])
        with pytest.raises(ValueError):
            free_slots([bad], window=(0, 10))
        with pytest.raises(ValueError):
            free_slots([], window=bad)

    for bad_dur in (0, -1, -5):
        with pytest.raises(ValueError):
            free_slots([], window=(0, 10), min_duration=bad_dur)
