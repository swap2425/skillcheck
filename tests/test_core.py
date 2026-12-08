"""WP1 unit tests: pricing fidelity, isolation invariants, linter, verbatim rule parity, planner."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from skillcheck.isolation import capture_workspace_diff, prepare_workspace
from skillcheck.linter import lint_artifact, load_artifact
from skillcheck.models import TargetSpec
from skillcheck.planner import build_power_table, required_n_per_arm, wilson_ci
from skillcheck.pricing import PricingTable

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPricingFidelity:
    def test_claude_haiku_matches_recorded_cost_within_5pct(self) -> None:
        pt = PricingTable.load()
        # Recorded live run: claude-haiku-5-5, costUSD=0.00200761
        est = pt.estimate_cost_usd(
            "claude-haiku-5-5",
            tokens_in=2,
            tokens_out=4,
            cache_read_tokens=12441,
            cache_write_1h_tokens=9405,
            thinking_included_in_output=True,
        )
        assert est is not None
        reported = 0.00200761
        assert abs(est - reported) / reported < 0.001  # <0.1% (spec requires <5%)

    def test_claude_sonnet_matches_recorded_cost_within_5pct(self) -> None:
        pt = PricingTable.load()
        # Recorded live run: claude-sonnet-5-5, costUSD=0.0379567
        est = pt.estimate_cost_usd(
            "claude-sonnet-5-5",
            tokens_in=4,
            tokens_out=112,
            cache_read_tokens=35967,
            cache_write_1h_tokens=8308,
            thinking_included_in_output=True,
        )
        assert est is not None
        reported = 0.0379567
        assert abs(est - reported) / reported < 0.001

    def test_claude_opus_matches_recorded_cost_within_5pct(self) -> None:
        pt = PricingTable.load()
        # Recorded live run: claude-opus-5-5, costUSD=0.0764874
        est = pt.estimate_cost_usd(
            "claude-opus-5-5",
            tokens_in=4,
            tokens_out=112,
            cache_read_tokens=36037,
            cache_write_1h_tokens=8378,
            thinking_included_in_output=True,
        )
        assert est is not None
        reported = 0.0764874
        assert abs(est - reported) / reported < 0.001

    def test_unknown_models_return_none_never_fabricated(self) -> None:
        pt = PricingTable.load()
        for unknown in ("composer-2.5", "gpt-6.2-sol-high", "mystery-model", "local-unpriced-v1"):
            assert pt.lookup(unknown) is None
            assert pt.estimate_cost_usd(unknown, tokens_in=10_000, tokens_out=1_000) is None
            assert pt.cost_label_for("cursor", unknown, None) == "n/a"

    def test_major_harness_models_resolve_verified_prices(self) -> None:
        pt = PricingTable.load()
        expected_providers = {
            "gemini-4-hydrogen-medium": "google",
            "gemini-4-neon-high": "google",
            "gemini-4-carbon-high": "google",
            "gemini-3.1-pro": "google",
            "gpt-5.4-high": "openai",
            "gpt-5.4-mini-medium": "openai",
            "gpt-5.4-nano-low": "openai",
            "gpt-5.3-codex-high": "openai",
            "claude-4.6-opus-high": "anthropic",
            "claude-4.5-sonnet": "anthropic",
        }
        for model_id, provider in expected_providers.items():
            rate = pt.lookup(model_id)
            assert rate is not None, f"Expected pricing for {model_id}"
            assert rate.provider == provider
            est = pt.estimate_cost_usd(
                model_id,
                tokens_in=100_000,
                tokens_out=10_000,
                cache_read_tokens=50_000,
            )
            assert est is not None and est > 0

    def test_thinking_tokens_billed_at_output_rate_when_separate(self) -> None:
        pt = PricingTable.load()
        # Sonnet: $10 / 1M output -> 100k output + 100k separate thinking = $2.00
        est_sep = pt.estimate_cost_usd(
            "claude-sonnet-5-5-medium",
            tokens_in=0,
            tokens_out=100_000,
            thinking_tokens=100_000,
            thinking_included_in_output=False,
        )
        est_inc = pt.estimate_cost_usd(
            "claude-sonnet-5-5-medium",
            tokens_in=0,
            tokens_out=100_000,
            thinking_tokens=100_000,
            thinking_included_in_output=True,
        )
        assert est_sep == pytest.approx(2.00, rel=1e-6)
        assert est_inc == pytest.approx(1.00, rel=1e-6)
        assert pt.cost_label_for("antigravity", "claude-sonnet-5-5-medium", None) == (
            "API-equivalent (Anthropic list price)"
        )


class TestIsolationInvariants:
    @pytest.mark.parametrize("harness", ["claude", "antigravity", "cursor"])
    @pytest.mark.parametrize("condition", ["off", "skill_on", "rule_on"])
    def test_git_log_never_reveals_condition(self, harness: str, condition: str) -> None:
        art = load_artifact(REPO_ROOT / "artifacts/skills/vague-control", kind="skill")
        iso = prepare_workspace(harness=harness, artifact=art, condition=condition)  # type: ignore[arg-type]
        try:
            log = subprocess.run(
                ["git", "log", "--oneline"],
                cwd=iso.workspace,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip().splitlines()
            # Must always be exactly 1 commit ("base fixture"), never "mount ..."
            assert len(log) == 1
            assert "base fixture" in log[0]
            assert "mount" not in log[0].lower()

            # git status must be clean (mounted skill/rule hidden via .git/info/exclude)
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=iso.workspace,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            assert status == ""
        finally:
            iso.cleanup()

    def test_capture_workspace_diff_captures_modified_and_new_test_files(self) -> None:
        art = load_artifact(REPO_ROOT / "artifacts/skills/vague-control", kind="skill")
        iso = prepare_workspace(harness="claude", artifact=art, condition="rule_on")
        try:
            (iso.workspace / "impl.py").write_text("def add(a, b):\n    return a + b\n")
            (iso.workspace / "test_impl.py").write_text("from impl import add\ndef test_add(): assert add(1, 2) == 3\n")
            changed, diff, test_code = capture_workspace_diff(iso.workspace)
            assert "impl.py" in changed
            assert "test_impl.py" in changed
            assert "CLAUDE.md" not in changed
            assert "+def add(a, b):" in diff
            assert "def test_add()" in test_code
        finally:
            iso.cleanup()

    def test_antigravity_temp_home_never_exposes_brain_conversations_or_mcp(self) -> None:
        art = load_artifact(REPO_ROOT / "artifacts/skills/vague-control", kind="skill")
        iso = prepare_workspace(harness="antigravity", artifact=art, condition="off")
        try:
            assert iso.fake_home is not None
            assert iso.isolation_mode == "clean"
            # Confidentiality invariant: ~/.gemini/antigravity must NOT be symlinked
            ag_dir = iso.fake_home / ".gemini" / "antigravity"
            assert not ag_dir.is_symlink()
            for forbidden in (
                ".gemini/antigravity/brain",
                ".gemini/antigravity/conversations",
                ".gemini/antigravity/mcp",
                ".gemini/antigravity/conversation_summaries.db",
                ".gemini/config/plugins",
                ".agents",
            ):
                assert not (iso.fake_home / forbidden).exists(), f"Forbidden path leaked: {forbidden}"
        finally:
            iso.cleanup()


class TestLinterAndRuleParity:
    def test_verbatim_tdd_rule_matches_full_skill_content(self) -> None:
        tdd_dir = REPO_ROOT / "artifacts/skills/tdd"
        rule_path = REPO_ROOT / "artifacts/rules/tdd-rule.md"
        if not tdd_dir.exists() or not rule_path.exists():
            pytest.skip("Local third-party tdd skill not present")
        skill_body = re.sub(
            r"\A---\s*\n.*?\n---\s*\n?",
            "",
            (tdd_dir / "SKILL.md").read_text(encoding="utf-8"),
            count=1,
            flags=re.DOTALL,
        ).strip()
        tests_body = (tdd_dir / "tests.md").read_text(encoding="utf-8").strip()
        mocking_body = (tdd_dir / "mocking.md").read_text(encoding="utf-8").strip()
        rule_text = rule_path.read_text(encoding="utf-8")
        assert skill_body in rule_text
        assert tests_body in rule_text
        assert mocking_body in rule_text

    def test_linter_flags_builtin_collisions_and_dmi(self, tmp_path: Path) -> None:
        sdir = tmp_path / "code-review"
        sdir.mkdir()
        (sdir / "SKILL.md").write_text(
            "---\nname: code-review\ndescription: Thorough code review skill for diffs.\ndisable-model-invocation: true\n---\nBody\n",
            encoding="utf-8",
        )
        rep = lint_artifact(sdir, home_dir=tmp_path)
        codes = {f.code for f in rep.findings}
        assert "WARN_DMI_ENABLED" in codes
        assert "WARN_BUILTIN_COLLISION" in codes


class TestPlannerAndTargets:
    def test_power_calculation_discloses_large_mde(self) -> None:
        # Detecting +20pp from 65% requires ~70 independent trials per arm
        n_req = required_n_per_arm(0.65, 0.20)
        assert 60 <= n_req <= 80
        rows = build_power_table(cases=6, repeats=3, baseline=0.65)
        demo_row = rows[1]
        assert demo_row.mde_80_power_pct >= 28.0
        lo, hi = wilson_ci(3, 6)
        assert 0.15 < lo < 0.5 < hi < 0.85

    def test_target_spec_effort_pinning(self) -> None:
        t1 = TargetSpec.parse("claude:haiku", default_effort="medium")
        assert t1.effort == "medium" and t1.tier == "small"
        t2 = TargetSpec.parse("antigravity:gemini-4-hydrogen-low")
        assert t2.effort == "low" and t2.tier == "small"
        t3 = TargetSpec.parse("claude:sonnet:high")
        assert t3.effort == "high" and t3.tier == "balanced"
