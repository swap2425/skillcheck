import { describe, expect, it } from "vitest";
import { parseLocation, routeToUrl, tabDefaultPath, type RouteState } from "./router";

describe("router", () => {
  const routes: RouteState[] = [
    { tab: "overview", exploreSection: "triggers" },
    { tab: "benchmark", exploreSection: "triggers" },
    { tab: "label", exploreSection: "triggers" },
    { tab: "explore", exploreSection: "triggers" },
    { tab: "explore", exploreSection: "triggers", skill: "a b/c" },
    { tab: "explore", exploreSection: "evidence" },
    { tab: "explore", exploreSection: "evidence", run: "case|claude" },
  ];

  it.each(routes)("round-trips %o", (route) => {
    const [path, search = ""] = routeToUrl(route).split("?");
    expect(parseLocation(path, search ? `?${search}` : "")).toEqual(route);
  });

  it("maps tab ids to the matching URL", () => {
    expect(tabDefaultPath("overview")).toBe("/overview");
    expect(tabDefaultPath("benchmark")).toBe("/benchmark");
    expect(parseLocation("/benchmark", "").tab).toBe("benchmark");
    expect(parseLocation("/", "").tab).toBe("overview");
  });

  it("falls back to overview and keeps legacy links working", () => {
    expect(parseLocation("/nope", "").tab).toBe("overview");
    expect(parseLocation("/coding-benchmark/", "").tab).toBe("benchmark");
    expect(parseLocation("/explore/skill-vs-rule", "").exploreSection).toBe("triggers");
  });
});
