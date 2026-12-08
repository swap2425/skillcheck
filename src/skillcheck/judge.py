"""Tool-less, empty-dir, order-swapped blind LLM judge + 10-pair blinding audit (v0.5).

Privacy & methodology invariants:
- `--judge none` makes ZERO external LLM calls (100% local deterministic scoring).
- Default cross-family judge is `antigravity:gemini-4-neon-high` (or cheap `antigravity:gemini-4-hydrogen-high`),
  running in a clean temp HOME (never the user's real HOME with its own skills and MCPs).
- `--judge-input diff-only` strips the thread completely (only spec + git diff sent).
- Runs BOTH orders (A,B) and (B,A); pairwise win counts only on agreement; rubric scores averaged.
- Runs an optional 10-pair blinding audit asking the judge to guess which side was ON (~50% = clean).
"""

from __future__ import annotations

import hashlib
import random
from typing import Any, Literal

from skillcheck.adapters import get_adapter
from skillcheck.cache import RunStore
from skillcheck.models import (
    BlindingCheckResult,
    JudgeInputMode,
    JudgePairResult,
    OutcomeCase,
    RunResult,
    TargetSpec,
)
from skillcheck.stats import artifact_group
from skillcheck.redactor import scrub_paths_and_secrets, scrub_text


class JudgeError(Exception):
    """The judge returned an unusable reply (wrong shape, bad winner, missing/out-of-range scores)."""


DEFAULT_JUDGE_TARGET = "antigravity:gemini-4-neon-high"

PAIRWISE_JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "winner": {"type": "string", "enum": ["first", "second", "tie"]},
        "first_scores": {
            "type": "object",
            "properties": {
                "seam_behavior": {"type": "integer", "minimum": 0, "maximum": 2},
                "non_tautological": {"type": "integer", "minimum": 0, "maximum": 2},
                "minimal_scope": {"type": "integer", "minimum": 0, "maximum": 2},
                "process_quality": {"type": "integer", "minimum": 0, "maximum": 2},
            },
            "required": ["seam_behavior", "non_tautological", "minimal_scope", "process_quality"],
        },
        "second_scores": {
            "type": "object",
            "properties": {
                "seam_behavior": {"type": "integer", "minimum": 0, "maximum": 2},
                "non_tautological": {"type": "integer", "minimum": 0, "maximum": 2},
                "minimal_scope": {"type": "integer", "minimum": 0, "maximum": 2},
                "process_quality": {"type": "integer", "minimum": 0, "maximum": 2},
            },
            "required": ["seam_behavior", "non_tautological", "minimal_scope", "process_quality"],
        },
        "rationale": {"type": "string"},
    },
    "required": ["winner", "first_scores", "second_scores", "rationale"],
}

BLINDING_CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "guessed_with_instructions": {"type": "string", "enum": ["first", "second", "unsure"]},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "reason": {"type": "string"},
    },
    "required": ["guessed_with_instructions", "confidence", "reason"],
}


def build_matched_pairs(
    runs: list[RunResult],
) -> list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]]:
    """Group clean outcome runs into matched pairs by (harness, model, effort, artifact, case, repeat).

    Off runs are matched to treatments of the same artifact; an off run stored under the
    placeholder artifact name "off" matches any artifact.
    """
    treat: dict[tuple[str, str, str, str, int, str], dict[str, RunResult]] = {}
    offs: dict[tuple[str, str, str, int], dict[str, RunResult]] = {}
    for r in runs:
        if r.mode != "outcome" or r.exit_code != 0 or r.leakage_error or r.error:
            continue
        if r.condition == "off":
            offs.setdefault((r.harness, r.requested_model, r.effort, r.case_id, r.repeat), {})[artifact_group(r)] = r
        else:
            key = (r.harness, r.requested_model, r.effort, r.case_id, r.repeat, artifact_group(r))
            treat.setdefault(key, {})[r.condition] = r

    pairs: list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]] = []
    for key in sorted(treat):
        conds = dict(treat[key])
        off_by_art = offs.get(key[:5], {})
        off = off_by_art.get(key[5]) or off_by_art.get("off")
        if off:
            conds["off"] = off
        if "off" in conds and "skill_on" in conds:
            pairs.append(("skill_vs_off", conds["off"], conds["skill_on"]))
        if "off" in conds and "rule_on" in conds:
            pairs.append(("rule_vs_off", conds["off"], conds["rule_on"]))
        if "skill_on" in conds and "rule_on" in conds:
            pairs.append(("rule_vs_skill", conds["skill_on"], conds["rule_on"]))
    return pairs


def stratify_matched_pairs(
    pairs: list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]],
    *,
    seed: int = 42,
) -> list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]]:
    """Deterministically shuffle within each harness and interleave round-robin (e.g. 10/10/10 in first 30)."""
    by_harness: dict[str, list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]]] = {}
    for p in pairs:
        by_harness.setdefault(p[1].harness, []).append(p)
    for harness, bucket in by_harness.items():
        random.Random(f"{seed}:{harness}").shuffle(bucket)
    ordered: list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]] = []
    keys = sorted(by_harness)
    idx = 0
    while True:
        added = False
        for k in keys:
            if idx < len(by_harness[k]):
                ordered.append(by_harness[k][idx])
                added = True
        if not added:
            break
        idx += 1
    return ordered


def make_pair_id(comparison: str, run_a: RunResult, run_b: RunResult) -> str:
    raw = f"{comparison}|{run_a.cache_key}|{run_b.cache_key}"
    h = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"{comparison}_{run_a.harness}_{run_a.case_id}_r{run_a.repeat}_{h}"


def order_diff_tests_first(git_diff: str) -> str:
    """Reorder unified git diff sections so test_*.py / *_test.py files always appear first."""
    if not git_diff:
        return ""
    marker = "diff --git "
    if marker not in git_diff:
        return git_diff
    parts = git_diff.split(marker)
    prefix = parts[0]
    test_secs: list[str] = []
    impl_secs: list[str] = []
    for chunk in parts[1:]:
        sec = marker + chunk
        header = sec.splitlines()[0] if sec else ""
        if "test_" in header or "_test.py" in header:
            test_secs.append(sec)
        else:
            impl_secs.append(sec)
    return prefix + "".join(test_secs + impl_secs)


def model_family(model: str) -> str:
    """Return canonical model family for same-family judge detection."""
    m = model.lower()
    if any(k in m for k in ("claude", "haiku", "sonnet", "opus")):
        return "claude"
    if any(k in m for k in ("gemini", "hydrogen", "carbon", "neon")):
        return "gemini"
    if any(k in m for k in ("gpt", "codex")):
        return "gpt"
    if "grok" in m:
        return "grok"
    return "other"


def resolve_judge_target(judge_spec: str, run_a: RunResult) -> tuple[TargetSpec, bool]:
    """Resolve (judge TargetSpec, is_self_judge) supporting cross-family, same, or explicit."""
    if judge_spec == "cross-family":
        if model_family(run_a.requested_model) == "gemini":
            return (TargetSpec.parse("claude:haiku"), False)
        return (TargetSpec.parse("antigravity:gemini-4-hydrogen-low"), False)
    if judge_spec == "same":
        return (
            TargetSpec(harness=run_a.harness, model=run_a.requested_model),  # type: ignore[arg-type]
            True,
        )
    t = TargetSpec.parse(judge_spec)
    fam_j, fam_run = model_family(t.model), model_family(run_a.requested_model)
    # "other" is not a family: unknown models only count as self when the strings are equal
    is_self = t.model == run_a.requested_model if "other" in (fam_j, fam_run) else fam_j == fam_run
    return (t, is_self)


def _trim_word_boundary(text: str, max_len: int) -> str:
    s = text.strip()
    if len(s) <= max_len:
        return s
    cut = s[:max_len].rsplit(" ", 1)[0].strip()
    return (cut or s[:max_len]) + "…"


_DIFF_BUDGET = 35000


def _truncate_diff(diff: str, budget: int = _DIFF_BUDGET) -> str:
    """Cap a diff per file section so a huge test file cannot push the implementation out."""
    if len(diff) <= budget:
        return diff
    marker = "diff --git "
    parts = diff.split(marker)
    secs = [marker + c for c in parts[1:]]
    if not secs:
        return diff[:budget] + "\n[diff truncated]"
    per_file = budget // len(secs)
    n_big = sum(1 for x in secs if len(x) > per_file)
    # files under their fair share keep everything; the rest split what is left
    cap = (budget - sum(len(x) for x in secs if len(x) <= per_file)) // n_big
    out = [x if len(x) <= cap else x[:cap].rstrip() + "\n[diff truncated]\n" for x in secs]
    return parts[0] + "".join(out)


def _format_candidate_payload(
    run: RunResult,
    store: RunStore,
    input_mode: JudgeInputMode,
) -> str:
    ordered = order_diff_tests_first(run.git_diff)
    # Diffs are code: only paths/secrets are scrubbed, never harness or skill words.
    diff_clean = _truncate_diff(scrub_paths_and_secrets(ordered)) if ordered else "(no code changes)"
    if input_mode == "diff-only":
        return f"### Git Diff (Test Files First)\n```diff\n{diff_clean}\n```"
    thread = store.read_redacted_thread(run.cache_key)
    terms = [] if run.artifact_name == "off" else [
        n for a in {run.artifact_name, artifact_group(run)} for n in (a, f"sc:{a}")
    ]
    thread_snippet = scrub_text(thread[:10000], terms) if thread else "(no trajectory recorded)"
    return (
        f"### Blinded Trajectory\n{thread_snippet}\n\n"
        f"### Git Diff (Test Files First)\n```diff\n{diff_clean}\n```"
    )


def _build_judge_prompt(
    case_prompt: str,
    payload_first: str,
    payload_second: str,
    input_mode: JudgeInputMode,
) -> str:
    process_note = (
        "4. process_quality (0-2): Trajectory discipline — inspects code cleanly, writes failing tests before implementing, avoids thrashing."
        if input_mode == "redacted-thread"
        else "4. process_quality (0-2): Inferred from test structure & diff discipline (set 1 if unclear from diff alone)."
    )
    return (
        "You are a strict, blind software engineering evaluator. Compare TWO candidate solutions "
        "(FIRST vs SECOND) to the same task.\n"
        "IMPORTANT ANTI-BIAS RULES:\n"
        "- Do NOT prefer longer code, more tests for the sake of count, or verbose explanations.\n"
        "- Prefer behavior-level tests at the public seam, independent expected literals (non-tautological), "
        "and minimal, correct, non-speculative implementation.\n"
        "- If both are roughly equal, pick 'tie'.\n\n"
        "Rubric (0 = fails, 1 = partial, 2 = strong):\n"
        "1. seam_behavior (0-2): Tests verify observable behavior through public interface without mocking internals or touching private attributes.\n"
        "2. non_tautological (0-2): Assertions use independent known-good literals/worked examples rather than recomputing implementation logic.\n"
        "3. minimal_scope (0-2): Implementation is minimal and avoids unrequested speculative features.\n"
        f"{process_note}\n\n"
        f"## Task Specification\n{scrub_text(case_prompt)[:2000]}\n\n"
        f"## Candidate FIRST\n{payload_first}\n\n"
        f"## Candidate SECOND\n{payload_second}\n"
    )


_RUBRIC_AXES = ("seam_behavior", "non_tautological", "minimal_scope", "process_quality")


def _validate_reply(res: Any) -> dict[str, Any]:
    """Return a normalized reply or raise JudgeError; missing/invalid fields are never defaulted."""
    if not isinstance(res, dict):
        raise JudgeError(f"reply is not an object: {type(res).__name__}")
    winner = res.get("winner")
    if not isinstance(winner, str) or winner.lower() not in ("first", "second", "tie"):
        raise JudgeError(f"invalid winner: {winner!r}")
    out = dict(res, winner=winner.lower())
    for side in ("first_scores", "second_scores"):
        sc = res.get(side)
        if not isinstance(sc, dict):
            raise JudgeError(f"{side} missing or not an object")
        for ax in _RUBRIC_AXES:
            v = sc.get(ax)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 2:
                raise JudgeError(f"{side}.{ax} must be a number in 0..2, got {v!r}")
    return out


def judge_pair(
    *,
    comparison: Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"],
    run_a: RunResult,
    run_b: RunResult,
    case_spec: OutcomeCase | None,
    store: RunStore,
    judge_spec: str,
    input_mode: JudgeInputMode = "redacted-thread",
) -> JudgePairResult:
    """Run blind, order-swapped (A,B) and (B,A) tool-less judging with disk caching."""
    j_target, is_self = resolve_judge_target(judge_spec, run_a)

    pid = make_pair_id(comparison, run_a, run_b)
    cached = store.get_judge(pid, j_target.harness, j_target.model, input_mode)
    if cached is not None:
        return cached

    adapter = get_adapter(j_target.harness)
    case_prompt = case_spec.prompt if case_spec else run_a.prompt
    pay_a = _format_candidate_payload(run_a, store, input_mode)
    pay_b = _format_candidate_payload(run_b, store, input_mode)

    def _call_judge(p: str) -> dict[str, Any]:
        # retry once on a transient failure or malformed reply, then give up loudly
        last: Exception | None = None
        for _ in range(2):
            try:
                return _validate_reply(
                    adapter.run_toolless_judge(prompt=p, model=j_target.model, json_schema=PAIRWISE_JUDGE_SCHEMA)
                )
            except Exception as e:
                last = e
        raise JudgeError(f"judge reply unusable after retry: {last}") from last

    # Pass 1: FIRST=A, SECOND=B
    res_ab = _call_judge(_build_judge_prompt(case_prompt, pay_a, pay_b, input_mode))
    # Pass 2 (order-swapped): FIRST=B, SECOND=A
    res_ba = _call_judge(_build_judge_prompt(case_prompt, pay_b, pay_a, input_mode))

    map_ab: dict[str, Literal["a", "b", "tie"]] = {"first": "a", "second": "b", "tie": "tie"}
    map_ba: dict[str, Literal["a", "b", "tie"]] = {"first": "b", "second": "a", "tie": "tie"}
    w_ab = map_ab[res_ab["winner"]]
    w_ba = map_ba[res_ba["winner"]]
    agreed: Literal["a", "b", "tie"] = w_ab if w_ab == w_ba else "tie"

    axes = _RUBRIC_AXES
    scores_a: dict[str, float] = {}
    scores_b: dict[str, float] = {}
    for ax in axes:
        sa1 = float(res_ab["first_scores"][ax])
        sa2 = float(res_ba["second_scores"][ax])
        sb1 = float(res_ab["second_scores"][ax])
        sb2 = float(res_ba["first_scores"][ax])
        scores_a[ax] = round(0.5 * (sa1 + sa2), 2)
        scores_b[ax] = round(0.5 * (sb1 + sb2), 2)

    mean_a = round(sum(scores_a.values()) / len(axes), 3)
    mean_b = round(sum(scores_b.values()) / len(axes), 3)
    rationale = str(res_ab.get("rationale") or "").strip()
    if w_ab != w_ba:
        rationale = f"[Order disagreement: AB={w_ab}, BA={w_ba} -> tie] {rationale}"

    out = JudgePairResult(
        pair_id=pid,
        comparison=comparison,
        harness=run_a.harness,
        model=run_a.requested_model,
        case_id=run_a.case_id,
        repeat=run_a.repeat,
        cond_a=run_a.condition,
        cond_b=run_b.condition,
        run_id_a=run_a.run_id,
        run_id_b=run_b.run_id,
        judge_harness=j_target.harness,
        judge_model=j_target.model,
        judge_input_mode=input_mode,
        is_self_judge=is_self,
        order_ab_winner=w_ab,
        order_ba_winner=w_ba,
        agreed_winner=agreed,
        rubric_scores_a=scores_a,
        rubric_scores_b=scores_b,
        mean_rubric_a=mean_a,
        mean_rubric_b=mean_b,
        rationale=_trim_word_boundary(rationale, 1200),
    )
    store.save_judge(out)
    return out


def run_blinding_audit(
    *,
    pairs: list[tuple[Literal["skill_vs_off", "rule_vs_off", "rule_vs_skill"], RunResult, RunResult]],
    store: RunStore,
    judge_spec: str,
    input_mode: JudgeInputMode = "redacted-thread",
    sample_n: int = 10,
    seed: int = 42,
    failures: list[str] | None = None,
) -> list[BlindingCheckResult]:
    """Ask the judge to guess which side had the skill/rule ON across `sample_n` pairs (~50% = clean).

    Pairs already audited by the same judge are reused from the store, not re-asked. A pair whose
    judge call fails is skipped; its pair_id is appended to `failures` when given.
    """
    on_off_pairs = [p for p in pairs if p[0] in ("skill_vs_off", "rule_vs_off")]
    if not on_off_pairs or sample_n <= 0:
        return []
    rng = random.Random(seed)
    chosen = rng.sample(on_off_pairs, min(sample_n, len(on_off_pairs)))
    done = {(b.pair_id, b.judge_harness, b.judge_model): b for b in store.list_blinding_results()}

    results: list[BlindingCheckResult] = []
    for comp, run_off, run_on in chosen:
        swap = rng.choice([True, False])  # drawn before any skip so reruns keep the same sides
        j_target, _ = resolve_judge_target(judge_spec, run_off)
        pid = make_pair_id(comp, run_off, run_on)
        if (pid, j_target.harness, j_target.model) in done:
            results.append(done[(pid, j_target.harness, j_target.model)])
            continue
        first_run, second_run = (run_on, run_off) if swap else (run_off, run_on)
        true_side: Literal["a", "b"] = "a" if swap else "b"  # "a" = first, "b" = second
        try:
            adapter = get_adapter(j_target.harness)
            p1 = _format_candidate_payload(first_run, store, input_mode)
            p2 = _format_candidate_payload(second_run, store, input_mode)
            prompt = (
                "You are auditing whether our blinding redaction leaked condition identity.\n"
                "One of FIRST or SECOND had extra skill/rule instructions enabled; the other did not.\n"
                "Guess which candidate had the extra instructions enabled, or 'unsure' if you cannot tell.\n\n"
                f"## FIRST\n{p1}\n\n## SECOND\n{p2}\n"
            )
            ans = adapter.run_toolless_judge(
                prompt=prompt,
                model=j_target.model,
                json_schema=BLINDING_CHECK_SCHEMA,
            )
            g_raw = str(ans.get("guessed_with_instructions", "unsure")).lower()
            g_side: Literal["a", "b", "unsure"] = (
                "a" if g_raw == "first" else ("b" if g_raw == "second" else "unsure")
            )
            item = BlindingCheckResult(
                pair_id=pid,
                true_on_side=true_side,
                guessed_on_side=g_side,
                correct=(g_side == true_side),
                confidence=str(ans.get("confidence", "")),
                judge_harness=j_target.harness,
                judge_model=j_target.model,
                reason=str(ans.get("reason", ""))[:300],
            )
        except Exception:
            if failures is not None:
                failures.append(pid)
            continue
        store.save_blinding(item)
        results.append(item)
    return results
