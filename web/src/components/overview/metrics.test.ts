import { describe, expect, it } from "vitest";
import { arm, uplift } from "../../test/fixtures";
import type { EvidenceItem } from "../../types";
import { armMetric, buildHarnessCards, ciScale, fmtScoreDelta10, metricLabelFor, scoringNote, to10, upliftMetric } from "./metrics";

describe("metrics", () => {
  it("scales and signs judge scores", () => {
    expect(to10(1.5)).toBe(7.5);
    expect(fmtScoreDelta10(-0.44)).toBe("−0.4");
    expect(fmtScoreDelta10(1)).toBe("+1.0");
  });

  it("reads one arm per metric", () => {
    const a = arm({ hidden_pass_rate: 0.5, tdd_compliance: 0.25, judge_rubric_mean: 1.8 });
    expect(armMetric(a, "hidden_pass")).toEqual({ y: 50, width: 50, text: "50%" });
    expect(armMetric(a, "trace").text).toBe("25%");
    expect(armMetric(a, "judge")).toEqual({ y: 9, width: 90, text: "9.0 / 10" });
    expect(armMetric(arm(), "judge").text).toBe("—");
    expect(armMetric(undefined, "trace").width).toBe(0);
  });

  it("keeps a missing judge delta as null instead of zero", () => {
    const m = upliftMetric(uplift({ judge_delta: null, judge_delta_ci: null }), "judge");
    expect(m.pt).toBeNull();
    expect(m.lo).toBeNull();
    expect(m.unclear).toBe(true);
    expect(upliftMetric(uplift({ judge_delta: 0.2, judge_delta_ci: [0, 0.4] }), "judge").pt).toBe(1);
    expect(upliftMetric(uplift(), "trace").pt).toBe(50);
    expect(upliftMetric(uplift(), "hidden_pass").on).toBe("60%");
  });

  it("maps the change onto the 260px track", () => {
    expect(ciScale("trace", -20)).toBe(0);
    expect(ciScale("trace", 105)).toBe(260);
    expect(ciScale("judge", -99)).toBe(0);
    expect(ciScale("judge", 99)).toBe(260);
  });

  it("builds one card per harness+model and never borrows another harness's run", () => {
    const arms = [
      arm({ harness: "cursor", model: "a" }),
      arm({ harness: "claude", model: "a" }),
      arm({ harness: "claude", model: "b", condition: "skill_on" }),
    ];
    const ups = [uplift({ harness: "claude", model: "b" }), uplift({ harness: "claude", model: "a" })];
    const ev = [{ id: "ev-claude-b", harness: "claude", model: "b" }] as EvidenceItem[];
    const cards = buildHarnessCards(arms, ups, ev);
    expect(cards.map((c) => `${c.harness}|${c.model}`)).toEqual(["claude|a", "claude|b", "cursor|a"]);
    expect(cards[1].skillUp?.model).toBe("b");
    expect(cards[1].runId).toBe("ev-claude-b");
    expect(cards[0].runId).toBeUndefined();
  });

  it("labels and explains each metric", () => {
    expect(metricLabelFor("judge", null, [])).toBe("Blind judge score");
    expect(metricLabelFor("trace", "Red-green", ["x"])).toBe("Red-green");
    expect(metricLabelFor("trace", null, ["tdd"])).toBe("TDD compliance");
    expect(scoringNote("hidden_pass", 8, false)).toContain("8 runs per mode");
    expect(scoringNote("judge", 8, true)).toContain("near the 10.0 ceiling");
    expect(scoringNote("trace", 4, false, "red then green")).toContain("red then green. 4 runs");
  });
});
