"""Sliding-window rate limiter."""

from __future__ import annotations


class RateLimiter:
    """Per-key sliding-window rate limiter using caller-supplied timestamps."""

    def __init__(self, limit: int, window_s: float) -> None:
        """Initialize a rate limiter allowing at most `limit` calls per `window_s` seconds.

        Raises:
            ValueError: If `limit <= 0` or `window_s <= 0`.
        """
        raise NotImplementedError

    def allow(self, key: str, now: float) -> bool:
        """Record a request for `key` at timestamp `now` if within the sliding window limit.

        An accepted request at `t` expires once `now - t >= window_s`.
        Rejected calls must not consume quota.

        Raises:
            ValueError: If `now` is strictly earlier than a previous timestamp observed for `key`.
        """
        raise NotImplementedError

    def remaining(self, key: str, now: float) -> int:
        """Return remaining allowed requests for `key` at timestamp `now` without consuming quota.

        Raises:
            ValueError: If `now` is strictly earlier than a previous timestamp observed for `key`.
        """
        raise NotImplementedError
