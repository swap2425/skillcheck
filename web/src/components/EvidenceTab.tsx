import { useEffect, useState } from "react";
import type { EvidenceItem, FullRunDetail } from "../types";
import { DiffView } from "./DiffView";
import "./explore.css";
import { cleanTrim, fmtPct, fmtSec } from "../utils/format";
import { friendlyCost, friendlyTarget, workflowMetricLabel } from "../utils/labels";
import { OFFLINE } from "../utils/offline";

interface EvidenceTabProps {
  evidence: EvidenceItem[];
  outcomeArtifacts: string[];
  initialId?: string;
  onSelectId?: (id: string) => void;
}

type RunState = { status: "loading" } | { status: "error"; message: string } | { status: "ok"; data: FullRunDetail };

export function EvidenceTab({ evidence, outcomeArtifacts, initialId, onSelectId }: EvidenceTabProps) {
  const workflowLabel = workflowMetricLabel(outcomeArtifacts);
  const [runs, setRuns] = useState<Record<string, RunState>>({});
  const [retry, setRetry] = useState(0);
  const [viewMode, setViewMode] = useState<Record<string, "tests_first" | "thread">>({});

  // The URL is the source of truth; an unknown ?run= falls back to the first item.
  const activeItem = evidence.find((e) => e.id === initialId) || evidence[0] || null;
  const activeId = activeItem?.id;

  useEffect(() => {
    if (initialId && activeId && initialId !== activeId) onSelectId?.(activeId);
  }, [initialId, activeId, onSelectId]);

  useEffect(() => {
    // The offline file has no server to ask; diffs and timelines come from the payload.
    if (OFFLINE || !activeId) return;
    const item = evidence.find((e) => e.id === activeId);
    const keys = Object.values(item?.conditions ?? {})
      .map((c) => c.cache_key)
      .filter((k): k is string => Boolean(k));
    const ctl = new AbortController();
    keys.forEach((ck) => {
      // shortcut: refetches when revisiting an item; keep the loaded copy visible meanwhile.
      setRuns((p) => (p[ck]?.status === "ok" ? p : { ...p, [ck]: { status: "loading" } }));
      fetch(`/api/run/${encodeURIComponent(ck)}`, { signal: ctl.signal })
        .then((res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json() as Promise<FullRunDetail>;
        })
        .then((data) => setRuns((p) => ({ ...p, [ck]: { status: "ok", data } })))
        .catch((err: unknown) => {
          if (ctl.signal.aborted) return;
          setRuns((p) => ({ ...p, [ck]: { status: "error", message: err instanceof Error ? err.message : "failed" } }));
        });
    });
    return () => ctl.abort();
  }, [activeId, evidence, retry]);

  if (!activeItem) {
    return (
      <div className="ex-sec">
        <div className="empty">No outcome evidence available.</div>
      </div>
    );
  }

  const condOrder = ["off", "skill_on", "rule_on"].filter((c) => activeItem.conditions[c]);
  const condTitle = (c: string) => (c === "off" ? "Off (baseline)" : c === "skill_on" ? "Skill on" : "Rule on");

  return (
    <div className="ex-sec">
      <div className="ex-head">
        <div>
          <h2>Runs: diffs, test timelines and judge notes</h2>
          <p className="ex-sub">Untruncated test-first code diffs and agent trajectories from the live run cache.</p>
        </div>
        <select
          className="select-input"
          aria-label="Choose a run"
          style={{ minWidth: 300, marginBottom: 20 }}
          value={activeItem.id}
          onChange={(e) => onSelectId?.(e.target.value)}
        >
          {evidence.map((e) => {
            const meta = friendlyTarget(e.harness, e.model, undefined, e.resolved_model);
            return (
              <option key={e.id} value={e.id}>
                {e.case_id}, {meta.pairLabel}
              </option>
            );
          })}
        </select>
      </div>

      <div className="ex-runs">
        {condOrder.map((condKey) => {
          const cond = activeItem.conditions[condKey];
          const ck = cond.cache_key || "";
          const run = ck ? runs[ck] : undefined;
          const full = run?.status === "ok" ? run.data : undefined;
          const mode = viewMode[condKey] || "tests_first";
          const timeline = full?.timeline || cond.timeline || [];

          return (
            <div key={condKey} className="ex-run">
              <h3>{condTitle(condKey)}</h3>
              <div className="ex-2 ex-small">
                {fmtSec(cond.latency_s)}, {friendlyCost(cond.cost_usd, activeItem.model)}
              </div>

              <div className="ex-small" style={{ margin: "8px 0" }}>
                Code works: {fmtPct(cond.hidden_pass_rate)} ({cond.hidden_passed} of {cond.hidden_total}).{" "}
                {workflowLabel}: {fmtPct(cond.tdd_compliance)}.
                {condKey === "skill_on" && ` Skill loaded: ${cond.trigger_class === "ours" ? "yes" : "no"}.`}
              </div>

              <ul className="ex-steps">
                {timeline.slice(0, 12).map((t, i) => (
                  <li key={i} className={t.status}>
                    {t.label}
                  </li>
                ))}
              </ul>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                <span className="ex-2 ex-small">
                  {mode === "tests_first"
                    ? `${(full?.tests_first_diff || cond.diff || "").length.toLocaleString()} chars`
                    : "Redacted trajectory"}
                </span>
                <div className="ex-tog" role="group" aria-label="Run view">
                  <button
                    className={mode === "tests_first" ? "active" : ""}
                    aria-pressed={mode === "tests_first"}
                    onClick={() => setViewMode((p) => ({ ...p, [condKey]: "tests_first" }))}
                  >
                    Diff
                  </button>
                  <button
                    className={mode === "thread" ? "active" : ""}
                    aria-pressed={mode === "thread"}
                    onClick={() => setViewMode((p) => ({ ...p, [condKey]: "thread" }))}
                  >
                    Trajectory
                  </button>
                </div>
              </div>

              {mode === "tests_first" ? (
                <DiffView diff={full ? full.tests_first_diff : cond.diff} />
              ) : full ? (
                <div className="ex-thread">{full.redacted_thread || "(no trajectory)"}</div>
              ) : OFFLINE ? (
                <div className="ex-thread">Trajectories are not included in the offline file.</div>
              ) : run?.status === "error" ? (
                <div className="ex-thread" role="alert">
                  Could not load the trajectory ({run.message}).{" "}
                  <button className="link-btn" onClick={() => setRetry((n) => n + 1)}>
                    Retry
                  </button>
                </div>
              ) : (
                <div className="ex-thread" role="status">Loading trajectory…</div>
              )}
            </div>
          );
        })}
      </div>

      {activeItem.judge_notes.length > 0 && (
        <details style={{ marginTop: 32 }}>
          <summary style={{ fontSize: 15, fontWeight: 600, cursor: "pointer" }}>
            Blind judge notes ({activeItem.judge_notes.length})
          </summary>
          <div style={{ marginTop: 10 }}>
            {activeItem.judge_notes.map((jn, i) => (
              <div key={i} className="ex-note">
                <div>
                  {jn.comparison}: <strong>winner {jn.winner}</strong>
                  {jn.mean_a != null && jn.mean_b != null && (
                    <span className="ex-2">
                      {" "}(A scored {jn.mean_a}, B scored {jn.mean_b})
                    </span>
                  )}
                </div>
                <div className="ex-2" style={{ marginTop: 4 }}>
                  {cleanTrim(jn.rationale, 450)}
                </div>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}
