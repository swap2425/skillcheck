"""Robustness of checker loading, runner trace fallback, and dashboard checker resolution."""

from __future__ import annotations

import sys
from pathlib import Path

from skillcheck import runner as runner_mod
from skillcheck.cache import RunStore
from skillcheck.checker_loader import load_checker
from skillcheck.dashboard import build_report_payload
from skillcheck.models import ArtifactSpec, RunConfig, RunResult, TargetSpec
from skillcheck.runner import MatrixRunner

_META = 'CHECKER_META = {"id": "x", "label": "X label", "scoring_note": "note"}\n'

_DATACLASS_CHECKER = (
    "from __future__ import annotations\n"
    "from dataclasses import dataclass\n"
    "from typing import ClassVar\n"
    "@dataclass\n"
    "class S:\n"
    "    n: int = 0\n"
    "    K: ClassVar[int] = 1\n"
    + _META
    + "def score_trace(events, result):\n    raise RuntimeError('boom')\n"
)


def _write(d: Path, name: str, body: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.py").write_text(body, encoding="utf-8")
    return d


def test_load_checker_with_classvar_dataclass(tmp_path: Path) -> None:
    cdir = _write(tmp_path / "checkers", "dc_ok", _DATACLASS_CHECKER)
    assert load_checker("dc_ok", cdir).label == "X label"


def test_load_checker_failed_import_leaves_no_sys_modules_entry(tmp_path: Path) -> None:
    cdir = _write(tmp_path / "checkers", "bad_import", "raise ImportError('nope')\n")
    try:
        load_checker("bad_import", cdir)
    except ImportError:
        pass
    else:
        raise AssertionError("expected ImportError")
    assert "skillcheck_user_checker_bad_import" not in sys.modules


def test_runner_saves_run_when_checker_raises(tmp_path: Path, monkeypatch) -> None:
    cdir = _write(tmp_path / "checkers", "raiser", _META + "def score_trace(events, result):\n    raise RuntimeError('boom')\n")

    class FakeAdapter:
        def get_version(self) -> str:
            return "1"

        def run(self, cfg, *, cache_key, run_id):
            res = RunResult(
                run_id=run_id, cache_key=cache_key, harness="claude", requested_model="m",
                artifact_name="a", artifact_kind="skill", condition="skill_on", mode="outcome",
                case_id=cfg.case_id, repeat=0,
            )
            return res, []

    monkeypatch.setattr(runner_mod, "get_adapter", lambda h: FakeAdapter())
    cfg = RunConfig(
        target=TargetSpec(harness="claude", model="m"),
        artifact=ArtifactSpec(name="a", kind="skill", path="p"),
        condition="skill_on", mode="outcome", case_id="c1", prompt="hi", checker="raiser",
    )
    store = RunStore(tmp_path / "runs")
    out = MatrixRunner(store, checkers_dir=cdir).run_all([cfg])
    assert len(out) == 1 and out[0].error is None
    saved = store.list_runs()
    assert len(saved) == 1
    assert saved[0].trace is not None and saved[0].trace.workflow_score is None


def test_dashboard_survives_broken_checker(tmp_path: Path) -> None:
    _write(tmp_path / "checkers", "broken", "raise ImportError('nope')\n")
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "s.outcomes.yaml").write_text(
        "artifact:\n  name: a\nchecker: broken\n", encoding="utf-8"
    )
    store = RunStore(tmp_path / "runs")
    store.save(
        RunResult(
            run_id="r1", cache_key="ck1", harness="claude", requested_model="m",
            artifact_name="a", artifact_kind="skill", condition="skill_on", mode="outcome",
            case_id="c1", repeat=0,
        ),
        raw_thread_lines=[], redacted_thread_md="",
    )
    payload = build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "artifacts")
    assert payload["trace_metric_label"] is None
