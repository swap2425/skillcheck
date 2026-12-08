"""Suite file loading shared by the run and score commands."""

from __future__ import annotations

from pathlib import Path

import click
import yaml

from skillcheck.linter import load_artifact
from skillcheck.models import ArtifactSpec, OutcomeSuite, TriggerSuite


class MissingArtifactError(click.ClickException):
    """A suite's artifact is not on disk (third-party skills are not shipped)."""


def _suite_root(suite: Path) -> Path:
    """Directory that anchors checkers/ discovery: a suite file's parent, or the suite dir itself."""
    suite = suite.resolve()
    return suite.parent if suite.is_file() else suite


def _load_suite_artifact(suite_file: Path, spec: ArtifactSpec) -> ArtifactSpec:
    path = Path(spec.path)
    if not path.exists():
        raise MissingArtifactError(
            f"{suite_file}: artifact '{spec.path}' not found. Third-party skills are not shipped with "
            "this repo (see artifacts/manifest.yaml for sources); add them, or pass --suite a single "
            "suite file whose artifact exists. Paths are relative to the repo root."
        )
    return load_artifact(path, kind=spec.kind)


def _load_yaml_suites(suite_path: Path) -> tuple[list[TriggerSuite], list[OutcomeSuite]]:
    files = sorted(suite_path.glob("*.yaml")) if suite_path.is_dir() else [suite_path]
    triggers: list[TriggerSuite] = []
    outcomes: list[OutcomeSuite] = []
    skipped = 0
    for f in files:
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        # A typo'd top-level key must fail loudly, not make the suite silently vanish.
        for suffix, key in ((".triggers.yaml", "queries"), (".holdout.yaml", "queries"), (".outcomes.yaml", "cases")):
            if f.name.endswith(suffix) and key not in data:
                raise click.ClickException(f"{f}: missing top-level '{key}:' key")
        try:
            if "queries" in data:
                ts = TriggerSuite.model_validate(data)
                ts.artifact = _load_suite_artifact(f, ts.artifact)
                triggers.append(ts)
            elif "cases" in data:
                osuite = OutcomeSuite.model_validate(data)
                osuite.artifact = _load_suite_artifact(f, osuite.artifact)
                if osuite.rule_variant is not None:
                    osuite.rule_variant = _load_suite_artifact(f, osuite.rule_variant)
                outcomes.append(osuite)
        except MissingArtifactError as e:
            # A directory scan skips suites whose artifact is absent; a named file still fails.
            if not suite_path.is_dir():
                raise
            click.echo(f"warning: skipping {f.name}: {e.message.split(': ', 1)[-1].split('.')[0]}", err=True)
            skipped += 1
    if suite_path.is_dir() and skipped and not (triggers or outcomes):
        raise click.ClickException(f"{suite_path}: every suite was skipped (artifacts missing); see artifacts/manifest.yaml")
    return triggers, outcomes
