"""Half-open integer interval operations: merge, subtract, and free slot discovery."""

from __future__ import annotations

Interval = tuple[int, int]


def merge(intervals: list[Interval]) -> list[Interval]:
    """Merge overlapping and touching half-open integer intervals `[start, end)`.

    Returns a sorted list of disjoint, non-touching intervals without mutating `intervals`.

    Raises:
        ValueError: If any interval has `start >= end`.
    """
    raise NotImplementedError


def subtract(base: list[Interval], exclusions: list[Interval]) -> list[Interval]:
    """Return canonical intervals representing points in `base` that are not in `exclusions`.

    Both `base` and `exclusions` are treated as unions of half-open `[start, end)` intervals.
    Inputs must not be mutated.

    Raises:
        ValueError: If any interval in `base` or `exclusions` has `start >= end`.
    """
    raise NotImplementedError


def free_slots(
    busy: list[Interval],
    window: Interval,
    min_duration: int = 1,
) -> list[Interval]:
    """Return canonical free slots within `window` not covered by `busy` with length >= `min_duration`.

    Raises:
        ValueError: If `window` or any interval in `busy` has `start >= end`, or `min_duration <= 0`.
    """
    raise NotImplementedError
