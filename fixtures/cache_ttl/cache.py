"""Capacity-bounded LRU cache with per-entry TTL."""

from __future__ import annotations

from typing import Any


class TTLCache:
    """LRU cache with explicit caller-supplied timestamps and per-entry TTL."""

    def __init__(self, capacity: int) -> None:
        """Initialize an empty cache holding at most `capacity` live entries.

        Raises:
            ValueError: If `capacity <= 0`.
        """
        raise NotImplementedError

    def set(self, key: str, value: Any, ttl_s: float, now: float) -> None:
        """Insert or update `key` with `value`, expiring at `now + ttl_s`.

        - Entries with `now >= expires_at` are considered expired.
        - When at capacity for a new key, expired entries must be purged BEFORE evicting
          any live LRU entry.
        - Overwriting a live key updates its value, expiration, and LRU recency without
          increasing size or evicting other entries.

        Raises:
            ValueError: If `ttl_s <= 0`.
        """
        raise NotImplementedError

    def get(self, key: str, now: float) -> Any | None:
        """Return the value for `key` if present and live (`now < expires_at`), else None.

        A cache hit refreshes `key` as most-recently-used.
        """
        raise NotImplementedError

    def size(self, now: float) -> int:
        """Return the number of currently live (non-expired) entries at timestamp `now`."""
        raise NotImplementedError
