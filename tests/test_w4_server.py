"""Server API contract: opaque tokens, blinding, label mapping, caching, host check, failure paths."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skillcheck.cache import RunStore
from skillcheck.judge import make_pair_id
from skillcheck.models import DeterministicScore, JudgePairResult, RunResult, TraceScore
from skillcheck.server import TARGET_SAMPLE, create_app, is_pair_swapped, pair_token


def _run(cond: str, case: str, *, diff: str = "", timeline: list | None = None, repeat: int = 0) -> RunResult:
    return RunResult(
        run_id=f"run-{cond}-{case}-{repeat}",
        cache_key=f"ck-{cond}-{case}-{repeat}",
        harness="claude",
        requested_model="haiku",
        resolved_model="claude-haiku-x",
        artifact_name="tdd",
        artifact_kind="skill",
        condition=cond,  # type: ignore[arg-type]
        mode="outcome",
        case_id=case,
        repeat=repeat,
        prompt="Implement it.",
        git_diff=diff or f"diff --git a/a.py b/a.py\n+# {cond}-{case}\n",
        deterministic=DeterministicScore(hidden_passed_count=3, hidden_total_count=4, hidden_pass_rate=0.75),
        trace=TraceScore(timeline=timeline or []),
    )


def _seed(root: Path, cases: list[str], *, thread: str = "1. Write test", timeline: list | None = None):
    """Judged off/skill_on pair per case (judge always says b). Returns {case: (pair_id, run_off, run_on)}."""
    store = RunStore(root / "runs")
    out = {}
    for c in cases:
        ra, rb = _run("off", c, timeline=timeline), _run("skill_on", c, timeline=timeline)
        for r in (ra, rb):
            store.save(r, raw_thread_lines=[], redacted_thread_md=thread)
        pid = make_pair_id("skill_vs_off", ra, rb)
        store.save_judge(
            JudgePairResult(
                pair_id=pid, comparison="skill_vs_off", harness="claude", model="haiku", case_id=c, repeat=0,
                cond_a="off", cond_b="skill_on", run_id_a=ra.run_id, run_id_b=rb.run_id,
                judge_harness="antigravity", judge_model="g", order_ab_winner="b", order_ba_winner="b",
                agreed_winner="b",
            )
        )
        out[c] = (pid, ra, rb)
    return out


def _client(root: Path, **kw) -> TestClient:
    return TestClient(
        create_app(
            runs_dir=root / "runs",
            labels_path=root / "labels" / "h.jsonl",
            web_dist_dir=root / "nodist",
            artifacts_dir=root / "artifacts",
            **kw,
        )
    )


def _labels(root: Path) -> list[dict]:
    p = root / "labels" / "h.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def test_queue_is_light_and_tokens_are_opaque(tmp_path: Path) -> None:
    seeded = _seed(tmp_path, ["c0", "c1"])
    q = _client(tmp_path).get("/api/label-queue").json()
    assert set(q) == {"total_judged_pairs", "labeled_count", "target_sample", "kappa_unlocked", "kappa", "items"}
    assert q["target_sample"] == TARGET_SAMPLE == 30
    for it in q["items"]:
        assert set(it) == {"pair_id", "case_id", "existing_label"}
    raw = json.dumps(q)
    for pid, _, _ in seeded.values():
        assert pid not in raw
    assert {it["pair_id"] for it in q["items"]} == {pair_token(p) for p, _, _ in seeded.values()}


def test_swap_mapping_both_orders_and_kappa(tmp_path: Path) -> None:
    cases = [f"c{i}" for i in range(12)]
    seeded = _seed(tmp_path, cases)
    swapped = next(c for c in cases if is_pair_swapped(seeded[c][0]))
    plain = next(c for c in cases if not is_pair_swapped(seeded[c][0]))
    client = _client(tmp_path)

    for case, expect_opt1_is_on in ((plain, False), (swapped, True)):
        pid, ra, rb = seeded[case]
        tok = pair_token(pid)
        d = client.get(f"/api/label-queue/{tok}").json()
        assert set(d) == {"pair_id", "case_id", "prompt", "option_1", "option_2", "existing_label"}
        on_marker, off_marker = f"skill_on-{case}", f"off-{case}"
        opt1 = d["option_1"]["tests_first_diff"]
        assert (on_marker in opt1) is expect_opt1_is_on and (off_marker in opt1) is not expect_opt1_is_on
        # The human picks the skill_on side, whichever option shows it; judge also said b.
        pick = "1" if expect_opt1_is_on else "2"
        r = client.post("/api/labels", json={"pair_id": tok, "chosen_option": pick})
        assert r.status_code == 200 and r.json()["pair_id"] == tok
        assert client.get(f"/api/label-queue/{tok}").json()["existing_label"]["chosen_option"] == pick

    stored = {x["pair_id"]: x["human_winner"] for x in _labels(tmp_path)}
    assert stored == {seeded[plain][0]: "b", seeded[swapped][0]: "b"}
    body = r.json()
    assert body["labeled_count"] == 2 and body["kappa"]["n"] == 2 and body["kappa"]["raw_agreement"] == 1.0
    # picking option "1" on the plain pair stores "a"; on the swapped pair stores "b" for the same click
    client.post("/api/labels", json={"pair_id": pair_token(seeded[plain][0]), "chosen_option": "1"})
    client.post("/api/labels", json={"pair_id": pair_token(seeded[swapped][0]), "chosen_option": "1"})
    stored = {x["pair_id"]: x["human_winner"] for x in _labels(tmp_path)}
    assert stored == {seeded[plain][0]: "a", seeded[swapped][0]: "b"}


def test_failure_paths(tmp_path: Path) -> None:
    seeded = _seed(tmp_path, ["c0"])
    tok = pair_token(seeded["c0"][0])
    client = _client(tmp_path)
    assert client.get("/api/label-queue/nope").status_code == 404
    assert client.post("/api/labels", json={"pair_id": "nope", "chosen_option": "1"}).status_code == 404
    assert client.post("/api/labels", json={"pair_id": tok, "chosen_option": "3"}).status_code == 422
    assert client.post("/api/labels", json={"pair_id": tok, "chosen_option": "1", "notes": "x" * 501}).status_code == 422
    assert client.delete("/api/labels/nope").status_code == 404
    assert client.delete(f"/api/labels/{tok}").status_code == 404  # known pair, no label yet
    assert not (tmp_path / "labels" / "h.jsonl").exists()  # no orphan written
    assert client.get("/api/run/does-not-exist").status_code == 404
    assert client.get("/api/run/..").status_code == 404
    assert client.get("/api/run/%2e%2e").status_code == 404


def test_corrupt_labels_file_and_orphans_are_tolerated(tmp_path: Path) -> None:
    seeded = _seed(tmp_path, ["c0"])
    (tmp_path / "labels").mkdir()
    good = {"pair_id": seeded["c0"][0], "human_winner": "b"}
    orphan = {"pair_id": "skill_vs_off_claude_old_r0_deadbeef", "human_winner": "a"}
    (tmp_path / "labels" / "h.jsonl").write_text(f"not json\n{json.dumps(good)}\n{json.dumps(orphan)}\n{{bad")
    client = _client(tmp_path)
    q = client.get("/api/label-queue")
    assert q.status_code == 200
    assert q.json()["labeled_count"] == 1  # orphan not counted
    assert client.get("/api/data").status_code == 200


def test_blind_option_strips_leaks(tmp_path: Path) -> None:
    thread = "\n".join(
        [
            "1. Write the failing test",
            "2. Skill(tdd)",
            "3. Read .cursor/rules/tdd.mdc",
            "4. Read GEMINI.md",
            "5. cat ~/.gemini/x",
            "6. cat .cursorrules",
            "7. Following the tdd skill, add the test",
            "8. Run pytest",
        ]
    )
    timeline = [
        {"label": "Edit file: a.py", "status": "impl", "secret": "SECRETVAL"},
        {"label": "Load skill: tdd", "status": "info"},
        {"label": "Read .cursor/rules/tdd.mdc", "status": "info"},
        {"label": "Run: cat GEMINI.md", "status": "info"},
        {"label": "Run: pytest tdd", "status": "info"},
    ]
    seeded = _seed(tmp_path, ["c0"], thread=thread, timeline=timeline)
    d = _client(tmp_path).get(f"/api/label-queue/{pair_token(seeded['c0'][0])}").json()
    raw = json.dumps(d)
    for leak in ("Skill(tdd)", ".mdc", "GEMINI.md", ".gemini", ".cursorrules", "tdd skill", "SECRETVAL", "tdd", "secret"):
        assert leak not in raw, leak
    for opt in (d["option_1"], d["option_2"]):
        assert set(opt) == {"tests_first_diff", "redacted_thread", "timeline"}  # no hidden_* counts
        assert "Write the failing test" in opt["redacted_thread"] and "Run pytest" in opt["redacted_thread"]
        assert opt["timeline"] == [{"label": "Edit file: a.py", "status": "impl"}]


def test_concurrent_label_posts(tmp_path: Path) -> None:
    cases = [f"c{i}" for i in range(20)]
    seeded = _seed(tmp_path, cases)
    app = create_app(
        runs_dir=tmp_path / "runs", labels_path=tmp_path / "labels" / "h.jsonl",
        web_dist_dir=tmp_path / "nodist", artifacts_dir=tmp_path / "artifacts",
    )
    codes: list[int] = []

    def post(c: str) -> None:
        codes.append(
            TestClient(app).post("/api/labels", json={"pair_id": pair_token(seeded[c][0]), "chosen_option": "1"}).status_code
        )

    ts = [threading.Thread(target=post, args=(c,)) for c in cases]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes == [200] * 20
    assert len(_labels(tmp_path)) == 20


def test_data_is_cached_by_signature_and_has_new_fields(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import skillcheck.server as srv

    seeded = _seed(tmp_path, ["c0"])
    calls = []
    real = srv.build_report_payload
    monkeypatch.setattr(srv, "build_report_payload", lambda **kw: calls.append(1) or real(**kw))
    client = _client(tmp_path)
    d = client.get("/api/data").json()
    client.get("/api/data")
    assert len(calls) == 1
    ev = d["evidence"][0]
    assert ev["resolved_model"] == "claude-haiku-x" and ev["effort"] == "medium"
    assert d["outcome_artifacts"] == ["tdd"]
    client.post("/api/labels", json={"pair_id": pair_token(seeded["c0"][0]), "chosen_option": "tie"})
    client.get("/api/data")
    assert len(calls) == 2  # labels file changed


def test_trusted_host_and_docs_disabled(tmp_path: Path) -> None:
    _seed(tmp_path, ["c0"])
    app_kw = dict(runs_dir=tmp_path / "runs", labels_path=tmp_path / "l.jsonl", artifacts_dir=tmp_path / "a", web_dist_dir=tmp_path / "nodist")
    evil = TestClient(create_app(**app_kw), base_url="http://evil.example")
    assert evil.get("/api/health").status_code == 400
    assert TestClient(create_app(**app_kw, allowed_hosts=["*"]), base_url="http://evil.example").get("/api/health").status_code == 200
    assert TestClient(create_app(**app_kw), base_url="http://localhost").get("/api/health").status_code == 200
    assert TestClient(create_app(**app_kw)).get("/docs").status_code == 404
