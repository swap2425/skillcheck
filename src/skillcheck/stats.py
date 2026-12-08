"""Honest statistical aggregation engine (v0.5).

Statistical rigor rules:
- Outcome CIs use case-cluster bootstrap (2,000 resamples over cases, NEVER treating
  repeats of the same case as independent trials).
- Trigger CIs use query-cluster bootstrap AND Wilson 95% CI over per-query majority votes.
- Any uplift whose 95% CI includes 0 is flagged `no_clear_difference=True`.
- Computes Cohen's kappa & raw agreement for human calibration and self-vs-cross-judge bias.
"""

from __future__ import annotations

import math
import random
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from skillcheck.linter import load_artifact
from skillcheck.models import BlindingCheckResult, HandLabel, JudgePairResult, RunResult
from skillcheck.planner import min_detectable_uplift, wilson_ci
from skillcheck.pricing import PricingTable


def effective_cost_usd(run: RunResult, pricing: PricingTable | None) -> float | None:
    if run.headline_cost_usd is not None:
        return run.headline_cost_usd
    if pricing is None:
        return None
    for model in (run.requested_model, run.resolved_model):
        if not model:
            continue
        cost = pricing.estimate_cost_usd(
            model,
            tokens_in=run.tokens_in,
            tokens_out=run.tokens_out,
            thinking_tokens=run.thinking_tokens,
            cache_read_tokens=run.cache_read_tokens,
            cache_write_5m_tokens=run.cache_write_5m_tokens,
            cache_write_1h_tokens=run.cache_write_1h_tokens,
            thinking_included_in_output=(run.harness == "claude"),
        )
        if cost is not None:
            return cost
    return None


def _effective_turn1_input_tokens(run: RunResult) -> int | None:
    """Ignore cached pre-fix Cursor turn_1_input_tokens that stored cumulative all-turns input."""
    if run.turn_1_input_tokens is None:
        return None
    if run.harness == "cursor" and run.num_turns > 1:
        all_in = (
            run.tokens_in
            + run.cache_read_tokens
            + run.cache_write_5m_tokens
            + run.cache_write_1h_tokens
        )
        if run.turn_1_input_tokens == all_in:
            return None
    return run.turn_1_input_tokens


if TYPE_CHECKING:
    from skillcheck.cache import RunStore


def _load_skill_description(skill_name: str, artifacts_dir: Path | None) -> str:
    if not artifacts_dir:
        return ""
    candidate = artifacts_dir / "skills" / skill_name
    if not candidate.exists():
        return ""
    try:
        return load_artifact(candidate, kind="skill").description
    except Exception:
        return ""


def _summarize_missed_action(run: RunResult, store: "RunStore | None" = None) -> str:
    prefix = ""
    if run.triggered_skill_name:
        prefix = f"Fired {run.triggered_skill_name} ({run.trigger_class}) — "
    if run.trace and run.trace.timeline:
        steps = [str(t.get("label", "")).strip() for t in run.trace.timeline[:5] if t.get("label")]
        if steps:
            return (prefix + " → ".join(steps))[:220]
    if store is not None:
        raw = store.read_redacted_thread(run.cache_key)
        lines: list[str] = []
        for ln in raw.splitlines():
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            s = re.sub(r"^\d+\.\s*", "", s).replace("**", "").replace("``", "").strip()
            if s and s not in ("Search:", "Search: "):
                lines.append(s)
            if len(lines) >= 3:
                break
        if lines:
            return (prefix + " | ".join(lines))[:220]
    return (prefix + "No skill loaded; answered directly or inspected files.")[:220]


def _bootstrap_percentile_ci(values: list[float], n_resamples: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)
    k = len(values)
    samples = sorted(sum(values[rng.randrange(k)] for _ in range(k)) / k for _ in range(n_resamples))
    return samples[int(0.025 * (n_resamples - 1))], samples[int(0.975 * (n_resamples - 1))]


def cluster_bootstrap_mean_ci(
    clusters: dict[str, list[float]],
    *,
    n_resamples: int = 2000,
    seed: int = 42,
) -> tuple[float, float | None, float | None]:
    """Return (mean, ci_lo, ci_hi) via cluster bootstrap over cluster IDs.

    With fewer than 2 clusters a bootstrap CI is meaningless: ci_lo/ci_hi are None
    (callers must treat that as "too few cases", not as a zero-width interval).
    """
    unit_means = [sum(vals) / len(vals) for vals in clusters.values() if vals]
    if not unit_means:
        return (0.0, None, None)
    point = sum(unit_means) / len(unit_means)
    if len(unit_means) < 2:
        return (round(point, 4), None, None)
    lo, hi = _bootstrap_percentile_ci(unit_means, n_resamples, seed)
    return (round(point, 4), round(lo, 4), round(hi, 4))


def cluster_bootstrap_delta_ci(
    base_clusters: dict[str, list[float]],
    treat_clusters: dict[str, list[float]],
    *,
    n_resamples: int = 2000,
    seed: int = 42,
) -> tuple[float, float | None, float | None, bool]:
    """Paired cluster bootstrap on (treat - base) across matched case IDs.

    Returns (delta_mean, ci_lo, ci_hi, no_clear_difference). With fewer than 2 shared
    cases the CI is (None, None) and no_clear_difference is always True.
    """
    shared = sorted(set(base_clusters) & set(treat_clusters))
    deltas = [
        (sum(treat_clusters[c]) / len(treat_clusters[c]))
        - (sum(base_clusters[c]) / len(base_clusters[c]))
        for c in shared
        if base_clusters[c] and treat_clusters[c]
    ]
    if not deltas:
        return (0.0, None, None, True)
    point = sum(deltas) / len(deltas)
    if len(deltas) < 2:
        return (round(point, 4), None, None, True)
    lo, hi = _bootstrap_percentile_ci(deltas, n_resamples, seed)
    no_clear = (lo <= 0.0 <= hi) or (abs(point) < 1e-6)
    return (round(point, 4), round(lo, 4), round(hi, 4), no_clear)


def cohens_kappa(labels_a: list[str], labels_b: list[str]) -> dict[str, Any]:
    """Compute Cohen's kappa and raw agreement over paired categorical labels.

    kappa is None (status "undefined") when chance agreement is ~1 (both raters use one
    constant label). `low_n` is True below 10 pairs, where kappa is not trustworthy.
    """
    if len(labels_a) != len(labels_b):
        raise ValueError(f"label length mismatch: {len(labels_a)} vs {len(labels_b)}")
    n = len(labels_a)
    if n == 0:
        return {"n": 0, "kappa": None, "raw_agreement": None, "status": "pending", "low_n": True}
    a, b = labels_a, labels_b
    agree = sum(1 for x, y in zip(a, b) if x == y)
    po = agree / n
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in sorted(set(a) | set(b)))
    low_n = n < 10
    if abs(1.0 - pe) < 1e-9:
        return {"n": n, "kappa": None, "raw_agreement": round(po, 3), "status": "undefined", "low_n": low_n}
    kappa = (po - pe) / (1.0 - pe)
    status = "strong" if kappa >= 0.8 else ("acceptable" if kappa >= 0.6 else "weak")
    return {"n": n, "kappa": round(kappa, 3), "raw_agreement": round(po, 3), "status": status, "low_n": low_n}


def artifact_group(run: RunResult) -> str:
    """Skill under test: a rule variant mounted as "<skill>-rule" groups with its skill.

    Rule: strip one trailing "-rule" from the artifact name. Different skills never merge.
    """
    return run.artifact_name.removesuffix("-rule")


def _primary_judge_keys(judge_results: list[JudgePairResult]) -> dict[str, tuple[str, str, str]]:
    """Per judged run harness, the non-self judge with the most pairs (ties: lexicographic)."""
    counts: dict[str, dict[tuple[str, str, str], set[str]]] = defaultdict(lambda: defaultdict(set))
    for jp in judge_results:
        if not jp.is_self_judge:
            counts[jp.harness][(jp.judge_harness, jp.judge_model, jp.judge_input_mode)].add(jp.pair_id)
    return {h: min(c, key=lambda k: (-len(c[k]), k)) for h, c in counts.items()}


def select_primary_judge(judge_results: list[JudgePairResult]) -> list[JudgePairResult]:
    """Non-self results from ONE judge per judged harness (most pairs), one per pair_id."""
    keys = _primary_judge_keys(judge_results)
    seen: set[str] = set()
    out: list[JudgePairResult] = []
    for jp in judge_results:
        if jp.is_self_judge or keys.get(jp.harness) != (jp.judge_harness, jp.judge_model, jp.judge_input_mode):
            continue
        if jp.pair_id not in seen:
            seen.add(jp.pair_id)
            out.append(jp)
    return out


def _judge_summary(judge_results: list[JudgePairResult]) -> dict[str, Any]:
    """judge_used / n_judges are dicts keyed by judged run harness."""
    keys = _primary_judge_keys(judge_results)
    all_judges: dict[str, set[tuple[str, str, str]]] = defaultdict(set)
    for j in judge_results:
        if not j.is_self_judge:
            all_judges[j.harness].add((j.judge_harness, j.judge_model, j.judge_input_mode))
    return {
        "judge_used": {h: {"harness": k[0], "model": k[1], "input_mode": k[2]} for h, k in sorted(keys.items())},
        "n_judges": {h: len(v) for h, v in sorted(all_judges.items())},
    }


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


def summarize_trigger_suite(
    runs: list[RunResult],
    *,
    store: "RunStore | None" = None,
    artifacts_dir: Path | None = None,
    pricing: PricingTable | None = None,
) -> list[dict[str, Any]]:
    """Aggregate trigger recall, false-trigger rate, and built-in/other clash counts per (skill, harness, model, effort).

    Failed runs (non-zero exit / error) and leakage_error runs are excluded and counted in
    n_failed / n_excluded. Per-query majority vote is strict: a query counts as hit when
    more than 50% of its repeats fired our skill (a 1-of-2 split is NOT a hit).
    """
    pt = pricing if pricing is not None else PricingTable.load()
    grouped: dict[tuple[str, str, str, str], list[RunResult]] = defaultdict(list)
    n_failed: dict[tuple[str, str, str, str], int] = defaultdict(int)
    n_excluded: dict[tuple[str, str, str, str], int] = defaultdict(int)
    for r in runs:
        if r.mode != "trigger":
            continue
        gkey = (r.artifact_name, r.harness, r.requested_model, r.effort)
        if r.leakage_error:
            n_excluded[gkey] += 1
        elif r.exit_code != 0 or r.error:
            n_failed[gkey] += 1
        else:
            grouped[gkey].append(r)

    rows: list[dict[str, Any]] = []
    for (skill, harness, model, effort), items in sorted(grouped.items()):
        gkey = (skill, harness, model, effort)
        pos_by_q: dict[str, list[float]] = defaultdict(list)
        neg_by_q: dict[str, list[float]] = defaultdict(list)
        class_counts = {"ours": 0, "builtin": 0, "other": 0, "none": 0}
        pos_class_counts = {"ours": 0, "builtin": 0, "other": 0, "none": 0}
        query_details: dict[str, dict[str, Any]] = {}

        for r in items:
            cls = r.trigger_class
            class_counts[cls] = class_counts.get(cls, 0) + 1
            fired_ours = 1.0 if cls == "ours" else 0.0
            q_rec = query_details.setdefault(
                r.case_id,
                {
                    "case_id": r.case_id,
                    "expect_trigger": bool(r.expect_trigger),
                    "prompt": r.prompt,
                    "repeats": 0,
                    "ours_hits": 0,
                    "builtin_hits": 0,
                    "other_hits": 0,
                    "fired_names": [],
                    "missed_examples": [],
                },
            )
            q_rec["repeats"] += 1
            if cls == "ours":
                q_rec["ours_hits"] += 1
            elif cls == "builtin":
                q_rec["builtin_hits"] += 1
            elif cls == "other":
                q_rec["other_hits"] += 1
            if r.triggered_skill_name:
                q_rec["fired_names"].append(r.triggered_skill_name)
            if r.expect_trigger and cls != "ours" and len(q_rec["missed_examples"]) < 2:
                q_rec["missed_examples"].append(
                    {
                        "repeat": r.repeat,
                        "trigger_class": cls,
                        "fired_skill": r.triggered_skill_name,
                        "what_it_did": _summarize_missed_action(r, store),
                    }
                )

            if r.expect_trigger:
                pos_by_q[r.case_id].append(fired_ours)
                pos_class_counts[cls] = pos_class_counts.get(cls, 0) + 1
            else:
                neg_by_q[r.case_id].append(fired_ours)

        rec_mean, rec_lo, rec_hi = cluster_bootstrap_mean_ci(pos_by_q)
        fpr_mean, fpr_lo, fpr_hi = cluster_bootstrap_mean_ci(neg_by_q)

        # Majority-vote Wilson CI over independent queries
        pos_maj_hits = sum(1 for vs in pos_by_q.values() if (sum(vs) / len(vs)) > 0.5)
        neg_maj_fp = sum(1 for vs in neg_by_q.values() if (sum(vs) / len(vs)) > 0.5)
        w_rec_lo, w_rec_hi = wilson_ci(pos_maj_hits, len(pos_by_q))
        w_fpr_lo, w_fpr_hi = wilson_ci(neg_maj_fp, len(neg_by_q))

        tp = sum(sum(vs) for vs in pos_by_q.values())
        fp = sum(sum(vs) for vs in neg_by_q.values())
        precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None

        latencies = [r.latency_s for r in items if r.latency_s > 0]
        costs = [c for r in items if (c := effective_cost_usd(r, pt)) is not None]

        rows.append(
            {
                "skill": skill,
                "skill_description": _load_skill_description(skill, artifacts_dir),
                "harness": harness,
                "model": model,
                "resolved_model": items[0].resolved_model,
                "effort": effort,
                "isolation_mode": items[0].isolation_mode,
                "isolation_note": items[0].isolation_note,
                "n_failed": n_failed[gkey],
                "n_excluded": n_excluded[gkey],
                "majority_rule": "strict (>50% of repeats)",
                "n_pos_queries": len(pos_by_q),
                "n_neg_queries": len(neg_by_q),
                "total_runs": len(items),
                "recall": rec_mean,
                "recall_ci": [rec_lo, rec_hi],
                "recall_wilson_maj": [round(w_rec_lo, 4), round(w_rec_hi, 4)],
                "fpr": fpr_mean,
                "fpr_ci": [fpr_lo, fpr_hi],
                "fpr_wilson_maj": [round(w_fpr_lo, 4), round(w_fpr_hi, 4)],
                "precision": precision,
                "class_counts": class_counts,
                "pos_class_counts": pos_class_counts,
                "median_latency_s": round(statistics.median(latencies), 2) if latencies else 0.0,
                "mean_cost_usd": round(sum(costs) / len(costs), 6) if costs else None,
                "cost_label": "estimated" if (costs and items[0].cost_label == "n/a") else items[0].cost_label,
                "queries": sorted(query_details.values(), key=lambda x: x["case_id"]),
            }
        )
    return rows


def summarize_outcomes(
    runs: list[RunResult],
    judge_pairs: list[JudgePairResult],
    *,
    pricing: PricingTable | None = None,
) -> dict[str, Any]:
    """Build Model-Tier ROI rows, Pure-Harness anchor comparison, Rules-vs-Skills, and Pareto points."""
    pt = pricing if pricing is not None else PricingTable.load()
    # One judge only: mixing judges would count a pair several times.
    judge_info = _judge_summary(judge_pairs)
    judge_pairs = select_primary_judge(judge_pairs)
    run_by_id = {r.run_id: r for r in runs}

    def jp_scope(jp: JudgePairResult) -> tuple[str, str] | None:
        tr = run_by_id.get(jp.run_id_b)
        return (tr.effort, artifact_group(tr)) if tr else None

    def jp_in_arm(jp: JudgePairResult, harness: str, model: str, effort: str, artifact: str) -> bool:
        if jp.harness != harness or jp.model != model:
            return False
        scope = jp_scope(jp)
        # off runs may be stored under a placeholder artifact name; match them on the treatment's artifact
        return scope is None or (scope[0] == effort and artifact in (scope[1], "off"))

    clean_outcomes = [
        r for r in runs if r.mode == "outcome" and r.exit_code == 0 and not r.leakage_error and not r.error
    ]

    # Group by (harness, requested_model, effort, artifact, condition)
    ArmKey = tuple[str, str, str, str, str]
    arm_runs: dict[ArmKey, list[RunResult]] = defaultdict(list)
    for r in clean_outcomes:
        arm_runs[(r.harness, r.requested_model, r.effort, artifact_group(r), r.condition)].append(r)

    arms: list[dict[str, Any]] = []
    # Also retain cluster dicts for paired uplift computation
    hidden_clusters: dict[ArmKey, dict[str, list[float]]] = {}
    tdd_clusters: dict[ArmKey, dict[str, list[float]]] = {}
    allpass_clusters: dict[ArmKey, dict[str, list[float]]] = {}

    for (harness, model, effort, artifact, cond), items in sorted(arm_runs.items()):
        h_cl: dict[str, list[float]] = defaultdict(list)
        a_cl: dict[str, list[float]] = defaultdict(list)
        t_cl: dict[str, list[float]] = defaultdict(list)
        lat_vals: list[float] = []
        cost_vals: list[float] = []
        tok_vals: list[int] = []
        t1_vals: list[int] = []
        denials_total = 0
        skill_trigger_hits = 0

        for r in items:
            det = r.deterministic
            tr = r.trace
            h_cl[r.case_id].append(det.hidden_pass_rate if det else 0.0)
            a_cl[r.case_id].append(1.0 if (det and det.hidden_tests_pass) else 0.0)
            t_cl[r.case_id].append(tr.effective_workflow_score if tr else 0.0)
            if r.trigger_class == "ours":
                skill_trigger_hits += 1
            if r.latency_s > 0:
                lat_vals.append(r.latency_s)
            if (eff_cost := effective_cost_usd(r, pt)) is not None:
                cost_vals.append(eff_cost)
            tok_vals.append(r.total_tokens)
            if (t1 := _effective_turn1_input_tokens(r)) is not None:
                t1_vals.append(t1)
            denials_total += len(r.permission_denials)

        hidden_clusters[(harness, model, effort, artifact, cond)] = h_cl
        allpass_clusters[(harness, model, effort, artifact, cond)] = a_cl
        tdd_clusters[(harness, model, effort, artifact, cond)] = t_cl

        h_mean, h_lo, h_hi = cluster_bootstrap_mean_ci(h_cl)
        a_mean, a_lo, a_hi = cluster_bootstrap_mean_ci(a_cl)
        t_mean, t_lo, t_hi = cluster_bootstrap_mean_ci(t_cl)

        # Judge rubric averages for this arm (excluding self-judge and rule_vs_skill)
        j_scores: list[float] = []
        for jp in judge_pairs:
            if not jp_in_arm(jp, harness, model, effort, artifact):
                continue
            if jp.comparison not in ("skill_vs_off", "rule_vs_off"):
                continue
            if jp.cond_a == cond:
                j_scores.append(jp.mean_rubric_a)
            elif jp.cond_b == cond:
                j_scores.append(jp.mean_rubric_b)

        saturation_flag = "ceiling" if (cond == "off" and h_mean >= 0.95) else (
            "floor" if (cond == "off" and h_mean <= 0.05) else "ok"
        )

        j_sorted = sorted(j_scores)
        arms.append(
            {
                "harness": harness,
                "model": model,
                "resolved_model": items[0].resolved_model,
                "tier": items[0].model_tier,
                "effort": effort,
                "artifact_name": artifact,
                "condition": cond,
                "isolation_mode": items[0].isolation_mode,
                "isolation_note": items[0].isolation_note,
                "n_cases": len(h_cl),
                "n_runs": len(items),
                "skill_trigger_hits": skill_trigger_hits,
                "skill_trigger_rate": round(skill_trigger_hits / len(items), 4) if items else 0.0,
                "hidden_pass_rate": h_mean,
                "hidden_pass_ci": [h_lo, h_hi],
                "all_pass_rate": a_mean,
                "all_pass_ci": [a_lo, a_hi],
                "tdd_compliance": t_mean,
                "tdd_compliance_ci": [t_lo, t_hi],
                "judge_rubric_mean": round(sum(j_scores) / len(j_scores), 3) if j_scores else None,
                "judge_rubric_min": round(min(j_scores), 3) if j_scores else None,
                "judge_rubric_max": round(max(j_scores), 3) if j_scores else None,
                "judge_rubric_q1": round(_percentile(j_sorted, 0.25), 3) if j_sorted else None,
                "judge_rubric_q3": round(_percentile(j_sorted, 0.75), 3) if j_sorted else None,
                "median_latency_s": round(statistics.median(lat_vals), 2) if lat_vals else 0.0,
                "mean_cost_usd": round(sum(cost_vals) / len(cost_vals), 6) if cost_vals else None,
                "cost_label": "estimated" if (cost_vals and items[0].cost_label == "n/a") else items[0].cost_label,
                "median_total_tokens": int(statistics.median(tok_vals)) if tok_vals else 0,
                "median_turn1_tokens": int(statistics.median(t1_vals)) if t1_vals else None,
                "n_turn1": len(t1_vals),
                "permission_denials_total": denials_total,
                "saturation_flag": saturation_flag,
            }
        )

    # Paired uplifts per (harness, model, effort, artifact): skill_on vs off, and rule_on vs off
    uplifts: list[dict[str, Any]] = []
    arm_index = {(a["harness"], a["model"], a["effort"], a["artifact_name"], a["condition"]): a for a in arms}
    targets = sorted({k[:4] for k in arm_index if k[4] != "off"})
    for harness, model, effort, artifact in targets:
        off_key = (harness, model, effort, artifact, "off")
        if off_key not in arm_index:
            off_key = (harness, model, effort, "off", "off")  # placeholder-named off arm
        off_arm = arm_index.get(off_key)
        if not off_arm:
            continue
        for treat_cond in ("skill_on", "rule_on"):
            tr_key = (harness, model, effort, artifact, treat_cond)
            tr_arm = arm_index.get(tr_key)
            if not tr_arm:
                continue
            d_hid, lo_hid, hi_hid, ncd_hid = cluster_bootstrap_delta_ci(
                hidden_clusters[off_key], hidden_clusters[tr_key]
            )
            d_tdd, lo_tdd, hi_tdd, ncd_tdd = cluster_bootstrap_delta_ci(
                tdd_clusters[off_key], tdd_clusters[tr_key]
            )
            off_cases, on_cases = set(hidden_clusters[off_key]), set(hidden_clusters[tr_key])
            lat_delta = round(tr_arm["median_latency_s"] - off_arm["median_latency_s"], 2)
            cost_delta = (
                round(tr_arm["mean_cost_usd"] - off_arm["mean_cost_usd"], 6)
                if (tr_arm["mean_cost_usd"] is not None and off_arm["mean_cost_usd"] is not None)
                else None
            )
            t1_tax = (
                tr_arm["median_turn1_tokens"] - off_arm["median_turn1_tokens"]
                if (tr_arm["median_turn1_tokens"] is not None and off_arm["median_turn1_tokens"] is not None)
                else None
            )
            # Pairwise win rate from non-self judge
            comp_name = "skill_vs_off" if treat_cond == "skill_on" else "rule_vs_off"
            jp_sub = [
                jp
                for jp in judge_pairs
                if jp.comparison == comp_name
                and jp_in_arm(jp, harness, model, effort, artifact)
            ]
            wins = sum(1 for jp in jp_sub if jp.agreed_winner == "b")
            losses = sum(1 for jp in jp_sub if jp.agreed_winner == "a")
            ties = sum(1 for jp in jp_sub if jp.agreed_winner == "tie")

            if jp_sub:
                off_j_cl: dict[str, list[float]] = defaultdict(list)
                on_j_cl: dict[str, list[float]] = defaultdict(list)
                for jp in jp_sub:
                    off_j_cl[jp.case_id].append(jp.mean_rubric_a)
                    on_j_cl[jp.case_id].append(jp.mean_rubric_b)
                off_j_mean: float | None = round(sum(jp.mean_rubric_a for jp in jp_sub) / len(jp_sub), 3)
                on_j_mean: float | None = round(sum(jp.mean_rubric_b for jp in jp_sub) / len(jp_sub), 3)
                off_j_min: float | None = round(min(jp.mean_rubric_a for jp in jp_sub), 3)
                off_j_max: float | None = round(max(jp.mean_rubric_a for jp in jp_sub), 3)
                on_j_min: float | None = round(min(jp.mean_rubric_b for jp in jp_sub), 3)
                on_j_max: float | None = round(max(jp.mean_rubric_b for jp in jp_sub), 3)
                d_j, lo_j, hi_j, ncd_j = cluster_bootstrap_delta_ci(off_j_cl, on_j_cl)
                j_delta_ci: list[float] | None = [lo_j, hi_j]
            else:
                off_j_mean = None
                on_j_mean = None
                off_j_min = None
                off_j_max = None
                on_j_min = None
                on_j_max = None
                d_j = None
                j_delta_ci = None
                ncd_j = True

            uplifts.append(
                {
                    "harness": harness,
                    "model": model,
                    "resolved_model": off_arm["resolved_model"],
                    "artifact_name": artifact,
                    "effort": effort,
                    "n_shared": len(off_cases & on_cases),
                    "n_dropped_off": len(on_cases - off_cases),
                    "n_dropped_on": len(off_cases - on_cases),
                    "too_few_cases": len(off_cases & on_cases) < 2,
                    "tier": off_arm["tier"],
                    "isolation_mode": off_arm["isolation_mode"],
                    "treatment": treat_cond,
                    "off_hidden_rate": off_arm["hidden_pass_rate"],
                    "on_hidden_rate": tr_arm["hidden_pass_rate"],
                    "hidden_delta": d_hid,
                    "hidden_delta_ci": [lo_hid, hi_hid],
                    "no_clear_difference": ncd_hid,
                    "off_tdd": off_arm["tdd_compliance"],
                    "on_tdd": tr_arm["tdd_compliance"],
                    "off_skill_hits": off_arm["skill_trigger_hits"],
                    "on_skill_hits": tr_arm["skill_trigger_hits"],
                    "on_runs": tr_arm["n_runs"],
                    "tdd_delta": d_tdd,
                    "tdd_delta_ci": [lo_tdd, hi_tdd],
                    "tdd_no_clear_difference": ncd_tdd,
                    "off_judge_mean": off_j_mean,
                    "on_judge_mean": on_j_mean,
                    "off_judge_min": off_j_min,
                    "off_judge_max": off_j_max,
                    "on_judge_min": on_j_min,
                    "on_judge_max": on_j_max,
                    "judge_delta": d_j,
                    "judge_delta_ci": j_delta_ci,
                    "judge_no_clear_difference": ncd_j,
                    "latency_delta_s": lat_delta,
                    "cost_delta_usd": cost_delta,
                    "cost_label": off_arm["cost_label"],
                    "turn1_context_tax_tokens": t1_tax,
                    "turn1_n_off": off_arm["n_turn1"],
                    "turn1_n_on": tr_arm["n_turn1"],
                    "judge_wins": wins,
                    "judge_losses": losses,
                    "judge_ties": ties,
                }
            )

    has_trace_check = any(
        r.trace is not None
        and (
            r.trace.workflow_score is not None
            or r.trace.tdd_compliance_score > 0
            or r.trace.test_before_impl
            or r.trace.red_before_green
            or r.trace.vertical_slice_cycles > 0
        )
        for r in clean_outcomes
    )
    has_judge_scores = any(a["judge_rubric_mean"] is not None for a in arms)
    primary_metric = "trace" if has_trace_check else ("judge" if has_judge_scores else "hidden_pass")

    return {"primary_metric": primary_metric, "arms": arms, "uplifts": uplifts, **judge_info}


def _isolation_audit(runs: list[RunResult]) -> dict[str, str]:
    """Per-harness isolation facts as recorded on the runs (not hard-coded claims)."""
    by_h: dict[str, list[RunResult]] = defaultdict(list)
    for r in runs:
        by_h[r.harness].append(r)
    out: dict[str, str] = {}
    for h, rs in sorted(by_h.items()):
        modes = "/".join(sorted({r.isolation_mode for r in rs}))
        parts = [f"isolation={modes}", f"n_runs={len(rs)}"]
        for label, sizes in (
            ("skills visible", [len(r.available_skills) for r in rs]),
            ("MCP servers", [len(r.loaded_mcps) for r in rs]),
        ):
            if any(sizes):
                parts.append(f"{label}: {min(sizes)}-{max(sizes)} per run")
        note = next((r.isolation_note for r in rs if r.isolation_note), "")
        out[h] = "; ".join(parts) + (f"; {note}" if note else "")
    return out


def _power_note(runs: list[RunResult]) -> str:
    outcomes = [r for r in runs if r.mode == "outcome"]
    if not outcomes:
        return (
            "Repeats of one case are correlated; CIs are cluster-bootstrapped over cases/queries. "
            "Small differences are marked 'No clear difference'."
        )
    per_arm_case: dict[tuple[str, ...], int] = defaultdict(int)
    for r in outcomes:
        per_arm_case[(r.harness, r.requested_model, r.effort, artifact_group(r), r.condition, r.case_id)] += 1
    n_cases = len({r.case_id for r in outcomes})
    repeats = max(per_arm_case.values())
    n_eff = n_cases * repeats / (1.0 + (repeats - 1) * 0.5)
    mde, capped = min_detectable_uplift(n_eff, 0.5)
    mde_txt = f">={mde * 100:.0f} pp" if capped else f"~{mde * 100:.0f} pp"
    return (
        f"With {n_cases} cases x up to {repeats} repeats per arm, repeats of one case are correlated; "
        f"CIs are cluster-bootstrapped over cases/queries and resolve effects of about {mde_txt} "
        "(80% power, 50% baseline, ICC 0.5). Smaller differences are marked 'No clear difference'."
    )


def summarize_trust(
    runs: list[RunResult],
    judge_pairs: list[JudgePairResult],
    blinding_checks: list[BlindingCheckResult],
    hand_labels: list[HandLabel],
) -> dict[str, Any]:
    total_runs = len(runs)
    leak_count = sum(1 for r in runs if r.leakage_error)
    denial_runs = sum(1 for r in runs if r.permission_denials)

    # Human vs primary non-self judge kappa
    non_self = select_primary_judge(judge_pairs)
    judge_info = _judge_summary(judge_pairs)
    self_only = [jp for jp in judge_pairs if jp.is_self_judge]
    jp_by_id = {jp.pair_id: jp for jp in non_self}
    h_w: list[str] = []
    j_w: list[str] = []
    for hl in hand_labels:
        if hl.pair_id in jp_by_id:
            h_w.append(hl.human_winner)
            j_w.append(jp_by_id[hl.pair_id].agreed_winner)
    kappa_info = cohens_kappa(h_w, j_w)

    # Self-vs-cross judge anecdotal bias check
    cross_by_id = jp_by_id
    s_labels: list[str] = []
    c_labels: list[str] = []
    for sj in self_only:
        if sj.pair_id in cross_by_id:
            s_labels.append(sj.agreed_winner)
            c_labels.append(cross_by_id[sj.pair_id].agreed_winner)
    self_bias = {
        "n": len(s_labels),
        "label": f"Anecdotal (n={len(s_labels)})",
        "agreement": cohens_kappa(s_labels, c_labels) if s_labels else None,
        "self_favors_on_rate": round(sum(1 for x in s_labels if x == "b") / len(s_labels), 3) if s_labels else None,
        "cross_favors_on_rate": round(sum(1 for x in c_labels if x == "b") / len(c_labels), 3) if c_labels else None,
    }

    # Blinding check: accuracy over decisive guesses only; "unsure" is reported separately.
    b_n = len(blinding_checks)
    decisive = [b for b in blinding_checks if b.guessed_on_side != "unsure"]
    b_correct = sum(1 for b in decisive if b.correct)
    b_acc = round(b_correct / len(decisive), 3) if decisive else None
    if b_n == 0:
        b_status = "pending"
    else:
        lo, hi = wilson_ci(b_correct, len(decisive))
        if len(decisive) >= 10 and hi < 0.7:
            b_status = "clean"
        elif decisive and lo > 0.5:
            b_status = "warning"
        else:
            b_status = "inconclusive"

    # Privacy mode pill
    if not judge_pairs:
        privacy_mode = "Deterministic Only (no external judge)"
    else:
        modes = sorted({jp.judge_input_mode for jp in judge_pairs})
        judges = sorted({f"{jp.judge_harness}:{jp.judge_model}" for jp in judge_pairs if not jp.is_self_judge}) or sorted(
            {f"{jp.judge_harness}:{jp.judge_model}" for jp in judge_pairs}
        )
        privacy_mode = f"{'/'.join(modes)} via {', '.join(judges[:2])}"

    return {
        "total_runs": total_runs,
        "leak_count": leak_count,
        "denial_runs": denial_runs,
        "kappa": kappa_info,
        "blinding": {
            "n": b_n,
            "n_decisive": len(decisive),
            "n_unsure": b_n - len(decisive),
            "correct": b_correct,
            "accuracy": b_acc,
            "status": b_status,
        },
        "self_judge_bias": self_bias,
        "privacy_mode": privacy_mode,
        **judge_info,
        "isolation_audit_by_harness": _isolation_audit(runs),
        "power_note": _power_note(runs),
    }
