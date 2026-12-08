import { describe, expect, it } from "vitest";
import { loadVerdict } from "./verdict";

describe("loadVerdict", () => {
  it("is ready only with high recall and low false positives", () => {
    expect(loadVerdict(0.9, 0.05).level).toBe("ok");
    expect(loadVerdict(1, 0.5).level).toBe("bad"); // high recall must not hide a high FPR
    expect(loadVerdict(0.6, 0).level).toBe("warn");
    expect(loadVerdict(0.2, 0).level).toBe("bad");
    expect(loadVerdict(null, null).level).toBe("bad");
  });
});
