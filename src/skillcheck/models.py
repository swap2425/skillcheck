"""Core Pydantic schemas for skillcheck (v0.5)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator


ArtifactKind = Literal["skill", "rule"]
Condition = Literal["off", "skill_on", "rule_on"]
RunMode = Literal["trigger", "outcome"]
Harness = Literal["claude", "antigravity", "cursor"]
ModelTier = Literal["small", "balanced", "flagship"]
EffortLevel = Literal["low", "medium", "high", "xhigh", "max"]
IsolationMode = Literal["clean", "real_user_setup"]
TriggerClass = Literal["ours", "builtin", "other", "none"]
JudgeInputMode = Literal["diff-only", "redacted-thread"]


class TargetSpec(BaseModel):
    """Explicit harness:model target with pinned effort level."""

    harness: Harness
    model: str
    effort: EffortLevel = "medium"
    tier: ModelTier = "balanced"

    @property
    def label(self) -> str:
        return f"{self.harness}:{self.model}"

    @classmethod
    def parse(cls, raw: str, default_effort: EffortLevel = "medium") -> "TargetSpec":
        """Parse 'harness:model' or 'harness:model:effort'."""
        parts = [p.strip() for p in raw.split(":") if p.strip()]
        if len(parts) < 2:
            raise ValueError(
                f"Invalid target {raw!r}: expected 'harness:model' (e.g. 'claude:haiku')"
            )
        harness, model = parts[0].lower(), parts[1]
        if harness not in get_args(Harness):
            raise ValueError(f"Unsupported harness {harness!r}")
        effort: EffortLevel = default_effort
        if len(parts) >= 3 and parts[2] in ("low", "medium", "high", "xhigh", "max"):
            effort = parts[2]  # type: ignore[assignment]
        else:
            # Infer effort if suffix encoded in model name (e.g. gemini-4-hydrogen-low)
            for lvl in ("xhigh", "high", "medium", "low", "max"):
                if model.lower().endswith(f"-{lvl}"):
                    effort = lvl  # type: ignore[assignment]
                    break
        return cls(
            harness=harness,  # type: ignore[arg-type]
            model=model,
            effort=effort,
            tier=infer_model_tier(model),
        )


_FLAGSHIP_TOKENS = frozenset({"opus", "pro", "o3", "flagship", "carbon"})
_SMALL_TOKENS = frozenset({"haiku", "flash", "mini", "hydrogen", "nano", "small", "fast"})
_in_tier_lookup = False


def infer_model_tier(model: str) -> ModelTier:
    """Tier from the pricing table when the model is priced, else from whole name tokens."""
    global _in_tier_lookup
    if not _in_tier_lookup:
        _in_tier_lookup = True  # PricingTable.load() may itself call us for untiered entries
        try:
            from skillcheck.pricing import PricingTable

            rate = PricingTable.load().lookup(model)
            if rate is not None and rate.tier in get_args(ModelTier):
                return rate.tier
        except Exception:
            pass
        finally:
            _in_tier_lookup = False
    tokens = set(re.split(r"[-_.:\s]+", model.lower()))
    if tokens & _FLAGSHIP_TOKENS:
        return "flagship"
    if tokens & _SMALL_TOKENS:
        return "small"
    return "balanced"


class ArtifactSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: ArtifactKind
    path: str
    description: str = ""
    disable_model_invocation: bool = False
    frontmatter_tokens: int = 0
    body_tokens: int = 0
    content_hash: str = ""


class LintFinding(BaseModel):
    severity: Literal["error", "warning", "info"]
    code: str
    message: str


class LintReport(BaseModel):
    artifact_name: str
    artifact_kind: ArtifactKind
    path: str
    valid: bool
    disable_model_invocation: bool = False
    frontmatter_tokens: int = 0
    body_tokens: int = 0
    findings: list[LintFinding] = Field(default_factory=list)


class TriggerQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    prompt: str
    expect_trigger: bool
    category: str = "implicit_intent"


class TriggerSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: ArtifactSpec
    queries: list[TriggerQuery]


class DeterministicCheckSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_new_tests: bool = True
    min_test_functions: int = 3
    hidden_eval_tests: str | None = None


class OutcomeCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    fixture: str
    prompt: str
    deterministic_checks: DeterministicCheckSpec = Field(
        default_factory=DeterministicCheckSpec
    )


class OutcomeSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact: ArtifactSpec
    rule_variant: ArtifactSpec | None = None
    checker: str | None = None
    cases: list[OutcomeCase]


class NormalizedEvent(BaseModel):
    seq: int
    call_id: str | None = None
    kind: Literal[
        "init",
        "skill_load",
        "tool_call",
        "tool_result",
        "assistant_text",
        "result",
        "error",
    ]
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    tool_output_preview: str = ""
    tool_exit_code: int | None = None
    file_path: str | None = None
    skill_name: str | None = None
    text: str = ""
    usage: dict[str, Any] = Field(default_factory=dict)


class RunConfig(BaseModel):
    target: TargetSpec
    artifact: ArtifactSpec
    condition: Condition
    mode: RunMode
    case_id: str
    prompt: str
    fixture_dir: str | None = None
    repeat: int = 0
    timeout_s: int = 300
    max_budget_usd: float | None = None
    expect_trigger: bool | None = None
    checker: str | None = None


class DeterministicScore(BaseModel):
    agent_tests_pass: bool = False
    agent_tests_passed_count: int = 0
    agent_tests_total_count: int = 0
    new_test_functions: int = 0
    hidden_tests_pass: bool = False
    hidden_passed_count: int = 0
    hidden_total_count: int = 0
    hidden_pass_rate: float = 0.0
    lines_added: int = 0
    lines_removed: int = 0
    composite_pass: bool = False
    notes: str = ""


class TraceScore(BaseModel):
    skill_triggered: bool = False
    trigger_class: TriggerClass = "none"
    triggered_skill_name: str | None = None
    test_before_impl: bool = False
    red_before_green: bool = False
    vertical_slice_cycles: int = 0
    test_write_count: int = 0
    impl_write_count: int = 0
    pytest_runs: int = 0
    pytest_failures: int = 0
    pytest_passes: int = 0
    checker_id: str | None = None
    workflow_score: float | None = None
    tdd_compliance_score: float = 0.0
    timeline: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def effective_workflow_score(self) -> float:
        """Prefer generic workflow_score; fall back to legacy tdd_compliance_score for cached runs."""
        if self.workflow_score is not None:
            return self.workflow_score
        return self.tdd_compliance_score


class RunResult(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _default_thinking_flag(cls, data: Any) -> Any:
        # Results cached before this field existed: only Claude folds thinking into output tokens.
        if isinstance(data, dict) and "thinking_included_in_output" not in data:
            data = {**data, "thinking_included_in_output": data.get("harness") == "claude"}
        return data

    run_id: str
    cache_key: str
    harness: Harness
    harness_version: str = ""
    isolation_mode: IsolationMode = "clean"
    isolation_note: str = ""
    requested_model: str
    resolved_model: str = ""
    effort: EffortLevel = "medium"
    model_tier: ModelTier = "balanced"
    artifact_name: str
    artifact_kind: ArtifactKind
    condition: Condition
    mode: RunMode
    case_id: str
    repeat: int
    expect_trigger: bool | None = None
    prompt: str = ""
    output: str = ""
    files_changed: list[str] = Field(default_factory=list)
    git_diff: str = ""
    agent_test_code: str = ""
    latency_s: float = 0.0
    num_turns: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    thinking_tokens: int = 0
    # Claude folds thinking into output_tokens; Antigravity/Cursor report it separately.
    thinking_included_in_output: bool = True
    reported_cost_usd: float | None = None
    estimated_cost_usd: float | None = None
    cost_label: str = "n/a"
    turn_1_input_tokens: int | None = None
    events: list[NormalizedEvent] = Field(default_factory=list)
    triggered_skills: list[str] = Field(default_factory=list)
    trigger_class: TriggerClass = "none"
    triggered_skill_name: str | None = None
    available_skills: list[str] = Field(default_factory=list)
    loaded_plugins: list[str] = Field(default_factory=list)
    loaded_mcps: list[str] = Field(default_factory=list)
    permission_denials: list[dict[str, Any]] = Field(default_factory=list)
    exit_code: int = 0
    timed_out: bool = False
    leakage_error: bool = False
    leakage_details: str = ""
    error: str | None = None
    # Populated during scoring
    deterministic: DeterministicScore | None = None
    trace: TraceScore | None = None

    @property
    def total_tokens(self) -> int:
        total = (
            self.tokens_in
            + self.tokens_out
            + self.cache_read_tokens
            + self.cache_write_5m_tokens
            + self.cache_write_1h_tokens
        )
        return total if self.thinking_included_in_output else total + self.thinking_tokens

    @property
    def headline_cost_usd(self) -> float | None:
        """For Claude, prefer CLI reported total_cost_usd; else API-equivalent estimate."""
        if self.reported_cost_usd is not None:
            return self.reported_cost_usd
        return self.estimated_cost_usd


class JudgePairResult(BaseModel):
    pair_id: str
    comparison: Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"]
    harness: Harness
    model: str
    case_id: str
    repeat: int
    cond_a: Condition
    cond_b: Condition
    run_id_a: str
    run_id_b: str
    judge_harness: str
    judge_model: str
    judge_input_mode: JudgeInputMode = "redacted-thread"
    is_self_judge: bool = False
    order_ab_winner: Literal["a", "b", "tie"]
    order_ba_winner: Literal["a", "b", "tie"]  # mapped back to original a/b
    agreed_winner: Literal["a", "b", "tie"]
    rubric_scores_a: dict[str, float] = Field(default_factory=dict)
    rubric_scores_b: dict[str, float] = Field(default_factory=dict)
    mean_rubric_a: float = 0.0
    mean_rubric_b: float = 0.0
    rationale: str = ""


class BlindingCheckResult(BaseModel):
    pair_id: str
    true_on_side: Literal["a", "b"]
    guessed_on_side: Literal["a", "b", "unsure"]
    correct: bool
    confidence: str = ""
    judge_harness: str
    judge_model: str
    reason: str = ""


class HandLabel(BaseModel):
    pair_id: str
    human_winner: Literal["a", "b", "tie"]
    notes: str = ""
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
