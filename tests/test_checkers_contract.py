"""Contract tests for isolated per-skill trace checkers and stored-run parity."""

from __future__ import annotations

from pathlib import Path

import pytest

from skillcheck.cache import RunStore
from skillcheck.checker_loader import (
    list_checker_names,
    load_checker,
    resolve_checkers_dir,
    resolve_suite_checker,
)
from skillcheck.checks import analyze_trace
from skillcheck.models import JudgePairResult, RunResult
from skillcheck.stats import summarize_outcomes

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_all_checkers_contract() -> None:
    names = list_checker_names()
    assert "tdd" in names

    for name in names:
        checker = load_checker(name)
        assert checker.id == name
        assert checker.label
        assert checker.scoring_note

        dummy_run = RunResult(
            run_id=f"contract-{name}",
            cache_key=f"ck-{name}",
            harness="claude",
            requested_model="haiku",
            artifact_name=name,
            artifact_kind="skill",
            condition="skill_on",
            mode="outcome",
            case_id="c1",
            repeat=0,
            prompt="p",
        )

        # Empty events must not crash and must return a score in [0.0, 1.0].
        empty_score = checker.score_trace([], dummy_run)
        assert 0.0 <= empty_score.effective_workflow_score <= 1.0

        # Sample trace shipped by the checker must score in [0.0, 1.0].
        assert len(checker.sample_events) > 0, f"Checker {name} should ship SAMPLE_EVENTS"
        sample_score = checker.score_trace(checker.sample_events, dummy_run)
        assert 0.0 <= sample_score.effective_workflow_score <= 1.0
        assert sample_score.checker_id == name


def test_tdd_checker_is_stable_on_stored_outcome_runs(tmp_path: Path) -> None:
    """Re-scoring a stored run reproduces its stored trace (synthetic runs, no dependency on runs/)."""
    store = RunStore(tmp_path / "runs")
    sample = load_checker("tdd").sample_events
    assert sample
    for i, events in enumerate([[], sample, sample[:2]]):
        r = RunResult(
            run_id=f"syn-{i}",
            cache_key=f"ck-syn-{i}",
            harness="claude",
            requested_model="haiku",
            artifact_name="tdd",
            artifact_kind="skill",
            condition="skill_on",
            mode="outcome",
            case_id=f"c{i}",
            repeat=0,
            prompt="p",
            events=events,
        )
        r.trace = analyze_trace(r, checker="tdd")
        store.save(r, raw_thread_lines=[], redacted_thread_md="")

    outcomes = [r for r in store.list_runs() if r.mode == "outcome" and r.artifact_name == "tdd"]
    assert len(outcomes) == 3
    for r in outcomes:
        assert r.trace is not None
        rescored = analyze_trace(r, checker="tdd")
        assert rescored.workflow_score == r.trace.tdd_compliance_score
        assert rescored.tdd_compliance_score == r.trace.tdd_compliance_score
        assert rescored.test_before_impl == r.trace.test_before_impl
        assert rescored.red_before_green == r.trace.red_before_green
        assert rescored.vertical_slice_cycles == r.trace.vertical_slice_cycles


def test_no_checker_declared_falls_back_to_judge(tmp_path: Path) -> None:
    r_off = RunResult(
        run_id="r-off",
        cache_key="ck-off",
        harness="claude",
        requested_model="haiku",
        artifact_name="custom-skill",
        artifact_kind="skill",
        condition="off",
        mode="outcome",
        case_id="c1",
        repeat=0,
        prompt="p",
    )
    r_on = r_off.model_copy(update={"run_id": "r-on", "cache_key": "ck-on", "condition": "skill_on"})
    r_off.trace = analyze_trace(r_off, checker=None)
    r_on.trace = analyze_trace(r_on, checker=None)

    assert r_off.trace.workflow_score is None
    assert r_on.trace.workflow_score is None

    jp = JudgePairResult(
        pair_id="p1",
        comparison="skill_vs_off",
        harness="claude",
        model="haiku",
        case_id="c1",
        repeat=0,
        cond_a="off",
        cond_b="skill_on",
        run_id_a="r-off",
        run_id_b="r-on",
        judge_harness="antigravity",
        judge_model="gemini-4-hydrogen-medium",
        is_self_judge=False,
        order_ab_winner="b",
        order_ba_winner="b",
        agreed_winner="b",
        mean_rubric_a=1.2,
        mean_rubric_b=1.8,
    )
    summary = summarize_outcomes([r_off, r_on], [jp])
    assert summary["primary_metric"] == "judge"


def test_load_checker_resolves_relative_to_suite_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    cases_dir = REPO_ROOT / "cases"
    cdir = resolve_checkers_dir(cases_dir)
    assert cdir == (REPO_ROOT / "checkers").resolve()

    loaded = load_checker("tdd", checkers_dir=cdir)
    assert loaded.id == "tdd"
    assert loaded.label == "TDD compliance"

    suite_loaded = resolve_suite_checker(cases_dir, "tdd")
    assert suite_loaded is not None and suite_loaded.id == "tdd"
    rule_loaded = resolve_suite_checker(cases_dir, "tdd-rule")
    assert rule_loaded is not None and rule_loaded.id == "tdd"


def test_every_declared_checker_exists_and_loads() -> None:
    """A `checker:` typo in an outcomes file must fail here, not later inside a paid run."""
    import yaml

    cdir = resolve_checkers_dir(REPO_ROOT / "cases")
    for ypath in sorted((REPO_ROOT / "cases").glob("*.outcomes.yaml")):
        name = (yaml.safe_load(ypath.read_text(encoding="utf-8")) or {}).get("checker")
        if name:
            loaded = load_checker(str(name), checkers_dir=cdir)  # raises if missing or invalid
            assert loaded.id == name, f"{ypath}: checker id {loaded.id!r} != declared {name!r}"
