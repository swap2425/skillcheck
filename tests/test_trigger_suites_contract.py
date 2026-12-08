"""Contract tests for isolated trigger suites, held-out anti-overfitting separation, and the bundled authoring skill."""

from __future__ import annotations

from pathlib import Path

import yaml

from skillcheck.linter import lint_artifact
from skillcheck.models import TriggerSuite

REPO_ROOT = Path(__file__).resolve().parents[1]


def _not_redistributed() -> set[str]:
    manifest = yaml.safe_load((REPO_ROOT / "artifacts" / "manifest.yaml").read_text(encoding="utf-8")) or {}
    entries = (manifest.get("skills") or []) + (manifest.get("rules") or [])
    return {e["name"] for e in entries if e.get("committed") is False}


def _load_trigger_suites(directory: Path, pattern: str) -> list[tuple[Path, TriggerSuite]]:
    suites: list[tuple[Path, TriggerSuite]] = []
    if not directory.is_dir():
        return suites
    for path in sorted(directory.glob(pattern)):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        # A typo'd key must fail, not make the suite silently vanish from the checks.
        assert "queries" in data, f"{path}: missing top-level 'queries:' key"
        suites.append((path, TriggerSuite.model_validate(data)))
    return suites


def test_all_trigger_and_holdout_suites_contract() -> None:
    dev_suites = _load_trigger_suites(REPO_ROOT / "cases", "*.triggers.yaml")
    holdout_suites = _load_trigger_suites(REPO_ROOT / "holdout", "*.holdout.yaml")
    assert len(dev_suites) >= 1

    for path, suite in dev_suites + holdout_suites:
        art = REPO_ROOT / suite.artifact.path
        if not art.exists():
            # Third-party skills are gitignored (license); a public clone lacks them by design.
            assert art.stem in _not_redistributed(), f"{path}: missing artifact {suite.artifact.path}"
        ids = [q.id for q in suite.queries]
        assert len(ids) == len(set(ids)), f"{path}: duplicate query IDs"
        for q in suite.queries:
            assert q.prompt.strip(), f"{path}: empty prompt for {q.id}"

        pos = [q for q in suite.queries if q.expect_trigger]
        neg = [q for q in suite.queries if not q.expect_trigger]
        assert len(pos) >= 6, f"{path}: expected at least 6 positive queries, found {len(pos)}"
        assert len(neg) >= 6, f"{path}: expected at least 6 negative queries, found {len(neg)}"
        assert len(pos) == len(neg), f"{path}: expected equal positive and negative counts, found {len(pos)} pos vs {len(neg)} neg"

        slash_giveaway = f"/{suite.artifact.name.lower()}"
        for q in pos:
            assert slash_giveaway not in q.prompt.lower(), (
                f"{path}: positive query {q.id} leaks explicit slash command {slash_giveaway}"
            )


def _norm(prompt: str) -> str:
    return " ".join(prompt.lower().split())


def _holdout_overlap_problems(cases_dir: Path, holdout_dir: Path) -> list[str]:
    """Pair suites by artifact name, not file name: tdd_v2.holdout.yaml targets the tdd dev set."""
    dev_by_name: dict[str, list[tuple[Path, TriggerSuite]]] = {}
    for path, suite in _load_trigger_suites(cases_dir, "*.triggers.yaml"):
        dev_by_name.setdefault(suite.artifact.name, []).append((path, suite))

    problems: list[str] = []
    for ho_path, ho_suite in _load_trigger_suites(holdout_dir, "*.holdout.yaml"):
        devs = dev_by_name.get(ho_suite.artifact.name)
        if not devs:
            problems.append(f"{ho_path}: no dev suite with artifact name {ho_suite.artifact.name!r}")
            continue
        for dev_path, dev_suite in devs:
            shared_ids = {q.id for q in dev_suite.queries} & {q.id for q in ho_suite.queries}
            if shared_ids:
                problems.append(f"{ho_path} vs {dev_path}: shared query ids {sorted(shared_ids)}")
            shared = {_norm(q.prompt) for q in dev_suite.queries} & {_norm(q.prompt) for q in ho_suite.queries}
            if shared:
                problems.append(f"{ho_path} vs {dev_path}: {len(shared)} identical prompt(s)")
    return problems


def test_dev_and_holdout_suites_have_no_overlap() -> None:
    assert _holdout_overlap_problems(REPO_ROOT / "cases", REPO_ROOT / "holdout") == []


def test_overlap_check_catches_leak_in_differently_named_holdout(tmp_path: Path) -> None:
    import shutil

    shutil.copytree(REPO_ROOT / "cases", tmp_path / "cases")
    shutil.copytree(REPO_ROOT / "holdout", tmp_path / "holdout")
    dev = yaml.safe_load((tmp_path / "cases" / "tdd.triggers.yaml").read_text())
    ho_file = tmp_path / "holdout" / "tdd_v2.holdout.yaml"
    ho = yaml.safe_load(ho_file.read_text())
    leaked = dict(dev["queries"][0], id="leaked")
    ho["queries"].append(leaked)
    ho_file.write_text(yaml.safe_dump(ho))

    problems = _holdout_overlap_problems(tmp_path / "cases", tmp_path / "holdout")
    assert any("tdd_v2.holdout.yaml" in p and "identical prompt" in p for p in problems), problems


def test_suite_file_with_typo_key_fails_loudly(tmp_path: Path) -> None:
    import click
    import pytest

    from skillcheck.cli import _load_yaml_suites

    (tmp_path / "x.triggers.yaml").write_text(
        "artifact:\n  name: tdd\n  kind: skill\n  path: artifacts/skills/tdd\nquery:\n  - id: a\n"
    )
    with pytest.raises(click.ClickException, match="missing top-level 'queries:'"):
        _load_yaml_suites(tmp_path)
    with pytest.raises(AssertionError, match="missing top-level 'queries:'"):
        _load_trigger_suites(tmp_path, "*.triggers.yaml")


def test_bundled_authoring_skill_passes_lint() -> None:
    rep = lint_artifact(REPO_ROOT / "skills" / "skillcheck-author", kind="skill")
    assert rep.valid is True
    assert not [f for f in rep.findings if f.severity == "error"]


def test_suite_with_missing_artifact_gives_clear_cli_error(tmp_path: Path, monkeypatch) -> None:
    """A public clone lacks the gitignored third-party skills; the CLI must say so plainly."""
    import click
    import pytest

    from skillcheck.cli import _load_yaml_suites

    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.triggers.yaml").write_text(
        "artifact:\n  name: tdd\n  kind: skill\n  path: artifacts/skills/tdd\n"
        "queries:\n  - id: a\n    prompt: p\n    expect_trigger: true\n"
    )
    with pytest.raises(click.ClickException, match="not found.*manifest.yaml"):
        _load_yaml_suites(tmp_path / "x.triggers.yaml")
    with pytest.raises(click.ClickException, match="every suite was skipped"):
        _load_yaml_suites(tmp_path)
