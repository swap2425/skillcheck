"""Interactive terminal blind labeler (`skillcheck label`) for human Cohen's kappa calibration."""

from __future__ import annotations

import random
from pathlib import Path

import click

from skillcheck.cache import RunStore, load_hand_labels, upsert_hand_label
from skillcheck.judge import (
    build_matched_pairs,
    make_pair_id,
    order_diff_tests_first,
    stratify_matched_pairs,
)
from skillcheck.models import HandLabel
from skillcheck.stats import cohens_kappa, select_primary_judge


def run_labeling_session(
    *,
    store: RunStore,
    labels_path: Path,
    sample_n: int = 30,
    seed: int | None = None,
    only_judged: bool = True,
) -> dict:
    runs = store.list_runs()
    if seed is None:
        seed = random.SystemRandom().randrange(2**31)  # fresh order per session unless pinned
    pairs = build_matched_pairs(runs)
    judged_ids = {jp.pair_id for jp in store.list_judge_results() if not jp.is_self_judge}
    judged_only = only_judged and bool(judged_ids)
    if only_judged and not judged_ids:
        click.echo("Warning: no judged pairs found; labeling from all matched pairs.", err=True)
    if judged_only:
        pairs = [p for p in pairs if make_pair_id(p[0], p[1], p[2]) in judged_ids]
    pairs = stratify_matched_pairs(pairs, seed=seed)

    existing = {h.pair_id: h for h in load_hand_labels(labels_path)}
    available_ids = {make_pair_id(c, a, b) for c, a, b in pairs}

    unlabeled = [
        (comp, ra, rb, make_pair_id(comp, ra, rb))
        for comp, ra, rb in pairs
        if make_pair_id(comp, ra, rb) not in existing
    ]
    rng = random.Random(seed)
    remaining_needed = max(0, sample_n - len(available_ids & existing.keys()))
    todo = unlabeled[:remaining_needed]

    click.echo(
        f"Found {len(pairs)} {'judged ' if judged_only else ''}matched pairs; "
        f"{len(available_ids & existing.keys())} already labeled; {len(todo)} to label."
    )
    for idx, (comp, ra, rb, pid) in enumerate(todo, start=1):
        swapped = rng.choice([True, False])
        first, second = (rb, ra) if swapped else (ra, rb)

        click.echo("\n" + "=" * 72)
        click.echo(f"Pair {idx}/{len(todo)} | Case: {ra.case_id} | Comparison: {comp} (BLINDED)")
        click.echo("-" * 72)
        click.echo("OPTION 1:")
        click.echo(store.read_redacted_thread(first.cache_key)[:3000])
        click.echo("\nDiff (Option 1 — tests first):")
        click.echo(order_diff_tests_first(first.git_diff)[:8000] or "(no diff)")
        click.echo("-" * 72)
        click.echo("OPTION 2:")
        click.echo(store.read_redacted_thread(second.cache_key)[:3000])
        click.echo("\nDiff (Option 2 — tests first):")
        click.echo(order_diff_tests_first(second.git_diff)[:8000] or "(no diff)")
        click.echo("=" * 72)

        choice = click.prompt(
            "Winner? [1 = Option 1, 2 = Option 2, t = Tie, s = Skip, q = Quit]",
            type=click.Choice(["1", "2", "t", "s", "q"], case_sensitive=False),
        ).lower()
        if choice == "q":
            break
        if choice == "s":
            continue

        if choice == "t":
            mapped = "tie"
        elif choice == "1":
            mapped = "b" if swapped else "a"
        else:
            mapped = "a" if swapped else "b"

        note = click.prompt("Optional 1-line note (Enter to skip)", default="", show_default=False)
        upsert_hand_label(labels_path, HandLabel(pair_id=pid, human_winner=mapped, notes=note))  # type: ignore[arg-type]

    all_labels = load_hand_labels(labels_path)
    jps = {jp.pair_id: jp for jp in select_primary_judge(store.list_judge_results())}
    hw, jw = [], []
    for hl in all_labels:
        if hl.pair_id in jps:
            hw.append(hl.human_winner)
            jw.append(jps[hl.pair_id].agreed_winner)
    kappa = cohens_kappa(hw, jw)
    click.echo(f"\nSaved {len(all_labels)} total hand labels -> {labels_path}")
    if kappa["n"]:
        click.echo(
            f"Human vs. Judge Cohen's kappa = {kappa['kappa']} "
            f"(raw agreement = {kappa['raw_agreement']:.1%}, n={kappa['n']}, status={kappa['status']})"
        )
    return kappa
