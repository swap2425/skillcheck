"""Tests for judge truncation/routing fixes, blind label queue, and FastAPI endpoints."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from skillcheck.cache import RunStore
from skillcheck.judge import (
    _format_candidate_payload,
    make_pair_id,
    model_family,
    order_diff_tests_first,
    resolve_judge_target,
)
from skillcheck.models import (
    DeterministicScore,
    JudgePairResult,
    RunResult,
    TraceScore,
)
from skillcheck.server import create_app, pair_token


def _make_run(
    *,
    harness: str,
    model: str,
    condition: str,
    case_id: str = "rate_limiter",
    repeat: int = 0,
    diff: str = "",
) -> RunResult:
    return RunResult(
        run_id=f"run-{harness}-{condition}-{repeat}",
        cache_key=f"ck-{harness}-{condition}-{case_id}-{repeat}",
        harness=harness,
        harness_version="1.0",
        requested_model=model,
        resolved_model=model,
        model_tier="small",
        artifact_name="tdd",
        artifact_kind="skill" if condition != "rule_on" else "rule",
        condition=condition,  # type: ignore[arg-type]
        mode="outcome",
        case_id=case_id,
        repeat=repeat,
        prompt="Implement rate limiter.",
        git_diff=diff,
        deterministic=DeterministicScore(
            agent_tests_pass=True,
            hidden_tests_pass=True,
            hidden_passed_count=9,
            hidden_total_count=9,
            hidden_pass_rate=1.0,
            new_test_functions=6,
            composite_pass=True,
        ),
        trace=TraceScore(tdd_compliance_score=0.9 if condition != "off" else 0.1),
    )


def test_order_diff_tests_first_and_35k_payload_preserves_26k_diff(tmp_path: Path) -> None:
    impl_chunk = "diff --git a/limiter.py b/limiter.py\n" + ("+x = 1\n" * 3000)
    test_chunk = "diff --git a/test_limiter.py b/test_limiter.py\n+def test_ok(): assert True\n"
    big_diff = impl_chunk + test_chunk
    assert len(big_diff) > 20000

    reordered = order_diff_tests_first(big_diff)
    assert reordered.index("test_limiter.py") < reordered.index("limiter.py")

    store = RunStore(tmp_path / "runs")
    r = _make_run(harness="claude", model="haiku", condition="skill_on", diff=big_diff)
    store.save(r, raw_thread_lines=[], redacted_thread_md="1. Write test")
    payload = _format_candidate_payload(r, store, "redacted-thread")
    assert "def test_ok()" in payload
    assert "+x = 1" in payload


def test_cross_family_routing_and_same_family_detection() -> None:
    r_agy = _make_run(harness="antigravity", model="gemini-4-hydrogen-medium", condition="off")
    r_cla = _make_run(harness="claude", model="haiku", condition="off")
    r_cur = _make_run(harness="cursor", model="claude-haiku-5-5-low", condition="off")

    assert model_family("gemini-4-hydrogen-medium") == "gemini"
    assert model_family("claude-haiku-5-5-low") == "claude"

    jt_agy, self_agy = resolve_judge_target("cross-family", r_agy)
    assert jt_agy.harness == "claude" and jt_agy.model == "haiku" and self_agy is False

    jt_cla, self_cla = resolve_judge_target("cross-family", r_cla)
    assert jt_cla.harness == "antigravity" and "hydrogen" in jt_cla.model and self_cla is False

    jt_cur, self_cur = resolve_judge_target("cross-family", r_cur)
    assert jt_cur.harness == "antigravity" and self_cur is False

    # Same-family explicit judge must be flagged is_self=True
    _, flagged = resolve_judge_target("antigravity:gemini-4-hydrogen-high", r_agy)
    assert flagged is True


def test_fastapi_endpoints_blind_queue_and_live_kappa(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    labels_path = tmp_path / "labels" / "hand_labels.jsonl"
    store = RunStore(runs_dir)

    ra = _make_run(
        harness="claude",
        model="haiku",
        condition="off",
        diff="diff --git a/a.py b/a.py\n+a=1\ndiff --git a/test_a.py b/test_a.py\n+def test_a(): pass\n",
    )
    rb = _make_run(
        harness="claude",
        model="haiku",
        condition="skill_on",
        diff="diff --git a/a.py b/a.py\n+a=2\ndiff --git a/test_a.py b/test_a.py\n+def test_b(): pass\n",
    )
    rc = _make_run(harness="claude", model="haiku", condition="rule_on", diff="diff --git a/a.py b/a.py\n+a=3\n")
    for r in (ra, rb, rc):
        store.save(r, raw_thread_lines=[], redacted_thread_md="1. Write test\n2. Run pytest")

    # Only (ra, rb) has a non-self judge result; (ra, rc) is unjudged and must NOT enter label queue
    pid_judged = make_pair_id("skill_vs_off", ra, rb)
    store.save_judge(
        JudgePairResult(
            pair_id=pid_judged,
            comparison="skill_vs_off",
            harness="claude",
            model="haiku",
            case_id="rate_limiter",
            repeat=0,
            cond_a="off",
            cond_b="skill_on",
            run_id_a=ra.run_id,
            run_id_b=rb.run_id,
            judge_harness="antigravity",
            judge_model="gemini-4-hydrogen-low",
            is_self_judge=False,
            order_ab_winner="b",
            order_ba_winner="b",
            agreed_winner="b",
            mean_rubric_a=1.2,
            mean_rubric_b=1.9,
            rationale="B has cleaner seam tests.",
        )
    )

    app = create_app(
        runs_dir=runs_dir,
        labels_path=labels_path,
        web_dist_dir=tmp_path / "missing_dist",
        artifacts_dir=tmp_path / "artifacts",
    )
    client = TestClient(app)

    assert client.get("/api/health").json()["runs_count"] == 3
    data_resp = client.get("/api/data")
    assert data_resp.status_code == 200
    assert data_resp.json()["outcome_artifacts"] == ["tdd"]

    run_resp = client.get(f"/api/run/{ra.cache_key}")
    assert run_resp.status_code == 200
    assert run_resp.json()["tests_first_diff"].index("test_a.py") < run_resp.json()["tests_first_diff"].index("a.py")

    q_resp = client.get("/api/label-queue")
    assert q_resp.status_code == 200
    q_data = q_resp.json()
    assert q_data["total_judged_pairs"] == 1
    token = pair_token(pid_judged)
    assert q_data["items"][0]["pair_id"] == token
    assert pid_judged not in json.dumps(q_data)
    detail = client.get(f"/api/label-queue/{token}").json()
    # Verify strict blinding: no condition/harness/model leaked in payload fields
    raw_item_str = json.dumps({k: v for k, v in detail.items() if k != "pair_id"})
    for secret in ("cond_a", "cond_b", "skill_on", "rule_on", "claude", "haiku", "hidden_"):
        assert secret not in raw_item_str

    post_resp = client.post(
        "/api/labels",
        json={"pair_id": token, "chosen_option": "1", "notes": "looks better"},
    )
    assert post_resp.status_code == 200
    assert post_resp.json()["labeled_count"] == 1
    assert post_resp.json()["kappa"]["n"] == 1

    del_resp = client.delete(f"/api/labels/{token}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert del_resp.json()["labeled_count"] == 0


def test_stratified_label_queue_balances_harnesses(tmp_path: Path) -> None:
    from skillcheck.judge import stratify_matched_pairs

    runs_dir = tmp_path / "runs"
    labels_path = tmp_path / "labels" / "hand_labels.jsonl"
    store = RunStore(runs_dir)

    pair_to_harness: dict[str, str] = {}
    for h in ("antigravity", "claude", "cursor"):
        for cid in ("c1", "c2", "c3", "c4"):
            for rep in (0, 1):
                ra = _make_run(harness=h, model="m", condition="off", case_id=cid, repeat=rep, diff="a")
                rb = _make_run(harness=h, model="m", condition="skill_on", case_id=cid, repeat=rep, diff="b")
                rc = _make_run(harness=h, model="m", condition="rule_on", case_id=cid, repeat=rep, diff="c")
                for r in (ra, rb, rc):
                    store.save(r, raw_thread_lines=[], redacted_thread_md="1. Write test")
                for comp, x, y in (("skill_vs_off", ra, rb), ("rule_vs_off", ra, rc), ("rule_vs_skill", rb, rc)):
                    pid = make_pair_id(comp, x, y)
                    pair_to_harness[pair_token(pid)] = h
                    store.save_judge(
                        JudgePairResult(
                            pair_id=pid,
                            comparison=comp,  # type: ignore[arg-type]
                            harness=h,
                            model="m",
                            case_id=cid,
                            repeat=rep,
                            cond_a=x.condition,
                            cond_b=y.condition,
                            run_id_a=x.run_id,
                            run_id_b=y.run_id,
                            judge_harness="antigravity",
                            judge_model="gemini-4-hydrogen-low",
                            is_self_judge=False,
                            order_ab_winner="b",
                            order_ba_winner="b",
                            agreed_winner="b",
                            mean_rubric_a=1.0,
                            mean_rubric_b=2.0,
                            rationale="ok",
                        )
                    )

    app = create_app(
        runs_dir=runs_dir,
        labels_path=labels_path,
        web_dist_dir=tmp_path / "missing_dist",
        artifacts_dir=tmp_path / "artifacts",
    )
    client = TestClient(app)
    q = client.get("/api/label-queue").json()
    assert q["total_judged_pairs"] == 72
    assert q["kappa_unlocked"] is False

    first30 = [pair_to_harness[it["pair_id"]] for it in q["items"][:30]]
    assert first30.count("antigravity") == 10
    assert first30.count("claude") == 10
    assert first30.count("cursor") == 10
    assert len(stratify_matched_pairs([])) == 0


def test_cli_check_exit_codes_and_missed_diagnostics(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from skillcheck.cli import main as cli_main
    from skillcheck.stats import summarize_trigger_suite

    runs_dir = tmp_path / "runs"
    store = RunStore(runs_dir)

    art_dir = tmp_path / "artifacts" / "skills" / "tdd"
    art_dir.mkdir(parents=True)
    (art_dir / "SKILL.md").write_text(
        "---\nname: tdd\ndescription: Write failing tests first.\n---\nBody\n",
        encoding="utf-8",
    )

    for idx, (expect, cls) in enumerate([(True, "ours"), (True, "none"), (False, "none")]):
        r = RunResult(
            run_id=f"trig-{idx}",
            cache_key=f"ck-trig-{idx}",
            harness="claude",
            harness_version="1.0",
            requested_model="haiku",
            resolved_model="haiku",
            model_tier="small",
            artifact_name="tdd",
            artifact_kind="skill",
            condition="skill_on",
            mode="trigger",
            case_id=f"q_{idx}",
            repeat=0,
            prompt=f"Prompt {idx}",
            expect_trigger=expect,
            trigger_class=cls,  # type: ignore[arg-type]
        )
        store.save(r, raw_thread_lines=[], redacted_thread_md="1. Read README.md")

    rows = summarize_trigger_suite(store.list_runs(), store=store, artifacts_dir=tmp_path / "artifacts")
    assert len(rows) == 1
    assert rows[0]["skill_description"] == "Write failing tests first."
    missed_q = next(q for q in rows[0]["queries"] if q["case_id"] == "q_1")
    assert len(missed_q["missed_examples"]) == 1
    assert "Read README.md" in missed_q["missed_examples"][0]["what_it_did"]

    runner = CliRunner()
    fail_res = runner.invoke(cli_main, ["check", "--runs-dir", str(runs_dir), "--min-recall", "0.8"])
    assert fail_res.exit_code == 1
    assert "[FAIL]" in fail_res.output

    pass_res = runner.invoke(cli_main, ["check", "--runs-dir", str(runs_dir), "--min-recall", "0.5"])
    assert pass_res.exit_code == 0
    assert "[PASS]" in pass_res.output


def test_sanitize_for_report_preserves_pytest_decorators_and_scrubs_pii() -> None:
    from skillcheck.dashboard import sanitize_for_report

    diff_snippet = "+@pytest.mark.parametrize('x', [1, 2])\n+def test_fn(x): assert x > 0"
    assert sanitize_for_report(diff_snippet) == diff_snippet

    home_user = Path.home().name
    dirty = f"Path /Users/jane.doe/project email jane.doe@example.com path /Users/{home_user}/x"
    cleaned = sanitize_for_report(dirty)
    assert "/Users/jane.doe" not in cleaned
    assert "jane.doe@example.com" not in cleaned
    if len(home_user) >= 4:
        assert home_user not in cleaned


def test_summarize_outcomes_primary_metric_fallback_and_judge_pairing() -> None:
    from skillcheck.models import DeterministicScore, JudgePairResult, TraceScore
    from skillcheck.stats import summarize_outcomes

    def make_run(cond: str, cid: str) -> RunResult:
        return RunResult(
            run_id=f"{cond}-{cid}",
            cache_key=f"ck-{cond}-{cid}",
            harness="claude",
            harness_version="1.0",
            requested_model="haiku",
            resolved_model="haiku",
            model_tier="small",
            artifact_name="code-review" if cond != "off" else "off",
            artifact_kind="rule" if cond == "rule_on" else "skill",
            condition=cond,  # type: ignore[arg-type]
            mode="outcome",
            case_id=cid,
            repeat=0,
            prompt="Review this PR",
            deterministic=DeterministicScore(hidden_passed=1, hidden_total=1, hidden_pass_rate=1.0, hidden_tests_pass=True),
        )

    runs = [make_run(cond, cid) for cid in ("c1", "c2") for cond in ("off", "skill_on", "rule_on")]

    # No trace, no judge -> hidden_pass fallback
    res_hidden = summarize_outcomes(runs, [])
    assert res_hidden["primary_metric"] == "hidden_pass"

    # Cross-family pairs + one poisoned self-judge pair
    judge_pairs = [
        JudgePairResult(
            pair_id="p-sk-1", comparison="skill_vs_off", harness="claude", model="haiku",
            case_id="c1", repeat=0, judge_harness="antigravity", judge_model="gemini-4-hydrogen-low",
            is_self_judge=False, run_id_a="off-c1", run_id_b="skill_on-c1",
            cond_a="off", cond_b="skill_on",
            agreed_winner="b", order_ab_winner="b", order_ba_winner="a",
            mean_rubric_a=1.2, mean_rubric_b=1.8, rationale="better",
        ),
        JudgePairResult(
            pair_id="p-sk-2", comparison="skill_vs_off", harness="claude", model="haiku",
            case_id="c2", repeat=0, judge_harness="antigravity", judge_model="gemini-4-hydrogen-low",
            is_self_judge=False, run_id_a="off-c2", run_id_b="skill_on-c2",
            cond_a="off", cond_b="skill_on",
            agreed_winner="tie", order_ab_winner="tie", order_ba_winner="tie",
            mean_rubric_a=1.4, mean_rubric_b=1.6, rationale="close",
        ),
        JudgePairResult(
            pair_id="p-rl-1", comparison="rule_vs_off", harness="claude", model="haiku",
            case_id="c1", repeat=0, judge_harness="antigravity", judge_model="gemini-4-hydrogen-low",
            is_self_judge=False, run_id_a="off-c1", run_id_b="rule_on-c1",
            cond_a="off", cond_b="rule_on",
            agreed_winner="b", order_ab_winner="b", order_ba_winner="a",
            mean_rubric_a=1.6, mean_rubric_b=2.0, rationale="clear",
        ),
        JudgePairResult(
            pair_id="p-self-poison", comparison="skill_vs_off", harness="claude", model="haiku",
            case_id="c1", repeat=0, judge_harness="claude", judge_model="haiku",
            is_self_judge=True, run_id_a="off-c1", run_id_b="skill_on-c1",
            cond_a="off", cond_b="skill_on",
            agreed_winner="b", order_ab_winner="b", order_ba_winner="a",
            mean_rubric_a=0.0, mean_rubric_b=2.0, rationale="self-judge bias",
        ),
    ]

    res_judge = summarize_outcomes(runs, judge_pairs)
    assert res_judge["primary_metric"] == "judge"
    arms = {a["condition"]: a for a in res_judge["arms"]}
    # off arm averages both non-self pairings: (1.2 + 1.4 + 1.6) / 3 = 1.4
    assert arms["off"]["judge_rubric_mean"] == 1.4
    assert arms["off"]["judge_rubric_min"] == 1.2
    assert arms["off"]["judge_rubric_max"] == 1.6
    assert arms["off"]["judge_rubric_q1"] == 1.3
    assert arms["off"]["judge_rubric_q3"] == 1.5
    assert arms["skill_on"]["judge_rubric_mean"] == 1.7
    assert arms["skill_on"]["judge_rubric_min"] == 1.6
    assert arms["skill_on"]["judge_rubric_max"] == 1.8
    assert arms["skill_on"]["judge_rubric_q1"] == 1.65
    assert arms["skill_on"]["judge_rubric_q3"] == 1.75
    assert arms["rule_on"]["judge_rubric_mean"] == 2.0

    ups = {u["treatment"]: u for u in res_judge["uplifts"]}
    assert ups["skill_on"]["off_judge_mean"] == 1.3
    assert ups["skill_on"]["on_judge_mean"] == 1.7
    assert ups["skill_on"]["off_judge_min"] == 1.2
    assert ups["skill_on"]["off_judge_max"] == 1.4
    assert ups["skill_on"]["on_judge_min"] == 1.6
    assert ups["skill_on"]["on_judge_max"] == 1.8
    assert ups["skill_on"]["judge_wins"] == 1  # self-judge win excluded
    assert ups["rule_on"]["off_judge_mean"] == 1.6
    assert ups["rule_on"]["on_judge_mean"] == 2.0

    # With TDD trace present -> trace primary metric
    runs[0].trace = TraceScore(tdd_compliance_score=0.4, test_before_impl=True)
    res_trace = summarize_outcomes(runs, judge_pairs)
    assert res_trace["primary_metric"] == "trace"


def test_effective_cost_backfills_priced_models_and_keeps_unknown_none() -> None:
    from skillcheck.pricing import PricingTable
    from skillcheck.stats import effective_cost_usd

    pt = PricingTable.load()
    gemini_run = RunResult(
        run_id="r-gem",
        cache_key="ck-gem",
        harness="antigravity",
        harness_version="1.0",
        requested_model="gemini-4-hydrogen-medium",
        resolved_model="gemini-4-hydrogen-medium",
        model_tier="small",
        artifact_name="tdd",
        artifact_kind="skill",
        condition="skill_on",
        mode="outcome",
        case_id="c1",
        repeat=0,
        prompt="p",
        tokens_in=10_000,
        tokens_out=2_000,
        thinking_tokens=500,
        cache_read_tokens=20_000,
        headline_cost_usd=None,
    )
    est = effective_cost_usd(gemini_run, pt)
    assert est is not None and est > 0

    unknown_run = gemini_run.model_copy(
        update={"requested_model": "unknown-model-xyz", "resolved_model": "unknown-model-xyz"}
    )
    assert effective_cost_usd(unknown_run, pt) is None


def test_spa_routes_serve_index_html_and_api_404(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><body>skillcheck-spa</body></html>", encoding="utf-8")

    app = create_app(
        runs_dir=tmp_path / "runs",
        labels_path=tmp_path / "labels" / "hand_labels.jsonl",
        web_dist_dir=dist_dir,
        artifacts_dir=tmp_path / "artifacts",
    )
    client = TestClient(app)

    for path in (
        "/",
        "/overview",
        "/benchmark",
        "/coding-benchmark",
        "/explore/triggers",
        "/explore/skill-vs-rule",
        "/explore/runs",
        "/label",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"Expected 200 for {path}, got {resp.status_code}"
        assert "skillcheck-spa" in resp.text

    assert client.get("/api/unknown").status_code == 404
    assert client.get("/api").status_code == 404
