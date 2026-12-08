import { useCallback, useEffect, useState } from "react";
import type { ExploreSection, TabId } from "../types";
import { OFFLINE } from "./offline";

export interface RouteState {
  tab: TabId;
  exploreSection: ExploreSection;
  skill?: string;
  run?: string;
}

const DEFAULT_ROUTE: RouteState = {
  tab: "overview",
  exploreSection: "triggers",
};

function normalizePath(pathname: string): string {
  const trimmed = pathname.replace(/\/+$/, "");
  return trimmed === "" ? "/" : trimmed;
}

export function parseLocation(pathname: string, search: string): RouteState {
  const path = normalizePath(pathname);
  const params = new URLSearchParams(search);

  if (path === "/" || path === "/overview") {
    return DEFAULT_ROUTE;
  }
  if (path === "/benchmark" || path === "/coding-benchmark") {
    return { tab: "benchmark", exploreSection: "triggers" };
  }
  if (path === "/explore" || path === "/explore/triggers") {
    const skill = params.get("skill") || undefined;
    return { tab: "explore", exploreSection: "triggers", skill };
  }
  if (path === "/explore/skill-vs-rule") {
    // Sub-tab removed (it duplicated Benchmark); keep old links working.
    return { tab: "explore", exploreSection: "triggers" };
  }
  if (path === "/explore/runs") {
    const run = params.get("run") || undefined;
    return { tab: "explore", exploreSection: "evidence", run };
  }
  if (path === "/label") {
    return { tab: "label", exploreSection: "triggers" };
  }
  return DEFAULT_ROUTE;
}

export function routeToUrl(route: RouteState): string {
  if (route.tab === "overview") return "/overview";
  if (route.tab === "benchmark") return "/benchmark";
  if (route.tab === "label") return "/label";

  if (route.exploreSection === "evidence") {
    return route.run
      ? `/explore/runs?run=${encodeURIComponent(route.run)}`
      : "/explore/runs";
  }
  return route.skill
    ? `/explore/triggers?skill=${encodeURIComponent(route.skill)}`
    : "/explore/triggers";
}

export function tabDefaultPath(tab: TabId): string {
  switch (tab) {
    case "overview":
      return "/overview";
    case "benchmark":
      return "/benchmark";
    case "explore":
      return "/explore/triggers";
    case "label":
      return "/label";
  }
}

export function routeTitle(route: RouteState): string {
  if (route.tab === "overview") return "Overview — skillcheck";
  if (route.tab === "benchmark") return "Benchmark — skillcheck";
  if (route.tab === "label") return "Label — skillcheck";
  if (route.exploreSection === "evidence") return "Explore: Runs — skillcheck";
  return "Explore: Triggers — skillcheck";
}

// The offline file may be opened from disk, so it routes through the hash instead of the path.
function readLocation(): RouteState {
  if (OFFLINE) {
    const [path, search = ""] = window.location.hash.slice(1).split("?");
    return parseLocation(path, search);
  }
  return parseLocation(window.location.pathname, window.location.search);
}

function currentUrl(): string {
  return OFFLINE ? window.location.hash.slice(1) : window.location.pathname + window.location.search;
}

function writeUrl(url: string, replace: boolean) {
  const target = OFFLINE ? `#${url}` : url;
  if (replace) window.history.replaceState(null, "", target);
  else window.history.pushState(null, "", target);
}

export function useRoute() {
  const [route, setRoute] = useState<RouteState>(readLocation);

  useEffect(() => {
    const canonical = routeToUrl(route);
    if (currentUrl() !== canonical) writeUrl(canonical, true);
    // Only normalize on initial mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setRoute(readLocation());
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  useEffect(() => {
    document.title = routeTitle(route);
  }, [route]);

  const navigate = useCallback(
    (next: RouteState, options?: { replace?: boolean; scrollTop?: boolean }) => {
      const targetUrl = routeToUrl(next);
      if (targetUrl !== currentUrl()) writeUrl(targetUrl, Boolean(options?.replace));
      setRoute(next);
      if (options?.scrollTop) {
        window.scrollTo(0, 0);
      }
    },
    []
  );

  return { route, navigate };
}
