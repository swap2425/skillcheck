"""Dashboard payload: scrubbing, evidence selection, section isolation, holdout robustness, offline HTML."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

import skillcheck.dashboard as dash
from skillcheck.cache import RunStore
from skillcheck.dashboard import build_report_payload, generate_dashboard, sanitize_for_report
from skillcheck.models import DeterministicScore, RunResult, TraceScore


def _run(cond: str = "skill_on", repeat: int = 0, **kw) -> RunResult:
    base = dict(
        run_id=f"r-{cond}-{repeat}-{kw.get('case_id', 'c1')}",
        cache_key=f"ck-{cond}-{repeat}-{kw.get('case_id', 'c1')}",
        harness="claude",
        requested_model="haiku",
        artifact_name="tdd",
        artifact_kind="skill",
        condition=cond,
        mode="outcome",
        case_id="c1",
        repeat=repeat,
        prompt="p",
        trigger_class="ours",
        deterministic=DeterministicScore(),
        trace=TraceScore(),
    )
    base.update(kw)
    return RunResult(**base)


def _save(store: RunStore, *runs: RunResult) -> None:
    for r in runs:
        store.save(r, raw_thread_lines=[], redacted_thread_md="")


def test_sanitize_covers_linux_and_windows_paths_and_keeps_code() -> None:
    out = sanitize_for_report("/home/bob/x C:\\Users\\bob\\y /Users/bob/z")
    assert "bob" not in out
    code = "root = runner.root  # the runner and root words stay"
    assert sanitize_for_report(code) == code


def test_timelines_prompts_and_notes_are_scrubbed(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    tl = [{"label": "Run: cat /Users/bob/secret.txt", "detail": "token sk-ant-abcdef123456", "status": "info"}]
    _save(store, _run(trace=TraceScore(timeline=tl), prompt="see /home/bob/p and bob@corp.com"))
    raw = json.dumps(build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "a"))
    for leak in ("/Users/bob", "sk-ant-abcdef123456", "/home/bob", "bob@corp.com"):
        assert leak not in raw


def test_evidence_uses_lowest_repeat_and_skips_leakage(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    _save(
        store,
        _run(repeat=2, git_diff="+two"),
        _run(repeat=1, git_diff="+one"),
        _run(repeat=0, git_diff="+leaky", leakage_error=True),
        _run(cond="off", repeat=0, git_diff="+off", trigger_class="none"),
    )
    p = build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "a")
    ev = p["evidence"][0]
    assert ev["conditions"]["skill_on"]["repeat"] == 1  # lowest clean repeat, leakage run excluded
    assert ev["conditions"]["skill_on"]["diff"] == "+one"
    # leakage run is also excluded from missed outcomes (it would count as 1 of 2 otherwise)
    assert p["missed_outcomes"] == []


def test_failing_section_yields_none_not_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    store = RunStore(tmp_path / "runs")
    _save(store, _run())

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(dash, "summarize_trust", boom)
    with caplog.at_level(logging.WARNING):
        p = build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "a")
    assert p["trust"] is None and p["evidence"]
    assert "trust" in caplog.text


def _holdout(root: Path, ver: str, name: str, **fields) -> None:
    d = root / "runs_holdout" / ver / "items" / name
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps(fields))


def test_fix_loop_skips_malformed_and_refuses_mismatched_skills(tmp_path: Path, caplog) -> None:
    store = RunStore(tmp_path / "runs")
    ok = dict(case_id="q1", expect_trigger=True, prompt="p", trigger_class="ours", artifact_name="s")
    _holdout(tmp_path, "v1", "a", **ok)
    _holdout(tmp_path, "v2", "a", **ok)
    bad = tmp_path / "runs_holdout" / "v2" / "items" / "bad"
    bad.mkdir()
    (bad / "result.json").write_text("{not json")
    _holdout(tmp_path, "v2", "nocase", expect_trigger=True)  # missing case_id
    with caplog.at_level(logging.WARNING):
        fl = build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "a")["fix_loop"]
    assert fl["after_recall_total"] == 1 and caplog.text.count("malformed holdout") == 2

    _holdout(tmp_path, "v1", "0", **{**ok, "case_id": "q2", "artifact_name": "other"})
    assert build_report_payload(store=store, hand_labels=[], artifacts_dir=tmp_path / "a")["fix_loop"] is None


def test_fix_loop_accepts_explicit_holdout_dir(tmp_path: Path) -> None:
    ok = dict(case_id="q1", expect_trigger=True, prompt="p", trigger_class="ours")
    _holdout(tmp_path / "elsewhere", "v1", "a", **ok)
    _holdout(tmp_path / "elsewhere", "v2", "a", **ok)
    fl = build_report_payload(
        store=RunStore(tmp_path / "runs"),
        hand_labels=[],
        artifacts_dir=tmp_path / "a",
        holdout_dir=tmp_path / "elsewhere" / "runs_holdout",
    )["fix_loop"]
    assert fl is not None


STUB = '<html><script id="skillcheck-data" type="application/json">__SKILLCHECK_DATA__</script></html>'


def test_generate_dashboard_injects_and_escapes(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    _save(store, _run(git_diff="+<!--<script>alert(1)</script>"))
    stub = tmp_path / "index.html"
    stub.write_text(STUB)
    out = generate_dashboard(
        store=store, hand_labels=[], out_path=tmp_path / "o" / "d.html", artifacts_dir=tmp_path / "a",
        web_offline_html=stub,
    )
    html = out.read_text()
    assert "<!--" not in html and "</script>alert" not in html
    assert "__SKILLCHECK_DATA__" not in html
    blob = html.split('application/json">')[1].split("</script>")[0]
    assert json.loads(blob)["evidence"][0]["conditions"]["skill_on"]["diff"].startswith("+<!--<script>")


def test_generate_dashboard_missing_template_explains_build(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"cd web && npm ci && npm run build:offline"):
        generate_dashboard(
            store=RunStore(tmp_path / "runs"), hand_labels=[], out_path=tmp_path / "d.html",
            artifacts_dir=tmp_path / "a", web_offline_html=tmp_path / "nope.html",
        )


def test_dashboard_has_no_hardcoded_machine_strings() -> None:
    src = Path(dash.__file__).read_text()
    for s in ("Semgrep", "ponytail", "66 skills", "_HTML_TEMPLATE"):
        assert s not in src


def test_artifacts_dir_default_prefers_cwd_and_warns(tmp_path: Path, monkeypatch, caplog) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "artifacts").mkdir()
    assert dash.resolve_artifacts_dir() == tmp_path / "artifacts"
    assert dash.resolve_artifacts_dir(tmp_path / "x") == tmp_path / "x"
    with caplog.at_level(logging.WARNING):
        dash.resolve_artifacts_dir(tmp_path / "missing")
    assert "artifacts dir not found" in caplog.text
