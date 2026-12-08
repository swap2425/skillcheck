import { useMemo, useState } from "react";
import type { PrimaryMetric, UpliftRow } from "../../types";
import { orderHarness } from "../../utils/harness";
import { friendlyTarget, friendlyTokens, judgeText } from "../../utils/labels";
import { BlindJudgeInfo } from "./BlindJudgeInfo";
import { ciScale, fmtDelta, to10, upliftMetric } from "./metrics";
import { ToggleGroup } from "./ToggleGroup";

type Treatment = "skill_on" | "rule_on";

function CiBar({
  metric,
  pt,
  lo,
  hi,
  unclear,
  color,
  softColor,
}: {
  metric: PrimaryMetric;
  pt: number | null;
  lo: number | null;
  hi: number | null;
  unclear: boolean;
  color: string;
  softColor: string;
}) {
  if (pt == null) return <span className="ov-muted">n/a</span>;
  const scale = (v: number) => ciScale(metric, v);
  return (
    <svg width={268} height={26} style={{ display: "block", overflow: "visible" }} aria-hidden="true">
      <line x1={0} y1={13} x2={260} y2={13} stroke="var(--rule, #D4D8DC)" strokeWidth={1} />
      <line x1={scale(0)} y1={3} x2={scale(0)} y2={23} stroke="#8A939C" strokeDasharray="2,2" strokeWidth={1} />
      {lo != null && hi != null && (
        <rect
          x={Math.min(scale(lo), scale(hi))}
          y={9}
          width={Math.max(4, Math.abs(scale(hi) - scale(lo)))}
          height={8}
          fill={unclear ? "#D4D8DC" : softColor}
        />
      )}
      <circle cx={scale(pt)} cy={13} r={5} fill={unclear ? "#8A939C" : color} />
      <text x={scale(pt)} y={10} dx={8} dy={7} fontSize={12} fontWeight={600} fill={unclear ? "#5A636D" : "#1E2328"}>
        {fmtDelta(metric, pt)}
      </text>
    </svg>
  );
}

interface UpliftTableProps {
  uplifts: UpliftRow[];
  metric: PrimaryMetric;
  metricLabel: string;
}

export function UpliftTable({ uplifts, metric, metricLabel }: UpliftTableProps) {
  const [mode, setMode] = useState<Treatment>("skill_on");
  const rows = useMemo(
    () =>
      uplifts
        .filter((u) => u.treatment === mode)
        .sort((a, b) => orderHarness(a.harness) - orderHarness(b.harness)),
    [uplifts, mode]
  );
  const showJudgeCol = metric !== "hidden_pass" || rows.some((u) => u.judge_wins + u.judge_losses + u.judge_ties > 0);

  return (
    <div className="ov-section">
      <div className="ov-head">
        <h2>Did it change {metricLabel.toLowerCase()}?</h2>
        <ToggleGroup
          label="Compare against off"
          value={mode}
          onChange={setMode}
          options={[
            ["skill_on", "skill vs off"],
            ["rule_on", "rule vs off"],
          ]}
        />
      </div>
      <p className="ov-note">
        Dots show the change vs off; bars show the 95% plausible range. Grey dots mean no clear difference.
      </p>
      <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>Harness</th>
            <th>{metricLabel}</th>
            <th style={{ width: 280 }}>Change and plausible range</th>
            <th className="r">Extra prompt size</th>
            {showJudgeCol && (
              <th className="r">
                <span className="ov-th-inline">
                  Blind judge
                  <BlindJudgeInfo align="right" />
                </span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {rows.map((u) => {
            const meta = friendlyTarget(u.harness, u.model, u.isolation_mode, u.resolved_model, u.effort);
            const m = upliftMetric(u, metric);
            const jTotal = u.judge_wins + u.judge_losses + u.judge_ties;
            const judgeScoreLine =
              metric === "trace" && jTotal > 0 && u.off_judge_mean != null && u.on_judge_mean != null
                ? `score ${to10(u.off_judge_mean).toFixed(1)} to ${to10(u.on_judge_mean).toFixed(1)} / 10`
                : null;
            const ciTitle =
              m.lo != null && m.hi != null ? `95% CI: [${fmtDelta(metric, m.lo)}, ${fmtDelta(metric, m.hi)}]` : undefined;
            return (
              <tr key={`${u.harness}|${u.model}|${u.treatment}`} title={ciTitle}>
                <td className="nw">
                  <strong style={{ fontWeight: 600 }} title={meta.rawId}>{meta.pairLabel}</strong>
                  {meta.isRealSetup && <span className="ov-muted"> (not sandboxed)</span>}
                </td>
                <td className="nw">
                  {m.off} to <strong style={{ fontWeight: 600 }}>{m.on}</strong>{" "}
                  {u.on_runs != null && <span className="ov-muted">({u.on_runs} runs)</span>}
                </td>
                <td>
                  <CiBar metric={metric} pt={m.pt} lo={m.lo} hi={m.hi} unclear={m.unclear} color={meta.color} softColor={meta.softBg} />
                  {m.unclear && <div className="ov-muted ov-small">no clear difference</div>}
                </td>
                <td className="r nw">{friendlyTokens(u.turn1_context_tax_tokens)}</td>
                {showJudgeCol && (
                  <td className="r nw">
                    <div>{jTotal > 0 ? judgeText(u.judge_wins, u.judge_losses, u.judge_ties) : "—"}</div>
                    {judgeScoreLine && <div className="ov-muted ov-small">{judgeScoreLine}</div>}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
    </div>
  );
}
