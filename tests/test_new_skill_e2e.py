"""Offline end-to-end check of the documented "add a new skill eval" workflow (AUTHORING.md).

Scaffolds a toy skill + suites + checker in tmp_path, then drives the real CLI loader, `skillcheck score`
and the dashboard payload with synthetic RunResults. No harness, LLM, network or real runs/ is touched.
"""

from __future__ import annotations

from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner

from skillcheck import cli
from skillcheck.cache import RunStore
from skillcheck.checker_loader import load_checker
from skillcheck.dashboard import build_report_payload
from skillcheck.models import JudgePairResult, NormalizedEvent as E, RunResult

NAME = "reproduce-first"
SUFFIX = " Do not edit files; outline your first step or load any relevant workflow only."
LABEL = "Reproduce-first compliance"
NOTE = "50% test before impl edit, 50% red run before impl edit"

CHECKER = f'''
from skillcheck.models import NormalizedEvent, TraceScore

CHECKER_META = {{"id": "{NAME}", "label": "{LABEL}", "scoring_note": "{NOTE}"}}
SAMPLE_EVENTS = [NormalizedEvent(seq=0, kind="tool_call", tool_name="Write", file_path="test_x.py")]


def score_trace(events, result):
    test = red = False
    for ev in events:
        if ev.kind == "tool_call" and ev.file_path:
            if ev.file_path.startswith("test_"):
                test = True
            else:
                return TraceScore(checker_id="{NAME}", workflow_score=0.5 * test + 0.5 * red)
        elif ev.kind == "tool_result" and ev.tool_exit_code:
            red = True
    return TraceScore(checker_id="{NAME}", workflow_score=0.0)
'''

GOOD = [
    E(seq=0, kind="tool_call", tool_name="Write", file_path="test_slug.py"),
    E(seq=1, kind="tool_call", tool_name="Bash", tool_input={"command": "pytest -q"}),
    E(seq=2, kind="tool_result", tool_name="Bash", tool_exit_code=1, tool_output_preview="1 failed"),
    E(seq=3, kind="tool_call", tool_name="Edit", file_path="slug.py"),
]
BAD = [E(seq=0, kind="tool_call", tool_name="Edit", file_path="slug.py")]


def _queries(prefix: str, pos: list[str], neg: list[str]) -> dict:
    qs = [{"id": f"{prefix}_pos_{i}", "expect_trigger": True, "prompt": p + SUFFIX} for i, p in enumerate(pos)]
    qs += [{"id": f"{prefix}_neg_{i}", "expect_trigger": False, "prompt": p + SUFFIX} for i, p in enumerate(neg)]
    return {"artifact": {"name": NAME, "kind": "skill", "path": f"artifacts/skills/{NAME}"}, "queries": qs}


def _scaffold(root: Path, with_checker: bool = True) -> None:
    skill = root / "artifacts" / "skills" / NAME
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {NAME}\ndescription: Use when fixing a bug; write a failing repro test first.\n---\nbody\n"
    )
    rule = root / "artifacts" / "rules" / f"{NAME}-rule.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("Write a failing repro test before fixing bugs.\n")
    (root / "fixtures" / "slugify").mkdir(parents=True)
    (root / "fixtures" / "slugify" / "slug.py").write_text("def slugify(s):\n    return s\n")
    (root / "cases").mkdir()
    (root / "holdout").mkdir()
    dev = _queries("rf", [f"dev bug {i}" for i in range(6)], [f"dev read-only {i}" for i in range(6)])
    ho = _queries("ho", [f"held bug {i}" for i in range(6)], [f"held read-only {i}" for i in range(6)])
    (root / "cases" / f"{NAME}.triggers.yaml").write_text(yaml.safe_dump(dev))
    (root / "holdout" / f"{NAME}.holdout.yaml").write_text(yaml.safe_dump(ho))
    outcomes = {
        "artifact": dev["artifact"],
        "rule_variant": {"name": f"{NAME}-rule", "kind": "rule", "path": f"artifacts/rules/{NAME}-rule.md"},
        "cases": [{"id": "slug", "fixture": "fixtures/slugify", "prompt": "fix slugify"}],
    }
    if with_checker:
        outcomes = {"checker": NAME, **outcomes}
        (root / "checkers").mkdir()
        (root / "checkers" / f"{NAME}.py").write_text(CHECKER)
    (root / "cases" / f"{NAME}.outcomes.yaml").write_text(yaml.safe_dump(outcomes, sort_keys=False))


def _run(name: str, kind: str, cond: str, mode: str, case: str, n: int, events=(), **kw) -> RunResult:
    return RunResult(
        run_id=f"r{n}", cache_key=f"ck{n}", harness="claude", requested_model="haiku",
        artifact_name=name, artifact_kind=kind, condition=cond, mode=mode, case_id=case,
        repeat=0, prompt="p", events=list(events), exit_code=0, **kw,
    )


def _save_runs(root: Path) -> RunStore:
    store = RunStore(root / "runs")
    n = 0
    for i in range(6):
        n += 2
        store.save(_run(NAME, "skill", "skill_on", "trigger", f"rf_pos_{i}", n,
                        expect_trigger=True, triggered_skills=[NAME]))
        store.save(_run(NAME, "skill", "skill_on", "trigger", f"rf_neg_{i}", n + 1, expect_trigger=False))
    for k, (name, kind, cond, ev) in enumerate(
        [(NAME, "skill", "off", BAD), (NAME, "skill", "skill_on", GOOD), (f"{NAME}-rule", "rule", "rule_on", GOOD)]
    ):
        store.save(_run(name, kind, cond, "outcome", "slug", 100 + k, ev))
    return store


def _score(root: Path) -> click.testing.Result:
    return CliRunner().invoke(
        cli.main, ["score", "--runs-dir", str(root / "runs"), "--suite", str(root / "cases"), "--judge", "none"]
    )


@pytest.fixture
def proj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)  # suite paths (artifact, fixture) are cwd-relative
    monkeypatch.setattr(cli, "run_deterministic_checks", lambda *a, **k: None)
    _scaffold(tmp_path)
    return tmp_path


def _payload(root: Path) -> dict:
    return build_report_payload(store=RunStore(root / "runs"), hand_labels=[], artifacts_dir=root / "artifacts")


def test_new_skill_flows_from_suites_through_score_to_dashboard(proj: Path) -> None:
    trig, _ = cli._load_yaml_suites(proj / "cases")
    ho, _ = cli._load_yaml_suites(proj / "holdout")
    _, outs = cli._load_yaml_suites(proj / "cases")
    assert [t.artifact.name for t in trig] == [NAME] and [t.artifact.name for t in ho] == [NAME]
    assert len(trig[0].queries) == len(ho[0].queries) == 12
    assert outs[0].checker == NAME and outs[0].rule_variant.name == f"{NAME}-rule"

    assert load_checker(NAME, proj / "checkers").score_trace(
        load_checker(NAME, proj / "checkers").sample_events, _run(NAME, "skill", "off", "outcome", "c", 1)
    ).checker_id == NAME

    _save_runs(proj)
    res = _score(proj)
    assert res.exit_code == 0, res.output
    got = {r.condition: r.trace.workflow_score for r in RunStore(proj / "runs").list_runs() if r.mode == "outcome"}
    assert got == {"off": 0.0, "skill_on": 1.0, "rule_on": 1.0}

    p = _payload(proj)
    assert [t["skill"] for t in p["triggers"]] == [NAME]
    assert p["trace_metric_label"] == LABEL and p["trace_scoring_note"] == NOTE
    assert p["outcomes"]["primary_metric"] == "trace"
    arms = {a["condition"]: a["tdd_compliance"] for a in p["outcomes"]["arms"]}  # key name is legacy
    assert arms == {"off": 0.0, "skill_on": 1.0, "rule_on": 1.0}


def test_dropping_checker_falls_back_to_hidden_pass_then_judge(proj: Path) -> None:
    out = proj / "cases" / f"{NAME}.outcomes.yaml"
    data = yaml.safe_load(out.read_text())
    del data["checker"]
    out.write_text(yaml.safe_dump(data))
    store = _save_runs(proj)
    assert _score(proj).exit_code == 0
    p = _payload(proj)
    assert p["trace_metric_label"] is None and p["trace_scoring_note"] is None
    assert p["outcomes"]["primary_metric"] == "hidden_pass"

    runs = {r.condition: r for r in store.list_runs() if r.mode == "outcome"}
    store.save_judge(JudgePairResult(
        pair_id="p1", comparison="skill_vs_off", harness="claude", model="haiku", case_id="slug", repeat=0,
        cond_a="off", cond_b="skill_on", run_id_a=runs["off"].run_id, run_id_b=runs["skill_on"].run_id,
        judge_harness="antigravity", judge_model="g", is_self_judge=False, order_ab_winner="b",
        order_ba_winner="b", agreed_winner="b", mean_rubric_a=1.2, mean_rubric_b=1.8,
    ))
    assert _payload(proj)["outcomes"]["primary_metric"] == "judge"


def _edit_yaml(path: Path, fn) -> None:
    d = yaml.safe_load(path.read_text())
    fn(d)
    path.write_text(yaml.safe_dump(d))


def test_typo_queries_key_fails_loudly_in_cli(proj: Path) -> None:
    f = proj / "cases" / f"{NAME}.triggers.yaml"
    f.write_text(f.read_text().replace("queries:", "query:"))
    with pytest.raises(click.ClickException, match="missing top-level 'queries:'"):
        cli._load_yaml_suites(proj / "cases")
    _save_runs(proj)
    res = _score(proj)
    assert res.exit_code != 0 and "missing top-level 'queries:'" in res.output


def test_checker_without_meta_fails_loudly(proj: Path) -> None:
    (proj / "checkers" / f"{NAME}.py").write_text("def score_trace(events, result):\n    return None\n")
    with pytest.raises(ValueError, match="missing CHECKER_META"):
        load_checker(NAME, proj / "checkers")
    _save_runs(proj)
    res = _score(proj)
    assert res.exit_code != 0 and "CHECKER_META" in res.output


def test_checker_that_raises_aborts_score_and_unknown_checker_name_fails(proj: Path) -> None:
    (proj / "checkers" / f"{NAME}.py").write_text(
        CHECKER.replace("    test = red = False", "    raise RuntimeError('boom')")
    )
    _save_runs(proj)
    res = _score(proj)
    assert res.exit_code != 0 and "boom" in res.output

    (proj / "checkers" / f"{NAME}.py").write_text(CHECKER)
    _edit_yaml(proj / "cases" / f"{NAME}.outcomes.yaml", lambda d: d.update(checker="reproduce_frist"))
    res = _score(proj)
    assert res.exit_code != 0 and "reproduce_frist" in res.output


def test_holdout_overlap_and_slash_leak_are_caught_by_contract_helpers(proj: Path) -> None:
    from test_trigger_suites_contract import _holdout_overlap_problems, _load_trigger_suites

    assert _holdout_overlap_problems(proj / "cases", proj / "holdout") == []

    dev = yaml.safe_load((proj / "cases" / f"{NAME}.triggers.yaml").read_text())
    _edit_yaml(
        proj / "holdout" / f"{NAME}.holdout.yaml",
        lambda d: d["queries"][0].update(prompt=dev["queries"][0]["prompt"]),
    )
    problems = _holdout_overlap_problems(proj / "cases", proj / "holdout")
    assert any("identical prompt" in p for p in problems), problems

    # The slash-command leak rule lives inside the contract test body; assert the same predicate here.
    _edit_yaml(
        proj / "cases" / f"{NAME}.triggers.yaml",
        lambda d: d["queries"][0].update(prompt=f"Use /{NAME} now."),
    )
    (_, suite), = _load_trigger_suites(proj / "cases", "*.triggers.yaml")
    pos = [q for q in suite.queries if q.expect_trigger]
    assert any(f"/{NAME}" in q.prompt.lower() for q in pos)
