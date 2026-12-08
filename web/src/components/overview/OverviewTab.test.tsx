import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { arm, uplift } from "../../test/fixtures";
import type { EvidenceItem } from "../../types";
import { OverviewTab } from "./OverviewTab";

afterEach(cleanup);

const arms = [
  arm({ condition: "off", judge_rubric_mean: 1.0 }),
  arm({ condition: "skill_on", judge_rubric_mean: 1.4 }),
  arm({ condition: "rule_on", judge_rubric_mean: 1.2 }),
];

function view(over: { ups?: ReturnType<typeof uplift>[]; evidence?: EvidenceItem[]; metric?: "judge" | "trace" } = {}) {
  return render(
    <OverviewTab
      arms={arms}
      uplifts={over.ups ?? [uplift({ tdd_no_clear_difference: true })]}
      primaryMetric={over.metric ?? "trace"}
      evidence={over.evidence ?? []}
      outcomeArtifacts={["tdd"]}
      onOpenEvidence={() => {}}
    />
  );
}

describe("OverviewTab", () => {
  it("shows an empty state instead of zero-harness copy", () => {
    render(<OverviewTab arms={[]} uplifts={[]} evidence={[]} outcomeArtifacts={[]} onOpenEvidence={() => {}} />);
    expect(screen.getByText(/No runs yet/)).toBeTruthy();
    expect(screen.queryByText(/0 harnesses/)).toBeNull();
  });

  it("hides See runs without matching evidence and shows it with some", () => {
    const { unmount } = view();
    expect(screen.queryByText("See runs")).toBeNull();
    unmount();
    view({ evidence: [{ id: "e1", harness: "claude", model: "m1" } as EvidenceItem] });
    expect(screen.getByText("See runs")).toBeTruthy();
  });

  it("marks unclear rows in text rather than by fading", () => {
    view();
    expect(screen.getByText("no clear difference")).toBeTruthy();
    expect(document.querySelector("tbody tr")!.getAttribute("style")).toBeNull();
  });

  it("shows n/a for a missing judge delta", () => {
    view({ metric: "judge", ups: [uplift({ judge_delta: null, judge_delta_ci: null })] });
    expect(screen.getByText("n/a")).toBeTruthy();
  });

  it("exposes charts as images with focusable marks, a values table and aria-pressed toggles", () => {
    view({ metric: "judge" });
    expect(screen.getAllByRole("img").length).toBeGreaterThanOrEqual(2);
    const marks = document.querySelectorAll('svg g[tabindex="0"]');
    expect(marks.length).toBe(6); // 3 range boxes + 3 scatter points
    fireEvent.focus(marks[0]);
    expect(document.querySelector(".tooltip-floating")).not.toBeNull();
    fireEvent.blur(marks[0]);
    expect(document.querySelector(".tooltip-floating")).toBeNull();
    expect(document.querySelectorAll("table.sr-only").length).toBe(2);
    const cost = screen.getByText("cost");
    fireEvent.click(cost);
    expect(cost.getAttribute("aria-pressed")).toBe("true");
  });
});
