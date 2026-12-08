from __future__ import annotations

import logging
import threading
from pathlib import Path

import pytest

from skillcheck import cache
from skillcheck.cache import RunStore, compute_cache_key, load_hand_labels, upsert_hand_label
from skillcheck.models import ArtifactSpec, BlindingCheckResult, HandLabel, RunConfig, RunResult, TargetSpec
from skillcheck.pricing import PricingTable


def _cfg(**kw) -> RunConfig:
    base = dict(
        target=TargetSpec(harness="claude", model="haiku"),
        artifact=ArtifactSpec(name="a", kind="skill", path="p", content_hash="h"),
        condition="off", mode="outcome", case_id="c", prompt="p",
    )
    base.update(kw)
    return RunConfig(**base)


def _res(key: str) -> RunResult:
    return RunResult(run_id="r", cache_key=key, harness="claude", requested_model="m",
                     artifact_name="a", artifact_kind="skill", condition="off",
                     mode="outcome", case_id="c", repeat=0)


def test_cache_key_covers_timeout_budget_and_cursor_isolation(monkeypatch) -> None:
    assert compute_cache_key(_cfg()) != compute_cache_key(_cfg(timeout_s=1))
    assert compute_cache_key(_cfg()) != compute_cache_key(_cfg(max_budget_usd=1.0))
    cursor = _cfg(target=TargetSpec(harness="cursor", model="m"))
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)
    k1 = compute_cache_key(cursor)
    monkeypatch.setenv("CURSOR_API_KEY", "x")
    assert compute_cache_key(cursor) != k1


def test_run_dir_rejects_bad_keys_and_get_returns_none(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    for bad in ("../x", "a/b", "", "..", "x" * 65, "a b"):
        with pytest.raises(ValueError):
            store.run_dir(bad)
        assert store.get(bad) is None
    assert store.run_dir("ok-key_1.2").parent == store.runs_dir


def test_judge_and_blinding_names_are_sanitised(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    b = BlindingCheckResult(pair_id="../../evil", true_on_side="a", guessed_on_side="a",
                            correct=True, judge_harness="claude", judge_model="a/b:..c")
    p = store.save_blinding(b)
    assert p.parent == store.blinding_dir and ".." not in p.name
    assert store.get_blinding("../../evil", "claude", "a/b:..c") == b
    assert f"_v{cache.JUDGE_CACHE_VERSION}" in store._judge_file("p", "h", "m", "x").name


def test_list_runs_warns_on_unreadable(tmp_path: Path, caplog) -> None:
    store = RunStore(tmp_path)
    store.save(_res("good"))
    (store.runs_dir / "bad").mkdir()
    (store.runs_dir / "bad" / "result.json").write_text("{nope")
    with caplog.at_level(logging.WARNING):
        assert len(store.list_runs()) == 1
    assert "bad" in caplog.text


def test_concurrent_label_upserts_keep_all(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    ts = [threading.Thread(target=upsert_hand_label, args=(path, HandLabel(pair_id=f"p{i}", human_winner="a")))
          for i in range(40)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(load_hand_labels(path)) == 40
    assert not list(tmp_path.glob("*.tmp"))


def test_load_hand_labels_skips_malformed(tmp_path: Path, caplog) -> None:
    path = tmp_path / "l.jsonl"
    good = HandLabel(pair_id="p", human_winner="a").model_dump_json()
    path.write_text(f"{good}\nnot json\n{{}}\n")
    with caplog.at_level(logging.WARNING):
        assert [h.pair_id for h in load_hand_labels(path)] == ["p"]
    assert "malformed" in caplog.text


def test_pricing_packaged_and_validated(tmp_path: Path, monkeypatch) -> None:
    assert PricingTable.load().lookup("haiku") is not None
    assert not (Path(__file__).parents[1] / "pricing.yaml").exists()

    def table(text: str) -> Path:
        p = tmp_path / f"t{abs(hash(text))}.yaml"
        p.write_text(text)
        return p

    with pytest.raises(FileNotFoundError):
        PricingTable.load(tmp_path / "missing.yaml")
    with pytest.raises(ValueError, match="m1.*output_per_m"):
        PricingTable.load(table("models:\n  m1:\n    input_per_m: 1\n"))
    with pytest.raises(ValueError, match="m1.*cache_read_per_m"):
        PricingTable.load(table("models:\n  m1:\n    input_per_m: 1\n    output_per_m: 2\n"))
    PricingTable.load(table("models:\n  m1:\n    input_per_m: 1\n    output_per_m: 2\n    cache: none\n"))
    with pytest.raises(ValueError, match="nope"):
        PricingTable.load(table("models:\n  m1:\n    input_per_m: 1\n    output_per_m: 2\n    cache: none\nexact_aliases:\n  a: nope\n"))
    monkeypatch.setenv("SKILLCHECK_PRICING", str(tmp_path / "missing.yaml"))
    with pytest.raises(FileNotFoundError):
        PricingTable.load()


def test_pricing_stale_warning(tmp_path: Path, caplog) -> None:
    p = tmp_path / "old.yaml"
    p.write_text("as_of: 2020-01-01\nmodels:\n  m1:\n    input_per_m: 1\n    output_per_m: 2\n    cache: none\n")
    with caplog.at_level(logging.WARNING):
        PricingTable.load(p)
    assert "days old" in caplog.text
