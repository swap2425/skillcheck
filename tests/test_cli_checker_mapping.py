"""score must pick the checker/case per (artifact, case_id), not per case_id alone."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from skillcheck import cli
from skillcheck.cache import RunStore
from skillcheck.models import RunResult, TraceScore

CHECKER_SRC = '''
from skillcheck.models import TraceScore

CHECKER_META = {{"id": "{n}", "label": "{n}", "scoring_note": "x"}}
SAMPLE_EVENTS = []


def score_trace(events, result):
    return TraceScore(workflow_score={s}, checker_id="{n}")
'''


def test_score_uses_checker_of_matching_suite(tmp_path: Path, monkeypatch) -> None:
    cases = tmp_path / "cases"
    checkers = tmp_path / "checkers"
    cases.mkdir()
    checkers.mkdir()
    for name, score in (("alpha", 0.11), ("beta", 0.22)):
        (checkers / f"{name}.py").write_text(CHECKER_SRC.format(n=name, s=score))
        skill = tmp_path / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\nbody\n")
        rule = tmp_path / "rules" / f"{name}-rule.md"
        rule.parent.mkdir(exist_ok=True)
        rule.write_text("Always do the thing.\n")
        (cases / f"{name}.outcomes.yaml").write_text(
            f"artifact:\n  name: {name}\n  kind: skill\n  path: {skill}\n"
            f"rule_variant:\n  name: {name}-rule\n  kind: rule\n  path: {rule}\n"
            f"checker: {name}\n"
            "cases:\n  - id: shared\n    fixture: fx\n    prompt: p\n"
        )
    monkeypatch.setattr(cli, "run_deterministic_checks", lambda *a, **k: None)

    store = RunStore(tmp_path / "runs")
    # Rule-variant runs carry the rule's name, so they must map to the same suite's checker.
    for name, kind, cond in (
        ("alpha", "skill", "skill_on"),
        ("beta", "skill", "skill_on"),
        ("alpha-rule", "rule", "rule_on"),
        ("beta-rule", "rule", "rule_on"),
    ):
        store.save(
            RunResult(
                run_id=f"r-{name}", cache_key=f"ck-{name}", harness="claude",
                requested_model="haiku", artifact_name=name, artifact_kind=kind,
                condition=cond, mode="outcome", case_id="shared", repeat=0,
                prompt="p", exit_code=0,
            )
        )

    res = CliRunner().invoke(
        cli.main,
        ["score", "--runs-dir", str(tmp_path / "runs"), "--suite", str(cases), "--judge", "none"],
    )
    assert res.exit_code == 0, res.output
    got = {r.artifact_name: r.trace.workflow_score for r in RunStore(tmp_path / "runs").list_runs()}
    assert got == {"alpha": 0.11, "beta": 0.22, "alpha-rule": 0.11, "beta-rule": 0.22}
