import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { arm, uplift } from "../test/fixtures";
import type { ReportPayload } from "../types";
import { ResultsTab } from "./ResultsTab";

afterEach(cleanup);

function payload(metric: "trace" | "judge", extra: Partial<ReportPayload> = {}): ReportPayload {
  return {
    generated_at_utc: "",
    harnesses: ["claude"],
    models: ["m1"],
    versions: {},
    lint: [],
    triggers: [],
    evidence: [],
    trust: { total_runs: 8 } as ReportPayload["trust"],
    outcome_artifacts: ["other-skill"],
    outcomes: {
      primary_metric: metric,
      arms: [arm()],
      uplifts: [uplift({ tdd_delta: 0.5, judge_delta: 0.4, judge_delta_ci: [0, 0.8], judge_no_clear_difference: false })],
    },
    artifacts: [
      { name: "other-skill", kind: "skill", when_to_use: "x", what_it_does: "", sections: [], files: [], size_tokens: 0, frontmatter_tokens: null, source: "", derived_from: null, tested_in: ["outcomes"] },
    ],
    ...extra,
  };
}

describe("ResultsTab headline", () => {
  it("uses the payload's metric instead of the TDD delta", () => {
    render(<ResultsTab data={payload("judge")} onOpen={() => {}} />);
    expect(screen.getByText("Blind judge score vs off")).toBeTruthy();
    expect(screen.getByText("+2.0")).toBeTruthy(); // 0.4 * 5, not tdd_delta's "+50 pts"
    expect(screen.queryByText("+50 pts")).toBeNull();
  });

  it("uses the suite's trace label for non-TDD skills", () => {
    render(<ResultsTab data={payload("trace", { trace_metric_label: "Plan adherence" })} onOpen={() => {}} />);
    expect(screen.getByText("Plan adherence vs off")).toBeTruthy();
    expect(screen.getByText("+50 pts")).toBeTruthy();
  });
});
