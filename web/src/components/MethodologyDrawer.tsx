import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import type { FixLoopComparison, TrustSummary } from "../types";

interface MethodologyDrawerProps {
  open: boolean;
  onClose: () => void;
  totalRuns: number;
  harnessesCount: number;
  generatedAt: string;
  versions: Record<string, string>;
  trust: TrustSummary;
  /** null until the label queue has loaded (and always in the offline build). */
  labelCount: number | null;
  labelTarget: number | null;
  fixLoop?: FixLoopComparison | null;
}

export function MethodologyDrawer({
  open,
  onClose,
  totalRuns,
  harnessesCount,
  generatedAt,
  versions,
  trust,
  labelCount,
  labelTarget,
  fixLoop,
}: MethodologyDrawerProps) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    return () => opener?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const k = trust.kappa;
  const kappaUnlocked = labelTarget != null ? k.n >= labelTarget : k.kappa != null;
  const b = trust.blinding;

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      <aside
        className="drawer-panel"
        role="dialog"
        aria-modal="true"
        aria-label="How we measured"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div>
            <h2>How we measured</h2>
            <p className="section-sub">
              {totalRuns} cached runs across {harnessesCount} harnesses, generated {generatedAt}
            </p>
          </div>
          <button ref={closeRef} className="btn" onClick={onClose} aria-label="Close methodology">
            <X size={15} />
          </button>
        </div>

        <div className="drawer-body">
          <div className="drawer-card">
            <h3>Isolation check</h3>
            <p className="drawer-copy">
              {trust.leak_count} of {trust.total_runs} runs leaked. Clean-room harnesses run in
              isolated temporary workspaces with no user skills. Harnesses that are not isolated,
              such as your own local setup, are marked wherever they appear.
            </p>
            {trust.isolation_audit_by_harness && (
              <div className="drawer-meta-list">
                {Object.entries(trust.isolation_audit_by_harness).map(([h, desc]) => (
                  <div key={h} className="drawer-meta-row">
                    <span className="mono">{h}</span>
                    <span>{desc}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="drawer-card">
            <h3>Human labels</h3>
            <p className="drawer-copy">
              {kappaUnlocked
                ? `Cohen's κ is ${k.kappa}, with ${Math.round((k.raw_agreement || 0) * 100)}% agreement across ${k.n} blind pairs.`
                : labelTarget == null
                  ? "No human-label agreement is available yet."
                  : !labelCount
                    ? `No human labels yet. Complete ${labelTarget} blind A/B picks to unlock Cohen's κ agreement.`
                    : `${labelCount} of ${labelTarget} blind labels done. Agreement stays hidden until all ${labelTarget} are complete.`}
            </p>
          </div>

          <div className="drawer-card">
            <h3>Blind judge and blinding audit</h3>
            {b.n > 0 && (
              <p className="drawer-copy">
                The reviewer guessed which run was test-first {Math.round((b.accuracy || 0) * 100)}%
                of the time ({b.correct} of {b.n}).
              </p>
            )}
            <p className="drawer-copy">
              Skill loading, hidden tests and the test-first trace come straight from the execution
              logs. The cross-family blind judge (Gemini and Claude, order-swapped) is a second
              opinion on code quality. Test-first runs look visibly different from the rest, so a
              blind reviewer can still often tell which run followed TDD.
            </p>
          </div>

          {fixLoop && (
            <div className="drawer-card">
              <h3>Held-out check of a tuned description</h3>
              <p className="drawer-copy">
                We tuned {fixLoop.skill ? `the ${fixLoop.skill} skill's` : "the skill's"} description until it loaded on every one of its own test queries. On {fixLoop.query_deltas.length} new queries it was never tuned on, recall went from {fixLoop.before_recall_hits} of {fixLoop.before_recall_total} runs to {fixLoop.after_recall_hits} of {fixLoop.after_recall_total}
                {fixLoop.after_fpr_hits > fixLoop.before_fpr_hits
                  ? `, but it also loaded on ${fixLoop.after_fpr_hits} of ${fixLoop.after_fpr_total} runs it should have ignored (${fixLoop.before_fpr_hits} before)`
                  : `, and it loaded on ${fixLoop.after_fpr_hits} of ${fixLoop.after_fpr_total} runs it should have ignored`}
                . So skill descriptions should be checked on held-out queries.
              </p>
            </div>
          )}

          <div className="drawer-card">
            <h3>Statistical uncertainty</h3>
            <p className="drawer-copy">{trust.power_note}</p>
          </div>

          <div className="drawer-card">
            <h3>Privacy and versions</h3>
            <p className="drawer-copy">Judge input mode: {trust.privacy_mode}</p>
            {Object.keys(versions).length > 0 && (
              <div className="drawer-meta-list">
                {Object.entries(versions).map(([kName, v]) => (
                  <div key={kName} className="drawer-meta-row">
                    <span className="mono">{kName}</span>
                    <span className="mono">{v}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}
