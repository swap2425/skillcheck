from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from click.testing import CliRunner

from skillcheck import cli
from skillcheck.cache import RunStore
from skillcheck.cli.matrix import build_run_configs
from skillcheck.cli.suites import _suite_root
from skillcheck.models import (
    ArtifactSpec, OutcomeCase, OutcomeSuite, RunResult, TargetSpec, TraceScore, TriggerSuite,
)


def _suite_dir(tmp_path: Path) -> Path:
    skill = tmp_path / "skills" / "alpha"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: alpha\ndescription: d\n---\nbody\n")
    cases = tmp_path / "lay" / "cases"
    cases.mkdir(parents=True)
    (cases / "x.outcomes.yaml").write_text(
        f"artifact:\n  name: alpha\n  kind: skill\n  path: {skill}\nchecker: alpha\n"
        "cases:\n  - id: c1\n    fixture: fx\n    prompt: p\n"
    )
    return cases


CHECKER = (
    "from skillcheck.models import TraceScore\nCHECKER_META={'id':'alpha','label':'a','scoring_note':'x'}\n"
    "SAMPLE_EVENTS=[]\ndef score_trace(events, result):\n    return TraceScore(workflow_score=0.77, checker_id='alpha')\n"
)


def test_suite_root_file_and_dir(tmp_path: Path) -> None:
    cases = _suite_dir(tmp_path)
    f = cases / "x.outcomes.yaml"
    assert _suite_root(f) == cases.resolve() == _suite_root(cases)


def test_score_resolves_checkers_for_suite_file(tmp_path: Path, monkeypatch) -> None:
    cases = _suite_dir(tmp_path)
    chk = tmp_path / "lay" / "checkers"
    chk.mkdir()
    (chk / "alpha.py").write_text(CHECKER)
    monkeypatch.setattr(cli, "run_deterministic_checks", lambda *a, **k: None)
    store = RunStore(tmp_path / "runs")
    store.save(RunResult(run_id="r", cache_key="k1", harness="claude", requested_model="h",
                         artifact_name="alpha", artifact_kind="skill", condition="skill_on",
                         mode="outcome", case_id="c1", repeat=0, exit_code=0))
    res = CliRunner().invoke(cli.main, ["score", "--runs-dir", str(tmp_path / "runs"),
                                        "--suite", str(cases / "x.outcomes.yaml")])
    assert res.exit_code == 0, res.output
    assert store.get("k1").trace.workflow_score == 0.77


def test_score_skips_scored_counts_failures_and_exits_1(tmp_path: Path, monkeypatch) -> None:
    cases = _suite_dir(tmp_path)
    (tmp_path / "lay" / "checkers").mkdir()
    (tmp_path / "lay" / "checkers" / "alpha.py").write_text(CHECKER)
    store = RunStore(tmp_path / "runs")
    for k in ("k1", "k2"):
        store.save(RunResult(run_id=k, cache_key=k, harness="claude", requested_model="h",
                             artifact_name="alpha", artifact_kind="skill", condition="skill_on",
                             mode="outcome", case_id="c1", repeat=0, exit_code=0))
    calls: list[str] = []

    def det(r, **k):
        calls.append(r.run_id)
        if r.run_id == "k2":
            raise RuntimeError("boom")
        from skillcheck.models import DeterministicScore
        return DeterministicScore()

    monkeypatch.setattr(cli, "run_deterministic_checks", det)
    args = ["score", "--runs-dir", str(tmp_path / "runs"), "--suite", str(cases)]
    res = CliRunner().invoke(cli.main, args)
    assert res.exit_code == 1
    assert "scored 1, skipped 0 already scored, failed 1" in res.output
    calls.clear()
    res = CliRunner().invoke(cli.main, args)
    assert "skipped 1 already scored" in res.output and calls == ["k2"]


def test_build_run_configs_matrix() -> None:
    art = ArtifactSpec(name="a", kind="skill", path="p", content_hash="h")
    rule = ArtifactSpec(name="r", kind="rule", path="p", content_hash="h2")
    osuite = OutcomeSuite(artifact=art, rule_variant=rule, checker="x",
                          cases=[OutcomeCase(id="c1", fixture="fx", prompt="p")])
    targets = [TargetSpec.parse("claude:haiku")]
    cfgs = build_run_configs([], [osuite], targets, ["off", "skill_on", "rule_on"], mode="outcome", repeats=2)
    assert len(cfgs) == 6 and {c.artifact.name for c in cfgs if c.condition == "rule_on"} == {"r"}
    assert build_run_configs([], [osuite], targets, ["rule_on"], mode="trigger") == []


def test_run_validation_errors(tmp_path: Path) -> None:
    cases = _suite_dir(tmp_path)
    base = ["run", "--suite", str(cases), "--targets", "claude:haiku", "--runs-dir", str(tmp_path / "r")]
    r = CliRunner()
    for extra in (["--conditions", "off,bogus"], ["--repeats", "0"], ["--concurrency", "0"],
                  ["--max-estimated-usd", "0"], ["--targets", "claude:haiku:hgih"], ["--targets", "bad"]):
        res = r.invoke(cli.main, base + extra)
        assert res.exit_code == 2, (extra, res.output)
    assert "valid values" in r.invoke(cli.main, base + ["--conditions", "zzz"]).output
    # trigger mode on an outcome-only suite queues nothing -> non-zero
    res = r.invoke(cli.main, base + ["--mode", "trigger"])
    assert res.exit_code != 0 and "No runs queued" in res.output
    assert r.invoke(cli.main, ["plan", "--baseline", "1"]).exit_code == 2
    assert r.invoke(cli.main, ["plan", "--cases", "0"]).exit_code == 2


def test_run_prints_cached_failures(tmp_path: Path, monkeypatch) -> None:
    cases = _suite_dir(tmp_path)

    class FakeRunner:
        def __init__(self, *a, **k): self.cached_failures, self.unpriced_runs = 2, 0
        def run_all(self, configs): return []

    monkeypatch.setattr(cli, "MatrixRunner", FakeRunner)
    res = CliRunner().invoke(cli.main, ["run", "--suite", str(cases), "--targets", "claude:haiku",
                                        "--runs-dir", str(tmp_path / "r")])
    assert "2 cached failures reused; pass --retry-failed to rerun" in res.output


def test_app_remote_guard_and_passthrough(tmp_path: Path, monkeypatch) -> None:
    seen: dict = {}
    fake = types.ModuleType("skillcheck.server")
    fake.create_app = lambda **k: seen.update(k) or "APP"
    monkeypatch.setitem(sys.modules, "skillcheck.server", fake)
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: seen.update(host=k["host"]))
    runs = tmp_path / "newruns"  # does not exist: must be created
    r = CliRunner()
    res = r.invoke(cli.main, ["app", "--runs-dir", str(runs), "--host", "0.0.0.0"])
    assert res.exit_code == 2 and "--allow-remote" in res.output and not seen
    res = r.invoke(cli.main, ["app", "--runs-dir", str(runs), "--artifacts-dir", "A"])
    assert res.exit_code == 0 and runs.is_dir()
    assert seen["allowed_hosts"] is None and str(seen["artifacts_dir"]) == "A"
    res = r.invoke(cli.main, ["app", "--runs-dir", str(runs), "--host", "0.0.0.0", "--allow-remote"])
    assert res.exit_code == 0 and seen["allowed_hosts"] == ["*"] and "WARNING" in res.output


def test_report_requires_offline_bundle(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "runs").mkdir()
    monkeypatch.setattr(cli, "OFFLINE_HTML", tmp_path / "missing.html")
    res = CliRunner().invoke(cli.main, ["report", "--runs-dir", str(tmp_path / "runs")])
    assert res.exit_code == 1 and "npm run build:offline" in res.output
