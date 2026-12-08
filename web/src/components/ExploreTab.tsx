import { useMemo, useState } from "react";
import type {
  ArtifactInfo,
  EvidenceItem,
  ExploreSection,
  TriggerQueryDetail,
  TriggerRow,
} from "../types";
import { fmtPct } from "../utils/format";
import { friendlyTarget } from "../utils/labels";
import { splitSteps } from "../utils/steps";
import { loadVerdict } from "../utils/verdict";
import "./explore.css";
import { ArtifactCard } from "./ArtifactCard";
import { EvidenceTab } from "./EvidenceTab";

interface ExploreTabProps {
  section: ExploreSection;
  onSectionChange: (s: ExploreSection) => void;
  triggers: TriggerRow[];
  evidence: EvidenceItem[];
  outcomeArtifacts: string[];
  selectedEvidenceId?: string;
  onEvidenceSelect?: (id: string) => void;
  selectedSkill?: string;
  onSkillSelect?: (skill: string) => void;
  artifacts?: ArtifactInfo[];
}

type Status = "ok" | "warn" | "bad";
const queryStatus = (q: TriggerQueryDetail): Status =>
  q.expect_trigger
    ? q.ours_hits === q.repeats ? "ok" : q.ours_hits === 0 ? "bad" : "warn"
    : q.ours_hits === 0 ? "ok" : q.ours_hits === q.repeats ? "bad" : "warn";
const isFailing = (q: TriggerQueryDetail) =>
  q.expect_trigger ? q.ours_hits < q.repeats : q.ours_hits > 0;
const stripProbe = (p: string) => p.replace(/\s*Do not edit files[\s\S]*$/i, "");
const stepsOf = (q: TriggerQueryDetail) => splitSteps(q.missed_examples?.[0]?.what_it_did ?? "");

/** One square per run. Loaded runs come first so the count reads at a glance. */
function Squares({ loaded, total, expect }: { loaded: number; total: number; expect: boolean }) {
  return (
    <span className="ex-sq" aria-hidden="true">
      {Array.from({ length: total }, (_, i) => {
        const hit = i < loaded;
        const cls = expect ? (hit ? "ok-fill" : "bad-line") : hit ? "bad-fill" : "neutral";
        return <i key={i} className={cls} />;
      })}
    </span>
  );
}

function GroupSquares({ qs, expect }: { qs: TriggerQueryDetail[]; expect: boolean }) {
  const group = qs.filter((q) => q.expect_trigger === expect);
  const loaded = group.reduce((a, q) => a + q.ours_hits, 0);
  const total = group.reduce((a, q) => a + q.repeats, 0);
  return (
    <div className="ex-sumline">
      <span className="ex-sumlbl">{expect ? "Should load" : "Should ignore"}</span>
      <Squares loaded={loaded} total={total} expect={expect} />
      <span className="ex-2">{loaded} of {total} loaded</span>
    </div>
  );
}

const cellKeyOf = (t: TriggerRow) => `${t.skill}|${t.harness}:${t.model}`;

export function ExploreTab({
  section,
  onSectionChange,
  triggers,
  evidence,
  outcomeArtifacts,
  selectedEvidenceId,
  onEvidenceSelect,
  selectedSkill,
  onSkillSelect,
  artifacts,
}: ExploreTabProps) {
  const defaultCell =
    triggers.find((t) => t.skill === "tdd" && t.harness === "claude") || triggers[0];
  // Only the user's own click is state; a ?skill= link picks a row without overwriting it on refresh.
  const [picked, setPicked] = useState<string | null>(null);
  const [prevSkill, setPrevSkill] = useState(selectedSkill);
  const lookup = useMemo(() => {
    const m = new Map<string, TriggerRow>();
    triggers.forEach((t) => m.set(cellKeyOf(t), t));
    return m;
  }, [triggers]);
  if (prevSkill !== selectedSkill) {
    setPrevSkill(selectedSkill);
    if (picked && lookup.get(picked)?.skill !== selectedSkill) setPicked(null);
  }
  const [openQuery, setOpenQuery] = useState<string | null>(null);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");

  const skills = useMemo(() => Array.from(new Set(triggers.map((t) => t.skill))), [triggers]);
  const cols = useMemo(
    () => Array.from(new Set(triggers.map((t) => `${t.harness}:${t.model}`))),
    [triggers]
  );
  const skillRow =
    selectedSkill != null
      ? triggers.find((t) => t.skill === selectedSkill && t.harness === "claude") ||
        triggers.find((t) => t.skill === selectedSkill)
      : undefined;
  const activeCell = (picked && lookup.get(picked)) || skillRow || defaultCell || null;

  const clsFor = (r: TriggerRow) => `ex-${loadVerdict(r.recall, r.fpr).level}`;

  const cellCounts = (rec: TriggerRow) => {
    const nPos =
      rec.pos_class_counts.ours +
      rec.pos_class_counts.builtin +
      rec.pos_class_counts.other +
      rec.pos_class_counts.none;
    const nNeg = Math.max(0, rec.total_runs - nPos);
    return { nPos, nNeg };
  };

  const tabs: [ExploreSection, string][] = [
    ["triggers", "Triggers"],
    ["evidence", "Runs"],
  ];

  return (
    <div>
      <div className="ex-nav" role="group" aria-label="Explore sections">
        {tabs.map(([k, label]) => (
          <button
            key={k}
            aria-pressed={section === k}
            className={section === k ? "active" : ""}
            onClick={() => onSectionChange(k)}
          >
            {label}
          </button>
        ))}
      </div>

      {section === "triggers" && (
        <div>
          <div className="ex-sec">
            <h2>How often did each skill load?</h2>
            <p className="ex-sub">
              Recall: loaded when it should. False positive rate: loaded when it shouldn't. Click a cell to see each query.
            </p>

            {!triggers.length ? (
              <div className="empty">No trigger runs available.</div>
            ) : (
              <div className="table-scroll">
                <table className="ex-heat">
                  <thead>
                    <tr>
                      <th>Skill</th>
                      {cols.map((c) => {
                        const [h, m] = c.split(":");
                        const sample = triggers.find((t) => t.harness === h && t.model === m);
                        const meta = friendlyTarget(h, m, sample?.isolation_mode, sample?.resolved_model, sample?.effort);
                        return (
                          <th key={c}>
                            <div title={meta.rawId}>{meta.pairLabel}</div>
                            {(meta.effortLabel || meta.isRealSetup) && (
                              <div
                                className="ex-th-sub"
                                title={
                                  meta.isRealSetup
                                    ? sample?.isolation_note || "Ran in local environment, not a clean sandbox"
                                    : undefined
                                }
                              >
                                {[meta.effortLabel, meta.isRealSetup ? "not sandboxed" : null]
                                  .filter(Boolean)
                                  .join(", ")}
                              </div>
                            )}
                          </th>
                        );
                      })}
                    </tr>
                  </thead>
                  <tbody>
                    {skills.map((sk) => (
                      <tr key={sk}>
                        <td className="ex-rowh">{sk}</td>
                        {cols.map((c) => {
                          const cellKey = `${sk}|${c}`;
                          const rec = lookup.get(cellKey);
                          if (!rec) {
                            return (
                              <td key={c} className="ex-empty">
                                No runs
                              </td>
                            );
                          }
                          const { nNeg } = cellCounts(rec);
                          const falseLoads = Math.round(rec.fpr * nNeg);
                          const isSelected = activeCell ? cellKeyOf(activeCell) === cellKey : false;
                          return (
                            <td key={c}>
                              <button
                                className={`ex-cell ${clsFor(rec)} ${isSelected ? "selected" : ""}`}
                                aria-pressed={isSelected}
                                onClick={() => {
                                  setPicked(cellKey);
                                  onSkillSelect?.(rec.skill);
                                }}
                              >
                                <span className="ex-fig">
                                  {fmtPct(rec.recall)} <span className="ex-fig-unit">recall</span>
                                </span>
                                <span className="ex-small">
                                  {falseLoads} false {falseLoads === 1 ? "trigger" : "triggers"}
                                </span>
                              </button>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {activeCell && (
            <div className="ex-sec">
              {(() => {
                const meta = friendlyTarget(
                  activeCell.harness,
                  activeCell.model,
                  activeCell.isolation_mode,
                  activeCell.resolved_model,
                  activeCell.effort
                );
                const qs = activeCell.queries;
                const competing = Array.from(
                  new Set(
                    qs
                      .filter((q) => q.builtin_hits > 0 || q.other_hits > 0)
                      .flatMap((q) => q.fired_names)
                      .filter((name) => name && !name.endsWith(activeCell.skill))
                  )
                );
                const artifact = artifacts?.find((x) => x.kind === "skill" && x.name === activeCell.skill);
                const failing = qs.filter(isFailing);
                const rank = { bad: 0, warn: 1, ok: 2 };
                const copyFailing = async () => {
                  const payload = failing.map((q) => ({
                    id: q.case_id,
                    prompt: q.prompt,
                    expected: q.expect_trigger ? "load" : "ignore",
                    loaded: `${q.ours_hits} of ${q.repeats}`,
                    what_it_did: stepsOf(q),
                  }));
                  try {
                    await navigator.clipboard.writeText(JSON.stringify(payload, null, 2));
                    setCopyState("copied");
                  } catch {
                    setCopyState("failed");
                  }
                  setTimeout(() => setCopyState("idle"), 2000);
                };
                return (
                  <>
                    <h2>
                      {activeCell.skill} on <span title={meta.rawId}>{meta.pairLabel}</span>
                    </h2>
                    <div className="ex-summary">
                      <GroupSquares qs={qs} expect={true} />
                      <GroupSquares qs={qs} expect={false} />
                      {competing.length > 0 && (
                        <div className="ex-sumline ex-warn-text">
                          Another skill loaded instead: {competing.join(", ")}
                        </div>
                      )}
                    </div>

                    {(artifact || activeCell.skill_description) && (
                      <details className="ex-saw">
                        <summary>What the agent saw</summary>
                        {artifact ? (
                          <div style={{ margin: "12px 0 0", maxWidth: 760 }}>
                            <ArtifactCard artifact={artifact} />
                          </div>
                        ) : (
                          <p className="ex-desc">Description seen by agent: {activeCell.skill_description}</p>
                        )}
                      </details>
                    )}

                    {failing.length > 0 && (
                      <div className="ex-copyrow">
                        <button className="btn" onClick={copyFailing}>
                          {copyState === "copied" ? "Copied" : copyState === "failed" ? "Copy failed" : "Copy failing queries"}
                        </button>
                      </div>
                    )}

                    {[true, false].map((expect) => {
                      const group = qs
                        .filter((q) => q.expect_trigger === expect)
                        .sort((x, y) => rank[queryStatus(x)] - rank[queryStatus(y)]);
                      return (
                        <div key={String(expect)} className="ex-group">
                          <h3>{expect ? "Should load" : "Should ignore"} ({group.length})</h3>
                          {group.map((q) => {
                            const st = queryStatus(q);
                            const open = openQuery === q.case_id;
                            const other = q.builtin_hits + q.other_hits > 0;
                            const names = q.fired_names.filter((n) => n && !n.endsWith(activeCell.skill));
                            return (
                              <div key={q.case_id} className={`ex-qrow ${st}`}>
                                <button
                                  className="ex-qbtn"
                                  aria-expanded={open}
                                  onClick={() => setOpenQuery(open ? null : q.case_id)}
                                >
                                  <span className={open ? "ex-qtext open" : "ex-qtext"}>{open ? q.prompt : stripProbe(q.prompt)}</span>
                                  {other && names.length > 0 && (
                                    <span className="ex-warn-text ex-small ex-qinstead">loaded {names.join(", ")} instead</span>
                                  )}
                                  <Squares loaded={q.ours_hits} total={q.repeats} expect={expect} />
                                  <span className="ex-small ex-2 ex-qcount">{q.ours_hits} of {q.repeats}</span>
                                </button>
                                {open && (
                                  <div className="ex-qdetail">
                                    {st !== "ok" && (
                                      <>
                                        <div className="ex-small ex-2">{expect ? "What it did instead" : "What it did"}</div>
                                        {stepsOf(q).length > 0 ? (
                                          <ol className="ex-qsteps">
                                            {stepsOf(q).map((x, i) => (
                                              <li key={i}>{x}</li>
                                            ))}
                                          </ol>
                                        ) : (
                                          <p className="ex-small">
                                            {expect
                                              ? "No skill loaded; answered directly."
                                              : `The skill loaded in ${q.ours_hits} of ${q.repeats} runs where it should have been ignored.`}
                                          </p>
                                        )}
                                      </>
                                    )}
                                    <div className="ex-id ex-2">{q.case_id}</div>
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      );
                    })}
                  </>
                );
              })()}
            </div>
          )}

        </div>
      )}

      {section === "evidence" && (
        <EvidenceTab
          evidence={evidence}
          outcomeArtifacts={outcomeArtifacts}
          initialId={selectedEvidenceId}
          onSelectId={onEvidenceSelect}
        />
      )}
    </div>
  );
}
