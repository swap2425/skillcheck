"""Reference oracle for cron_matcher."""

from __future__ import annotations

from datetime import datetime, timedelta

_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _num(tok: str) -> int:
    if not tok.isdigit():
        raise ValueError(f"bad number {tok!r}")
    return int(tok)


def _field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        base, _, step_s = part.partition("/")
        step = 1
        if "/" in part:
            step = _num(step_s)
            if step <= 0:
                raise ValueError("step must be > 0")
        if base == "*":
            a, b = lo, hi
        elif "-" in base:
            x, _, y = base.partition("-")
            a, b = _num(x), _num(y)
            if a > b:
                raise ValueError("reversed range")
        else:
            a = _num(base)
            b = hi if "/" in part else a
        if a < lo or b > hi:
            raise ValueError("out of range")
        out.update(range(a, b + 1, step))
    return out


def _parse(expr: str):
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError("expected 5 fields")
    sets = [_field(p, lo, hi) for p, (lo, hi) in zip(parts, _RANGES)]
    sets[4] = {d % 7 for d in sets[4]}
    return sets, parts[2] != "*" and parts[4] != "*"


def _day_ok(sets, both: bool, dt: datetime) -> bool:
    _, _, dom, month, dow = sets
    if dt.month not in month:
        return False
    d_ok, w_ok = dt.day in dom, (dt.weekday() + 1) % 7 in dow
    return (d_ok or w_ok) if both else (d_ok and w_ok)


def matches(expr: str, dt: datetime) -> bool:
    sets, both = _parse(expr)
    return dt.minute in sets[0] and dt.hour in sets[1] and _day_ok(sets, both, dt)


def next_match(expr: str, after: datetime) -> datetime:
    sets, both = _parse(expr)
    cur = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = cur.replace(hour=0, minute=0)
    for _ in range(366 * 10):
        if _day_ok(sets, both, day):
            for h in sorted(sets[1]):
                for m in sorted(sets[0]):
                    cand = day.replace(hour=h, minute=m)
                    if cand >= cur:
                        return cand
        day += timedelta(days=1)
    raise ValueError("expression never matches")
