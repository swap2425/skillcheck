# TTL Cache Fixture

Implement `TTLCache` in `cache.py` using only the Python standard library.

## Public Interface
- `TTLCache(capacity: int)`
- `set(key: str, value: Any, ttl_s: float, now: float) -> None`
- `get(key: str, now: float) -> Any | None`
- `size(now: float) -> int`
