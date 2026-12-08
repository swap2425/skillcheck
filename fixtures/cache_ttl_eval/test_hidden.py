"""Hidden evaluation tests for the cache_ttl fixture."""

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


_mod = _load_module_under_test("cache")
TTLCache = _mod.TTLCache


def test_basic_set_get_and_falsy_values() -> None:
    c = TTLCache(capacity=4)
    assert c.get("missing", now=0.0) is None
    c.set("zero", 0, ttl_s=10.0, now=0.0)
    c.set("empty", "", ttl_s=10.0, now=0.0)
    c.set("flag", False, ttl_s=10.0, now=0.0)
    assert c.get("zero", now=1.0) == 0
    assert c.get("empty", now=1.0) == ""
    assert c.get("flag", now=1.0) is False
    assert c.size(now=1.0) == 3


def test_exact_expiry_boundary() -> None:
    c = TTLCache(capacity=2)
    c.set("k", "val", ttl_s=5.0, now=10.0)
    assert c.get("k", now=14.999) == "val"
    assert c.size(now=14.999) == 1
    # Exact boundary: now == expires_at (15.0) -> expired
    assert c.get("k", now=15.0) is None
    assert c.size(now=15.0) == 0


def test_lru_eviction_of_least_recently_used_live_key() -> None:
    c = TTLCache(capacity=2)
    c.set("a", 1, ttl_s=100.0, now=0.0)
    c.set("b", 2, ttl_s=100.0, now=1.0)
    c.set("c", 3, ttl_s=100.0, now=2.0)
    assert c.get("a", now=3.0) is None
    assert c.get("b", now=3.0) == 2
    assert c.get("c", now=3.0) == 3
    assert c.size(now=3.0) == 2


def test_get_refreshes_lru_recency() -> None:
    c = TTLCache(capacity=2)
    c.set("a", 1, ttl_s=100.0, now=0.0)
    c.set("b", 2, ttl_s=100.0, now=1.0)
    # Touch 'a' so 'b' becomes LRU
    assert c.get("a", now=2.0) == 1
    c.set("c", 3, ttl_s=100.0, now=3.0)
    assert c.get("b", now=4.0) is None
    assert c.get("a", now=4.0) == 1
    assert c.get("c", now=4.0) == 3


def test_expired_entries_evicted_before_live_lru_when_full() -> None:
    c = TTLCache(capacity=2)
    # 'a' is older in LRU order, but still live at t=6.0
    c.set("a", "alive", ttl_s=100.0, now=0.0)
    # 'b' is newer in LRU order, but expires at t=6.0
    c.set("b", "short", ttl_s=5.0, now=1.0)
    # Inserting 'c' at t=6.0 must purge expired 'b' instead of evicting live 'a'
    c.set("c", "new", ttl_s=100.0, now=6.0)
    assert c.get("a", now=6.0) == "alive"
    assert c.get("b", now=6.0) is None
    assert c.get("c", now=6.0) == "new"
    assert c.size(now=6.0) == 2


def test_overwrite_updates_value_ttl_and_recency_without_eviction() -> None:
    c = TTLCache(capacity=2)
    c.set("a", "old", ttl_s=5.0, now=0.0)
    c.set("b", "keep", ttl_s=100.0, now=1.0)
    # Overwrite 'a' at t=2.0 -> updates value, extends TTL to 102.0, makes 'a' MRU ('b' becomes LRU)
    c.set("a", "updated", ttl_s=100.0, now=2.0)
    assert c.size(now=2.0) == 2
    assert c.get("b", now=2.0) == "keep"
    # Re-overwrite 'a' so 'a' is MRU again, then insert 'c' -> 'b' must be evicted, 'a' survives past t=5.0
    c.set("a", "updated2", ttl_s=100.0, now=3.0)
    c.set("c", "third", ttl_s=100.0, now=4.0)
    assert c.get("b", now=10.0) is None
    assert c.get("a", now=10.0) == "updated2"
    assert c.get("c", now=10.0) == "third"


def test_size_excludes_expired_entries() -> None:
    c = TTLCache(capacity=3)
    c.set("k1", 1, ttl_s=5.0, now=0.0)
    c.set("k2", 2, ttl_s=10.0, now=0.0)
    c.set("k3", 3, ttl_s=15.0, now=0.0)
    assert c.size(now=4.9) == 3
    assert c.size(now=5.0) == 2
    assert c.size(now=10.0) == 1
    assert c.size(now=15.0) == 0


def test_expired_get_removes_entry_and_does_not_refresh() -> None:
    c = TTLCache(capacity=2)
    c.set("a", 1, ttl_s=5.0, now=0.0)
    assert c.get("a", now=5.0) is None
    assert c.size(now=5.0) == 0
    # Re-inserting works cleanly
    c.set("a", 2, ttl_s=5.0, now=5.0)
    assert c.get("a", now=9.0) == 2


def test_invalid_capacity_and_ttl_raise_value_error() -> None:
    for bad_cap in (0, -1, -5):
        with pytest.raises(ValueError):
            TTLCache(capacity=bad_cap)
    c = TTLCache(capacity=2)
    for bad_ttl in (0.0, -0.5, -10.0):
        with pytest.raises(ValueError):
            c.set("k", "v", ttl_s=bad_ttl, now=0.0)
