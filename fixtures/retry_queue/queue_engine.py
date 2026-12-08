"""Priority retry queue with deduplication, exponential backoff, and dead-lettering."""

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
    """In-memory priority job queue with retry backoff and dead-letter queue."""

    def __init__(
        self,
        max_attempts: int = 3,
        base_delay: float = 1.0,
        max_delay: float = 10.0,
    ) -> None:
        """Initialize the retry queue.

        Raises:
            ValueError: If `max_attempts < 1`, `base_delay < 0`, or `max_delay < base_delay`.
        """
        raise NotImplementedError

    def enqueue(
        self,
        job_id: str,
        payload: Any,
        priority: int = 0,
        now: float = 0.0,
    ) -> bool:
        """Enqueue a job if `job_id` is not already pending or currently leased.

        Returns True if enqueued, False if deduplicated against an active/pending job.
        Re-enqueuing a previously acked or dead-lettered `job_id` is allowed.

        Raises:
            ValueError: If `job_id` is empty.
        """
        raise NotImplementedError

    def lease(self, now: float) -> Job | None:
        """Lease the highest-priority eligible pending job (`available_at <= now`).

        Ties are broken by earliest `available_at`, then earliest enqueue order (FIFO).
        Increments `attempts` by 1 and marks the job in-flight. Returns None if none eligible.
        """
        raise NotImplementedError

    def ack(self, job_id: str) -> None:
        """Acknowledge a currently leased job, removing it from active state.

        Raises:
            ValueError: If `job_id` is not currently leased.
        """
        raise NotImplementedError

    def nack(self, job_id: str, now: float, reason: str = "") -> None:
        """Reject a currently leased job with `reason`.

        If `attempts >= max_attempts`, moves the job to dead letters.
        Otherwise re-queues it with `available_at = now + min(max_delay, base_delay * 2**(attempts - 1))`.

        Raises:
            ValueError: If `job_id` is not currently leased.
        """
        raise NotImplementedError

    def dead_letters(self) -> list[Job]:
        """Return a list of dead-lettered jobs in order of arrival."""
        raise NotImplementedError
