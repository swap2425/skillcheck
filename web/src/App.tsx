import { useCallback, useEffect, useRef, useState } from "react";
import type { LabelQueueResponse, ReportPayload, TabId } from "./types";
import { Header } from "./components/Header";
import { MethodologyDrawer } from "./components/MethodologyDrawer";
import { OverviewTab } from "./components/overview/OverviewTab";
import { ExploreTab } from "./components/ExploreTab";
import { ResultsTab } from "./components/ResultsTab";
import { LabelerTab } from "./components/LabelerTab";
import { embeddedData, OFFLINE } from "./utils/offline";
import { useRoute } from "./utils/router";

async function getJson<T>(url: string): Promise<T> {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return (await res.json()) as T;
}

const errMessage = (e: unknown) => (e instanceof Error ? e.message : "request failed");

export default function App() {
  const [data, setData] = useState<ReportPayload | null>(embeddedData);
  const [error, setError] = useState<string | null>(null);
  const { route, navigate } = useRoute();
  const [methodologyOpen, setMethodologyOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(!OFFLINE); // the first load counts as a refresh
  const [labels, setLabels] = useState<{ count: number; target: number } | null>(null);
  const latest = useRef(0);

  // withQueue=false after a vote: the labeler already holds the fresh label counts.
  const fetchAll = useCallback(async (withQueue = true) => {
    if (OFFLINE) return;
    const id = ++latest.current;
    const [dRes, qRes] = await Promise.allSettled([
      getJson<ReportPayload>("/api/data"),
      withQueue ? getJson<LabelQueueResponse>("/api/label-queue") : Promise.resolve(null),
    ]);
    if (id !== latest.current) return; // a newer request owns the state
    if (dRes.status === "fulfilled") {
      setData(dRes.value);
      setError(null);
    } else {
      setError(errMessage(dRes.reason));
    }
    if (qRes.status === "fulfilled" && qRes.value) {
      setLabels({ count: qRes.value.labeled_count, target: qRes.value.target_sample });
    }
    setRefreshing(false);
  }, []);

  useEffect(() => {
    // Fetch on mount; fetchAll only sets state after its awaits.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void fetchAll();
  }, [fetchAll]);

  const refreshData = useCallback(() => void fetchAll(false), [fetchAll]);
  const onRefresh = useCallback(() => {
    setRefreshing(true);
    void fetchAll();
  }, [fetchAll]);
  const onSummaryUpdate = useCallback((count: number, target: number) => setLabels({ count, target }), []);

  const handleTabChange = (nextTab: TabId) => {
    const keep = nextTab === "explore";
    navigate(
      {
        tab: nextTab,
        exploreSection: keep ? route.exploreSection : "triggers",
        skill: keep ? route.skill : undefined,
        run: keep ? route.run : undefined,
      },
      { scrollTop: true }
    );
  };

  const openEvidence = (evidenceId: string) => {
    navigate({ tab: "explore", exploreSection: "evidence", run: evidenceId }, { scrollTop: true });
  };

  const onEvidenceSelect = useCallback(
    (id: string) => navigate({ tab: "explore", exploreSection: "evidence", run: id }, { replace: true }),
    [navigate]
  );

  if (!data) {
    return (
      <>
        <Header activeTab={route.tab} onTabChange={handleTabChange} onRefresh={onRefresh} refreshing={refreshing} />
        <div className="wrap" style={{ paddingTop: 48 }}>
          <div className="section" role={error ? "alert" : "status"} aria-live="polite">
            {error ? (
              <>
                <h2>Cannot reach skillcheck API</h2>
                <p className="section-sub">
                  Start the backend with <span className="mono">uv run skillcheck app</span> ({error}).
                </p>
                <button className="btn" onClick={onRefresh} disabled={refreshing}>
                  Retry
                </button>
              </>
            ) : (
              <div className="empty">Loading evaluation data…</div>
            )}
          </div>
        </div>
      </>
    );
  }

  const k = data.trust.kappa;
  const target = labels?.target ?? null;
  const allTrustGreen = data.trust.leak_count === 0 && (target != null ? k.n >= target : k.kappa != null);
  const dotColor = data.trust.leak_count > 0 ? "var(--bad)" : allTrustGreen ? "var(--ok)" : "var(--warn)";
  const statusTitle =
    data.trust.leak_count > 0
      ? `${data.trust.leak_count} isolation leaks detected`
      : allTrustGreen
        ? `All trust checks pass (0 leaks, κ=${k.kappa})`
        : labels
          ? `0 isolation leaks, ${labels.count} of ${labels.target} human labels`
          : "0 isolation leaks, human labels not checked";
  const outcomeArtifacts = data.outcome_artifacts ?? [];
  // The offline file has no labeler; a pasted #/label link lands on Overview.
  const tab: TabId = OFFLINE && route.tab === "label" ? "overview" : route.tab;

  return (
    <>
      <div inert={methodologyOpen}>
        <Header
          activeTab={tab}
          onTabChange={handleTabChange}
          onRefresh={OFFLINE ? undefined : onRefresh}
          refreshing={refreshing}
        />

        <div className="wrap">
          {error && (
            <div className="banner" role="alert">
              <span>Could not refresh ({error}). Showing the last loaded data.</span>
              <button className="link-btn" onClick={onRefresh}>
                Retry
              </button>
              <button className="link-btn" onClick={() => setError(null)}>
                Dismiss
              </button>
            </div>
          )}

          <main className="content">
            {tab === "overview" && (
              <ResultsTab
                data={data}
                onOpen={(t, section, skill) => {
                  navigate({ tab: t, exploreSection: section ?? "triggers", skill }, { scrollTop: true });
                }}
              />
            )}

            {tab === "benchmark" && (
              <OverviewTab
                arms={data.outcomes.arms}
                uplifts={data.outcomes.uplifts}
                primaryMetric={data.outcomes.primary_metric}
                evidence={data.evidence}
                outcomeArtifacts={outcomeArtifacts}
                traceMetricLabel={data.trace_metric_label}
                traceScoringNote={data.trace_scoring_note}
                artifacts={data.artifacts ?? []}
                onOpenEvidence={openEvidence}
              />
            )}

            {tab === "explore" && (
              <ExploreTab
                section={route.exploreSection}
                onSectionChange={(sec) => {
                  navigate(
                    {
                      tab: "explore",
                      exploreSection: sec,
                      skill: sec === "triggers" ? route.skill : undefined,
                      run: sec === "evidence" ? route.run : undefined,
                    },
                    { scrollTop: false }
                  );
                }}
                triggers={data.triggers}
                evidence={data.evidence}
                outcomeArtifacts={outcomeArtifacts}
                selectedEvidenceId={route.run}
                onEvidenceSelect={onEvidenceSelect}
                selectedSkill={route.skill}
                onSkillSelect={(skill) =>
                  navigate({ tab: "explore", exploreSection: "triggers", skill }, { replace: true })
                }
                artifacts={data.artifacts ?? []}
              />
            )}

            {tab === "label" && (
              <LabelerTab onLabelChange={refreshData} onSummaryUpdate={onSummaryUpdate} />
            )}
          </main>

          <footer className="app-footer">
            <span>
              {data.trust.total_runs} cached runs across {data.harnesses.length} harnesses,{" "}
              {data.trust.leak_count === 0 ? "0 isolation leaks" : `${data.trust.leak_count} leaks`}
            </span>
            <span className="footer-links">
              {/* Blind human labels check the AI judge; a one-off tool, so it lives here, not in the top bar. */}
              {!OFFLINE && (
                <button className="link-btn" onClick={() => handleTabChange("label")}>
                  Check the judge{labels ? ` (${labels.count} of ${labels.target})` : ""}
                </button>
              )}
              <button className="link-btn" onClick={() => setMethodologyOpen(true)} title={statusTitle}>
                <span className="status-dot" style={{ background: dotColor, marginRight: 6 }} aria-hidden="true" />
                How we measured
              </button>
            </span>
          </footer>
        </div>
      </div>

      <MethodologyDrawer
        open={methodologyOpen}
        onClose={() => setMethodologyOpen(false)}
        totalRuns={data.trust.total_runs}
        harnessesCount={data.harnesses.length}
        generatedAt={data.generated_at_utc}
        versions={data.versions}
        trust={data.trust}
        labelCount={labels?.count ?? null}
        labelTarget={labels?.target ?? null}
        fixLoop={data.fix_loop || null}
      />
    </>
  );
}
