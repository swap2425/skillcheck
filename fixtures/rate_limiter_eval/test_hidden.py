"""Hidden evaluation tests for the rate_limiter fixture."""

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


_mod = _load_module_under_test("limiter")
RateLimiter = _mod.RateLimiter


def test_basic_allow_up_to_limit() -> None:
    rl = RateLimiter(limit=3, window_s=10.0)
    assert rl.allow("u1", 1.0) is True
    assert rl.allow("u1", 2.0) is True
    assert rl.allow("u1", 3.0) is True
    assert rl.allow("u1", 4.0) is False


def test_remaining_tracks_quota_without_consuming() -> None:
    rl = RateLimiter(limit=3, window_s=5.0)
    assert rl.remaining("u1", 0.0) == 3
    assert rl.remaining("u1", 0.0) == 3
    assert rl.allow("u1", 1.0) is True
    assert rl.remaining("u1", 1.0) == 2
    assert rl.allow("u1", 2.0) is True
    assert rl.remaining("u1", 2.0) == 1
    assert rl.remaining("u1", 6.0) == 2  # t=1.0 expired at t=6.0
    assert rl.remaining("u1", 7.0) == 3  # t=2.0 expired at t=7.0


def test_multi_key_isolation() -> None:
    rl = RateLimiter(limit=2, window_s=10.0)
    assert rl.allow("alice", 100.0) is True
    assert rl.allow("alice", 101.0) is True
    assert rl.allow("alice", 102.0) is False
    # Independent key can use its own quota and independent timestamps
    assert rl.remaining("bob", 5.0) == 2
    assert rl.allow("bob", 5.0) is True
    assert rl.allow("bob", 6.0) is True
    assert rl.remaining("bob", 6.0) == 0


def test_exact_window_boundary_expiry() -> None:
    rl = RateLimiter(limit=1, window_s=5.0)
    assert rl.allow("k", 10.0) is True
    assert rl.allow("k", 14.999) is False
    assert rl.remaining("k", 14.999) == 0
    # At exact boundary now - t == window_s (15.0 - 10.0 == 5.0), entry is expired
    assert rl.remaining("k", 15.0) == 1
    assert rl.allow("k", 15.0) is True
    assert rl.remaining("k", 15.0) == 0


def test_sliding_window_not_fixed_bucket() -> None:
    rl = RateLimiter(limit=2, window_s=5.0)
    assert rl.allow("k", 0.0) is True
    assert rl.allow("k", 4.0) is True
    assert rl.allow("k", 4.5) is False
    # At t=5.0, t=0.0 expires, but t=4.0 is still inside (5.0 - 4.0 < 5.0)
    assert rl.remaining("k", 5.0) == 1
    assert rl.allow("k", 5.0) is True
    assert rl.allow("k", 5.1) is False
    # At t=9.0, t=4.0 expires, leaving only t=5.0
    assert rl.remaining("k", 9.0) == 1
    assert rl.allow("k", 9.0) is True


def test_rejected_calls_do_not_consume_quota() -> None:
    rl = RateLimiter(limit=2, window_s=5.0)
    assert rl.allow("k", 0.0) is True
    assert rl.allow("k", 1.0) is True
    for t in (1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 4.9):
        assert rl.allow("k", t) is False
    # Once t=0.0 and t=1.0 expire, full quota must be available again
    assert rl.remaining("k", 5.0) == 1
    assert rl.remaining("k", 6.0) == 2
    assert rl.allow("k", 6.0) is True
    assert rl.allow("k", 6.0) is True


def test_burst_at_exact_boundary_refills_all() -> None:
    rl = RateLimiter(limit=3, window_s=5.0)
    assert rl.allow("k", 1.0) is True
    assert rl.allow("k", 1.0) is True
    assert rl.allow("k", 1.0) is True
    assert rl.allow("k", 5.999) is False
    assert rl.remaining("k", 6.0) == 3
    assert rl.allow("k", 6.0) is True
    assert rl.allow("k", 6.0) is True
    assert rl.allow("k", 6.0) is True
    assert rl.allow("k", 6.0) is False


def test_non_monotonic_timestamp_rejected() -> None:
    rl = RateLimiter(limit=3, window_s=10.0)
    assert rl.allow("k", 10.0) is True
    assert rl.allow("k", 10.0) is True  # equal timestamp is monotonic
    with pytest.raises(ValueError):
        rl.allow("k", 9.9)
    with pytest.raises(ValueError):
        rl.remaining("k", 9.5)
    # Different key is unaffected
    assert rl.allow("other", 1.0) is True


def test_invalid_init_params_raise_value_error() -> None:
    for bad_limit in (0, -1, -100):
        with pytest.raises(ValueError):
            RateLimiter(limit=bad_limit, window_s=5.0)
    for bad_window in (0.0, -0.1, -10.0):
        with pytest.raises(ValueError):
            RateLimiter(limit=3, window_s=bad_window)
