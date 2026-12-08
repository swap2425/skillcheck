import type { HarnessCard } from "./metrics";

export type LegendFilter = { type: "harness" | "condition"; value: string } | null;

interface ChartLegendProps {
  cards: HarnessCard[];
  /** "range" draws square swatches for the box chart; "scatter" draws the marker shapes. */
  variant: "range" | "scatter";
  onFilter?: (f: LegendFilter) => void;
}

const GREY = "#5A636D";

export function ChartLegend({ cards, variant, onFilter }: ChartLegendProps) {
  const hover = (f: LegendFilter) => (onFilter ? { onMouseEnter: () => onFilter(f) } : {});
  const modes =
    variant === "range"
      ? [
          ["off", "Off", <span key="o" className="ov-swatch" style={{ background: "#FFFFFF", border: `1.5px solid ${GREY}` }} />],
          ["skill_on", "Skill", <span key="s" className="ov-swatch" style={{ background: "rgba(90, 99, 109, 0.45)", border: `1.5px solid ${GREY}` }} />],
          ["rule_on", "Rule", <span key="r" className="ov-swatch" style={{ background: GREY }} />],
        ]
      : [
          ["off", "Off", <svg key="o" width={14} height={14} viewBox="0 0 14 14" aria-hidden="true"><circle cx={7} cy={7} r={5} fill="none" stroke={GREY} strokeWidth={1.5} /></svg>],
          ["skill_on", "Skill", <svg key="s" width={14} height={14} viewBox="0 0 14 14" aria-hidden="true"><circle cx={7} cy={7} r={5} fill={GREY} fillOpacity={0.45} stroke={GREY} strokeWidth={1.5} /></svg>],
          ["rule_on", "Rule", <svg key="r" width={14} height={14} viewBox="0 0 14 14" aria-hidden="true"><polygon points="7,1 13,7 7,13 1,7" fill={GREY} stroke={GREY} strokeWidth={1.5} /></svg>],
        ];
  return (
    <div className="ov-legend" onMouseLeave={() => onFilter?.(null)}>
      <div className="ov-legend-group">
        <span className="ov-legend-label">Harness</span>
        {cards.map(({ harness, model, meta }) => (
          <span key={`${harness}|${model}`} className="ov-legend-item" {...hover({ type: "harness", value: harness })}>
            <span className="ov-swatch" style={{ background: meta.color }} />
            <span>{meta.harnessName}</span>
          </span>
        ))}
      </div>
      <span className="ov-legend-sep" aria-hidden="true" />
      <div className="ov-legend-group">
        <span className="ov-legend-label">Mode</span>
        {modes.map(([cond, text, icon]) => (
          <span key={cond as string} className="ov-legend-item" {...hover({ type: "condition", value: cond as string })}>
            {icon}
            <span>{text}</span>
          </span>
        ))}
        {variant === "range" && (
          <span className="ov-legend-item">
            <svg width={10} height={14} viewBox="0 0 10 14" aria-hidden="true">
              <line x1={5} y1={1} x2={5} y2={13} stroke={GREY} strokeWidth={1.5} />
              <line x1={2} y1={1} x2={8} y2={1} stroke={GREY} strokeWidth={1.5} />
              <line x1={2} y1={13} x2={8} y2={13} stroke={GREY} strokeWidth={1.5} />
            </svg>
            <span>Min to max</span>
          </span>
        )}
      </div>
    </div>
  );
}
