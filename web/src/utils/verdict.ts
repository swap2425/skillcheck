export type VerdictLevel = "ok" | "warn" | "bad";

// Same gate as `skillcheck check` defaults; drives the Explore heatmap and the Overview rows.
export function loadVerdict(recall: number | null | undefined, fpr: number | null | undefined) {
  const r = recall ?? 0;
  const f = fpr ?? 0;
  if (r >= 0.8 && f <= 0.1) return { ok: true, label: "Ready", level: "ok" as VerdictLevel, color: "var(--ok)" };
  if (f > 0.1) return { ok: false, label: "Loads too often", level: "bad" as VerdictLevel, color: "var(--bad)" };
  if (r >= 0.5) return { ok: false, label: "Misses some", level: "warn" as VerdictLevel, color: "var(--warn)" };
  return { ok: false, label: "Not ready", level: "bad" as VerdictLevel, color: "var(--bad)" };
}
