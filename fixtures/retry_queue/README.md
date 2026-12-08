# Retry Queue Fixture

Implement `RetryQueue` in `queue_engine.py` using only the Python standard library.

## Public Interface
- `Job(job_id, payload, priority, attempts, last_error="")`
- `RetryQueue(max_attempts=3, base_delay=1.0, max_delay=10.0)`
- `enqueue(job_id, payload, priority=0, now=0.0) -> bool`
- `lease(now: float) -> Job | None`
- `ack(job_id: str) -> None`
- `nack(job_id: str, now: float, reason: str = "") -> None`
- `dead_letters() -> list[Job]`
