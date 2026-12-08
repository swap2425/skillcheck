import { describe, expect, it } from "vitest";
import {
  friendlyCost,
  friendlyCostDelta,
  friendlyHarnessName,
  friendlyModelName,
  friendlyTarget,
  friendlyTokens,
  judgeText,
  workflowMetricLabel,
} from "./labels";

describe("labels", () => {
  it("prefers the resolved model name", () => {
    expect(friendlyModelName("alias", "claude-sonnet-5-5-20260101")).toBe("Claude Sonnet 5.5");
    expect(friendlyModelName("claude-haiku-5-5")).toBe("Claude Haiku 5.5");
    expect(friendlyModelName("some-haiku")).toBe("Claude Haiku");
    expect(friendlyModelName("gpt-5.1-mini")).toBe("GPT-5.1");
    expect(friendlyModelName("")).toBe("Model");
  });

  it("builds a target label with effort and isolation", () => {
    const t = friendlyTarget("claude", "claude-sonnet-4-5", "real_user_setup", undefined, "high");
    expect(t.pairLabel).toBe("Claude Code with Claude Sonnet 4.5");
    expect(t.effortLabel).toBe("high thinking");
    expect(t.isRealSetup).toBe(true);
    expect(friendlyHarnessName("other")).toBe("Other");
  });

  it("formats cost, tokens and judge text", () => {
    expect(friendlyCost(0.005)).toBe("$0.0050");
    expect(friendlyCost(null, "claude-opus-4-6")).toBe("No list price for Claude Opus 4.6");
    expect(friendlyCostDelta(-0.5)).toBe("-$0.500");
    expect(friendlyTokens(1500)).toBe("+1.5k tokens");
    expect(judgeText(1, 0, 2)).toBe("1 win, 2 ties");
    expect(judgeText(0, 0, 0)).toBe("Not judged");
  });

  it("names the workflow metric only for a lone tdd artifact", () => {
    expect(workflowMetricLabel(["tdd"])).toBe("TDD compliance");
    expect(workflowMetricLabel(["tdd", "other"])).toBe("Workflow compliance");
    expect(workflowMetricLabel([])).toBe("Workflow compliance");
  });
});
