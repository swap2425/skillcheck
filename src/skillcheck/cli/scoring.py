"""Score pipeline: layer 1/2 scoring of stored runs and judge-pair selection."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from skillcheck.cache import RunStore
from skillcheck.checks import analyze_trace
from skillcheck.models import OutcomeCase, OutcomeSuite, RunResult

_log = logging.getLogger(__name__)
CaseKey = tuple[str, str]


@dataclass
class ScoreStats:
    scored: int = 0
    skipped: int = 0
    failed: int = 0
    unmatched: int = 0
    triggers: int = 0
    excluded: int = 0
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"scored {self.scored}, skipped {self.skipped} already scored, failed {self.failed}, "
            f"unmatched {self.unmatched} ({self.triggers} trigger runs classified, "
            f"{self.excluded} errored runs excluded)"
        )


def build_case_maps(
    outcomes: list[OutcomeSuite],
) -> tuple[dict[CaseKey, OutcomeCase], dict[CaseKey, str | None]]:
    """Keyed by (artifact_name, case_id): suites may reuse case ids. A run's artifact_name is
    the skill name or the rule-variant name, so register both."""
    cases_by_id: dict[CaseKey, OutcomeCase] = {}
    checker_by_case: dict[CaseKey, str | None] = {}
    for suite in outcomes:
        names = [suite.artifact.name]
        if suite.rule_variant is not None:
            names.append(suite.rule_variant.name)
        for c in suite.cases:
            for n in names:
                cases_by_id[(n, c.id)] = c
                checker_by_case[(n, c.id)] = suite.checker
    return cases_by_id, checker_by_case


def score_runs(
    runs: list[RunResult],
    store: RunStore,
    cases_by_id: dict[CaseKey, OutcomeCase],
    checker_by_case: dict[CaseKey, str | None],
    *,
    checkers_dir: Path | None,
    deterministic_fn: Callable[..., object],
    rescore: bool = False,
    repo_root: Path | None = None,
) -> ScoreStats:
    from skillcheck.adapters.base import classify_trigger

    st = ScoreStats()
    for r in runs:
        if r.exit_code != 0 or r.error:
            st.excluded += 1
            continue
        try:
            before = r.model_dump_json()
            key = (r.artifact_name, r.case_id)
            is_outcome = r.mode == "outcome"
            if is_outcome and r.deterministic is not None and not rescore:
                st.skipped += 1
                continue
            r.trigger_class, r.triggered_skill_name = classify_trigger(
                r.triggered_skills, r.artifact_name, r.harness
            )
            r.trace = analyze_trace(
                r,
                checker=checker_by_case.get(key) if is_outcome else None,
                checkers_dir=checkers_dir,
            )
            if is_outcome and key in cases_by_id:
                cspec = cases_by_id[key]
                r.deterministic = deterministic_fn(
                    r,
                    fixture_dir=Path(cspec.fixture),
                    check_spec=cspec.deterministic_checks,
                    repo_root=repo_root or Path.cwd(),
                )
                st.scored += 1
            elif is_outcome:
                st.unmatched += 1
            else:
                st.triggers += 1
            if r.model_dump_json() != before:
                store.save(r)
        except Exception as exc:
            st.failed += 1
            st.errors.append(f"{r.run_id}: {type(exc).__name__}: {exc}")
            _log.warning("scoring %s failed: %s", r.run_id, exc)
    return st


def select_pairs(pairs: list, judge_sample: int, *, seed: int = 42) -> list:
    from skillcheck.judge import stratify_matched_pairs

    if judge_sample > 0 and len(pairs) > judge_sample:
        return stratify_matched_pairs(pairs, seed=seed)[:judge_sample]
    return pairs
