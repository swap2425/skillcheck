"""Reference oracle for rate_limiter."""

from __future__ import annotations


class RateLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        if limit <= 0 or window_s <= 0:
            raise ValueError("limit and window_s must be > 0")
        self._limit = limit
        self._window = window_s
        self._hits: dict[str, list[float]] = {}
        self._last: dict[str, float] = {}

    def _active(self, key: str, now: float) -> list[float]:
        if now < self._last.get(key, now):
            raise ValueError("timestamp went backwards")
        self._last[key] = now
        hits = [t for t in self._hits.get(key, []) if now - t < self._window]
        self._hits[key] = hits
        return hits

    def allow(self, key: str, now: float) -> bool:
        hits = self._active(key, now)
        if len(hits) >= self._limit:
            return False
        hits.append(now)
        return True

    def remaining(self, key: str, now: float) -> int:
        return self._limit - len(self._active(key, now))
