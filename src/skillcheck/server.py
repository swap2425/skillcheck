"""Lean FastAPI backend serving live skillcheck data, untruncated diffs/threads, and blind labeling."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from skillcheck.cache import (
    RunStore,
    delete_hand_label,
    load_hand_labels,
    upsert_hand_label,
)
from skillcheck.dashboard import (
    build_report_payload,
    resolve_artifacts_dir,
    sanitize_for_report,
    scrub_obj,
)
from skillcheck.judge import (
    build_matched_pairs,
    make_pair_id,
    order_diff_tests_first,
    stratify_matched_pairs,
)
from skillcheck.models import HandLabel, RunResult
from skillcheck.pricing import PricingTable
from skillcheck.redactor import scrub_text
from skillcheck.stats import artifact_group, cohens_kappa, effective_cost_usd, select_primary_judge

TARGET_SAMPLE = 30
DEFAULT_ALLOWED_HOSTS = ["127.0.0.1", "localhost", "[::1]", "testserver"]


def pair_token(pair_id: str) -> str:
    """Opaque client-facing id: the real pair_id embeds harness/case names, which would unblind."""
    return hashlib.sha256(f"skillcheck-blind:{pair_id}".encode("utf-8")).hexdigest()[:16]


def is_pair_swapped(pair_id: str) -> bool:
    """Deterministic blind A/B display order from the real pair_id (never sent to the client)."""
    return int(hashlib.sha256(f"skillcheck-swap:{pair_id}".encode("utf-8")).hexdigest(), 16) % 2 == 1


class LabelSubmission(BaseModel):
    pair_id: str  # opaque token
    chosen_option: Literal["1", "2", "tie"]
    notes: str = Field(default="", max_length=500)


def _queue(store: RunStore, *, stratify: bool) -> list[tuple[str, str, RunResult, RunResult]]:
    """Judged matched pairs as (real_pair_id, comparison, run_a, run_b)."""
    pairs = build_matched_pairs(store.list_runs())
    judged_ids = {jp.pair_id for jp in store.list_judge_results() if not jp.is_self_judge}
    if judged_ids:
        pairs = [p for p in pairs if make_pair_id(p[0], p[1], p[2]) in judged_ids]
    if stratify:
        pairs = stratify_matched_pairs(pairs, seed=42)
    return [(make_pair_id(c, a, b), c, a, b) for c, a, b in pairs]


def _label_state(store: RunStore, labels_path: Path, queue_ids: set[str]) -> dict[str, Any]:
    """labeled_count (queue-scoped), kappa_unlocked and live kappa against ONE primary judge."""
    labels = [h for h in load_hand_labels(labels_path) if h.pair_id in queue_ids]
    jps = {jp.pair_id: jp for jp in select_primary_judge(store.list_judge_results())}
    hw = [h.human_winner for h in labels if h.pair_id in jps]
    jw = [jps[h.pair_id].agreed_winner for h in labels if h.pair_id in jps]
    return {
        "labeled_count": len(labels),
        "target_sample": TARGET_SAMPLE,
        "kappa_unlocked": len(labels) >= TARGET_SAMPLE,
        "kappa": cohens_kappa(hw, jw),
    }


# Anything that reveals which condition/harness/skill a run had: skill loads, rule/skill files, tool names.
_BLIND_LEAK_RE = re.compile(
    r"(?i)(?:\.(?:agents|claude|cursor|gemini)\b|load skill:|skill\(|skill\.md|claude\.md|agents\.md"
    r"|gemini\.md|\.cursorrules|\.mdc\b|~/\.gemini)"
)


def _blind_thread(text: str, extra_terms: list[str]) -> str:
    kept = [ln for ln in text.splitlines() if not _BLIND_LEAK_RE.search(ln)]
    return sanitize_for_report(scrub_text("\n".join(kept), extra_terms))


def _blind_filter_timeline(timeline: list[dict[str, Any]], extra_terms: list[str] | None = None) -> list[dict[str, Any]]:
    """Only {label, status}; drop items that reveal skill/rule loading."""
    terms = extra_terms or []
    out: list[dict[str, Any]] = []
    for item in timeline:
        lbl = str(item.get("label", ""))
        if _BLIND_LEAK_RE.search(lbl) or any(t and t.lower() in lbl.lower() for t in terms):
            continue
        out.append({"label": sanitize_for_report(scrub_text(lbl, terms)), "status": str(item.get("status", ""))})
    return out[:30]


def _format_blind_option(run: RunResult, store: RunStore) -> dict[str, Any]:
    # Hidden-test counts / agent_tests_pass are deliberately omitted: they correlate with the condition.
    terms = list(dict.fromkeys([artifact_group(run), run.artifact_name, f"sc:{run.artifact_name}"]))
    return {
        "tests_first_diff": sanitize_for_report(order_diff_tests_first(run.git_diff)),
        "redacted_thread": _blind_thread(store.read_redacted_thread(run.cache_key), terms),
        "timeline": _blind_filter_timeline(run.trace.timeline if run.trace else [], terms),
    }


def _data_signature(*paths: Path) -> tuple[int, int]:
    """Cheap change detector: (file count, max mtime_ns) over files under the given paths."""
    n = m = 0
    for root in paths:
        if root.is_file():
            files = [root]
        else:
            files = [Path(dp) / f for dp, _, fs in os.walk(root) for f in fs]
        for f in files:
            try:
                m = max(m, f.stat().st_mtime_ns)
                n += 1
            except OSError:
                continue
    return n, m


def create_app(
    runs_dir: Path,
    labels_path: Path,
    web_dist_dir: Path | None = None,
    artifacts_dir: Path | None = None,
    allowed_hosts: list[str] | None = None,
) -> FastAPI:
    app = FastAPI(title="skillcheck API", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    # Blocks DNS-rebinding: the API serves redacted-but-sensitive run data and writes labels.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or DEFAULT_ALLOWED_HOSTS)
    store = RunStore(runs_dir)
    repo_root = Path(__file__).resolve().parents[2]
    dist_dir = (web_dist_dir or (repo_root / "web" / "dist")).resolve()
    art_dir = resolve_artifacts_dir(artifacts_dir)
    fallback_html = repo_root / "reports" / "dashboard.html"
    pricing = PricingTable.load()
    data_cache: dict[str, Any] = {}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "runs_count": len(store.list_runs())}

    @app.get("/api/data")
    def get_data() -> dict[str, Any]:
        holdout = store.root.parent / "runs_holdout"
        sig = _data_signature(
            store.runs_dir, store.judge_dir, store.blinding_dir, holdout, labels_path, art_dir
        )
        if data_cache.get("sig") != sig:
            data_cache["payload"] = build_report_payload(
                store=store,
                hand_labels=load_hand_labels(labels_path),
                artifacts_dir=art_dir,
                pricing=pricing,
            )
            data_cache["sig"] = sig
        return data_cache["payload"]

    @app.get("/api/run/{cache_key}")
    def get_run(cache_key: str) -> dict[str, Any]:
        r = store.get(cache_key, allow_failed=True)
        if r is None:
            raise HTTPException(status_code=404, detail="Run not found")
        eff_cost = effective_cost_usd(r, pricing)
        trace = scrub_obj(r.trace.model_dump()) if r.trace else None
        return {
            "cache_key": r.cache_key,
            "run_id": r.run_id,
            "harness": r.harness,
            "model": r.requested_model,
            "resolved_model": r.resolved_model,
            "condition": r.condition,
            "case_id": r.case_id,
            "repeat": r.repeat,
            "tests_first_diff": sanitize_for_report(order_diff_tests_first(r.git_diff)),
            "full_diff": sanitize_for_report(r.git_diff),
            "agent_test_code": sanitize_for_report(r.agent_test_code),
            "redacted_thread": sanitize_for_report(store.read_redacted_thread(r.cache_key)),
            "timeline": trace["timeline"] if trace else [],
            "deterministic": scrub_obj(r.deterministic.model_dump()) if r.deterministic else None,
            "trace": trace,
            "latency_s": r.latency_s,
            "headline_cost_usd": eff_cost,
            "cost_label": "estimated" if (eff_cost is not None and r.cost_label == "n/a") else r.cost_label,
            "tokens_in": r.tokens_in,
            "tokens_out": r.tokens_out,
            "thinking_tokens": r.thinking_tokens,
            "permission_denials": len(r.permission_denials),
        }

    def _existing_label(h: HandLabel | None, swapped: bool) -> dict[str, str] | None:
        if h is None:
            return None
        if h.human_winner == "tie":
            chosen = "tie"
        else:
            chosen = "1" if (h.human_winner == "a") != swapped else "2"
        return {"chosen_option": chosen, "notes": h.notes}

    @app.get("/api/label-queue")
    def get_label_queue() -> dict[str, Any]:
        queue = _queue(store, stratify=True)
        existing = {h.pair_id: h for h in load_hand_labels(labels_path)}
        items = [
            # STRICT BLINDING: only the opaque token, case id and existing label.
            {
                "pair_id": pair_token(pid),
                "case_id": ra.case_id,
                "existing_label": _existing_label(existing.get(pid), is_pair_swapped(pid)),
            }
            for pid, _comp, ra, _rb in queue
        ]
        return {
            "total_judged_pairs": len(items),
            **_label_state(store, labels_path, {q[0] for q in queue}),
            "items": items,
        }

    def _resolve(token: str, queue: list[tuple[str, str, RunResult, RunResult]]) -> tuple[str, RunResult, RunResult]:
        for pid, _comp, ra, rb in queue:
            if pair_token(pid) == token:
                return pid, ra, rb
        raise HTTPException(status_code=404, detail="Unknown pair")

    @app.get("/api/label-queue/{token}")
    def get_label_item(token: str) -> dict[str, Any]:
        pid, ra, rb = _resolve(token, _queue(store, stratify=False))
        swapped = is_pair_swapped(pid)
        r1, r2 = (rb, ra) if swapped else (ra, rb)
        existing = {h.pair_id: h for h in load_hand_labels(labels_path)}
        return {
            "pair_id": token,
            "case_id": ra.case_id,
            "prompt": sanitize_for_report(scrub_text(ra.prompt, [ra.artifact_name, f"sc:{ra.artifact_name}"])),
            "option_1": _format_blind_option(r1, store),
            "option_2": _format_blind_option(r2, store),
            "existing_label": _existing_label(existing.get(pid), swapped),
        }

    @app.post("/api/labels")
    def post_label(body: LabelSubmission) -> dict[str, Any]:
        queue = _queue(store, stratify=False)
        pid, _, _ = _resolve(body.pair_id, queue)
        swapped = is_pair_swapped(pid)
        if body.chosen_option == "tie":
            mapped: Literal["a", "b", "tie"] = "tie"
        else:
            mapped = "a" if (body.chosen_option == "1") != swapped else "b"
        upsert_hand_label(labels_path, HandLabel(pair_id=pid, human_winner=mapped, notes=body.notes.strip()))
        return {"saved": True, "pair_id": body.pair_id, **_label_state(store, labels_path, {q[0] for q in queue})}

    @app.delete("/api/labels/{token}")
    def remove_label(token: str) -> dict[str, Any]:
        queue = _queue(store, stratify=False)
        pid, _, _ = _resolve(token, queue)
        if not delete_hand_label(labels_path, pid):
            raise HTTPException(status_code=404, detail="No label for this pair")
        return {"deleted": True, "pair_id": token, **_label_state(store, labels_path, {q[0] for q in queue})}

    if (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_dir):
                return FileResponse(candidate)
            return FileResponse(dist_dir / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        def serve_fallback() -> HTMLResponse:
            if fallback_html.exists():
                return HTMLResponse(fallback_html.read_text(encoding="utf-8"))
            return HTMLResponse(
                "<html><body><h1>skillcheck</h1><p>Run <code>npm run build</code> in web/ or <code>skillcheck report</code>.</p></body></html>"
            )

    return app
