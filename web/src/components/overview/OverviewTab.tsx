import { useMemo } from "react";
import "./overview.css";
import type { ArtifactInfo, EvidenceItem, OutcomeArm, PrimaryMetric, UpliftRow } from "../../types";
import { fmtPct } from "../../utils/format";
import { ArtifactCard } from "../ArtifactCard";
import { HarnessCards } from "./HarnessCards";
import { JudgeRangeChart } from "./JudgeRangeChart";
import { buildHarnessCards, metricLabelFor, scoringNote } from "./metrics";
import { ScatterChart } from "./ScatterChart";
import { UpliftTable } from "./UpliftTable";

interface OverviewTabProps {
  arms: OutcomeArm[];
  uplifts: UpliftRow[];
  primaryMetric?: PrimaryMetric;
  evidence: EvidenceItem[];
  outcomeArtifacts: string[];
  traceMetricLabel?: string | null;
  traceScoringNote?: string | null;
  artifacts?: ArtifactInfo[];
  onOpenEvidence: (evidenceId: string) => void;
}

export function OverviewTab({
  arms,
  uplifts,
  primaryMetric,
  evidence,
  outcomeArtifacts,
  traceMetricLabel,
  traceScoringNote,
  artifacts,
  onOpenEvidence,
}: OverviewTabProps) {
  const metric: PrimaryMetric = primaryMetric || "trace";
  const metricLabel = metricLabelFor(metric, traceMetricLabel, outcomeArtifacts);
  const title = outcomeArtifacts.length ? `Skill & rule benchmark: ${outcomeArtifacts.join(", ")}` : "Skill & rule benchmark";
  const cards = useMemo(() => buildHarnessCards(arms, uplifts, evidence), [arms, uplifts, evidence]);

  if (!arms.length) {
    return (
      <div className="ov">
        <div className="ov-intro">
          <h2>{title}</h2>
          <div className="empty" role="status">No runs yet. Run the coding benchmark to fill this page.</div>
        </div>
      </div>
    );
  }

  const totalRuns = arms.reduce((s, a) => s + a.n_runs, 0);
  const meanHiddenPass = arms.reduce((s, a) => s + a.hidden_pass_rate, 0) / arms.length;
  const runsPerMode = arms[0].n_runs;
  const nearJudgeCeiling = arms.some((a) => a.condition === "off" && (a.judge_rubric_mean ?? 0) >= 1.7);
  const shown = (artifacts ?? []).filter((a) => a.kind === "skill" && outcomeArtifacts.includes(a.name));

  return (
    <div className="ov">
      <div className="ov-intro">
        <h2>{title}</h2>
        {shown.map((a) => (
          <div key={a.name} style={{ margin: "8px 0 12px", maxWidth: 780 }}>
            <ArtifactCard artifact={a} compact />
          </div>
        ))}
        <p>
          Same coding tasks run across {cards.length} {cards.length === 1 ? "harness" : "harnesses"} with
          instructions off, loaded on demand as a skill, or always-on as a rule ({totalRuns} runs; code
          worked in {fmtPct(meanHiddenPass)}).
        </p>
        <p className="ov-scoring-note">
          Models and thinking effort:{" "}
          {cards
            .map(({ meta }) => `${meta.harnessName} (${meta.modelName}${meta.effortLabel ? `, ${meta.effortLabel}` : ""})`)
            .join(", ")}
          .
        </p>
        <p className="ov-scoring-note">{scoringNote(metric, runsPerMode, nearJudgeCeiling, traceScoringNote)}</p>
      </div>

      <HarnessCards cards={cards} metric={metric} metricLabel={metricLabel} onOpenEvidence={onOpenEvidence} />
      <UpliftTable uplifts={uplifts} metric={metric} metricLabel={metricLabel} />
      <JudgeRangeChart arms={arms} uplifts={uplifts} cards={cards} runsPerMode={runsPerMode} />
      <ScatterChart arms={arms} cards={cards} metric={metric} metricLabel={metricLabel} />
    </div>
  );
}
