import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  document.body.innerHTML = "";
  window.location.hash = "";
  vi.resetModules();
  vi.unstubAllGlobals();
});

function embed(text: string) {
  document.body.innerHTML = `<div id="root"></div><script id="skillcheck-data" type="application/json"></script>`;
  document.getElementById("skillcheck-data")!.textContent = text;
}

const payload = {
  generated_at_utc: "now",
  harnesses: ["claude"],
  models: [],
  versions: {},
  lint: [],
  triggers: [],
  evidence: [],
  trust: { total_runs: 0, leak_count: 0, kappa: { n: 0, kappa: null } },
  outcomes: { arms: [], uplifts: [] },
};

describe("offline build", () => {
  it("treats the unfilled placeholder as no data", async () => {
    embed("__SKILLCHECK_DATA__");
    const { OFFLINE } = await import("./utils/offline");
    expect(OFFLINE).toBe(false);
  });

  it("renders the embedded payload without any network call and with hash routing", async () => {
    embed(JSON.stringify(payload));
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    window.location.hash = "#/benchmark";
    const { default: App } = await import("./App");
    render(<App />);
    expect(await screen.findByText(/No runs yet/)).toBeTruthy();
    expect(screen.queryByLabelText("Reload live data")).toBeNull();
    expect(screen.queryByText(/Check the judge/)).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(window.location.hash).toBe("#/benchmark");
  });
});
