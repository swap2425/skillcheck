"""Click CLI entrypoint for skillcheck (v0.5)."""

from __future__ import annotations

import typing
from pathlib import Path

import click

from skillcheck.adapters import get_adapter
from skillcheck.cache import RunStore, load_hand_labels
from skillcheck.checks import analyze_trace, run_deterministic_checks  # noqa: F401 (patched by tests)
from skillcheck.cli.matrix import build_run_configs
from skillcheck.cli.scoring import build_case_maps, score_runs, select_pairs
from skillcheck.cli.suites import _load_suite_artifact, _load_yaml_suites, _suite_root  # noqa: F401
from skillcheck.generator import generate_trigger_yaml
from skillcheck.judge import (
    DEFAULT_JUDGE_TARGET,
    build_matched_pairs,
    judge_pair,
    run_blinding_audit,
)
from skillcheck.labeler import run_labeling_session
from skillcheck.linter import lint_artifact, load_artifact
from skillcheck.models import Condition, EffortLevel, JudgeInputMode, RunConfig, TargetSpec
from skillcheck.planner import build_power_table, format_power_table
from skillcheck.runner import MatrixRunner

EFFORTS = list(typing.get_args(EffortLevel))
CONDITIONS = list(typing.get_args(Condition))
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
# Built by `cd web && npm ci && npm run build:offline`.
OFFLINE_HTML = Path(__file__).resolve().parents[3] / "web" / "dist-offline" / "index.html"


def _parse_conditions(ctx: click.Context, param: click.Parameter, value: str) -> list[Condition]:
    conds = [c.strip() for c in value.split(",") if c.strip()]
    bad = [c for c in conds if c not in CONDITIONS]
    if bad or not conds:
        raise click.BadParameter(f"invalid condition(s) {bad or value!r}; valid values: {', '.join(CONDITIONS)}")
    return conds  # type: ignore[return-value]


def _parse_targets(raw: str, effort: EffortLevel) -> list[TargetSpec]:
    specs: list[TargetSpec] = []
    for t in (t.strip() for t in raw.split(",")):
        if not t:
            continue
        parts = [p.strip() for p in t.split(":") if p.strip()]
        if len(parts) >= 3 and parts[2] not in EFFORTS:
            raise click.BadParameter(
                f"invalid effort {parts[2]!r} in target {t!r}; valid values: {', '.join(EFFORTS)}",
                param_hint="--targets",
            )
        try:
            specs.append(TargetSpec.parse(t, default_effort=effort))
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--targets") from exc
    if not specs:
        raise click.BadParameter("no targets given", param_hint="--targets")
    return specs


@click.group()
def main() -> None:
    """skillcheck: Cross-harness, model-tier evaluator for Agent Skills and Rules."""


@main.command()
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
def lint(paths: tuple[Path, ...]) -> None:
    """Pre-flight validate skills and rules (DMI, collisions, broken refs, context tax)."""
    any_err = False
    for p in paths:
        rep = lint_artifact(p)
        status = "OK" if rep.valid else "ERROR"
        if not rep.valid:
            any_err = True
        click.echo(
            f"[{status}] {rep.artifact_kind}:{rep.artifact_name} "
            f"(frontmatter~{rep.frontmatter_tokens} tok, full~{rep.body_tokens} tok)"
        )
        for f in rep.findings:
            click.echo(f"   {f.severity.upper():7} {f.code}: {f.message}")
    if any_err:
        raise SystemExit(1)


@main.command()
@click.option("--cases", default=6, show_default=True, type=click.IntRange(min=1), help="Independent cases/queries per arm.")
@click.option("--repeats", default=3, show_default=True, type=click.IntRange(min=1), help="Repeats per case.")
@click.option(
    "--baseline", default=0.65, show_default=True,
    type=click.FloatRange(0, 1, min_open=True, max_open=True), help="Expected OFF baseline pass rate.",
)
def plan(cases: int, repeats: int, baseline: float) -> None:
    """Print honest statistical power & CI-width table for sample sizes."""
    rows = build_power_table(cases=cases, repeats=repeats, baseline=baseline)
    click.echo(format_power_table(rows, baseline=baseline))


@main.command()
@click.option(
    "--targets",
    default="claude:haiku,antigravity:gemini-4-hydrogen-low,cursor:claude-haiku-5-5-low",
    show_default=True,
    help="Comma-separated harness:model targets to smoke-test (cheap models recommended).",
)
@click.option("--effort", default="low", show_default=True, type=click.Choice(EFFORTS))
def spike(targets: str, effort: EffortLevel) -> None:
    """Run a fast cheap-model spike across targets to verify isolation, stream-json, and denials."""
    art = load_artifact(Path("artifacts/skills/vague-control"), kind="skill")
    for tspec in _parse_targets(targets, effort):
        adapter = get_adapter(tspec.harness)
        cfg = RunConfig(
            target=tspec,
            artifact=art,
            condition="off",
            mode="trigger",
            case_id="spike_off",
            prompt="Reply with OK only. Do not edit files.",
            timeout_s=45,
        )
        res, _ = adapter.run(cfg, cache_key=f"spike-{tspec.harness}", run_id=f"spike-{tspec.harness}")
        click.echo(
            f"[{tspec.label}] rc={res.exit_code} iso={res.isolation_mode} "
            f"resolved={res.resolved_model} lat={res.latency_s}s "
            f"cost={res.headline_cost_usd} ({res.cost_label}) "
            f"leaks={res.leakage_error} ({res.leakage_details or 'clean'}) "
            f"denials={len(res.permission_denials)}"
        )


@main.command()
@click.argument("artifact", type=click.Path(exists=True, path_type=Path))
@click.option("--out", required=True, type=click.Path(path_type=Path))
@click.option("--target", default="claude:haiku", show_default=True)
def generate(artifact: Path, out: Path, target: str) -> None:
    """Generate 12 anti-leakage trigger queries (6 pos, 6 neg) from a SKILL.md."""
    try:
        ts = TargetSpec.parse(target)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--target") from exc
    written = generate_trigger_yaml(artifact, out, harness=ts.harness, model=ts.model)
    click.echo(f"Wrote anti-leakage trigger suite -> {written}")


@main.command()
@click.option("--suite", required=True, type=click.Path(exists=True, path_type=Path))
@click.option("--targets", required=True, help="Comma-separated harness:model targets.")
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(path_type=Path))
@click.option("--effort", default="medium", show_default=True, type=click.Choice(EFFORTS))
@click.option("--mode", default="all", show_default=True, type=click.Choice(["all", "trigger", "outcome"]))
@click.option(
    "--conditions", default="off,skill_on,rule_on", show_default=True, callback=_parse_conditions,
    help=f"Comma-separated outcome conditions ({', '.join(CONDITIONS)}).",
)
@click.option("--cases", "max_cases", default=0, type=click.IntRange(min=0), help="Optional cap on cases/queries per suite (0=all).")
@click.option("--repeats", default=3, show_default=True, type=click.IntRange(min=1))
@click.option("--concurrency", default=2, show_default=True, type=click.IntRange(min=1), help="Parallel runs per harness.")
@click.option("--max-estimated-usd", default=35.0, show_default=True, type=click.FloatRange(min=0, min_open=True))
@click.option("--max-wall-minutes", default=180.0, show_default=True, type=click.FloatRange(min=0, min_open=True))
@click.option("--retry-failed", is_flag=True, default=False)
def run(
    suite: Path,
    targets: str,
    runs_dir: Path,
    effort: EffortLevel,
    mode: str,
    conditions: list[Condition],
    max_cases: int,
    repeats: int,
    concurrency: int,
    max_estimated_usd: float,
    max_wall_minutes: float,
    retry_failed: bool,
) -> None:
    """Execute cached & resumable trigger/outcome/rule runs."""
    target_specs = _parse_targets(targets, effort)
    triggers, outcomes = _load_yaml_suites(suite)
    configs = build_run_configs(
        triggers, outcomes, target_specs, conditions, mode=mode, max_cases=max_cases, repeats=repeats
    )
    if not configs:
        raise click.ClickException(f"No runs queued from {suite} (mode={mode}); check the suite, --mode and --conditions.")

    click.echo(f"Queued {len(configs)} runs across {len(target_specs)} targets (concurrency={concurrency}/harness).")
    store = RunStore(runs_dir)

    def _cb(res, cached, done, tot):
        tag = "CACHED" if cached else ("SKIPPED" if res.exit_code == 99 else f"rc={res.exit_code}")
        trig = f" trig={res.trigger_class}" if res.mode == "trigger" else ""
        leak = " LEAK!" if res.leakage_error else ""
        click.echo(
            f"[{done}/{tot}] {tag:6} {res.harness}:{res.requested_model} "
            f"{res.artifact_name}/{res.condition}/{res.case_id}#r{res.repeat} "
            f"{res.latency_s:.1f}s{trig}{leak}"
        )

    from skillcheck.checker_loader import resolve_checkers_dir

    runner = MatrixRunner(
        store,
        concurrency_per_harness=concurrency,
        max_estimated_usd=max_estimated_usd,
        max_wall_minutes=max_wall_minutes,
        retry_failed=retry_failed,
        on_progress=_cb,
        checkers_dir=resolve_checkers_dir(_suite_root(suite)),
    )
    results = runner.run_all(configs)
    if runner.cached_failures:
        click.echo(f"{runner.cached_failures} cached failures reused; pass --retry-failed to rerun")
    if runner.unpriced_runs:
        click.echo(f"{runner.unpriced_runs} unpriced runs: the spend cap does not cover them.")
    leaks = sum(1 for r in results if r.leakage_error)
    skipped = sum(1 for r in results if r.exit_code == 99)
    errs = sum(1 for r in results if r.exit_code not in (0, 99))
    click.echo(f"Done: {len(results)} runs ({errs} non-zero, {skipped} skipped by cap/stop, {leaks} leaks).")


@main.command()
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(exists=True, path_type=Path))
@click.option("--suite", default="cases", show_default=True, type=click.Path(exists=True, path_type=Path))
@click.option(
    "--judge",
    default="none",
    show_default=True,
    help="Judge mode: 'none' (100% local), 'same', 'cross-family' (Gemini<->Claude), or 'harness:model'.",
)
@click.option(
    "--judge-input",
    "judge_input",
    default="redacted-thread",
    show_default=True,
    type=click.Choice(["diff-only", "redacted-thread"]),
)
@click.option("--judge-sample", default=0, type=click.IntRange(min=0), help="Max pairs to judge (0=all).")
@click.option("--blinding-check", default=0, type=click.IntRange(min=0), help="Number of pairs for blinding leak audit (e.g. 10).")
@click.option("--rescore", is_flag=True, default=False, help="Recompute runs that already have deterministic scores.")
def score(
    runs_dir: Path,
    suite: Path,
    judge: str,
    judge_input: JudgeInputMode,
    judge_sample: int,
    blinding_check: int,
    rescore: bool,
) -> None:
    """Run Layer 1 deterministic checks, Layer 2 trace checks, and optional tool-less blind judging."""
    from skillcheck.checker_loader import resolve_checkers_dir

    store = RunStore(runs_dir)
    _, outcomes = _load_yaml_suites(suite)
    cases_by_id, checker_by_case = build_case_maps(outcomes)
    st = score_runs(
        store.list_runs(),
        store,
        cases_by_id,
        checker_by_case,
        checkers_dir=resolve_checkers_dir(_suite_root(suite)),
        deterministic_fn=run_deterministic_checks,  # looked up here so tests can patch skillcheck.cli
        rescore=rescore,
        repo_root=Path.cwd(),
    )
    click.echo(f"Deterministic + trace: {st.summary()}.")
    for err in st.errors[:10]:
        click.echo(f"  FAILED {err}", err=True)
    judge_failed = 0

    if judge.lower() != "none":
        from concurrent.futures import ThreadPoolExecutor, as_completed

        pairs = select_pairs(build_matched_pairs(store.list_runs()), judge_sample)
        click.echo(f"Running tool-less order-swapped judge ({judge}, input={judge_input}) on {len(pairs)} pairs...")
        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = {
                pool.submit(
                    judge_pair,
                    comparison=comp,
                    run_a=ra,
                    run_b=rb,
                    case_spec=cases_by_id.get((ra.artifact_name, ra.case_id))
                    or cases_by_id.get((rb.artifact_name, rb.case_id)),
                    store=store,
                    judge_spec=judge,
                    input_mode=judge_input,
                ): (comp, ra)
                for comp, ra, rb in pairs
            }
            for idx, fut in enumerate(as_completed(futs), start=1):
                try:
                    jp = fut.result()
                except Exception as exc:  # one bad pair must not abort the rest
                    judge_failed += 1
                    comp, ra = futs[fut]
                    click.echo(f"  [{idx}/{len(pairs)}] FAILED {comp} {ra.harness}:{ra.case_id}: {type(exc).__name__}: {exc}", err=True)
                    continue
                click.echo(
                    f"  [{idx}/{len(pairs)}] {jp.comparison} {jp.harness}:{jp.model}/{jp.case_id}#r{jp.repeat} "
                    f"-> winner={jp.agreed_winner} (A={jp.mean_rubric_a}, B={jp.mean_rubric_b})"
                )
        if judge_failed:
            click.echo(f"Judge failed on {judge_failed}/{len(pairs)} pairs.", err=True)

        if blinding_check > 0:
            try:
                b_res = run_blinding_audit(
                    pairs=pairs,
                    store=store,
                    judge_spec=judge if judge != "same" else DEFAULT_JUDGE_TARGET,
                    input_mode=judge_input,
                    sample_n=blinding_check,
                )
                acc = sum(1 for x in b_res if x.correct) / len(b_res) if b_res else 0.0
                click.echo(f"Blinding audit: judge guessed ON side {acc:.0%} ({sum(x.correct for x in b_res)}/{len(b_res)}; ~50% = clean).")
            except Exception as exc:  # reported, not fatal
                click.echo(f"Blinding audit failed: {type(exc).__name__}: {exc}", err=True)
    else:
        click.echo("Judge skipped (--judge none: 100% local deterministic mode).")

    if st.failed or judge_failed:
        raise SystemExit(1)


@main.command()
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(exists=True, path_type=Path))
@click.option("--sample", default=30, show_default=True, type=int)
@click.option("--out", default="labels/hand_labels.jsonl", show_default=True, type=click.Path(path_type=Path))
def label(runs_dir: Path, sample: int, out: Path) -> None:
    """Interactive terminal helper to hand-label blind A/B pairs & compute Cohen's kappa."""
    run_labeling_session(store=RunStore(runs_dir), labels_path=out, sample_n=sample)


@main.command()
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(exists=True, path_type=Path))
@click.option("--labels", "labels_path", default="labels/hand_labels.jsonl", show_default=True, type=click.Path(path_type=Path))
@click.option("--out", default="reports/dashboard.html", show_default=True, type=click.Path(path_type=Path))
@click.option("--artifacts-dir", default="artifacts", show_default=True, type=click.Path(path_type=Path))
def report(runs_dir: Path, labels_path: Path, out: Path, artifacts_dir: Path) -> None:
    """Generate the self-contained offline interactive dashboard HTML."""
    from skillcheck.dashboard import generate_dashboard

    if not OFFLINE_HTML.is_file():
        raise click.ClickException(
            f"Offline web bundle missing ({OFFLINE_HTML}). Build it with: cd web && npm ci && npm run build:offline"
        )
    store = RunStore(runs_dir)
    hand = load_hand_labels(labels_path)
    out_file = generate_dashboard(
        store=store, hand_labels=hand, out_path=out, artifacts_dir=artifacts_dir, web_offline_html=OFFLINE_HTML
    )
    click.echo(f"Dashboard written -> {out_file} (open directly in your browser)")


@main.command()
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(path_type=Path))
@click.option("--labels", "labels_path", default="labels/hand_labels.jsonl", show_default=True, type=click.Path(path_type=Path))
@click.option("--artifacts-dir", default="artifacts", show_default=True, type=click.Path(path_type=Path))
@click.option("--web-dist", "web_dist", default=None, type=click.Path(path_type=Path), help="Built web bundle directory.")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8765, show_default=True, type=int)
@click.option("--allow-remote", is_flag=True, default=False, help="Allow binding a non-loopback host (exposes run data and labels).")
def app(runs_dir: Path, labels_path: Path, artifacts_dir: Path, web_dist: Path | None, host: str, port: int, allow_remote: bool) -> None:
    """Launch the FastAPI dashboard & interactive Blind Labeler server."""
    if host not in LOOPBACK_HOSTS and not allow_remote:
        raise click.UsageError(
            f"Refusing to bind {host!r}: the app serves run transcripts and accepts label writes with no "
            "authentication, so a non-loopback host exposes them to the network. Pass --allow-remote to proceed."
        )
    if allow_remote:
        click.secho(
            f"WARNING: --allow-remote: serving run data and label writes on {host}:{port} to anyone who can reach it.",
            fg="red", bold=True, err=True,
        )
    import uvicorn

    from skillcheck.server import create_app

    runs_dir.mkdir(parents=True, exist_ok=True)
    click.echo(f"Starting skillcheck app at http://{host}:{port} (runs={runs_dir}, labels={labels_path})")
    uvicorn.run(
        create_app(
            runs_dir=runs_dir,
            labels_path=labels_path,
            web_dist_dir=web_dist,
            artifacts_dir=artifacts_dir,
            allowed_hosts=["*"] if allow_remote else None,
        ),
        host=host,
        port=port,
    )


@main.command()
@click.option("--runs-dir", default="runs", show_default=True, type=click.Path(exists=True, path_type=Path))
@click.option("--min-recall", default=0.8, show_default=True, type=float, help="Minimum required trigger recall (0..1).")
@click.option("--max-fpr", default=0.1, show_default=True, type=float, help="Maximum allowed false-trigger rate (0..1).")
@click.option("--skill", default=None, type=str, help="Optional skill name filter.")
@click.option("--harness", default=None, type=str, help="Optional harness filter.")
def check(
    runs_dir: Path,
    min_recall: float,
    max_fpr: float,
    skill: str | None,
    harness: str | None,
) -> None:
    """CI quality gate: exit non-zero when trigger recall < --min-recall or FPR > --max-fpr."""
    from skillcheck.stats import summarize_trigger_suite

    runs = RunStore(runs_dir).list_runs()
    rows = summarize_trigger_suite(runs)
    if skill:
        rows = [r for r in rows if r["skill"] == skill]
    if harness:
        rows = [r for r in rows if r["harness"] == harness]
    if not rows:
        click.echo("No trigger runs matched filters.")
        raise SystemExit(2)

    failed = 0
    for r in rows:
        n_pos = sum(r["pos_class_counts"].values())
        n_neg = r["total_runs"] - n_pos
        reasons: list[str] = []
        if r["recall"] < min_recall:
            reasons.append(f"recall {r['recall']:.0%} < {min_recall:.0%}")
        if r["fpr"] > max_fpr:
            reasons.append(f"fpr {r['fpr']:.0%} > {max_fpr:.0%}")
        status = "FAIL" if reasons else "PASS"
        if reasons:
            failed += 1
        detail = f" ({'; '.join(reasons)})" if reasons else ""
        click.echo(
            f"[{status}] {r['skill']} @ {r['harness']}:{r['model']} — "
            f"recall={r['recall']:.0%} (n={n_pos}), fpr={r['fpr']:.0%} (n={n_neg}){detail}"
        )

    if failed:
        click.echo(f"CI gate FAILED: {failed}/{len(rows)} cell(s) below threshold.")
        raise SystemExit(1)
    click.echo(f"CI gate PASSED ({len(rows)} cell(s), min_recall={min_recall:.0%}, max_fpr={max_fpr:.0%}).")
