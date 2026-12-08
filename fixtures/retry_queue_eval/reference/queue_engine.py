"""Reference oracle for retry_queue."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Job:
    job_id: str
    payload: Any
    priority: int
    attempts: int
    last_error: str = ""


class RetryQueue:
    def __init__(self, max_attempts: int = 3, base_delay: float = 1.0, max_delay: float = 10.0) -> None:
        if max_attempts < 1 or base_delay < 0 or max_delay < base_delay:
            raise ValueError("invalid queue parameters")
        self._max, self._base, self._cap = max_attempts, base_delay, max_delay
        self._pending: dict[str, tuple[Job, float, int]] = {}  # id -> (job, available_at, seq)
        self._leased: dict[str, tuple[Job, int]] = {}
        self._dead: list[Job] = []
        self._seq = 0

    def enqueue(self, job_id: str, payload: Any, priority: int = 0, now: float = 0.0) -> bool:
        if not job_id:
            raise ValueError("empty job_id")
        if job_id in self._pending or job_id in self._leased:
            return False
        self._seq += 1
        self._pending[job_id] = (Job(job_id, payload, priority, 0), now, self._seq)
        return True

    def lease(self, now: float) -> Job | None:
        ready = [(-j.priority, at, seq, jid) for jid, (j, at, seq) in self._pending.items() if at <= now]
        if not ready:
            return None
        job, _, seq = self._pending.pop(min(ready)[3])
        job.attempts += 1
        self._leased[job.job_id] = (job, seq)
        return job

    def ack(self, job_id: str) -> None:
        if self._leased.pop(job_id, None) is None:
            raise ValueError("job not leased")

    def nack(self, job_id: str, now: float, reason: str = "") -> None:
        entry = self._leased.pop(job_id, None)
        if entry is None:
            raise ValueError("job not leased")
        job, seq = entry
        job.last_error = reason
        if job.attempts >= self._max:
            self._dead.append(job)
            return
        delay = min(self._cap, self._base * 2 ** (job.attempts - 1))
        self._pending[job_id] = (job, now + delay, seq)

    def dead_letters(self) -> list[Job]:
        return list(self._dead)
