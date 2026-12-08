import type { OutcomeArm, UpliftRow } from "../../types";
import type { HarnessCard } from "./metrics";
import { to10 } from "./metrics";

const W = 880;
const H = 275;
const pad = { l: 56, r: 32, t: 30, b: 56 };

const CONDS = ["off", "skill_on", "rule_on"] as const;
const CONDITION_LABEL = { off: "off", skill_on: "skill", rule_on: "rule" } as const;

/** Box-and-whisker layout of judge scores per harness and mode; null when nothing was judged. */
export function buildRange(arms: OutcomeArm[], uplifts: UpliftRow[], cards: HarnessCard[]) {
  const scoredArms = arms.filter((arm) => arm.judge_rubric_mean != null);
  if (!scoredArms.length) return null;

  const vals10 = scoredArms.flatMap((arm) => [
    to10(arm.judge_rubric_min ?? arm.judge_rubric_mean!),
    to10(arm.judge_rubric_max ?? arm.judge_rubric_mean!),
    to10(arm.judge_rubric_mean!),
  ]);
  const yMin = Math.min(...vals10) < 5 ? 0 : 5;
  const yMax = 10;
  const ticks = yMin === 0 ? [0, 2, 4, 6, 8, 10] : [5, 6, 7, 8, 9, 10];
  const sy = (v: number) => H - pad.b - ((v - yMin) / (yMax - yMin)) * (H - pad.t - pad.b);

  const groupW = (W - pad.l - pad.r) / (cards.length || 1);
  const groups = cards.map((hc, gi) => {
    const centerX = pad.l + groupW * (gi + 0.5);
    const offY = hc.off?.judge_rubric_mean != null ? sy(to10(hc.off.judge_rubric_mean)) : null;
    const slots = CONDS.map((cond, ci) => {
      const arm = cond === "off" ? hc.off : cond === "skill_on" ? hc.skill : hc.rule;
      if (!arm || arm.judge_rubric_mean == null) return null;
      const mean = arm.judge_rubric_mean;
      const mean10 = to10(mean);
      const min10 = to10(arm.judge_rubric_min ?? mean);
      const max10 = to10(arm.judge_rubric_max ?? mean);
      const q1_10 = to10(arm.judge_rubric_q1 ?? mean);
      const q3_10 = to10(arm.judge_rubric_q3 ?? mean);
      const meanY = sy(mean10);
      const wickTop = sy(max10);
      const wickBot = sy(min10);
      const rawTop = sy(q3_10);
      const rawBot = sy(q1_10);
      const rawH = Math.max(0, rawBot - rawTop);
      // Keep a visible box even when the middle 50% collapses to a point.
      const boxH = Math.max(6, rawH);
      const boxTop =
        rawH < 6 ? Math.max(pad.t, Math.min(H - pad.b - 6, (rawTop + rawBot) / 2 - 3)) : rawTop;
      return {
        arm,
        uplift:
          cond === "off"
            ? undefined
            : uplifts.find((u) => u.harness === hc.harness && u.model === hc.model && u.treatment === cond),
        cond,
        condLabel: CONDITION_LABEL[cond],
        cx: centerX + (ci - 1) * 54,
        meanY,
        mean10,
        min10,
        max10,
        q1_10,
        q3_10,
        wickTop,
        wickBot,
        boxTop,
        boxH,
        labelY: Math.max(pad.t - 8, Math.min(wickTop, boxTop, meanY) - 8),
      };
    }).filter((s): s is NonNullable<typeof s> => s !== null);
    return { key: `${hc.harness}|${hc.model}`, harness: hc.harness, meta: hc.meta, centerX, offY, slots };
  });

  return { W, H, pad, ticks, sy, groups };
}

export type RangeLayout = NonNullable<ReturnType<typeof buildRange>>;
export type RangeSlot = RangeLayout["groups"][number]["slots"][number];
