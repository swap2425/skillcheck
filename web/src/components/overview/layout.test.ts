import { describe, expect, it } from "vitest";
import { arm, uplift } from "../../test/fixtures";
import { buildHarnessCards } from "./metrics";
import { buildRange } from "./rangeLayout";
import { buildScatter } from "./scatterLayout";

const arms = [
  arm({ condition: "off", median_latency_s: 10, tdd_compliance: 0.2, judge_rubric_mean: 1.0 }),
  arm({ condition: "skill_on", median_latency_s: 20, tdd_compliance: 0.8, skill_trigger_rate: 0.5, judge_rubric_mean: 1.5, judge_rubric_min: 1, judge_rubric_max: 2 }),
  arm({ condition: "rule_on", median_latency_s: 15, tdd_compliance: 0.9, mean_cost_usd: null }),
];

describe("buildScatter", () => {
  it("places every arm inside the plot and connects off to skill and rule", () => {
    const c = buildScatter(arms, "latency", "trace");
    expect(c.items).toHaveLength(3);
    for (const it of c.items) {
      expect(it.cx).toBeGreaterThanOrEqual(c.pad.l);
      expect(it.cx).toBeLessThanOrEqual(c.W - c.pad.r);
      expect(it.cy).toBeGreaterThanOrEqual(c.pad.t);
      expect(it.cy).toBeLessThanOrEqual(c.H - c.pad.b);
    }
    expect(c.lines.map((l) => l.key)).toEqual(["claude|m1-skill_on", "claude|m1-rule_on"]);
    expect(c.items.some((i) => i.label === "Claude Code, skill")).toBe(true);
  });

  it("drops unpriced arms on the cost axis and reports them", () => {
    const c = buildScatter(arms, "cost", "trace");
    expect(c.items).toHaveLength(2);
    expect(c.omittedTargets).toEqual(["Claude Code with m1"]);
  });

  it("returns an empty chart for no data", () => {
    expect(buildScatter([], "latency", "judge").items).toEqual([]);
  });
});

describe("buildRange", () => {
  it("is null without judge scores", () => {
    expect(buildRange([arm()], [], buildHarnessCards([arm()], [], []))).toBeNull();
  });

  it("lays out one slot per judged mode with a minimum box height", () => {
    const cards = buildHarnessCards(arms, [uplift()], []);
    const r = buildRange(arms, [uplift()], cards)!;
    expect(r.ticks[0]).toBe(5); // all scores above 5, axis starts at 5
    const slots = r.groups[0].slots;
    expect(slots.map((s) => s.cond)).toEqual(["off", "skill_on"]);
    expect(slots.every((s) => s.boxH >= 6)).toBe(true);
    expect(slots[1].uplift?.treatment).toBe("skill_on");
    expect(slots[0].cx).toBeLessThan(slots[1].cx);
  });
});
