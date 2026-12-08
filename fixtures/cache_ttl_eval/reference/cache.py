"""Reference oracle for cache_ttl."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any


class TTLCache:
    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity must be > 0")
        self._cap = capacity
        self._d: OrderedDict[str, tuple[Any, float]] = OrderedDict()  # LRU first

    def _purge(self, now: float) -> None:
        for k in [k for k, (_, exp) in self._d.items() if now >= exp]:
            del self._d[k]

    def set(self, key: str, value: Any, ttl_s: float, now: float) -> None:
        if ttl_s <= 0:
            raise ValueError("ttl_s must be > 0")
        self._d.pop(key, None)
        if len(self._d) >= self._cap:
            self._purge(now)
        while len(self._d) >= self._cap:
            self._d.popitem(last=False)
        self._d[key] = (value, now + ttl_s)

    def get(self, key: str, now: float) -> Any | None:
        item = self._d.get(key)
        if item is None:
            return None
        if now >= item[1]:
            del self._d[key]
            return None
        self._d.move_to_end(key)
        return item[0]

    def size(self, now: float) -> int:
        return sum(1 for _, exp in self._d.values() if now < exp)
