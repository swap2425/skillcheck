"""Hidden evaluation tests for the retry_queue fixture."""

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


_mod = _load_module_under_test("queue_engine")
Job, RetryQueue = _mod.Job, _mod.RetryQueue


def test_basic_enqueue_lease_ack_lifecycle() -> None:
    q = RetryQueue()
    assert q.enqueue("j1", {"x": 1}, priority=1, now=0.0) is True
    job = q.lease(now=0.0)
    assert isinstance(job, Job)
    assert job.job_id == "j1"
    assert job.payload == {"x": 1}
    assert job.priority == 1
    assert job.attempts == 1
    # While leased, cannot be leased again
    assert q.lease(now=1.0) is None
    q.ack("j1")
    assert q.lease(now=2.0) is None
    assert q.dead_letters() == []


def test_priority_ordering_and_fifo_tie_break() -> None:
    q = RetryQueue()
    q.enqueue("low", "a", priority=1, now=0.0)
    q.enqueue("high-1", "b", priority=10, now=0.0)
    q.enqueue("high-2", "c", priority=10, now=0.0)
    q.enqueue("mid", "d", priority=5, now=0.0)

    leased = [q.lease(now=0.0) for _ in range(4)]
    assert [j.job_id for j in leased if j is not None] == ["high-1", "high-2", "mid", "low"]


def test_dedup_pending_and_in_flight_jobs() -> None:
    q = RetryQueue()
    assert q.enqueue("j1", "first", priority=1, now=0.0) is True
    # Duplicate while pending is rejected and does not overwrite payload
    assert q.enqueue("j1", "second", priority=99, now=0.0) is False
    job = q.lease(now=0.0)
    assert job is not None and job.payload == "first" and job.priority == 1
    # Duplicate while in-flight is also rejected
    assert q.enqueue("j1", "third", priority=99, now=1.0) is False


def test_re_enqueue_after_ack_allowed() -> None:
    q = RetryQueue()
    assert q.enqueue("j1", "v1", now=0.0) is True
    job1 = q.lease(now=0.0)
    assert job1 is not None and job1.attempts == 1
    q.ack("j1")

    assert q.enqueue("j1", "v2", now=5.0) is True
    job2 = q.lease(now=5.0)
    assert job2 is not None
    assert job2.payload == "v2"
    assert job2.attempts == 1


def test_exponential_backoff_and_delay_cap() -> None:
    # Delays after attempts 1, 2, 3, 4: min(5, 2*1)=2, min(5, 2*2)=4, min(5, 2*4)=5, min(5, 2*8)=5
    q = RetryQueue(max_attempts=5, base_delay=2.0, max_delay=5.0)
    q.enqueue("j1", "data", now=0.0)

    # Attempt 1 at t=0 -> nack -> ready at t=2.0
    j = q.lease(now=0.0)
    assert j is not None and j.attempts == 1
    q.nack("j1", now=0.0, reason="err1")
    assert q.lease(now=1.999) is None

    # Attempt 2 at t=2.0 -> nack -> ready at t=6.0
    j = q.lease(now=2.0)
    assert j is not None and j.attempts == 2 and j.last_error == "err1"
    q.nack("j1", now=2.0, reason="err2")
    assert q.lease(now=5.999) is None

    # Attempt 3 at t=6.0 -> nack -> capped at max_delay=5.0 -> ready at t=11.0
    j = q.lease(now=6.0)
    assert j is not None and j.attempts == 3
    q.nack("j1", now=6.0, reason="err3")
    assert q.lease(now=10.999) is None

    # Attempt 4 at t=11.0
    j = q.lease(now=11.0)
    assert j is not None and j.attempts == 4


def test_moves_to_dead_letters_after_max_attempts() -> None:
    q = RetryQueue(max_attempts=3, base_delay=1.0, max_delay=10.0)
    q.enqueue("j1", "payload", now=0.0)

    t = 0.0
    for expected_attempt, delay in ((1, 1.0), (2, 2.0), (3, 0.0)):
        job = q.lease(now=t)
        assert job is not None and job.attempts == expected_attempt
        q.nack("j1", now=t, reason=f"fail-{expected_attempt}")
        t += delay

    assert q.lease(now=1000.0) is None
    dlq = q.dead_letters()
    assert len(dlq) == 1
    assert dlq[0].job_id == "j1"
    assert dlq[0].attempts == 3
    assert dlq[0].last_error == "fail-3"


def test_future_scheduled_enqueue_respects_now() -> None:
    q = RetryQueue()
    q.enqueue("future", "p", priority=10, now=10.0)
    q.enqueue("ready", "p", priority=1, now=0.0)
    first = q.lease(now=5.0)
    assert first is not None and first.job_id == "ready"
    assert q.lease(now=9.99) is None
    second = q.lease(now=10.0)
    assert second is not None and second.job_id == "future"


def test_ack_and_nack_invalid_state_raise_value_error() -> None:
    q = RetryQueue()
    q.enqueue("pending", "p", now=0.0)
    with pytest.raises(ValueError):
        q.ack("unknown")
    with pytest.raises(ValueError):
        q.nack("unknown", now=0.0)
    with pytest.raises(ValueError):
        q.ack("pending")  # not leased yet
    with pytest.raises(ValueError):
        q.nack("pending", now=0.0)

    q.lease(now=0.0)
    q.ack("pending")
    with pytest.raises(ValueError):
        q.ack("pending")  # double ack


def test_invalid_init_params_and_empty_job_id() -> None:
    with pytest.raises(ValueError):
        RetryQueue(max_attempts=0)
    with pytest.raises(ValueError):
        RetryQueue(base_delay=-1.0)
    with pytest.raises(ValueError):
        RetryQueue(base_delay=5.0, max_delay=2.0)

    q = RetryQueue()
    with pytest.raises(ValueError):
        q.enqueue("", "payload")
