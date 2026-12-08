import { useMemo, useState } from "react";
import type { OutcomeArm, PrimaryMetric } from "../../types";
import { fmtPct, fmtSec } from "../../utils/format";
import { friendlyCost, friendlyTarget } from "../../utils/labels";
import { ChartLegend, type LegendFilter } from "./ChartLegend";
import { ChartTooltip, focusAnchor, type TooltipAnchor } from "./ChartTooltip";
import { armMetric, type HarnessCard } from "./metrics";
import { buildScatter, xValue, type XAxis } from "./scatterLayout";
import { ToggleGroup } from "./ToggleGroup";

interface ScatterChartProps {
  arms: OutcomeArm[];
  cards: HarnessCard[];
  metric: PrimaryMetric;
  metricLabel: string;
}

const X_NAME: Record<XAxis, string> = { latency: "time per run", cost: "cost per run", tokens: "total tokens" };

export function ScatterChart({ arms, cards, metric, metricLabel }: ScatterChartProps) {
  const [xAxis, setXAxis] = useState<XAxis>("latency");
  const [hovered, setHovered] = useState<(TooltipAnchor & { arm: OutcomeArm }) | null>(null);
  const [legendFilter, setLegendFilter] = useState<LegendFilter>(null);
  const chart = useMemo(() => buildScatter(arms, xAxis, metric), [arms, xAxis, metric]);
  const xName = X_NAME[xAxis];
  const { W, H, pad } = chart;
  const unit = (v: number) =>
    xAxis === "cost" ? `$${v.toFixed(3)}` : xAxis === "tokens" ? `${Math.round(v / 1000)}k` : `${v.toFixed(0)}s`;

  return (
    <div className="ov-section">
      <div className="ov-head">
        <h2>
          {metricLabel} vs {xName}
        </h2>
        <ToggleGroup
          label="X axis"
          value={xAxis}
          onChange={setXAxis}
          options={[
            ["latency", "time"],
            ["cost", "cost"],
            ["tokens", "tokens"],
          ]}
        />
      </div>
      <ChartLegend cards={cards} variant="scatter" onFilter={setLegendFilter} />

      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: "100%", maxWidth: W, height: "auto", display: "block" }}
        role="img"
        aria-label={`${metricLabel} against ${xName} for ${chart.items.length} harness and mode combinations. The values are listed in the table below the chart.`}
      >
        {(metric === "judge" ? [0, 2, 4, 6, 8, 10] : [0, 25, 50, 75, 100]).map((v) => {
          const yPos = H - pad.b - (v / chart.yMax) * (H - pad.t - pad.b);
          return (
            <g key={v}>
              <line x1={pad.l} y1={yPos} x2={W - pad.r} y2={yPos} stroke="var(--rule-soft, #E7EAEC)" />
              <text x={pad.l - 8} y={yPos + 4} textAnchor="end" fontSize={12} fill="#5A636D">
                {metric === "judge" ? `${v}` : `${v}%`}
              </text>
            </g>
          );
        })}

        {[0, 1, 2, 3, 4].map((i) => {
          const val = (chart.maxX / 4) * i;
          const xPos = pad.l + (val / chart.maxX) * (W - pad.l - pad.r);
          return (
            <g key={i}>
              <line x1={xPos} y1={pad.t} x2={xPos} y2={H - pad.b} stroke="var(--rule-soft, #E7EAEC)" />
              <text x={i === 0 ? xPos + 2 : xPos} y={H - pad.b + 18} textAnchor={i === 0 ? "start" : "middle"} fontSize={12} fill="#5A636D">
                {unit(val)}
              </text>
            </g>
          );
        })}

        <text x={(pad.l + W - pad.r) / 2} y={H - 6} textAnchor="middle" fontSize={12} fill="#5A636D">
          {xName.charAt(0).toUpperCase() + xName.slice(1)} (lower is better)
        </text>
        <text transform={`translate(12 ${(pad.t + H - pad.b) / 2}) rotate(-90)`} textAnchor="middle" fontSize={12} fill="#5A636D">
          {metric === "judge" ? `${metricLabel} (0 to 10)` : `${metricLabel} (%)`}
        </text>
        <line x1={pad.l} y1={H - pad.b} x2={W - pad.r} y2={H - pad.b} stroke="#8A939C" />
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={H - pad.b} stroke="#8A939C" />

        {chart.lines.map((l) => {
          const dimmed = legendFilter?.type === "harness" && l.harness !== legendFilter.value;
          return (
            <line
              key={l.key}
              x1={l.x1}
              y1={l.y1}
              x2={l.x2}
              y2={l.y2}
              stroke={l.color}
              strokeWidth={1.5}
              strokeOpacity={dimmed ? 0.12 : l.isRealSetup ? 0.3 : 0.5}
              strokeDasharray={l.isRealSetup ? "3,3" : undefined}
              style={{ transition: "stroke-opacity 150ms ease", pointerEvents: "none" }}
            />
          );
        })}

        {chart.items.map((m) => {
          const isOff = m.arm.condition === "off";
          const isRule = m.arm.condition === "rule_on";
          const hv = (e: React.MouseEvent) => setHovered({ arm: m.arm, x: e.clientX, y: e.clientY });
          const dimmed =
            legendFilter != null &&
            ((legendFilter.type === "harness" && m.arm.harness !== legendFilter.value) ||
              (legendFilter.type === "condition" && m.arm.condition !== legendFilter.value));
          return (
            <g
              key={`${m.arm.harness}|${m.arm.model}|${m.arm.condition}`}
              tabIndex={0}
              aria-label={`${m.meta.pairLabel}, ${m.arm.condition.replace("_on", "")}: ${armMetric(m.arm, metric).text}`}
              style={{ opacity: dimmed ? 0.18 : 1, transition: "opacity 150ms ease", cursor: "pointer" }}
              onMouseEnter={hv}
              onMouseMove={hv}
              onMouseLeave={() => setHovered(null)}
              onFocus={(e) => setHovered({ arm: m.arm, ...focusAnchor(e.currentTarget) })}
              onBlur={() => setHovered(null)}
            >
              {isRule ? (
                <polygon
                  points={`${m.cx},${m.cy - 8} ${m.cx + 8},${m.cy} ${m.cx},${m.cy + 8} ${m.cx - 8},${m.cy}`}
                  fill={m.meta.color}
                  stroke={m.meta.color}
                  strokeWidth={1.5}
                />
              ) : (
                <circle
                  cx={m.cx}
                  cy={m.cy}
                  r={6.5}
                  fill={isOff ? "none" : m.meta.color}
                  fillOpacity={isOff ? 1 : 0.5}
                  stroke={m.meta.color}
                  strokeWidth={1.5}
                  style={{ pointerEvents: "all" }}
                />
              )}
              {m.label && m.leader && (
                <line
                  x1={m.cx + (m.anchor === "start" ? 8 : -8)}
                  y1={m.cy}
                  x2={m.lx + (m.anchor === "start" ? -2 : 2)}
                  y2={m.ly - 4}
                  stroke="#8A939C"
                  strokeWidth={1}
                />
              )}
              {m.label && (
                <text x={m.lx} y={m.ly} textAnchor={m.anchor} fontSize={12} fontWeight={600} fill="#1E2328">
                  {m.label}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      <table className="sr-only">
        <caption>
          {metricLabel} and {xName} by harness and mode
        </caption>
        <thead>
          <tr><th>Harness</th><th>Mode</th><th>{metricLabel}</th><th>{xName}</th></tr>
        </thead>
        <tbody>
          {chart.items.map((m) => (
            <tr key={`${m.arm.harness}|${m.arm.model}|${m.arm.condition}`}>
              <td>{m.meta.pairLabel}</td>
              <td>{m.arm.condition.replace("_on", "")}</td>
              <td>{armMetric(m.arm, metric).text}</td>
              <td>{unit(xValue(m.arm, xAxis) ?? 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {chart.omittedTargets.length > 0 && (
        <p className="ov-note" style={{ marginTop: 8 }}>
          {chart.omittedTargets.join(", ")} omitted on the cost axis: no published list price.
        </p>
      )}

      {hovered && (
        <ChartTooltip at={hovered}>
          <div style={{ fontWeight: 600, marginBottom: 4 }}>
            {friendlyTarget(hovered.arm.harness, hovered.arm.model).pairLabel}, {hovered.arm.condition.replace("_on", "")}
          </div>
          <div className="mono" style={{ fontSize: 11, color: "#94A3B8", marginBottom: 4 }}>
            {hovered.arm.harness}:{hovered.arm.model}
          </div>
          <div className="num">
            {metricLabel}: <strong>{armMetric(hovered.arm, metric).text}</strong> ({hovered.arm.n_runs} runs)
            <br />
            Code works: <strong>{fmtPct(hovered.arm.hidden_pass_rate)}</strong>
            <br />
            Time: {fmtSec(hovered.arm.median_latency_s)}, cost: {friendlyCost(hovered.arm.mean_cost_usd, hovered.arm.model)}
          </div>
        </ChartTooltip>
      )}
    </div>
  );
}
