# Rate Limiter Fixture

Implement `RateLimiter` in `limiter.py` using only the Python standard library.

## Public Interface
- `RateLimiter(limit: int, window_s: float)`
- `allow(key: str, now: float) -> bool`
- `remaining(key: str, now: float) -> int`
