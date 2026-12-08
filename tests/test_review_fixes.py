"""Fixes found by end-to-end review: account-name leak in `ls -la` output and prose that names the skill."""

from __future__ import annotations

import pytest

from skillcheck import redactor


@pytest.fixture
def user_named(monkeypatch):
    monkeypatch.setattr(redactor.getpass, "getuser", lambda: "jane.doe")
    monkeypatch.setattr(redactor.Path, "home", classmethod(lambda cls: cls("/Users/jane.doe")))
    redactor._current_user_re.cache_clear()
    yield
    redactor._current_user_re.cache_clear()


def test_account_name_in_ls_listing_is_scrubbed(user_named):
    out = redactor.scrub_paths_and_secrets("drwxr-xr-x@  5 jane.doe  staff  160 Dec  5 13:46 .")
    assert "jane.doe" not in out and "<user>" in out


def test_generic_account_names_are_left_alone(monkeypatch):
    monkeypatch.setattr(redactor.getpass, "getuser", lambda: "runner")
    monkeypatch.setattr(redactor.Path, "home", classmethod(lambda cls: cls("/home/runner")))
    redactor._current_user_re.cache_clear()
    try:
        assert redactor.scrub_paths_and_secrets("runner started the runner service") == "runner started the runner service"
    finally:
        redactor._current_user_re.cache_clear()


@pytest.mark.parametrize(
    "text",
    ["Following the TDD rules, I write a test first.", "The skill says to vertically slice.", "Using the TDD loop here."],
)
def test_prose_naming_the_skill_is_redacted(text):
    out = redactor.scrub_text(text, ["tdd", "tdd-rule"])
    assert "TDD" not in out and "skill says" not in out.lower()


def test_directory_suite_skips_missing_artifact_but_named_file_fails(tmp_path) -> None:
    import click
    import pytest

    from skillcheck.cli.suites import _load_yaml_suites

    f = tmp_path / "x.triggers.yaml"
    f.write_text(
        "artifact: {name: nope, kind: skill, path: does/not/exist}\nqueries: []\n", encoding="utf-8"
    )
    with pytest.raises(click.ClickException):
        _load_yaml_suites(f)
    with pytest.raises(click.ClickException, match="every suite was skipped"):
        _load_yaml_suites(tmp_path)


def test_cached_cursor_cumulative_turn1_is_ignored_while_real_turn1_preserved() -> None:
    from skillcheck.models import RunResult
    from skillcheck.stats import summarize_outcomes

    def _mk(harness: str, cond: str, num_turns: int, t1: int, tok_in: int, cache_r: int) -> RunResult:
        return RunResult(
            run_id=f"{harness}-{cond}",
            cache_key=f"ck-{harness}-{cond}",
            harness=harness,  # type: ignore[arg-type]
            requested_model="m",
            artifact_name="tdd",
            artifact_kind="skill",
            condition=cond,  # type: ignore[arg-type]
            mode="outcome",
            case_id="c1",
            repeat=0,
            prompt="p",
            num_turns=num_turns,
            tokens_in=tok_in,
            cache_read_tokens=cache_r,
            turn_1_input_tokens=t1,
        )

    # Cached multi-turn Cursor runs where turn_1_input_tokens == all-turns input -> None tax
    runs_cached_cursor = [
        _mk("cursor", "off", 5, 160_000, 10_000, 150_000),
        _mk("cursor", "skill_on", 6, 195_000, 12_000, 183_000),
        # Real turn-1 Cursor run (t1 < all_in) and Claude run -> preserved
        _mk("claude", "off", 5, 5_000, 10_000, 80_000),
        _mk("claude", "skill_on", 5, 5_059, 10_200, 80_000),
    ]
    out = summarize_outcomes(runs_cached_cursor, [])
    ups = {u["harness"]: u for u in out["uplifts"]}
    assert ups["cursor"]["turn1_context_tax_tokens"] is None
    assert ups["claude"]["turn1_context_tax_tokens"] == 59

    # Real per-turn Cursor measurement (t1 < all_in) is preserved
    real_cursor = [
        _mk("cursor", "off", 5, 4_000, 10_000, 150_000),
        _mk("cursor", "skill_on", 6, 4_120, 12_000, 183_000),
    ]
    out_real = summarize_outcomes(real_cursor, [])
    assert out_real["uplifts"][0]["turn1_context_tax_tokens"] == 120
