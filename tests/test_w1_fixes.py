"""Regression tests for stats / judge / redactor / planner / generator / labeler / linter fixes."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from skillcheck import judge as judge_mod
from skillcheck.cache import RunStore
from skillcheck.models import (
    BlindingCheckResult,
    DeterministicScore,
    HandLabel,
    JudgePairResult,
    NormalizedEvent,
    RunResult,
)
from skillcheck.redactor import build_redacted_thread, scrub_paths_and_secrets, scrub_text
from skillcheck.stats import (
    cluster_bootstrap_delta_ci,
    cluster_bootstrap_mean_ci,
    cohens_kappa,
    effective_cost_usd,
    select_primary_judge,
    summarize_outcomes,
    summarize_trigger_suite,
    summarize_trust,
)


def mk_run(cond: str = "off", cid: str = "c1", *, art: str = "tdd", effort: str = "medium", rep: int = 0,
           mode: str = "outcome", rate: float = 1.0, **kw: Any) -> RunResult:
    return RunResult(
        run_id=f"{art}-{effort}-{cond}-{cid}-{rep}",
        cache_key=f"ck-{art}-{effort}-{cond}-{cid}-{rep}",
        harness="claude",
        requested_model="haiku",
        effort=effort,  # type: ignore[arg-type]
        artifact_name=art,
        artifact_kind="skill",
        condition=cond,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
        case_id=cid,
        repeat=rep,
        deterministic=DeterministicScore(hidden_pass_rate=rate, hidden_tests_pass=rate >= 1.0),
        **kw,
    )


def mk_jp(pid: str, *, harness: str = "antigravity", model: str = "g", mode: str = "redacted-thread",
          winner: str = "b", self_judge: bool = False, cid: str = "c1", **kw: Any) -> JudgePairResult:
    return JudgePairResult(
        pair_id=pid, comparison="skill_vs_off", harness="claude", model="haiku", case_id=cid, repeat=0,
        cond_a="off", cond_b="skill_on", run_id_a="a", run_id_b="b", judge_harness=harness, judge_model=model,
        judge_input_mode=mode,  # type: ignore[arg-type]
        is_self_judge=self_judge, order_ab_winner=winner, order_ba_winner=winner, agreed_winner=winner, **kw,  # type: ignore[arg-type]
    )


# ---- S1
def test_s1_single_cluster_has_no_ci_and_is_not_clear() -> None:
    assert cluster_bootstrap_mean_ci({"a": [1.0]}) == (1.0, None, None)
    d, lo, hi, ncd = cluster_bootstrap_delta_ci({"a": [0.0]}, {"a": [1.0]})
    assert (d, lo, hi, ncd) == (1.0, None, None, True)


def test_s1_percentile_index_uses_n_minus_one() -> None:
    n = 10
    rng = random.Random(42)
    vals = [0.0, 1.0]
    samples = sorted(sum(vals[rng.randrange(2)] for _ in range(2)) / 2 for _ in range(n))
    _, lo, hi = cluster_bootstrap_mean_ci({"a": [0.0], "b": [1.0]}, n_resamples=n)
    assert (lo, hi) == (samples[int(0.025 * (n - 1))], samples[int(0.975 * (n - 1))])


# ---- S2
def test_s2_matched_pairs_and_arms_split_by_artifact_and_effort() -> None:
    runs = [
        mk_run(c, art=a, effort=e) for a in ("tdd", "review") for e in ("low", "high") for c in ("off", "skill_on")
    ]
    pairs = judge_mod.build_matched_pairs(runs)
    assert len(pairs) == 4
    for _, off, on in pairs:
        assert (off.artifact_name, off.effort) == (on.artifact_name, on.effort)
    out = summarize_outcomes(runs, [])
    assert len(out["arms"]) == 8
    assert len(out["uplifts"]) == 4
    assert {(u["artifact_name"], u["effort"]) for u in out["uplifts"]} == {
        (a, e) for a in ("tdd", "review") for e in ("low", "high")
    }


# ---- S3
def test_s3_single_primary_judge_counts_each_pair_once() -> None:
    jps = [mk_jp("p1"), mk_jp("p2"), mk_jp("p1", model="other-judge"), mk_jp("p3", mode="diff-only"),
           mk_jp("p1", self_judge=True, harness="claude", model="haiku")]
    chosen = select_primary_judge(jps)
    assert [j.pair_id for j in chosen] == ["p1", "p2"]
    runs = [mk_run("off", "c1"), mk_run("skill_on", "c1")]
    jps2 = [mk_jp("p1"), mk_jp("p1", model="zzz"), mk_jp("p2", model="zzz")]
    out = summarize_outcomes(runs, jps2)
    assert out["n_judges"] == {"claude": 2}
    assert out["judge_used"] == {"claude": {"harness": "antigravity", "model": "zzz", "input_mode": "redacted-thread"}}
    up = out["uplifts"][0]
    assert up["judge_wins"] + up["judge_losses"] + up["judge_ties"] == 2
    trust = summarize_trust(runs, jps2, [], [])
    assert trust["n_judges"] == {"claude": 2} and trust["judge_used"]["claude"]["model"] == "zzz"


# ---- S4 / S16
class FakeAdapter:
    def __init__(self, replies: list[Any]) -> None:
        self.replies = list(replies)
        self.calls = 0

    def run_toolless_judge(self, **_: Any) -> Any:
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


GOOD = {
    "winner": "second",
    "first_scores": dict.fromkeys(judge_mod._RUBRIC_AXES, 1),
    "second_scores": dict.fromkeys(judge_mod._RUBRIC_AXES, 2),
    "rationale": "ok",
}


def _judge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replies: list[Any]) -> tuple[RunStore, FakeAdapter, Any]:
    store = RunStore(tmp_path / "runs")
    ad = FakeAdapter(replies)
    monkeypatch.setattr(judge_mod, "get_adapter", lambda _h: ad)
    off, on = mk_run("off"), mk_run("skill_on")
    call = lambda: judge_mod.judge_pair(  # noqa: E731
        comparison="skill_vs_off", run_a=off, run_b=on, case_spec=None, store=store,
        judge_spec="antigravity:gemini-x", input_mode="diff-only",
    )
    return store, ad, call


@pytest.mark.parametrize(
    "bad",
    [
        "not a dict",
        {**GOOD, "winner": "banana"},
        {**GOOD, "first_scores": {}},
        {**GOOD, "second_scores": {**GOOD["second_scores"], "minimal_scope": 7}},
        {**GOOD, "first_scores": {**GOOD["first_scores"], "seam_behavior": "high"}},
    ],
)
def test_s4_invalid_judge_reply_raises_and_is_not_cached(tmp_path, monkeypatch, bad) -> None:  # noqa: ANN001
    store, ad, call = _judge(tmp_path, monkeypatch, [bad, bad])
    with pytest.raises(judge_mod.JudgeError):
        call()
    assert ad.calls == 2  # retried once
    assert store.list_judge_results() == []


def test_s4_valid_reply_after_one_bad_retry(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    _, ad, call = _judge(tmp_path, monkeypatch, [{"winner": "x"}, GOOD, {**GOOD, "winner": "first"}])
    res = call()
    assert res.agreed_winner == "b" and res.mean_rubric_b == 1.5


def test_s16_unknown_family_is_not_self_judge() -> None:
    run = mk_run()
    _, is_self = judge_mod.resolve_judge_target("antigravity:mystery-1", run)
    assert is_self is False
    _, is_self = judge_mod.resolve_judge_target("claude:sonnet", run)
    assert is_self is True
    _, is_self = judge_mod.resolve_judge_target("claude:haiku", mk_run())
    assert is_self is True


# ---- S5
def test_s5_kappa_degenerate_low_n_and_mismatch() -> None:
    k = cohens_kappa(["a"] * 5, ["a"] * 5)
    assert k["kappa"] is None and k["status"] == "undefined" and k["low_n"] is True
    assert cohens_kappa(["a", "b"] * 6, ["a", "b"] * 6)["low_n"] is False
    with pytest.raises(ValueError):
        cohens_kappa(["a"], ["a", "b"])


# ---- S6
def _bres(pid: str, guess: str, true: str = "b") -> BlindingCheckResult:
    return BlindingCheckResult(pair_id=pid, true_on_side=true, guessed_on_side=guess, correct=guess == true,  # type: ignore[arg-type]
                               judge_harness="antigravity", judge_model="g")


def test_s6_trust_blinding_uses_decisive_guesses_and_wilson() -> None:
    few = [_bres(f"p{i}", "b" if i % 2 else "a") for i in range(4)]
    assert summarize_trust([], [], few, [])["blinding"]["status"] == "inconclusive"
    unsure = [_bres(f"u{i}", "unsure") for i in range(20)] + [_bres(f"w{i}", "a") for i in range(10)]
    b = summarize_trust([], [], unsure, [])["blinding"]
    assert (b["n_unsure"], b["n_decisive"], b["accuracy"]) == (20, 10, 0.0) and b["status"] == "clean"
    many = [_bres(f"p{i}", "b") for i in range(30)]
    assert summarize_trust([], [], many, [])["blinding"]["status"] == "warning"


def test_s6_audit_skips_done_pairs_and_counts_failures(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    store = RunStore(tmp_path / "runs")
    pairs = [("skill_vs_off", mk_run("off", f"c{i}"), mk_run("skill_on", f"c{i}")) for i in range(3)]
    ans = {"guessed_with_instructions": "unsure", "confidence": "low", "reason": "r"}
    ad = FakeAdapter([ans, RuntimeError("boom"), ans])
    monkeypatch.setattr(judge_mod, "get_adapter", lambda _h: ad)
    failed: list[str] = []
    res = judge_mod.run_blinding_audit(pairs=pairs, store=store, judge_spec="antigravity:g", sample_n=3, failures=failed)
    assert len(res) == 2 and len(failed) == 1
    ad2 = FakeAdapter([ans])
    monkeypatch.setattr(judge_mod, "get_adapter", lambda _h: ad2)
    res2 = judge_mod.run_blinding_audit(pairs=pairs, store=store, judge_spec="antigravity:g", sample_n=3)
    assert ad2.calls == 1 and len(res2) == 3  # only the failed pair is re-asked


# ---- S9 / S10 / S11 / S17 / S18
class SpyPricing:
    def __init__(self) -> None:
        self.models: list[str] = []
        self.thinking_flags: list[bool] = []

    def estimate_cost_usd(self, model: str, **kw: Any) -> float | None:
        self.models.append(model)
        self.thinking_flags.append(kw["thinking_included_in_output"])
        return 1.5 if model == "resolved-x" else None


def test_s9_cost_tries_requested_then_resolved_and_flags_claude_thinking() -> None:
    spy = SpyPricing()
    r = mk_run(resolved_model="resolved-x")
    assert effective_cost_usd(r, spy) == 1.5  # type: ignore[arg-type]
    assert spy.models == ["haiku", "resolved-x"] and spy.thinking_flags == [True, True]


def test_s10_turn1_tax_ignores_none_and_reports_n() -> None:
    runs = [mk_run("off", "c1", turn_1_input_tokens=100), mk_run("off", "c2"),
            mk_run("skill_on", "c1", turn_1_input_tokens=150), mk_run("skill_on", "c2")]
    up = summarize_outcomes(runs, [])["uplifts"][0]
    assert up["turn1_context_tax_tokens"] == 50 and (up["turn1_n_off"], up["turn1_n_on"]) == (1, 1)


def test_s11_report_text_is_computed_from_runs() -> None:
    runs = [mk_run(c, f"c{i}", rep=r) for c in ("off", "skill_on") for i in range(4) for r in range(2)]
    trust = summarize_trust(runs, [], [], [])
    assert "4 cases" in trust["power_note"] and "2 repeats" in trust["power_note"]
    blob = str(trust["isolation_audit_by_harness"]) + trust["power_note"]
    for banned in ("Semgrep", "66 skills", "5 MCPs", "A&M"):
        assert banned not in blob
    assert "claude" in trust["isolation_audit_by_harness"]


def test_s17_trigger_excludes_leaks_and_uses_strict_majority() -> None:
    def trig(cid: str, rep: int, cls: str, **kw: Any) -> RunResult:
        return mk_run("skill_on", cid, rep=rep, mode="trigger", expect_trigger=True, trigger_class=cls, **kw)

    runs = [trig("q1", 0, "ours"), trig("q1", 1, "none"),  # 1 of 2: not a majority
            trig("q2", 0, "ours"), trig("q2", 1, "none", leakage_error=True),
            trig("q3", 0, "none", exit_code=1)]
    row = summarize_trigger_suite(runs, pricing=None)[0]  # type: ignore[arg-type]
    assert row["n_failed"] == 1 and row["n_excluded"] == 1
    assert row["recall_wilson_maj"][0] < 0.5 and row["total_runs"] == 3
    assert row["majority_rule"]


def test_s18_uplift_rows_show_dropped_cases() -> None:
    runs = [mk_run("off", "c1"), mk_run("off", "c2"), mk_run("skill_on", "c1"), mk_run("skill_on", "c3")]
    up = summarize_outcomes(runs, [])["uplifts"][0]
    assert (up["n_shared"], up["n_dropped_off"], up["n_dropped_on"]) == (1, 1, 1)
    assert up["no_clear_difference"] is True and up["too_few_cases"] is True


# ---- S12 / S13 / S14
def test_scrub_paths_and_secrets_covers_users_tokens_and_workspace_roots() -> None:
    raw = (
        r"/home/alice/x C:\Users\bob\x mail me@corp.com sk-ant-abc123 Bearer abcdefgh12345 AKIAABCDEFGHIJKLMNOP "
        "ghp_" + "a" * 30 + " /tmp/pytest-of-carol/pytest-0/t /var/folders/ab/cdef/T/skc_run123/repo/a.py "
        "/tmp/skillcheck-9/ws/b.py"
    )
    out = scrub_paths_and_secrets(raw)
    for leak in ("alice", "bob", "me@corp", "sk-ant-abc", "abcdefgh12345", "AKIA", "ghp_", "carol", "skc_run123", "skillcheck-9"):
        assert leak not in out
    assert "<ws>/repo/a.py" in out


def test_scrub_paths_and_secrets_leaves_code_and_harness_words() -> None:
    code = "+@pytest.mark.parametrize('x', [1])\n+cursor = claude_client.gemini()"
    assert scrub_paths_and_secrets(code) == code
    assert "[agent]" in scrub_text("ran with cursor and gemini")


def test_judge_payload_diff_keeps_code_words_and_scrubs_paths(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "runs")
    r = mk_run("skill_on", git_diff="+cursor = claude_client.gemini()  # /home/alice/x")
    payload = judge_mod._format_candidate_payload(r, store, "diff-only")
    assert "cursor = claude_client.gemini()" in payload and "alice" not in payload


def test_redacted_thread_drops_paired_result_and_bare_artifact_name() -> None:
    def ev(seq: int, kind: str, **kw: Any) -> NormalizedEvent:
        return NormalizedEvent(seq=seq, kind=kind, **kw)  # type: ignore[arg-type]

    events = [
        ev(1, "tool_call", tool_name="shellToolCall", tool_input={"command": "cat .claude/skills/tdd/SKILL.md"}),
        ev(2, "tool_result", tool_name="shellToolCall", tool_exit_code=0, tool_output_preview="SECRET_SKILL_BODY"),
        ev(3, "tool_call", tool_name="Bash", tool_input={"command": "ls"}),
        ev(4, "tool_result", tool_name="Bash", tool_exit_code=0, tool_output_preview="ok.py"),
        ev(5, "assistant_text", text="Per my instructions I will use tdd here"),
    ]
    out = build_redacted_thread(mk_run("skill_on", events=events))
    assert "SECRET_SKILL_BODY" not in out and "ok.py" in out
    assert "tdd" not in out.lower() and "per my instructions" not in out.lower()


# ---- S15
def test_s15_diff_truncation_is_per_file_with_marker(tmp_path: Path) -> None:
    big_test = "diff --git a/test_x.py b/test_x.py\n" + "+t\n" * 40000
    impl = "diff --git a/impl.py b/impl.py\n+def f(): return 1\n"
    r = mk_run("skill_on", git_diff=impl + big_test)
    out = judge_mod._format_candidate_payload(r, RunStore(tmp_path / "runs"), "diff-only")
    assert "[diff truncated]" in out and "+def f(): return 1" in out
    assert out.index("test_x.py") < out.index("impl.py")  # tests first
    assert len(out) < 36000


# ---- S19
def test_s19_linter_hash_builtins_dmi_limits_and_fenced_links(tmp_path: Path) -> None:
    from skillcheck.linter import find_builtin_collisions, hash_path, lint_artifact

    d = tmp_path / "s"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: Bad_Name\ndescription: " + "x" * 1100 +
                                "\ndisable-model-invocation: \"false\"\n---\n```\n[l](missing.md)\n```\n")
    h1 = hash_path(d)
    (d / ".DS_Store").write_bytes(b"junk")
    (d / "__pycache__").mkdir()
    (d / "__pycache__" / "x.pyc").write_bytes(b"1")
    assert hash_path(d) == h1
    rep = lint_artifact(d)
    codes = {f.code for f in rep.findings}
    assert {"WARN_INVALID_NAME", "WARN_LONG_DESCRIPTION"} <= codes
    assert "WARN_DMI_ENABLED" not in codes and "WARN_BROKEN_LINK" not in codes
    assert find_builtin_collisions("debugging-tools") == []
    assert find_builtin_collisions("bug-triage") != []
    assert find_builtin_collisions("security-review")


# ---- S22
def _label_store(tmp_path: Path) -> RunStore:
    store = RunStore(tmp_path / "runs")
    for cid in ("c1", "c2"):
        for cond in ("off", "skill_on"):
            store.save(mk_run(cond, cid, rate=0.37), raw_thread_lines=[], redacted_thread_md="t")
    return store


def test_s22_labeler_hides_pass_rate_warns_and_counts_only_available(tmp_path, capsys, monkeypatch) -> None:  # noqa: ANN001
    import click

    from skillcheck.labeler import run_labeling_session
    from skillcheck.cache import upsert_hand_label

    store = _label_store(tmp_path)
    labels = tmp_path / "labels.json"
    upsert_hand_label(labels, HandLabel(pair_id="stale-pair-from-other-run", human_winner="a"))
    monkeypatch.setattr(click, "prompt", lambda *a, **k: "q")
    run_labeling_session(store=store, labels_path=labels, sample_n=1, only_judged=True, seed=1)
    cap = capsys.readouterr()
    assert "37%" not in cap.out and "hidden tests" not in cap.out
    assert "no judged pairs" in cap.err.lower()
    assert "1 to label" in cap.out  # stale label does not consume the quota


# ---- S23
def test_s23_planner_validation_and_computed_notes() -> None:
    from skillcheck.planner import build_power_table

    for kw in ({"baseline": 0.0}, {"baseline": 1.0}, {"cases": 0}, {"repeats": 0}):
        with pytest.raises(ValueError):
            build_power_table(**kw)
    for row in build_power_table():
        assert f"{row.mde_80_power_pct:.0f} pp" in row.note
        assert "~30 pp" not in row.note


def _fake_gen(monkeypatch: pytest.MonkeyPatch, queries: Any) -> None:
    import skillcheck.generator as gen

    class A:
        def run_toolless_judge(self, **_: Any) -> Any:
            return {"queries": queries}

    monkeypatch.setattr(gen, "get_adapter", lambda _h: A())


def _skill(tmp_path: Path, body: str = "Do things.") -> Path:
    d = tmp_path / "my-skill"
    d.mkdir()
    (d / "SKILL.md").write_text(f"---\nname: my-skill\ndescription: A skill that does useful things for tests.\n---\n{body}\n")
    return d


def _queries(n_pos: int = 6, n_neg: int = 6, pos_prefix: str = "fix the flaky login test") -> list[dict]:
    return [{"id": f"p{i}", "expect_trigger": True, "category": "c", "prompt": f"{pos_prefix} {i}"} for i in range(n_pos)] + [
        {"id": f"n{i}", "expect_trigger": False, "category": "c", "prompt": f"explain thing {i}"} for i in range(n_neg)
    ]


def test_s23_generator_validates_output_and_refuses_overwrite(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from skillcheck.generator import generate_trigger_yaml

    skill, out = _skill(tmp_path), tmp_path / "out.yaml"
    _fake_gen(monkeypatch, _queries())
    generate_trigger_yaml(skill, out)
    with pytest.raises(FileExistsError):
        generate_trigger_yaml(skill, out)
    generate_trigger_yaml(skill, out, overwrite=True)

    for bad in (_queries(5, 7), _queries(pos_prefix="use my-skill to"), _queries()[:-1] + [{"id": "p0", "expect_trigger": False, "category": "c", "prompt": "x"}], None):
        _fake_gen(monkeypatch, bad)
        bad_out = tmp_path / "bad.yaml"
        with pytest.raises(Exception):  # noqa: B017
            generate_trigger_yaml(skill, bad_out)
        assert not bad_out.exists()


def test_s23_generator_rejects_oversized_skill(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from skillcheck.generator import generate_trigger_yaml

    _fake_gen(monkeypatch, _queries())
    with pytest.raises(ValueError, match="truncated"):
        generate_trigger_yaml(_skill(tmp_path, "x" * 25000), tmp_path / "o.yaml")


# ---- regressions: rule variant grouping, per-harness judge
def _mk(cond: str, art: str, harness: str, cid: str = "c1") -> RunResult:
    r = mk_run(cond, cid, art=art)
    return r.model_copy(update={"harness": harness, "run_id": f"{harness}-{art}-{cond}-{cid}", "cache_key": f"{harness}-{art}-{cond}-{cid}"})


def test_rule_variant_groups_with_its_skill_but_skills_stay_apart() -> None:
    runs = [_mk("off", "tdd", "claude"), _mk("skill_on", "tdd", "claude"), _mk("rule_on", "tdd-rule", "claude"),
            _mk("off", "other", "claude"), _mk("skill_on", "other", "claude")]
    kinds = sorted((c, off.artifact_name, on.artifact_name) for c, off, on in judge_mod.build_matched_pairs(runs))
    assert ("rule_vs_off", "tdd", "tdd-rule") in kinds and ("rule_vs_skill", "tdd", "tdd-rule") in kinds
    assert ("skill_vs_off", "other", "other") in kinds and len(kinds) == 4
    ups = summarize_outcomes(runs, [])["uplifts"]
    assert sorted((u["artifact_name"], u["treatment"]) for u in ups) == [
        ("other", "skill_on"), ("tdd", "rule_on"), ("tdd", "skill_on")]


def test_primary_judge_is_chosen_per_harness() -> None:
    def jp(pid: str, harness: str, judge: str) -> JudgePairResult:
        return mk_jp(pid, harness=judge, model="m").model_copy(update={"harness": harness})

    jps = [jp("a1", "claude", "antigravity"), jp("a2", "claude", "antigravity"),
           jp("b1", "antigravity", "claude")]
    assert [j.pair_id for j in select_primary_judge(jps)] == ["a1", "a2", "b1"]
    info = summarize_trust([], jps, [], [])
    assert set(info["judge_used"]) == {"claude", "antigravity"}
