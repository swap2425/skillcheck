"""Strict token-to-USD pricing calculator (v0.5).

Rules:
- Only models with verified published list prices in pricing.yaml return a USD figure.
- Unknown models return None (rendered as "n/a") — never fabricated fallbacks.
- thinking_tokens are billed at output_per_m so reasoning cost is not understated.
- Supports distinct 5-minute (1.25x) and 1-hour (2.0x) ephemeral cache-write rates.
"""

from __future__ import annotations

import functools
import logging
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

from skillcheck.models import ModelTier, infer_model_tier


_log = logging.getLogger(__name__)
_DEFAULT_PATH = Path(__file__).with_name("pricing.yaml")
_MAX_AGE_DAYS = 120
_RATE_FIELDS = ("input_per_m", "output_per_m", "cache_read_per_m", "cache_write_5m_per_m", "cache_write_1h_per_m")


@dataclass(frozen=True)
class ModelRate:
    model: str
    tier: ModelTier
    provider: str
    input_per_m: float
    output_per_m: float
    cache_read_per_m: float
    cache_write_5m_per_m: float
    cache_write_1h_per_m: float


class PricingTable:
    def __init__(
        self,
        rates: dict[str, ModelRate],
        exact_aliases: dict[str, str],
    ) -> None:
        self.rates = rates
        self.exact_aliases = exact_aliases

    @classmethod
    def load(cls, path: Path | None = None) -> "PricingTable":
        """Load the packaged table (or SKILLCHECK_PRICING / explicit path). Cached per path."""
        if path is None and os.environ.get("SKILLCHECK_PRICING"):
            path = Path(os.environ["SKILLCHECK_PRICING"])
        return _load(path or _DEFAULT_PATH)

    def lookup(self, model: str) -> ModelRate | None:
        """Exact canonical or exact-alias lookup only. Returns None for unknown models."""
        key = model.lower().strip()
        if key in self.rates:
            return self.rates[key]
        if key in self.exact_aliases:
            target = self.exact_aliases[key]
            return self.rates.get(target)
        return None

    def estimate_cost_usd(
        self,
        model: str,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
        thinking_tokens: int = 0,
        cache_read_tokens: int = 0,
        cache_write_5m_tokens: int = 0,
        cache_write_1h_tokens: int = 0,
        thinking_included_in_output: bool = False,
    ) -> float | None:
        """Return API-equivalent USD cost, or None if model has no verified price.

        Args:
            thinking_included_in_output: True for Claude Code (where result.usage.output_tokens
                already includes thinking_tokens); False for Cursor/Antigravity (where thinking
                tokens are reported separately and billed at output_per_m).
        """
        rate = self.lookup(model)
        if rate is None:
            return None
        billable_out = tokens_out if thinking_included_in_output else (tokens_out + thinking_tokens)
        cost = (
            (tokens_in / 1_000_000) * rate.input_per_m
            + (billable_out / 1_000_000) * rate.output_per_m
            + (cache_read_tokens / 1_000_000) * rate.cache_read_per_m
            + (cache_write_5m_tokens / 1_000_000) * rate.cache_write_5m_per_m
            + (cache_write_1h_tokens / 1_000_000) * rate.cache_write_1h_per_m
        )
        return round(cost, 8)

    def cost_label_for(self, harness: str, model: str, reported_cost_usd: float | None) -> str:
        if reported_cost_usd is not None:
            return "CLI reported (list price)"
        rate = self.lookup(model)
        if rate is None:
            return "n/a"
        return f"API-equivalent ({rate.provider.title()} list price)"


@functools.lru_cache(maxsize=None)
def _load(path: Path) -> PricingTable:
    if not path.exists():
        raise FileNotFoundError(f"pricing table not found: {path} (set SKILLCHECK_PRICING to override)")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    as_of = raw.get("as_of")
    if as_of is not None:
        age = (date.today() - date.fromisoformat(str(as_of))).days
        if age > _MAX_AGE_DAYS:
            _log.warning("pricing table %s is %d days old (as_of %s); verify prices", path, age, as_of)
    rates: dict[str, ModelRate] = {}
    for name, cfg in (raw.get("models") or {}).items():
        # `cache: none` is the explicit opt-out; otherwise cache prices must be stated, never guessed.
        no_cache = str(cfg.get("cache", "")).lower() == "none"
        for f in _RATE_FIELDS[:2] + (() if no_cache else _RATE_FIELDS[2:]):
            if cfg.get(f) is None:
                raise ValueError(f"pricing model {name!r}: missing required field {f!r}")
        rates[name.lower()] = ModelRate(
            model=name,
            tier=cfg.get("tier", infer_model_tier(name)),
            provider=str(cfg.get("provider", "unknown")),
            input_per_m=float(cfg["input_per_m"]),
            output_per_m=float(cfg["output_per_m"]),
            cache_read_per_m=float(cfg.get("cache_read_per_m", 0.0)),
            cache_write_5m_per_m=float(cfg.get("cache_write_5m_per_m", 0.0)),
            cache_write_1h_per_m=float(cfg.get("cache_write_1h_per_m", 0.0)),
        )
    aliases = {k.lower(): v.lower() for k, v in (raw.get("exact_aliases") or {}).items()}
    for k, v in aliases.items():
        if v not in rates:
            raise ValueError(f"pricing alias {k!r} points to unknown model {v!r}")
    return PricingTable(rates=rates, exact_aliases=aliases)
