"""Reference oracle for interval_merger."""

from __future__ import annotations

Interval = tuple[int, int]


def _check(intervals: list[Interval]) -> None:
    if any(s >= e for s, e in intervals):
        raise ValueError("interval start must be < end")


def merge(intervals: list[Interval]) -> list[Interval]:
    _check(intervals)
    out: list[list[int]] = []
    for s, e in sorted(intervals):
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def subtract(base: list[Interval], exclusions: list[Interval]) -> list[Interval]:
    _check(base)
    _check(exclusions)
    excl = merge(exclusions)
    out: list[Interval] = []
    for s, e in merge(base):
        for xs, xe in excl:
            if xe <= s or xs >= e:
                continue
            if xs > s:
                out.append((s, xs))
            s = max(s, xe)
            if s >= e:
                break
        if s < e:
            out.append((s, e))
    return out


def free_slots(busy: list[Interval], window: Interval, min_duration: int = 1) -> list[Interval]:
    if min_duration <= 0:
        raise ValueError("min_duration must be > 0")
    _check([window])
    return [(s, e) for s, e in subtract([window], busy) if e - s >= min_duration]
