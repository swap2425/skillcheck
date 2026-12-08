export interface FriendlyTarget {
  harnessName: string;
  modelName: string;
  effortLabel: string | null;
  pairLabel: string;
  rawId: string;
  color: string;
  softBg: string;
  isRealSetup: boolean;
}

const HARNESS_NAMES: Record<string, string> = {
  antigravity: "Antigravity",
  claude: "Claude Code",
  cursor: "Cursor",
};

const HARNESS_PALETTE: Record<string, { color: string; softBg: string }> = {
  antigravity: { color: "#2B6A8F", softBg: "#E1EBF1" },
  claude: { color: "#7A5195", softBg: "#ECE4F1" },
  cursor: { color: "#B07A1A", softBg: "#F4EBDA" },
};

const FALLBACK_COLORS = [
  { color: "#0369A1", softBg: "#E0F2FE" },
  { color: "#7C3AED", softBg: "#EDE9FE" },
  { color: "#BE123C", softBg: "#FFE4E6" },
];

export function friendlyHarnessName(harness: string): string {
  if (HARNESS_NAMES[harness]) return HARNESS_NAMES[harness];
  return harness ? harness.charAt(0).toUpperCase() + harness.slice(1) : "Unknown";
}

export function friendlyModelName(model: string, resolvedModel?: string): string {
  const candidates = [resolvedModel, model].filter(Boolean).map((s) => s!.toLowerCase());
  for (const low of candidates) {
    if (low.includes("gemini-4-hydrogen")) return "Gemini 4 Hydrogen";
    if (low.includes("gemini-4-neon")) return "Gemini 4 Neon";
    if (low.includes("gemini-4-carbon")) return "Gemini 4 Carbon";
    if (low.includes("gemini-3.5-flash")) return "Gemini 3.5 Flash";
    if (low.includes("gemini-3.1-pro")) return "Gemini 3.1 Pro";
    if (low.includes("gemini-3-flash")) return "Gemini 3 Flash";
    if (low.includes("claude-haiku-5-5") || low.includes("haiku 5.5")) return "Claude Haiku 5.5";
    if (low.includes("claude-sonnet-5-5") || low.includes("sonnet 5.5")) return "Claude Sonnet 5.5";
    if (low.includes("claude-opus-5-5") || low.includes("opus 5.5")) return "Claude Opus 5.5";
    if (low.includes("claude-sonnet-4-5") || low.includes("sonnet 4.5")) return "Claude Sonnet 4.5";
    if (low.includes("claude-opus-4-6") || low.includes("opus 4.6")) return "Claude Opus 4.6";
  }
  const low = (model || "").toLowerCase();
  if (!low) return "Model";
  if (low.includes("haiku")) return "Claude Haiku";
  if (low.includes("sonnet")) return "Claude Sonnet";
  if (low.includes("opus")) return "Claude Opus";
  if (low.includes("gemini")) return "Gemini";
  const gptMatch = low.match(/gpt-([\d.]+)/);
  if (gptMatch) return `GPT-${gptMatch[1]}`;
  return model;
}

function inferEffortLabel(model: string, effort?: string): string | null {
  const e = (effort || "").toLowerCase().trim();
  if (e === "low" || e === "medium" || e === "high") return `${e} thinking`;
  const m = (model || "").toLowerCase();
  if (m.endsWith("-low")) return "low thinking";
  if (m.endsWith("-medium")) return "medium thinking";
  if (m.endsWith("-high")) return "high thinking";
  return null;
}

export function friendlyTarget(
  harness: string,
  model: string,
  isolationMode?: string,
  resolvedModel?: string,
  effort?: string
): FriendlyTarget {
  const harnessName = friendlyHarnessName(harness);
  const modelName = friendlyModelName(model, resolvedModel);
  const effortLabel = inferEffortLabel(model, effort);
  const idx = harness
    .split("")
    .reduce((acc, ch) => acc + ch.charCodeAt(0), 0) % FALLBACK_COLORS.length;
  const palette = HARNESS_PALETTE[harness] || FALLBACK_COLORS[idx];

  return {
    harnessName,
    modelName,
    effortLabel,
    pairLabel: `${harnessName} with ${modelName}`,
    rawId: `${harness} / ${resolvedModel || model}${effortLabel ? ` (${effortLabel})` : ""}`,
    color: palette.color,
    softBg: palette.softBg,
    isRealSetup: isolationMode != null ? isolationMode !== "clean" : false,
  };
}

export function friendlyCost(usd: number | null | undefined, model?: string): string {
  if (usd == null) {
    return model ? `No list price for ${friendlyModelName(model)}` : "No list price";
  }
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(3)}`;
}

export function friendlyCostDelta(delta: number | null | undefined, model?: string): string {
  if (delta == null) {
    return model ? `No list price for ${friendlyModelName(model)}` : "No list price";
  }
  const sign = delta >= 0 ? "+" : "-";
  const abs = Math.abs(delta);
  return `${sign}${abs < 0.01 ? `$${abs.toFixed(4)}` : `$${abs.toFixed(3)}`}`;
}

export function friendlyTokens(tok: number | null | undefined): string {
  if (tok == null) return "—";
  const sign = tok >= 0 ? "+" : "-";
  const abs = Math.abs(tok);
  if (abs >= 1000) return `${sign}${(abs / 1000).toFixed(1)}k tokens`;
  return `${sign}${abs.toLocaleString()} tokens`;
}

export function workflowMetricLabel(artifacts: string[]): string {
  return artifacts.length === 1 && artifacts[0] === "tdd" ? "TDD compliance" : "Workflow compliance";
}

/** Judge record in words: "5 wins, 3 ties". Zero parts are omitted. */
export function judgeText(wins: number, losses: number, ties: number): string {
  const parts: string[] = [];
  if (wins) parts.push(`${wins} ${wins === 1 ? "win" : "wins"}`);
  if (losses) parts.push(`${losses} ${losses === 1 ? "loss" : "losses"}`);
  if (ties) parts.push(`${ties} ${ties === 1 ? "tie" : "ties"}`);
  return parts.length ? parts.join(", ") : "Not judged";
}

interface RunSquaresProps {
  /** Runs where the thing happened (filled squares). */
  hit: number;
  /** Total runs (one square each). */
  total: number;
  color: string;
  size?: number;
  label?: string;
}

/** One square per run: filled when the skill loaded, outline when it did not. */
export function RunSquares({ hit, total, color, size = 10, label }: RunSquaresProps) {
  const n = Math.max(0, Math.min(total, 40));
  return (
    <span
      role="img"
      aria-label={label ?? `${hit} of ${total} runs`}
      style={{ display: "inline-flex", gap: 3, verticalAlign: "middle" }}
    >
      {Array.from({ length: n }, (_, i) => (
        <span
          key={i}
          style={{
            width: size,
            height: size,
            boxSizing: "border-box",
            border: `1.5px solid ${color}`,
            background: i < hit ? color : "transparent",
          }}
        />
      ))}
    </span>
  );
}
