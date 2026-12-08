"""ThreadPoolExecutor matrix runner with content-addressed caching, backoff, and circuit breakers (v0.5)."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from skillcheck.adapters import get_adapter
from skillcheck.cache import RunStore, compute_cache_key
from skillcheck.checks import analyze_trace
from skillcheck.linter import hash_path
from skillcheck.models import RunConfig, RunResult
from skillcheck.redactor import build_redacted_thread

_log = logging.getLogger(__name__)
_RATE_LIMIT_SIGNATURES = ("429", "rate limit", "quota", "too many requests", "overloaded")


class MatrixRunner:
    def __init__(
        self,
        store: RunStore,
        *,
        concurrency_per_harness: int = 2,
        max_estimated_usd: float = 35.0,
        max_wall_minutes: float = 180.0,
        retry_failed: bool = False,
        on_progress: Callable[[RunResult, bool, int, int], None] | None = None,
        checkers_dir: Path | None = None,
    ) -> None:
        self.store = store
        self.concurrency_per_harness = max(1, concurrency_per_harness)
        self.max_estimated_usd = max_estimated_usd
        self.max_wall_s = max_wall_minutes * 60.0
        self.retry_failed = retry_failed
        self.on_progress = on_progress
        self.checkers_dir = checkers_dir

        self._lock = threading.Lock()
        self._harness_sems: dict[str, threading.Semaphore] = {}
        self._harness_consec_quota: dict[str, int] = {}
        self._harness_paused: set[str] = set()
        self._spent_usd = 0.0
        self._unpriced_warned: set[str] = set()
        self.unpriced_runs = 0
        self.cached_failures = 0
        self._start_t = time.monotonic()

    def _sem_for(self, harness: str) -> threading.Semaphore:
        with self._lock:
            if harness not in self._harness_sems:
                self._harness_sems[harness] = threading.Semaphore(self.concurrency_per_harness)
            return self._harness_sems[harness]

    def _is_budget_exceeded(self) -> str | None:
        with self._lock:
            if (time.monotonic() - self._start_t) > self.max_wall_s:
                return f"Wall-clock cap ({self.max_wall_s / 60:.0f}m) reached"
            if self._spent_usd >= self.max_estimated_usd:
                return f"Estimated spend cap (${self.max_estimated_usd:.2f}) reached"
            return None

    def _stop_reason(self, h: str) -> str | None:
        """Budget or pause reason that forbids another paid attempt on harness h."""
        reason = self._is_budget_exceeded()
        if reason:
            return reason
        with self._lock:
            if h in self._harness_paused:
                return f"Harness '{h}' paused due to persistent quota errors"
        return None

    def _record_cost(self, h: str, res: RunResult) -> None:
        cost = res.headline_cost_usd
        with self._lock:
            if cost is not None:
                self._spent_usd += cost
            elif res.exit_code == 0 and self.max_estimated_usd != float("inf"):
                self.unpriced_runs += 1
                if h not in self._unpriced_warned:
                    self._unpriced_warned.add(h)
                    _log.warning("unpriced run; spend cap not enforced for %s", res.requested_model)

    def run_all(self, configs: list[RunConfig]) -> list[RunResult]:
        if not configs:
            return []
        self._start_t = time.monotonic()
        with self._lock:
            self._spent_usd = 0.0
            self._harness_paused.clear()
            self._harness_consec_quota.clear()
            self._unpriced_warned.clear()
            self.unpriced_runs = 0
            self.cached_failures = 0
        total = len(configs)
        completed = 0
        results: list[RunResult] = []
        fixture_hashes: dict[str, str] = {}
        versions: dict[str, str] = {}

        # Pre-compute harness versions and fixture hashes cleanly
        for cfg in configs:
            h = cfg.target.harness
            if h not in versions:
                try:
                    versions[h] = get_adapter(h).get_version()
                except Exception:
                    versions[h] = "unknown"
            if cfg.fixture_dir and cfg.fixture_dir not in fixture_hashes:
                p = Path(cfg.fixture_dir)
                fixture_hashes[cfg.fixture_dir] = hash_path(p) if p.exists() else ""

        def _exec_one(cfg: RunConfig, ckey: str) -> tuple[RunResult, bool]:
            h = cfg.target.harness

            cached = self.store.get(ckey, allow_failed=not self.retry_failed)
            if cached is not None:
                if cached.exit_code != 0 or cached.timed_out or cached.error:
                    with self._lock:
                        self.cached_failures += 1
                return cached, True

            sem = self._sem_for(h)
            res: RunResult | None = None
            raw_lines: list[str] = []
            for attempt in range(3):
                is_quota = False
                with sem:
                    # Re-check inside the semaphore: queued work may have outlived the budget.
                    stop_reason = self._stop_reason(h)
                    if stop_reason:
                        if res is None:
                            return _skipped_result(cfg, ckey, versions.get(h, ""), stop_reason), False
                        break
                    run_id = f"{h}-{cfg.case_id}-{cfg.condition}-r{cfg.repeat}-{uuid.uuid4().hex[:6]}"
                    try:
                        res, raw_lines = get_adapter(h).run(cfg, cache_key=ckey, run_id=run_id)
                    except Exception as exc:  # one broken adapter call must not kill the matrix
                        _log.warning("adapter %s failed: %s: %s", h, type(exc).__name__, exc)
                        res = _skipped_result(
                            cfg, ckey, versions.get(h, ""), f"{type(exc).__name__}: {exc}",
                            exit_code=98, prefix="ADAPTER ERROR",
                        )
                        raw_lines = []
                    self._record_cost(h, res)
                    err_blob = f"{res.error or ''} {res.output[:200]}".lower()
                    is_quota = (res.exit_code != 0) and any(sig in err_blob for sig in _RATE_LIMIT_SIGNATURES)
                    with self._lock:
                        if not is_quota:
                            self._harness_consec_quota[h] = 0
                        else:
                            self._harness_consec_quota[h] = self._harness_consec_quota.get(h, 0) + 1
                            if self._harness_consec_quota[h] >= 3:
                                self._harness_paused.add(h)
                if not is_quota or attempt == 2 or h in self._harness_paused:
                    break
                time.sleep(min(30 * (2**attempt), 120))  # outside the semaphore

            assert res is not None
            try:
                res.trace = analyze_trace(res, checker=cfg.checker, checkers_dir=self.checkers_dir)
            except Exception as exc:  # never lose a paid run to a broken checker
                _log.warning("trace checker '%s' failed: %s: %s", cfg.checker, type(exc).__name__, exc)
                res.trace = analyze_trace(res, checker=None)
            redacted = build_redacted_thread(res)
            self.store.save(res, raw_thread_lines=raw_lines, redacted_thread_md=redacted)
            return res, False

        # Identical configs share one cache key: run once, fan the result out.
        groups: dict[str, list[RunConfig]] = {}
        for cfg in configs:
            h = cfg.target.harness
            ckey = compute_cache_key(
                cfg, harness_version=versions.get(h, ""), fixture_hash=fixture_hashes.get(cfg.fixture_dir or "", "")
            )
            groups.setdefault(ckey, []).append(cfg)

        # Round-robin interleave unique configs by harness so all harnesses run concurrently
        by_harness: dict[str, list[tuple[str, RunConfig]]] = {}
        for ckey, cfgs in groups.items():
            by_harness.setdefault(cfgs[0].target.harness, []).append((ckey, cfgs[0]))
        interleaved: list[tuple[str, RunConfig]] = []
        while any(by_harness.values()):
            for h_key in list(by_harness.keys()):
                if by_harness[h_key]:
                    interleaved.append(by_harness[h_key].pop(0))

        max_workers = max(1, self.concurrency_per_harness * len(versions))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {pool.submit(_exec_one, cfg, ckey): ckey for ckey, cfg in interleaved}
            for fut in as_completed(futs):
                res, from_cache = fut.result()
                for i in range(len(groups[futs[fut]])):
                    results.append(res)
                    completed += 1
                    if self.on_progress:
                        self.on_progress(res, from_cache or i > 0, completed, total)

        return results


def _skipped_result(
    cfg: RunConfig, ckey: str, version: str, reason: str, *, exit_code: int = 99, prefix: str = "SKIPPED"
) -> RunResult:
    return RunResult(
        run_id=f"skip-{ckey[:8]}",
        cache_key=ckey,
        harness=cfg.target.harness,
        harness_version=version,
        requested_model=cfg.target.model,
        resolved_model=cfg.target.model,
        effort=cfg.target.effort,
        model_tier=cfg.target.tier,
        artifact_name=cfg.artifact.name,
        artifact_kind=cfg.artifact.kind,
        condition=cfg.condition,
        mode=cfg.mode,
        case_id=cfg.case_id,
        repeat=cfg.repeat,
        expect_trigger=cfg.expect_trigger,
        prompt=cfg.prompt,
        exit_code=exit_code,
        error=f"{prefix}: {reason}",
    )
