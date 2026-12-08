"""WP6 & WP7 unit tests: cluster bootstrap, Wilson CIs, kappa, privacy toggles, offline dashboard."""

from __future__ import annotations

from pathlib import Path

from skillcheck.cache import RunStore
from skillcheck.dashboard import generate_dashboard
from skillcheck.judge import _format_candidate_payload
from skillcheck.models import (
    DeterministicScore,
    JudgePairResult,
    RunResult,
    TraceScore,
)
from skillcheck.stats import (
    cluster_bootstrap_delta_ci,
    cluster_bootstrap_mean_ci,
    cohens_kappa,
    summarize_outcomes,
    summarize_trigger_suite,
)


def test_cluster_bootstrap_respects_case_level_correlation() -> None:
    # 6 cases, each repeated 3 times with identical outcomes inside each case
    clusters = {f"c{i}": ([1.0, 1.0, 1.0] if i < 4 else [0.0, 0.0, 0.0]) for i in range(6)}
    mean, lo, hi = cluster_bootstrap_mean_ci(clusters)
    assert abs(mean - 4 / 6) < 0.01
    # Must reflect uncertainty of n=6 cases (wide CI), not narrow n=18 CI
    assert (hi - lo) >= 0.45


def test_cluster_bootstrap_delta_flags_no_clear_difference() -> None:
    base = {f"c{i}": [0.5] for i in range(6)}
    treat = {"c0": [0.6], "c1": [0.4], "c2": [0.5], "c3": [0.55], "c4": [0.45], "c5": [0.5]}
    delta, lo, hi, ncd = cluster_bootstrap_delta_ci(base, treat)
    assert ncd is True
    assert lo <= 0.0 <= hi

    treat_strong = {f"c{i}": [0.95] for i in range(6)}
    delta2, lo2, hi2, ncd2 = cluster_bootstrap_delta_ci(base, treat_strong)
    assert ncd2 is False
    assert delta2 > 0.4 and lo2 > 0.3


def test_cohens_kappa_perfect_and_chance() -> None:
    perfect = cohens_kappa(["a", "b", "tie", "a", "b"], ["a", "b", "tie", "a", "b"])
    assert perfect["kappa"] == 1.0
    assert perfect["status"] == "strong"

    empty = cohens_kappa([], [])
    assert empty["status"] == "pending"


def test_diff_only_privacy_mode_never_includes_thread(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    r = RunResult(
        run_id="r1",
        cache_key="ck1",
        harness="claude",
        requested_model="haiku",
        artifact_name="tdd",
        artifact_kind="skill",
        condition="skill_on",
        mode="outcome",
        case_id="c1",
        repeat=0,
        git_diff="+def f(): return 1",
    )
    store.save(r, raw_thread_lines=['{"secret":"SECRET_THREAD_TOKEN"}'], redacted_thread_md="SECRET_THREAD_CONTENT")

    diff_only = _format_candidate_payload(r, store, "diff-only")
    assert "SECRET_THREAD_CONTENT" not in diff_only
    assert "+def f(): return 1" in diff_only

    with_thread = _format_candidate_payload(r, store, "redacted-thread")
    assert "SECRET_THREAD_CONTENT" in with_thread


def test_dashboard_generates_clean_offline_html_with_pii_scrubbed(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    for cond, hrate, tdd in (("off", 0.5, 0.0), ("skill_on", 0.9, 0.9), ("rule_on", 0.85, 0.85)):
        r = RunResult(
            run_id=f"r-{cond}",
            cache_key=f"ck-{cond}",
            harness="claude",
            harness_version="2.1.336",
            requested_model="haiku",
            resolved_model="claude-haiku-5-5",
            model_tier="small",
            artifact_name="tdd",
            artifact_kind="skill" if cond != "rule_on" else "rule",
            condition=cond,  # type: ignore[arg-type]
            mode="outcome",
            case_id="out_01_rate_limiter",
            repeat=0,
            latency_s=12.4,
            reported_cost_usd=0.0021,
            cost_label="CLI reported (list price)",
            turn_1_input_tokens=12000 if cond == "off" else 13500,
            git_diff="+def allow(): return True\n# /Users/secretperson/private",
            deterministic=DeterministicScore(
                agent_tests_pass=True,
                hidden_tests_pass=(hrate > 0.8),
                hidden_passed_count=int(hrate * 10),
                hidden_total_count=10,
                hidden_pass_rate=hrate,
                new_test_functions=4,
                composite_pass=(hrate > 0.8),
            ),
            trace=TraceScore(tdd_compliance_score=tdd, test_before_impl=(tdd > 0.5), red_before_green=(tdd > 0.5)),
        )
        store.save(r, raw_thread_lines=[], redacted_thread_md="1. Write test")

    out_html = tmp_path / "dashboard.html"
    stub = tmp_path / "index.html"
    stub.write_text("<html><title>skillcheck</title><script>__SKILLCHECK_DATA__</script></html>", encoding="utf-8")
    generate_dashboard(store=store, hand_labels=[], out_path=out_html, web_offline_html=stub)
    html = out_html.read_text(encoding="utf-8")
    assert "<title>skillcheck" in html
    assert "https://cdn." not in html  # strictly offline
    assert "/Users/secretperson" not in html  # PII scrubbed
    assert "out_01_rate_limiter" in html


def test_fix_loop_payload_uses_holdout_runs(tmp_path: Path) -> None:
    import json

    from skillcheck.dashboard import build_report_payload

    for ver, hits in (("v1", {"ho_pos_1": 1, "ho_neg_1": 0}), ("v2", {"ho_pos_1": 2, "ho_neg_1": 1})):
        for cid, n_hit in hits.items():
            for rep in range(2):
                d = tmp_path / "runs_holdout" / ver / "items" / f"{cid}-{rep}"
                d.mkdir(parents=True)
                (d / "result.json").write_text(
                    json.dumps(
                        {
                            "case_id": cid,
                            "expect_trigger": cid.startswith("ho_pos"),
                            "prompt": "p " + cid,
                            "trigger_class": "ours" if rep < n_hit else "none",
                        }
                    )
                )
    fl = build_report_payload(store=RunStore(tmp_path / "runs"), hand_labels=[])["fix_loop"]
    assert (fl["before_recall_hits"], fl["before_recall_total"]) == (1, 2)
    assert (fl["after_recall_hits"], fl["after_fpr_hits"], fl["after_fpr_total"]) == (2, 1, 2)
    assert [f["case_id"] for f in fl["false_triggers"]] == ["ho_neg_1"]
