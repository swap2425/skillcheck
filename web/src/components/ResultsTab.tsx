import { useMemo } from "react";
import "./results.css";
import type { ArtifactInfo, PrimaryMetric, ReportPayload, TabId, ExploreSection } from "../types";
import { fmtPct, fmtUsd } from "../utils/format";
import { orderHarness } from "../utils/harness";
import { friendlyHarnessName, friendlyTarget } from "../utils/labels";
import { loadVerdict } from "../utils/verdict";
import { ArtifactCard } from "./ArtifactCard";
import { fmtDelta, metricLabelFor, upliftMetric } from "./overview/metrics";

interface ResultsTabProps {
  data: ReportPayload;
  onOpen: (tab: TabId, section?: ExploreSection, skill?: string) => void;
}

const isControl = (a: ArtifactInfo) => a.kind === "skill" && a.name.endsWith("control");

export function ResultsTab({ data, onOpen }: ResultsTabProps) {
  const outcomeArtifacts = useMemo(() => data.outcome_artifacts ?? [], [data.outcome_artifacts]);
  const { arms, uplifts } = data.outcomes;
  const metric: PrimaryMetric = data.outcomes.primary_metric || "trace";

  const allArtifacts: ArtifactInfo[] = useMemo(() => {
    const real = data.artifacts ?? [];
    if (real.length) return real;
    const names = Array.from(new Set(data.triggers.map((t) => t.skill)));
    outcomeArtifacts.forEach((n) => {
      if (!names.includes(n)) names.push(n);
    });
    return names.map((name) => ({
      name,
      kind: "skill" as const,
      when_to_use: data.triggers.find((t) => t.skill === name)?.skill_description ?? "",
      what_it_does: "",
      sections: [],
      files: [],
      size_tokens: 0,
      frontmatter_tokens: null,
      source: "",
      derived_from: null,
      tested_in: [
        ...(data.triggers.some((t) => t.skill === name) ? (["triggers"] as const) : []),
        ...(outcomeArtifacts.includes(name) ? (["outcomes"] as const) : []),
      ],
    }));
  }, [data.artifacts, data.triggers, outcomeArtifacts]);

  const testedRows = useMemo(() => {
    return allArtifacts
      .map((a) => {
        const trig = data.triggers
          .filter((r) => r.skill === a.name)
          .slice()
          .sort((x, y) => orderHarness(x.harness) - orderHarness(y.harness));
        const treatment =
          a.kind === "rule"
            ? a.derived_from && outcomeArtifacts.includes(a.derived_from)
              ? "rule_on"
              : null
            : outcomeArtifacts.includes(a.name)
              ? "skill_on"
              : null;
        const ups = treatment
          ? uplifts
              .filter((u) => u.treatment === treatment)
              .slice()
              .sort((x, y) => orderHarness(x.harness) - orderHarness(y.harness))
          : [];
        return { artifact: a, trig, ups };
      })
      .filter((row) => row.trig.length > 0 || row.ups.length > 0)
      .sort((a, b) => {
        const aHasOut = a.ups.length > 0 ? 0 : 1;
        const bHasOut = b.ups.length > 0 ? 0 : 1;
        if (aHasOut !== bHasOut) return aHasOut - bHasOut;
        const aKind = a.artifact.kind === "skill" ? 0 : 1;
        const bKind = b.artifact.kind === "skill" ? 0 : 1;
        if (aKind !== bKind) return aKind - bKind;
        return a.artifact.name.localeCompare(b.artifact.name);
      });
  }, [allArtifacts, data.triggers, outcomeArtifacts, uplifts]);

  const costSummary = useMemo(() => {
    // Per-cell mean cost x runs; cells without a list price are left out and flagged.
    const costCells = [
      ...arms.map((a) => ({ c: a.mean_cost_usd, n: a.n_runs })),
      ...data.triggers.map((t) => ({ c: t.mean_cost_usd, n: t.total_runs })),
    ];
    const priced = costCells.filter((x) => x.c != null);
    const totalCost = priced.reduce((s, x) => s + (x.c as number) * x.n, 0);
    return {
      cost: priced.length ? fmtUsd(totalCost) : "n/a",
      costLabel: !priced.length
        ? "no published list prices"
        : priced.length < costCells.length
          ? "total spend (some models unpriced)"
          : "total API spend",
    };
  }, [arms, data.triggers]);

  const skillCount = testedRows.filter((r) => r.artifact.kind === "skill").length;
  const ruleCount = testedRows.filter((r) => r.artifact.kind === "rule").length;
  const testedParts: string[] = [];
  if (skillCount > 0) testedParts.push(`${skillCount} ${skillCount === 1 ? "skill" : "skills"}`);
  if (ruleCount > 0) testedParts.push(`${ruleCount} ${ruleCount === 1 ? "rule" : "rules"}`);

  const sortedHarnesses = useMemo(
    () => data.harnesses.slice().sort((a, b) => orderHarness(a) - orderHarness(b)),
    [data.harnesses]
  );

  const t = data.trust;
  const outcomeRuns = arms.reduce((s, a) => s + a.n_runs, 0);
  const triggerRuns = Math.max(0, t.total_runs - outcomeRuns);
  const testedFig = testedParts.length ? testedParts.join(", ") : "0";
  const runsLabel =
    triggerRuns > 0 && outcomeRuns > 0
      ? `${triggerRuns} load checks · ${outcomeRuns} coding tasks`
      : triggerRuns > 0
        ? `${triggerRuns} load checks`
        : outcomeRuns > 0
          ? `${outcomeRuns} coding tasks`
          : "cached runs";

  const stats: { fig: string; lbl: string }[] = [
    { fig: testedFig, lbl: "tested in this suite" },
    {
      fig: `${sortedHarnesses.length} ${sortedHarnesses.length === 1 ? "harness" : "harnesses"}`,
      lbl: sortedHarnesses.map(friendlyHarnessName).join(", "),
    },
    {
      fig: `${t.total_runs} ${t.total_runs === 1 ? "run" : "runs"}`,
      lbl: runsLabel,
    },
    { fig: costSummary.cost, lbl: costSummary.costLabel },
  ];

  const workflowLabel = metricLabelFor(metric, data.trace_metric_label, outcomeArtifacts);
  const fullRows = testedRows.filter((r) => r.ups.length > 0);
  const loadOnlyRows = testedRows.filter((r) => r.ups.length === 0);
  const showGroups = fullRows.length > 0 && loadOnlyRows.length > 0;
  const groups = showGroups
    ? [
        { title: "Full benchmark (load + coding)", rows: fullRows },
        { title: "Load checks only", rows: loadOnlyRows },
      ]
    : [{ title: "", rows: testedRows }];

  return (
    <div className="rs">
      <div className="rs-intro">
        <h2>Overview</h2>
        <p>
          Skills and rules tested across coding harnesses. Every metric stays per harness and is never
          averaged across tools.
        </p>
      </div>

      <div className="rs-strip">
        {stats.map((s) => (
          <div className="rs-stat" key={s.lbl}>
            <span className="rs-fig">{s.fig}</span>
            <span className="rs-lbl">{s.lbl}</span>
          </div>
        ))}
      </div>

      <div className="rs-rows">
        {!testedRows.length && <div className="empty">No skills or rules tested yet.</div>}
        {testedRows.length > 0 &&
          groups.map((g, gi) => (
            <div className="rs-group" key={g.title || `group-${gi}`}>
              {g.title && <h3 className="rs-group-head">{g.title}</h3>}
              {g.rows.map(({ artifact: a, trig, ups }) => (
                <div className="rs-row" key={`${a.kind}-${a.name}`}>
                  <ArtifactCard artifact={a} />
                  <div className="rs-tests">
                    {trig.length > 0 && (
                      <div className="rs-test">
                        <h3>
                          <span>Does it load at the right time?</span>
                          <button
                            className="link-btn"
                            onClick={() => onOpen("explore", "triggers", a.name)}
                          >
                            Details
                          </button>
                        </h3>
                        {a.kind === "skill" && (
                          <p className="rs-sub">
                            {isControl(a)
                              ? "Control: a deliberately vague description, expected to fail"
                              : `Ready on ${
                                  trig.filter((x) => loadVerdict(x.recall, x.fpr).ok).length === trig.length
                                    ? "all"
                                    : trig.filter((x) => loadVerdict(x.recall, x.fpr).ok).length === 0
                                      ? "none of"
                                      : `${trig.filter((x) => loadVerdict(x.recall, x.fpr).ok).length} of`
                                } ${trig.length} ${trig.length === 1 ? "harness" : "harnesses"}`}
                          </p>
                        )}
                        {trig.map((r) => {
                          const v = loadVerdict(r.recall, r.fpr);
                          const m = friendlyTarget(r.harness, r.model, r.isolation_mode, r.resolved_model, r.effort);
                          return (
                            <div className="rs-line" key={`${r.harness}|${r.model}`}>
                              <span className="rs-harness" title={m.rawId}>
                                <span className="rs-dot" style={{ background: m.color }} aria-hidden="true" />
                                <span>{m.pairLabel}</span>
                                {m.isRealSetup && <span className="rs-none">(not sandboxed)</span>}
                              </span>
                              <span>
                                <span className="rs-verdict" style={{ color: v.color }}>{v.label}</span>
                                <span title="Loaded when it should">{fmtPct(r.recall)} when it should</span>
                                {(r.fpr ?? 0) > 0 && (
                                  <span className="rs-none" title="Loaded when it shouldn't">
                                    , {fmtPct(r.fpr)} when it shouldn&apos;t
                                  </span>
                                )}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                    {ups.length > 0 && (
                      <div className="rs-test">
                        <h3>
                          <span>Does it change how the agent works?</span>
                          <button className="link-btn" onClick={() => onOpen("benchmark")}>
                            Details
                          </button>
                        </h3>
                        <p className="rs-sub">{workflowLabel} vs off</p>
                        {ups.map((u) => {
                          const m = friendlyTarget(u.harness, u.model, u.isolation_mode, u.resolved_model, u.effort);
                          const um = upliftMetric(u, metric);
                          return (
                            <div className="rs-line" key={`${u.harness}|${u.model}`}>
                              <span className="rs-harness" title={m.rawId}>
                                <span className="rs-dot" style={{ background: m.color }} aria-hidden="true" />
                                <span>{m.pairLabel}</span>
                                {m.isRealSetup && <span className="rs-none">(not sandboxed)</span>}
                              </span>
                              <span>
                                {um.pt == null ? "n/a" : fmtDelta(metric, um.pt)}
                                {um.unclear && (
                                  <span className="rs-none">, no clear difference</span>
                                )}
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              ))}
            </div>
          ))}
      </div>
    </div>
  );
}
