import { useMemo, useState } from "react";
import type { OutcomeArm, UpliftRow } from "../../types";
import { friendlyTarget, judgeText } from "../../utils/labels";
import { BlindJudgeInfo } from "./BlindJudgeInfo";
import { ChartLegend } from "./ChartLegend";
import { ChartTooltip, focusAnchor, type TooltipAnchor } from "./ChartTooltip";
import { fmtScoreDelta10, to10, type HarnessCard } from "./metrics";
import { buildRange, type RangeSlot } from "./rangeLayout";

interface JudgeRangeChartProps {
  arms: OutcomeArm[];
  uplifts: UpliftRow[];
  cards: HarnessCard[];
  runsPerMode: number;
}

export function JudgeRangeChart({ arms, uplifts, cards, runsPerMode }: JudgeRangeChartProps) {
  const chart = useMemo(() => buildRange(arms, uplifts, cards), [arms, uplifts, cards]);
  const [hovered, setHovered] = useState<(TooltipAnchor & { slot: RangeSlot }) | null>(null);
  if (!chart) return null;

  const { W, H, pad } = chart;
  const nSlots = chart.groups.reduce((n, g) => n + g.slots.length, 0);
  const tipArm = hovered?.slot.arm;
  const tipUplift = hovered?.slot.uplift;

  return (
    <div className="ov-section">
      <div className="ov-head">
        <h2 className="ov-title-with-info">
          Blind judge quality by mode
          <BlindJudgeInfo align="left" />
        </h2>
      </div>
      <p className="ov-note">
        Normalized 0 to 10 from the blind cross-family judge (4 criteria, 0 to 2 each{chart.ticks[0] > 0 ? "; axis starts at 5" : ""}). Box shows middle 50% of runs (25th to 75th percentile), bar inside shows average, and thin line shows min to max across {runsPerMode} runs.
      </p>
      <ChartLegend cards={cards} variant="range" />

      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: "100%", maxWidth: W, height: "auto", display: "block" }}
        role="img"
        aria-label={`Blind judge score from 0 to 10 for ${nSlots} harness and mode combinations. The values are listed in the table below the chart.`}
      >
        {chart.ticks.map((v) => {
          const yPos = chart.sy(v);
          return (
            <g key={v}>
              <line x1={pad.l} y1={yPos} x2={W - pad.r} y2={yPos} stroke="var(--rule-soft, #E7EAEC)" />
              <text x={pad.l - 8} y={yPos + 4} textAnchor="end" fontSize={12} fill="#5A636D">
                {v}
              </text>
            </g>
          );
        })}
        <text
          transform={`translate(14 ${(pad.t + H - pad.b) / 2}) rotate(-90)`}
          textAnchor="middle"
          fontSize={12}
          fill="#5A636D"
        >
          Blind judge score (0 to 10)
        </text>
        <line x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} stroke="#8A939C" />
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={H - pad.b} stroke="#8A939C" />

        {chart.groups.map((g) => (
          <g key={g.key}>
            {g.offY != null && (
              <line x1={g.centerX - 68} y1={g.offY} x2={g.centerX + 68} y2={g.offY} stroke="#CBD5E1" strokeDasharray="3,3" strokeWidth={1} />
            )}
            {g.slots.map((s) => {
              const hv = (e: React.MouseEvent) => setHovered({ slot: s, x: e.clientX, y: e.clientY });
              const isOff = s.cond === "off";
              const isRule = s.cond === "rule_on";
              return (
                <g
                  key={`${g.key}-${s.cond}`}
                  style={{ cursor: "pointer" }}
                  tabIndex={0}
                  aria-label={`${g.meta.pairLabel}, ${s.condLabel}: average ${s.mean10.toFixed(1)} out of 10`}
                  onMouseEnter={hv}
                  onMouseMove={hv}
                  onMouseLeave={() => setHovered(null)}
                  onFocus={(e) => setHovered({ slot: s, ...focusAnchor(e.currentTarget) })}
                  onBlur={() => setHovered(null)}
                >
                  <line x1={s.cx} y1={s.wickTop} x2={s.cx} y2={s.wickBot} stroke={g.meta.color} strokeOpacity={0.55} strokeWidth={1.5} />
                  <line x1={s.cx - 4} y1={s.wickTop} x2={s.cx + 4} y2={s.wickTop} stroke={g.meta.color} strokeOpacity={0.55} strokeWidth={1.5} />
                  <line x1={s.cx - 4} y1={s.wickBot} x2={s.cx + 4} y2={s.wickBot} stroke={g.meta.color} strokeOpacity={0.55} strokeWidth={1.5} />
                  <rect
                    x={s.cx - 12}
                    y={s.boxTop}
                    width={24}
                    height={s.boxH}
                    fill={isOff ? "#FFFFFF" : g.meta.color}
                    fillOpacity={isOff || isRule ? 1 : 0.45}
                    stroke={g.meta.color}
                    strokeWidth={isOff ? 1.75 : 1.5}
                  />
                  {s.boxH > 8 && (
                    <line x1={s.cx - 12} y1={s.meanY} x2={s.cx + 12} y2={s.meanY} stroke={isRule ? "#FFFFFF" : g.meta.color} strokeWidth={2} />
                  )}
                  <text x={s.cx} y={s.labelY} textAnchor="middle" fontSize={12} fontWeight={isOff ? 500 : 600} fill={isOff ? "#5A636D" : "#1E2328"}>
                    {s.mean10.toFixed(1)}
                  </text>
                  <text x={s.cx} y={H - pad.b + 16} textAnchor="middle" fontSize={12} fill="#5A636D">
                    {s.condLabel}
                  </text>
                </g>
              );
            })}
            <text x={g.centerX} y={H - pad.b + 36} textAnchor="middle" fontSize={12} fontWeight={600} fill="#1E2328">
              {g.meta.harnessName}
              {g.meta.isRealSetup ? " (not sandboxed)" : ""}
            </text>
          </g>
        ))}
      </svg>

      <table className="sr-only">
        <caption>Blind judge score by harness and mode, 0 to 10</caption>
        <thead>
          <tr><th>Harness</th><th>Mode</th><th>Average</th><th>Min</th><th>Max</th></tr>
        </thead>
        <tbody>
          {chart.groups.flatMap((g) =>
            g.slots.map((s) => (
              <tr key={`${g.key}-${s.cond}`}>
                <td>{g.meta.pairLabel}</td>
                <td>{s.condLabel}</td>
                <td>{s.mean10.toFixed(1)}</td>
                <td>{s.min10.toFixed(1)}</td>
                <td>{s.max10.toFixed(1)}</td>
              </tr>
            ))
          )}
        </tbody>
      </table>

      {hovered && tipArm && (
        <ChartTooltip at={hovered}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>
            {friendlyTarget(tipArm.harness, tipArm.model, tipArm.isolation_mode, tipArm.resolved_model, tipArm.effort).pairLabel}
            , {tipArm.condition.replace("_on", "")}
          </div>
          <div className="num">
            Average: <strong>{hovered.slot.mean10.toFixed(1)} / 10</strong> (min {hovered.slot.min10.toFixed(1)} to max {hovered.slot.max10.toFixed(1)})
            <br />
            Middle 50%: {hovered.slot.q1_10.toFixed(1)} to {hovered.slot.q3_10.toFixed(1)}
            {tipUplift && tipUplift.off_judge_mean != null && tipUplift.on_judge_mean != null && (
              <>
                <br />
                vs off: {fmtScoreDelta10(to10(tipUplift.on_judge_mean - tipUplift.off_judge_mean))} (
                {judgeText(tipUplift.judge_wins, tipUplift.judge_losses, tipUplift.judge_ties)})
              </>
            )}
          </div>
        </ChartTooltip>
      )}
    </div>
  );
}
