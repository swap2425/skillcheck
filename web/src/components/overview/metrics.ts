import type { EvidenceItem, OutcomeArm, PrimaryMetric, UpliftRow } from "../../types";
import { fmtPct, fmtPts } from "../../utils/format";
import { orderHarness } from "../../utils/harness";
import { friendlyTarget, workflowMetricLabel } from "../../utils/labels";

/** Judge rubric means are 0 to 2; the UI shows 0 to 10. */
export const to10 = (v: number) => v * 5;

export const fmtScoreDelta10 = (v: number) => `${v < 0 ? "−" : "+"}${Math.abs(v).toFixed(1)}`;

export function metricLabelFor(
  metric: PrimaryMetric,
  traceMetricLabel: string | null | undefined,
  outcomeArtifacts: string[]
): string {
  if (metric === "judge") return "Blind judge score";
  if (metric === "hidden_pass") return "Code works";
  return traceMetricLabel || workflowMetricLabel(outcomeArtifacts);
}

/** One arm on the chart scale (0 to 10 for judge, else percent) plus its bar and label. */
export function armMetric(a: OutcomeArm | undefined, metric: PrimaryMetric) {
  if (!a) return { y: null, width: 0, text: "—" };
  if (metric === "judge") {
    const y = a.judge_rubric_mean != null ? to10(a.judge_rubric_mean) : null;
    return { y, width: Math.round(((a.judge_rubric_mean ?? 0) / 2) * 100), text: y != null ? `${y.toFixed(1)} / 10` : "—" };
  }
  const y = (metric === "hidden_pass" ? a.hidden_pass_rate : a.tdd_compliance) * 100;
  return { y, width: Math.round(y), text: `${Math.round(y)}%` };
}

const tenth = (v: number | null | undefined) => (v != null ? to10(v) : null);
const pct = (v: number | null | undefined) => (v != null ? v * 100 : null);

/** One uplift row for the active metric. Null point or range means the payload has no value. */
export function upliftMetric(u: UpliftRow, metric: PrimaryMetric) {
  if (metric === "judge") {
    return {
      pt: tenth(u.judge_delta),
      lo: tenth(u.judge_delta_ci?.[0]),
      hi: tenth(u.judge_delta_ci?.[1]),
      unclear: u.judge_no_clear_difference ?? true,
      off: u.off_judge_mean != null ? to10(u.off_judge_mean).toFixed(1) : "—",
      on: u.on_judge_mean != null ? `${to10(u.on_judge_mean).toFixed(1)} / 10` : "—",
    };
  }
  if (metric === "hidden_pass") {
    return {
      pt: pct(u.hidden_delta),
      lo: pct(u.hidden_delta_ci[0]),
      hi: pct(u.hidden_delta_ci[1]),
      unclear: u.no_clear_difference,
      off: fmtPct(u.off_hidden_rate),
      on: fmtPct(u.on_hidden_rate),
    };
  }
  return {
    pt: pct(u.tdd_delta),
    lo: pct(u.tdd_delta_ci[0]),
    hi: pct(u.tdd_delta_ci[1]),
    unclear: u.tdd_no_clear_difference,
    off: fmtPct(u.off_tdd),
    on: fmtPct(u.on_tdd),
  };
}

export function fmtDelta(metric: PrimaryMetric, v: number): string {
  return metric === "judge" ? fmtScoreDelta10(v) : fmtPts(v);
}

/** Map a change (on the 0 to 10 or percent scale) onto the 260px range track. */
export function ciScale(metric: PrimaryMetric, val: number): number {
  if (metric === "judge") {
    const clamped = Math.max(-2.5, Math.min(5.0, val));
    return ((clamped + 2.5) / 7.5) * 260;
  }
  const clamped = Math.max(-20, Math.min(105, val));
  return ((clamped + 20) / 125) * 260;
}

export function buildHarnessCards(arms: OutcomeArm[], uplifts: UpliftRow[], evidence: EvidenceItem[]) {
  const keys = Array.from(new Set(arms.map((a) => `${a.harness}|${a.model}`))).sort(
    (a, b) => orderHarness(a.split("|")[0]) - orderHarness(b.split("|")[0])
  );
  return keys.map((k) => {
    const [harness, model] = k.split("|");
    const arm = (condition: OutcomeArm["condition"]) =>
      arms.find((a) => a.harness === harness && a.model === model && a.condition === condition);
    const off = arm("off");
    const skill = arm("skill_on");
    return {
      harness,
      model,
      meta: friendlyTarget(
        harness,
        model,
        skill?.isolation_mode || off?.isolation_mode,
        skill?.resolved_model || off?.resolved_model,
        skill?.effort || off?.effort
      ),
      off,
      skill,
      rule: arm("rule_on"),
      skillUp: uplifts.find((u) => u.harness === harness && u.model === model && u.treatment === "skill_on"),
      // No fallback to another harness's run: that would link to the wrong evidence.
      runId: evidence.find((e) => e.harness === harness && e.model === model)?.id,
    };
  });
}

export type HarnessCard = ReturnType<typeof buildHarnessCards>[number];

export function scoringNote(
  metric: PrimaryMetric,
  runsPerMode: number,
  nearJudgeCeiling: boolean,
  traceScoringNote?: string | null
): string {
  if (metric === "judge") {
    return `Scored by a blind cross-family judge (Gemini and Claude, order-swapped), normalized 0 to 10 from 4 criteria (0 to 2 each). Off bar averages both pairings; change table uses each matched pairing.${
      nearJudgeCeiling ? " Baseline scores are near the 10.0 ceiling, so small changes appear as no clear difference." : ""
    }`;
  }
  if (metric === "hidden_pass") return `Scored by hidden correctness tests across ${runsPerMode} runs per mode.`;
  return traceScoringNote
    ? `Scored from tool logs: ${traceScoringNote}. ${runsPerMode} runs per mode.`
    : `Scored from tool logs across ${runsPerMode} runs per mode.`;
}
