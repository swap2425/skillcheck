"""Statistical power & CI-width advisor (`skillcheck plan`).

Honest statistical framing (v0.5):
- Shows Wilson 95% CI half-width and two-proportion minimum detectable uplift (MDE)
  at 80% power, alpha=0.05.
- Explicitly distinguishes independent cases/queries from correlated repeats.
- No speculative wall-time or cost predictions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

Z_95 = 1.959963984540054
Z_80 = 0.8416212335729143


@dataclass(frozen=True)
class PowerRow:
    preset: str
    independent_units: int
    repeats: int
    total_runs_per_arm: int
    wilson_half_width_pct: float
    mde_80_power_pct: float
    note: str


def wilson_ci(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score 95% CI for an independent binary proportion."""
    if n <= 0:
        return (0.0, 0.0)
    p = successes / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p)) / n + (z * z) / (4.0 * n * n))
    return (max(0.0, center - half), min(1.0, center + half))


def required_n_per_arm(baseline: float, uplift: float) -> int:
    """Two-proportion sample size per arm (two-sided alpha=0.05, 80% power)."""
    p1 = min(max(baseline, 0.01), 0.99)
    p2 = min(max(baseline + uplift, 0.01), 0.99)
    delta = abs(p2 - p1)
    if delta < 1e-6:
        return 999999
    p_bar = 0.5 * (p1 + p2)
    num = (
        Z_95 * math.sqrt(2.0 * p_bar * (1.0 - p_bar))
        + Z_80 * math.sqrt(p1 * (1.0 - p1) + p2 * (1.0 - p2))
    ) ** 2
    return math.ceil(num / (delta * delta))


def min_detectable_uplift(n_effective: float, baseline: float) -> tuple[float, bool]:
    """Return (mde_proportion, capped_at_ceiling) at 80% power, alpha=0.05."""
    if n_effective <= 1:
        return (1.0 - baseline, True)
    p1 = min(max(baseline, 0.05), 0.95)
    hi = min(0.99 - p1, 0.95)
    if required_n_per_arm(p1, hi) > n_effective:
        return (hi, True)
    lo = 0.01
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if required_n_per_arm(p1, mid) <= n_effective:
            hi = mid
        else:
            lo = mid
    return (hi, False)


def build_power_table(
    *,
    cases: int = 6,
    repeats: int = 3,
    baseline: float = 0.65,
    icc: float = 0.5,
) -> list[PowerRow]:
    """Return CI-width & MDE rows accounting for within-case repeat correlation (ICC).

    Effective sample size for C cases x R repeats with intraclass correlation `icc`:
        n_eff = (C * R) / (1 + (R - 1) * icc)
    """
    if not 0.0 < baseline < 1.0:
        raise ValueError(f"baseline must be strictly between 0 and 1, got {baseline}")
    if cases < 1:
        raise ValueError(f"cases must be >= 1, got {cases}")
    if repeats < 1:
        raise ValueError(f"repeats must be >= 1, got {repeats}")
    specs = [
        ("quick (pilot)", 2, 1, "Floor/ceiling & leakage sanity check only"),
        ("standard (demo)", cases, repeats, "Repeats reduce per-case variance, not case-level uncertainty"),
        ("rigorous (20x3)", 20, 3, "Larger benchmark"),
        ("high-power (70x1)", 70, 1, "Independent cases"),
    ]
    rows: list[PowerRow] = []
    for name, c, r, note in specs:
        n_total = c * r
        n_eff = n_total / (1.0 + max(0, r - 1) * icc)
        lo, hi = wilson_ci(round(baseline * c), c)
        half_w = 0.5 * (hi - lo) * 100.0
        mde, capped = min_detectable_uplift(n_eff, baseline)
        mde_pct = round(mde * 100.0, 1)
        row_note = f"{note}; " + (
            f"underpowered (cannot resolve <{mde_pct:.0f} pp)" if capped else f"resolves ~{mde_pct:.0f} pp uplifts"
        )
        rows.append(
            PowerRow(
                preset=name,
                independent_units=c,
                repeats=r,
                total_runs_per_arm=n_total,
                wilson_half_width_pct=round(half_w, 1),
                mde_80_power_pct=mde_pct,
                note=row_note,
            )
        )
    return rows


def format_power_table(rows: list[PowerRow], baseline: float) -> str:
    lines = [
        f"Statistical Power & CI-Width Table (baseline={baseline:.0%}, alpha=0.05, 80% power)",
        "Note: Repeats of the same case are correlated (ICC=0.5), NOT independent trials.",
        "",
        f"{'Preset':<20} {'Cases':>5} {'Reps':>4} {'Runs/Arm':>8} {'Wilson ±CI':>11} {'MDE (80%)':>10}  Notes",
        "-" * 96,
    ]
    for r in rows:
        lines.append(
            f"{r.preset:<20} {r.independent_units:>5} {r.repeats:>4} {r.total_runs_per_arm:>8} "
            f"{f'±{r.wilson_half_width_pct:.1f}%':>11} {f'+{r.mde_80_power_pct:.0f} pp':>10}  {r.note}"
        )
    return "\n".join(lines)
