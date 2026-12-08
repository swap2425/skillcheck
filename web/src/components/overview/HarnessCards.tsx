import type { PrimaryMetric } from "../../types";
import { friendlyCostDelta, friendlyTokens, RunSquares } from "../../utils/labels";
import { armMetric, type HarnessCard } from "./metrics";

interface HarnessCardsProps {
  cards: HarnessCard[];
  metric: PrimaryMetric;
  metricLabel: string;
  onOpenEvidence: (evidenceId: string) => void;
}

export function HarnessCards({ cards, metric, metricLabel, onOpenEvidence }: HarnessCardsProps) {
  return (
    <div className="ov-cols">
      {cards.map(({ harness, model, meta, off, skill, rule, skillUp, runId }) => {
        const hits = skill?.skill_trigger_hits ?? 0;
        const total = skill?.n_runs ?? 0;
        const bar = (label: string, a: typeof off, style: React.CSSProperties) => {
          const m = armMetric(a, metric);
          return (
            <div className="ov-bar">
              <span>{label}</span>
              <div className="ov-track">
                <div className="ov-fill" style={{ width: `${m.width}%`, ...style }} />
              </div>
              <span>{m.text}</span>
            </div>
          );
        };
        const cost =
          skillUp?.cost_delta_usd == null
            ? friendlyCostDelta(null, model).replace(/^No/, "no")
            : `${friendlyCostDelta(skillUp.cost_delta_usd, model)} per run`;

        return (
          <div key={`${harness}|${model}`} className="ov-col">
            <div>
              <div className="ov-name" title={meta.rawId}>
                {meta.pairLabel}
              </div>
              {(meta.effortLabel || meta.isRealSetup) && (
                <div className="ov-effort">
                  {[meta.effortLabel, meta.isRealSetup ? "not sandboxed" : null].filter(Boolean).join(", ")}
                </div>
              )}
            </div>
            <div className="ov-loaded">
              <RunSquares hit={hits} total={total} color={meta.color} label={`skill loaded in ${hits} of ${total} runs`} />
              <span>skill loaded {hits} of {total}</span>
            </div>
            <div className="ov-sub">{metricLabel}</div>
            {bar("off", off, { border: `1.5px solid ${meta.color}`, background: "transparent" })}
            {bar("skill", skill, { background: meta.color, opacity: 0.5 })}
            {rule && bar("rule", rule, { background: meta.color })}
            <div className="ov-foot">
              <span>Prompt {friendlyTokens(skillUp?.turn1_context_tax_tokens)}, {cost}</span>
              {runId && (
                <button className="ov-link" onClick={() => onOpenEvidence(runId)}>
                  See runs
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
