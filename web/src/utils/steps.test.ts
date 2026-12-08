import { describe, expect, it } from "vitest";
import { splitSteps } from "./steps";

describe("splitSteps", () => {
  it("splits on pipes but not inside backticks", () => {
    expect(splitSteps("- read file | run `ls | wc -l` | done")).toEqual(["read file", "run `ls | wc -l`", "done"]);
  });
  it("drops empty parts and truncates long steps", () => {
    expect(splitSteps("")).toEqual([]);
    const long = splitSteps("x".repeat(200))[0];
    expect(long).toHaveLength(160);
    expect(long.endsWith("…")).toBe(true);
  });
});
