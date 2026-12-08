from __future__ import annotations

import logging
from pathlib import Path

from skillcheck import runner as runner_mod
from skillcheck.cache import RunStore
from skillcheck.models import ArtifactSpec, RunConfig, RunResult, TargetSpec
from skillcheck.runner import MatrixRunner


def _cfg(case: str = "c", harness: str = "claude", repeat: int = 0) -> RunConfig:
    return RunConfig(
        target=TargetSpec(harness=harness, model="haiku"),
        artifact=ArtifactSpec(name="a", kind="skill", path="p", content_hash="h"),
        condition="off", mode="trigger", case_id=case, prompt="p", repeat=repeat,
    )


class FakeAdapter:
    def __init__(self, behaviour) -> None:
        self.behaviour = behaviour
        self.calls = 0

    def get_version(self) -> str:
        return "1"

    def run(self, cfg, *, cache_key, run_id):
        self.calls += 1
        return self.behaviour(self, cfg, cache_key, run_id), []


def _ok(cfg, key, cost=0.0, rc=0, error=None, output=""):
    return RunResult(run_id="r", cache_key=key, harness=cfg.target.harness, requested_model="haiku",
                     artifact_name="a", artifact_kind="skill", condition="off", mode="trigger",
                     case_id=cfg.case_id, repeat=cfg.repeat, exit_code=rc, error=error,
                     output=output, reported_cost_usd=cost)


def _install(monkeypatch, adapter) -> None:
    monkeypatch.setattr(runner_mod, "get_adapter", lambda h: adapter)
    monkeypatch.setattr(runner_mod.time, "sleep", lambda s: None)


def test_adapter_exception_becomes_error_result(tmp_path, monkeypatch) -> None:
    def beh(self, cfg, key, rid):
        if cfg.case_id == "boom":
            raise RuntimeError("kaput")
        return _ok(cfg, key)

    _install(monkeypatch, FakeAdapter(beh))
    res = MatrixRunner(RunStore(tmp_path)).run_all([_cfg("boom"), _cfg("fine")])
    by = {r.case_id: r for r in res}
    assert by["boom"].exit_code == 98 and by["boom"].error.startswith("ADAPTER ERROR")
    assert by["fine"].exit_code == 0


def test_duplicate_configs_run_once(tmp_path, monkeypatch) -> None:
    ad = FakeAdapter(lambda self, cfg, key, rid: _ok(cfg, key))
    _install(monkeypatch, ad)
    res = MatrixRunner(RunStore(tmp_path)).run_all([_cfg(), _cfg(), _cfg("other")])
    assert len(res) == 3 and ad.calls == 2


def test_spend_cap_counts_every_attempt_and_rechecks(tmp_path, monkeypatch) -> None:
    # Quota failure costing 3 per attempt: the cap (5) must stop attempt 3.
    ad = FakeAdapter(lambda self, cfg, key, rid: _ok(cfg, key, cost=3.0, rc=1, error="429 rate limit"))
    _install(monkeypatch, ad)
    r = MatrixRunner(RunStore(tmp_path), max_estimated_usd=5.0)
    r.run_all([_cfg()])
    assert ad.calls == 2 and r._spent_usd == 6.0


def test_no_sleep_after_final_attempt_and_state_reset(tmp_path, monkeypatch) -> None:
    ad = FakeAdapter(lambda self, cfg, key, rid: _ok(cfg, key, rc=1, error="429"))
    _install(monkeypatch, ad)
    sleeps: list[float] = []
    monkeypatch.setattr(runner_mod.time, "sleep", sleeps.append)
    r = MatrixRunner(RunStore(tmp_path), max_estimated_usd=1e9)
    r._spent_usd = 99.0
    r._harness_paused.add("claude")
    r.run_all([_cfg()])
    # 3 attempts: consecutive quota hits pause the harness on the 3rd, so only 2 sleeps happen.
    assert ad.calls == 3 and len(sleeps) == 2


def test_unpriced_runs_warned_once_per_harness(tmp_path, monkeypatch, caplog) -> None:
    def beh(self, cfg, key, rid):
        res = _ok(cfg, key)
        res.reported_cost_usd = None
        return res

    _install(monkeypatch, FakeAdapter(beh))
    r = MatrixRunner(RunStore(tmp_path))
    with caplog.at_level(logging.WARNING):
        r.run_all([_cfg("a"), _cfg("b")])
    assert r.unpriced_runs == 2
    assert caplog.text.count("spend cap not enforced") == 1


def test_cached_failures_counted(tmp_path, monkeypatch) -> None:
    ad = FakeAdapter(lambda self, cfg, key, rid: _ok(cfg, key, rc=1, error="bad"))
    _install(monkeypatch, ad)
    store = RunStore(tmp_path)
    MatrixRunner(store).run_all([_cfg()])
    r = MatrixRunner(store)
    r.run_all([_cfg()])
    assert r.cached_failures == 1 and ad.calls == 1
    r2 = MatrixRunner(store, retry_failed=True)
    r2.run_all([_cfg()])
    assert ad.calls == 2 and r2.cached_failures == 0


def test_worker_pool_not_capped_at_six(tmp_path, monkeypatch) -> None:
    seen = {}
    real = runner_mod.ThreadPoolExecutor

    def spy(max_workers):
        seen["n"] = max_workers
        return real(max_workers=max_workers)

    monkeypatch.setattr(runner_mod, "ThreadPoolExecutor", spy)
    _install(monkeypatch, FakeAdapter(lambda self, cfg, key, rid: _ok(cfg, key)))
    MatrixRunner(RunStore(tmp_path), concurrency_per_harness=4).run_all([_cfg()])
    assert seen["n"] == 4
