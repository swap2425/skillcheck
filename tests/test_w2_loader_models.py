"""Checker loader strictness, model tier inference, dead-schema removal."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from skillcheck import checker_loader
from skillcheck.checker_loader import list_checker_names, load_checker, resolve_suite_checker
from skillcheck.models import (
    DeterministicCheckSpec,
    NormalizedEvent,
    OutcomeCase,
    OutcomeSuite,
    RunResult,
    TriggerSuite,
    infer_model_tier,
)

ROOT = Path(__file__).resolve().parents[1]
CHECKER = '''
from skillcheck.models import TraceScore
CHECKER_META = {{"id": "{n}", "label": "L", "scoring_note": "S"}}
def score_trace(events, result):
    return TraceScore()
'''


def test_explicit_checkers_dir_never_falls_back_to_cwd(tmp_path, monkeypatch):
    (tmp_path / "checkers").mkdir()
    (tmp_path / "checkers" / "tdd.py").write_text(CHECKER.format(n="tdd"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError):
        load_checker("tdd", checkers_dir=tmp_path / "nope")
    with pytest.raises(FileNotFoundError):
        list_checker_names(tmp_path / "nope")


def test_hyphen_and_underscore_names_get_distinct_modules(tmp_path):
    for n in ("a-b", "a_b"):
        (tmp_path / f"{n}.py").write_text(CHECKER.format(n=n))
    got = {n: load_checker(n, tmp_path) for n in ("a-b", "a_b")}
    assert got["a-b"].id == "a-b" and got["a_b"].id == "a_b"
    assert len([m for m in sys.modules if m.startswith("skillcheck_user_checker_a_b")]) == 2


def test_malformed_outcomes_yaml_is_logged(tmp_path, caplog):
    (tmp_path / "bad.outcomes.yaml").write_text("artifact: [unclosed\n")
    with caplog.at_level(logging.WARNING, logger="skillcheck.checker_loader"):
        assert resolve_suite_checker(tmp_path, "tdd", checkers_dir=tmp_path) is None
    assert "bad.outcomes.yaml" in caplog.text


def test_checker_cache_is_lock_guarded():
    assert hasattr(checker_loader._LOCK, "acquire")


@pytest.mark.parametrize(
    "model,tier",
    [
        ("gemini-4-neon", "balanced"),
        ("gemini-4-carbon", "flagship"),
        ("gemini-3.1-pro", "balanced"),
        ("claude-opus-5-5-high-fast", "flagship"),
        ("gpt-5.4", "flagship"),
        ("claude-haiku-5-5", "small"),
        ("some-unpriced-mini", "small"),  # whole-token heuristic, no pricing entry
        ("gemini-unpriced", "balanced"),  # "mini" inside "gemini" is not a token
        ("unpriced-sol-model", "balanced"),
    ],
)
def test_infer_model_tier(model, tier):
    assert infer_model_tier(model) == tier


def test_dead_fields_removed_and_typos_rejected():
    for dead in ("trace_checks", "rubric", "title"):
        with pytest.raises(ValidationError):
            OutcomeCase.model_validate({"id": "x", "fixture": "f", "prompt": "p", dead: []})
    with pytest.raises(ValidationError):
        DeterministicCheckSpec.model_validate({"test_command": "pytest"})
    with pytest.raises(ValidationError):
        TriggerSuite.model_validate({"artifact": {"name": "a", "kind": "skill", "path": "p"}, "queries": [], "quries": []})
    assert "ts_offset_s" not in NormalizedEvent.model_fields and "timestamp_utc" not in RunResult.model_fields


def test_all_shipped_suites_still_validate():
    for f in sorted([*(ROOT / "cases").glob("*.yaml"), *(ROOT / "holdout").glob("*.yaml")]):
        data = yaml.safe_load(f.read_text())
        (OutcomeSuite if "cases" in data else TriggerSuite).model_validate(data)


def test_total_tokens_and_call_id():
    r = RunResult(run_id="r", cache_key="k", harness="cursor", requested_model="m", artifact_name="t", artifact_kind="skill",
                  condition="off", mode="trigger", case_id="c", repeat=0, tokens_in=1, tokens_out=2, cache_read_tokens=4,
                  cache_write_5m_tokens=8, cache_write_1h_tokens=16, thinking_tokens=32)
    # Older cached results lack the flag: only Claude folds thinking into output.
    assert r.thinking_included_in_output is False
    assert r.total_tokens == 63
    assert r.model_copy(update={"harness": "claude", "thinking_included_in_output": True}).total_tokens == 31
    assert NormalizedEvent(seq=0, kind="tool_call", call_id="x").call_id == "x"
    with pytest.raises(ValidationError):
        RunResult(run_id="r", cache_key="k", harness="vim", requested_model="m", artifact_name="t", artifact_kind="skill",
                  condition="off", mode="trigger", case_id="c", repeat=0)
