"""Report payload builder and offline single-file dashboard generator.

`build_report_payload` assembles everything the web app shows (also served by `/api/data`);
`generate_dashboard` injects it into the prebuilt single-file React bundle.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from skillcheck.cache import RunStore
from skillcheck.linter import lint_artifact, load_artifact, parse_frontmatter
from skillcheck.models import HandLabel, RunResult
from skillcheck.pricing import PricingTable
from skillcheck.redactor import scrub_paths_and_secrets
from skillcheck.stats import (
    effective_cost_usd,
    summarize_outcomes,
    summarize_trigger_suite,
    summarize_trust,
)

log = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OFFLINE_HTML_HELP = "cd web && npm ci && npm run build:offline"


def sanitize_for_report(text: str) -> str:
    """Scrub home paths, usernames, emails and secrets from report data."""
    return scrub_paths_and_secrets(text) if text else ""


def scrub_obj(obj: Any) -> Any:
    """Recursively sanitize every string in a JSON-like structure."""
    if isinstance(obj, str):
        return sanitize_for_report(obj)
    if isinstance(obj, list):
        return [scrub_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub_obj(v) for k, v in obj.items()}
    return obj


def resolve_artifacts_dir(artifacts_dir: Path | None = None) -> Path:
    """Explicit argument, else ./artifacts if present, else <repo>/artifacts. Warns if none exists."""
    if artifacts_dir is not None:
        path = artifacts_dir
    elif (Path.cwd() / "artifacts").is_dir():
        path = Path.cwd() / "artifacts"
    else:
        path = _REPO_ROOT / "artifacts"
    if not path.is_dir():
        log.warning("artifacts dir not found: %s (skill/rule panels will be empty)", path)
    return path


def _what_it_does(body: str) -> str:
    lines = body.splitlines()
    i, para = 0, []
    while i < len(lines) and (not lines[i].strip() or (not para and lines[i].startswith("# ") and not i)):
        i += 1
    if i < len(lines) and lines[i].startswith("# "):
        i += 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    while i < len(lines) and lines[i].strip() and not lines[i].lstrip().startswith("#"):
        para.append(lines[i].strip())
        i += 1
    return " ".join(para)


def build_artifacts_summary(art_root: Path, runs: list[RunResult]) -> list[dict[str, Any]]:
    """Describe every skill/rule under art_root. Never raises."""
    manifest: dict[str, dict[str, Any]] = {}
    try:
        mf = yaml.safe_load((art_root / "manifest.yaml").read_text(encoding="utf-8")) or {}
        for key in ("skills", "rules"):
            for e in mf.get(key) or []:
                manifest[f"{key}:{e.get('name')}"] = e
    except FileNotFoundError:
        pass
    except Exception as exc:
        log.warning("manifest.yaml unreadable (%s: %s)", type(exc).__name__, exc)
    # Runs store artifact_name = folder/file stem (not frontmatter name); match on (name, kind).
    modes: dict[tuple[str, str], set[str]] = {}
    for r in runs:
        modes.setdefault((r.artifact_name, r.artifact_kind), set()).add(r.mode)

    out: list[dict[str, Any]] = []
    for sub, kind in (("skills", "skill"), ("rules", "rule")):
        d = art_root / sub
        if not d.is_dir():
            continue
        for item in sorted(d.iterdir()):
            try:
                if kind == "skill":
                    if not item.is_dir():
                        continue
                    main, name = item / "SKILL.md", item.name
                    files = ["SKILL.md"] + sorted(
                        f.relative_to(item).as_posix()
                        for f in item.rglob("*")
                        if f.is_file()
                        and f.name != "SKILL.md"
                        and not any(
                            part.startswith(".") or part == "__pycache__"
                            for part in f.relative_to(item).parts
                        )
                    )
                else:
                    if item.suffix != ".md":
                        continue
                    main, name, files = item, item.stem, [item.name]
                spec = load_artifact(item, kind)
                fm, body, _ = parse_frontmatter(main.read_text(encoding="utf-8"))
                src = str((manifest.get(f"{sub}:{name}") or {}).get("source") or "")
                m = re.search(r"([\w.-]+)/SKILL\.md", src) if kind == "rule" else None
                seen = modes.get((name, kind), set())
                out.append(
                    {
                        "name": sanitize_for_report(name),
                        "kind": kind,
                        "when_to_use": sanitize_for_report(spec.description) if kind == "skill" else "",
                        "what_it_does": sanitize_for_report(_what_it_does(body)),
                        "sections": [sanitize_for_report(x[3:].strip()) for x in body.splitlines() if x.startswith("## ")],
                        "files": [sanitize_for_report(f) for f in files],
                        "size_tokens": spec.body_tokens,
                        "frontmatter_tokens": spec.frontmatter_tokens if kind == "skill" else None,
                        "source": sanitize_for_report(src),
                        "derived_from": sanitize_for_report(m.group(1)) if m else None,
                        "tested_in": [t for t, mode in (("triggers", "trigger"), ("outcomes", "outcome")) if mode in seen],
                    }
                )
            except Exception as exc:
                log.warning("skipping artifact %s: %s: %s", item, type(exc).__name__, exc)
    return out


def _section(name: str, fn: Callable[[], Any], default: Any = None) -> Any:
    """Run one optional payload section; a failure logs and yields `default` instead of a 500."""
    try:
        return fn()
    except Exception:
        log.warning("report section %r failed", name, exc_info=True)
        return default


def _lint_rows(art_root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sub, kind in (("skills", "skill"), ("rules", "rule")):
        d = art_root / sub
        if not d.exists():
            continue
        for item in sorted(d.iterdir()):
            if item.name.startswith("."):
                continue
            try:
                rep = lint_artifact(item, kind=kind)  # type: ignore[arg-type]
            except Exception as exc:
                log.warning("lint skipped %s: %s: %s", item, type(exc).__name__, exc)
                continue
            display_name = (
                f"{rep.artifact_name} ({item.name})"
                if item.is_dir() and item.name != rep.artifact_name
                else rep.artifact_name
            )
            rows.append(
                {
                    "name": display_name,
                    "kind": rep.artifact_kind,
                    "valid": rep.valid,
                    "dmi": rep.disable_model_invocation,
                    "frontmatter_tokens": rep.frontmatter_tokens,
                    "body_tokens": rep.body_tokens,
                    "warnings": [f"{f.code}: {f.message}" for f in rep.findings],
                }
            )
    return rows


def _is_clean_outcome(r: RunResult) -> bool:
    return r.mode == "outcome" and r.exit_code == 0 and not r.error and not r.leakage_error


def _judge_index(judge_pairs: list[Any]) -> dict[tuple[str, str, str, int, str], list[dict[str, Any]]]:
    idx: dict[tuple[str, str, str, int, str], list[dict[str, Any]]] = {}
    for jp in judge_pairs:
        idx.setdefault((jp.harness, jp.model, jp.case_id, jp.repeat, jp.comparison), []).append(
            {
                "judge": f"{jp.judge_harness}:{jp.judge_model}",
                "is_self": jp.is_self_judge,
                "input_mode": jp.judge_input_mode,
                "winner": jp.agreed_winner,
                "order_ab": jp.order_ab_winner,
                "order_ba": jp.order_ba_winner,
                "mean_a": jp.mean_rubric_a,
                "mean_b": jp.mean_rubric_b,
                "rubric_a": jp.rubric_scores_a,
                "rubric_b": jp.rubric_scores_b,
                "rationale": jp.rationale,
            }
        )
    return idx


def _evidence(runs: list[RunResult], judge_pairs: list[Any], pt: PricingTable | None) -> list[dict[str, Any]]:
    jp_by_key = _judge_index(judge_pairs)
    # Representative run per (harness, model, case, condition) is chosen first: lowest repeat.
    reps: dict[tuple[str, str, str, str], RunResult] = {}
    for r in runs:
        if not _is_clean_outcome(r):
            continue
        k = (r.harness, r.requested_model, r.case_id, r.condition)
        if k not in reps or r.repeat < reps[k].repeat:
            reps[k] = r

    evidence_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in sorted(reps.values(), key=lambda x: (x.harness, x.requested_model, x.case_id, x.condition)):
        rec = evidence_map.setdefault(
            (r.harness, r.requested_model, r.case_id),
            {
                "id": f"{r.harness}|{r.requested_model}|{r.case_id}",
                "harness": r.harness,
                "model": r.requested_model,
                "resolved_model": r.resolved_model,
                "effort": r.effort,
                "tier": r.model_tier,
                "isolation_mode": r.isolation_mode,
                "isolation_note": r.isolation_note,
                "case_id": r.case_id,
                "conditions": {},
                "judge_notes": [],
            },
        )
        cost = effective_cost_usd(r, pt)
        rec["conditions"][r.condition] = {
            "cache_key": r.cache_key,
            "repeat": r.repeat,
            "hidden_pass_rate": r.deterministic.hidden_pass_rate if r.deterministic else None,
            "hidden_passed": r.deterministic.hidden_passed_count if r.deterministic else 0,
            "hidden_total": r.deterministic.hidden_total_count if r.deterministic else 0,
            "agent_tests_pass": r.deterministic.agent_tests_pass if r.deterministic else False,
            "new_test_functions": r.deterministic.new_test_functions if r.deterministic else 0,
            "tdd_compliance": r.trace.effective_workflow_score if r.trace else 0.0,
            "test_before_impl": r.trace.test_before_impl if r.trace else False,
            "red_before_green": r.trace.red_before_green if r.trace else False,
            "vertical_cycles": r.trace.vertical_slice_cycles if r.trace else 0,
            "trigger_class": r.trigger_class,
            "triggered_skill": r.triggered_skill_name,
            "resolved_model": r.resolved_model,
            "effort": r.effort,
            "latency_s": r.latency_s,
            "cost_usd": cost,
            "cost_label": "estimated" if (cost is not None and r.cost_label == "n/a") else r.cost_label,
            "tokens_total": r.total_tokens,
            "thinking_tokens": r.thinking_tokens,
            "permission_denials": len(r.permission_denials),
            "timeline": (r.trace.timeline if r.trace else [])[:24],
            "diff": r.git_diff[:5000],
        }
        for comp in ("skill_vs_off", "rule_vs_off", "rule_vs_skill"):
            for jn in jp_by_key.get((r.harness, r.requested_model, r.case_id, r.repeat, comp), []):
                entry = {"comparison": comp, **jn}
                if entry not in rec["judge_notes"]:
                    rec["judge_notes"].append(entry)
    return sorted(evidence_map.values(), key=lambda x: (x["case_id"], x["harness"], x["model"]))


def _missed_outcomes(runs: list[RunResult], triggers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """skill_on outcome runs where our skill did not trigger."""
    skill_desc_by_name = {
        row["skill"]: row.get("skill_description", "") for row in triggers if row.get("skill_description")
    }
    groups: dict[tuple[str, str, str, str], list[RunResult]] = {}
    for r in runs:
        if _is_clean_outcome(r) and r.condition == "skill_on":
            groups.setdefault((r.artifact_name, r.harness, r.requested_model, r.case_id), []).append(r)

    out: list[dict[str, Any]] = []
    for (sk, h, m, cid), group in sorted(groups.items()):
        missed = [r for r in group if r.trigger_class != "ours"]
        if not missed:
            continue
        rep = min(missed, key=lambda r: r.repeat)
        steps = [
            str(t.get("label", "")).strip() for t in (rep.trace.timeline[:5] if rep.trace else []) if t.get("label")
        ]
        what_it_did = " → ".join(steps) if steps else "Implemented directly without loading skill."
        if rep.triggered_skill_name:
            what_it_did = f"Fired {rep.triggered_skill_name} ({rep.trigger_class}) — {what_it_did}"
        out.append(
            {
                "skill": sk,
                "harness": h,
                "model": m,
                "case_id": cid,
                "skill_description": skill_desc_by_name.get(sk, ""),
                "prompt": rep.prompt[:240],
                "trigger_class": rep.trigger_class,
                "fired_skill": rep.triggered_skill_name,
                "what_it_did": what_it_did,
                "missed_count": len(missed),
                "total_count": len(group),
            }
        )
    return out


def _load_holdout(ho_dir: Path, ver: str) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Per-query trigger hits for one holdout version; malformed result.json files are skipped."""
    qs: dict[str, dict[str, Any]] = {}
    meta: dict[str, str] = {}
    for f in sorted((ho_dir / ver / "items").glob("*/result.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            cid = r["case_id"]
            if not meta:
                meta = {
                    "skill": str(r.get("artifact_name", "tdd")),
                    "harness": str(r.get("harness", "claude")),
                    "model": str(r.get("requested_model", "haiku")),
                }
            q = qs.setdefault(
                cid, {"expect": bool(r.get("expect_trigger")), "prompt": r.get("prompt", ""), "hits": 0, "n": 0}
            )
            q["n"] += 1
            q["hits"] += r.get("trigger_class") == "ours"
        except Exception as exc:
            log.warning("skipping malformed holdout result %s: %s: %s", f, type(exc).__name__, exc)
    return qs, meta


def _fix_loop(
    ho_dir: Path, art_root: Path, triggers: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Held-out fix test: v1 vs v2 skill description on queries v2 was never tuned on."""
    if not ((ho_dir / "v1" / "items").exists() and (ho_dir / "v2" / "items").exists()):
        return None
    v1, m1 = _load_holdout(ho_dir, "v1")
    v2, m2 = _load_holdout(ho_dir, "v2")
    if m1 and m2 and m1 != m2:
        log.warning("holdout v1/v2 differ (%s vs %s); not attaching fix_loop data", m1, m2)
        return None
    meta = m2 or m1
    fl_skill = meta.get("skill", "tdd")
    fl_harness = meta.get("harness", "claude")
    fl_model = meta.get("model", "haiku")

    def _sum(qs: dict[str, dict[str, Any]], pos: bool) -> tuple[int, int]:
        rows = [q for q in qs.values() if q["expect"] == pos]
        return sum(q["hits"] for q in rows), sum(q["n"] for q in rows)

    after_desc = ""
    v2_dir = art_root / "skills" / f"{fl_skill}-v2"
    if v2_dir.exists():
        try:
            after_desc = load_artifact(v2_dir, kind="skill").description
        except Exception as exc:
            log.warning("could not load %s: %s: %s", v2_dir, type(exc).__name__, exc)
    before_desc = next(
        (
            r.get("skill_description", "")
            for r in triggers
            if r["skill"] == fl_skill and r["harness"] == fl_harness and r["model"] == fl_model
        ),
        "",
    )
    r1, r2, f1, f2 = _sum(v1, True), _sum(v2, True), _sum(v1, False), _sum(v2, False)
    return {
        "skill": fl_skill,
        "harness": fl_harness,
        "model": fl_model,
        "before_description": before_desc,
        "after_description": after_desc,
        "before_recall_hits": r1[0],
        "before_recall_total": r1[1],
        "after_recall_hits": r2[0],
        "after_recall_total": r2[1],
        "before_fpr_hits": f1[0],
        "before_fpr_total": f1[1],
        "after_fpr_hits": f2[0],
        "after_fpr_total": f2[1],
        "false_triggers": [
            {"case_id": cid, "prompt": q["prompt"], "hits": q["hits"], "repeats": q["n"]}
            for cid, q in sorted(v2.items())
            if not q["expect"] and q["hits"]
        ],
        # PortabilityTab reads these: held-out numbers, not the overfit run
        "before_recall": r1[0] / r1[1] if r1[1] else 0.0,
        "after_recall": r2[0] / r2[1] if r2[1] else 0.0,
        "before_fpr": f1[0] / f1[1] if f1[1] else 0.0,
        "after_fpr": f2[0] / f2[1] if f2[1] else 0.0,
        "before_pos_runs": r1[1],
        "after_pos_runs": r2[1],
        "before_neg_runs": f1[1],
        "after_neg_runs": f2[1],
        "query_deltas": [
            {
                "case_id": cid,
                "expect_trigger": q["expect"],
                "prompt": q["prompt"],
                "before_hits": v1.get(cid, {}).get("hits", 0),
                "before_repeats": v1.get(cid, {}).get("n", 0),
                "after_hits": q["hits"],
                "after_repeats": q["n"],
            }
            for cid, q in sorted(v2.items())
        ],
    }


def _outcome_artifacts(runs: list[RunResult]) -> list[str]:
    ok = [r for r in runs if r.mode == "outcome" and r.exit_code == 0 and not r.error]
    return sorted({r.artifact_name for r in ok if r.artifact_kind == "skill"}) or sorted(
        {r.artifact_name for r in ok}
    )


def _trace_labels(store: RunStore, outcome_artifacts: list[str]) -> tuple[str | None, str | None]:
    from skillcheck.checker_loader import resolve_suite_checker

    name = outcome_artifacts[0] if len(outcome_artifacts) == 1 else ", ".join(outcome_artifacts)
    if not name:
        return None, None
    checker = resolve_suite_checker(store.root.resolve().parent / "cases", name)
    return (checker.label, checker.scoring_note) if checker else (None, None)


def build_report_payload(
    *,
    store: RunStore,
    hand_labels: list[HandLabel],
    artifacts_dir: Path | None = None,
    holdout_dir: Path | None = None,
    pricing: PricingTable | None = None,
) -> dict[str, Any]:
    runs = store.list_runs()
    judge_pairs = store.list_judge_results()
    blinding = store.list_blinding_results()
    pt = pricing or PricingTable.load()
    art_root = resolve_artifacts_dir(artifacts_dir)
    ho_dir = holdout_dir if holdout_dir is not None else store.root.resolve().parent / "runs_holdout"

    triggers = _section(
        "triggers", lambda: summarize_trigger_suite(runs, store=store, artifacts_dir=art_root, pricing=pt), []
    )
    outcome_artifacts = _outcome_artifacts(runs)
    outcome_artifact = outcome_artifacts[0] if len(outcome_artifacts) == 1 else ", ".join(outcome_artifacts)
    label, note = _section("trace labels", lambda: _trace_labels(store, outcome_artifacts), (None, None))

    payload = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "harnesses": sorted({r.harness for r in runs}),
        "models": sorted({r.requested_model for r in runs}),
        "versions": {r.harness: r.harness_version for r in runs if r.harness_version},
        "trust": _section("trust", lambda: summarize_trust(runs, judge_pairs, blinding, hand_labels)),
        "lint": _section("lint", lambda: _lint_rows(art_root), []),
        "artifacts": _section("artifacts", lambda: build_artifacts_summary(art_root, runs), []),
        "triggers": triggers,
        "outcome_artifact": outcome_artifact,  # legacy: prefer outcome_artifacts
        "outcome_artifacts": outcome_artifacts,
        "trace_metric_label": label,
        "trace_scoring_note": note,
        "missed_outcomes": _section("missed outcomes", lambda: _missed_outcomes(runs, triggers), []),
        "fix_loop": _section("fix loop", lambda: _fix_loop(ho_dir, art_root, triggers)),
        "outcomes": _section("outcomes", lambda: summarize_outcomes(runs, judge_pairs, pricing=pt)),
        "evidence": _section("evidence", lambda: _evidence(runs, judge_pairs, pt), []),
    }
    return scrub_obj(payload)


def generate_dashboard(
    *,
    store: RunStore,
    hand_labels: list[HandLabel],
    out_path: Path,
    artifacts_dir: Path | None = None,
    web_offline_html: Path | None = None,
) -> Path:
    """Inject the report payload into the single-file React build (placeholder __SKILLCHECK_DATA__)."""
    template = web_offline_html or (_REPO_ROOT / "web" / "dist-offline" / "index.html")
    if not template.is_file():
        raise FileNotFoundError(f"Offline dashboard build not found at {template}. Build it with: {_OFFLINE_HTML_HELP}")
    payload = build_report_payload(store=store, hand_labels=hand_labels, artifacts_dir=artifacts_dir)
    # "<" escaped so data can't close the script tag or open "<!--" inside it.
    data_json = json.dumps(payload).replace("<", "\\u003c")
    html = template.read_text(encoding="utf-8").replace("__SKILLCHECK_DATA__", data_json)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path
