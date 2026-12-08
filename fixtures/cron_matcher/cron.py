"""5-field Vixie cron expression matcher."""

from __future__ import annotations

from datetime import datetime


def matches(expr: str, dt: datetime) -> bool:
    """Return True if `dt` matches the 5-field cron expression `expr`.

    Fields: `minute hour dom month dow` (0-59, 0-23, 1-31, 1-12, 0-7 where 0 and 7 are Sunday).
    Supports `*`, comma lists, ranges `a-b`, and steps `*/s` and `a-b/s`.
    Uses standard Vixie cron semantics: if both `dom` and `dow` are restricted (neither is `*`),
    either matching satisfies the date; otherwise both must match.
    Ignores `dt.second` and `dt.microsecond`.

    Raises:
        ValueError: If `expr` is malformed or has out-of-range values.
    """
    raise NotImplementedError


def next_match(expr: str, after: datetime) -> datetime:
    """Return the earliest datetime strictly after `after` matching `expr`.

    The returned datetime has `second=0, microsecond=0` and preserves `after.tzinfo`.

    Raises:
        ValueError: If `expr` is invalid or cannot match any valid calendar date.
    """
    raise NotImplementedError
