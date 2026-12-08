# Interval Merger Fixture

Implement `merge`, `subtract`, and `free_slots` in `intervals.py` using only the Python standard library.

## Public Interface
- `Interval = tuple[int, int]`
- `merge(intervals: list[Interval]) -> list[Interval]`
- `subtract(base: list[Interval], exclusions: list[Interval]) -> list[Interval]`
- `free_slots(busy: list[Interval], window: Interval, min_duration: int = 1) -> list[Interval]`
