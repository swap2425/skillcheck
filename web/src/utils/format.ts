export function fmtPct(v: number | null | undefined): string {
  return v == null ? "n/a" : `${(v * 100).toFixed(0)}%`;
}

export function fmtSec(v: number | null | undefined): string {
  return v == null ? "n/a" : `${v.toFixed(1)}s`;
}

export function fmtUsd(v: number): string {
  return `$${v < 0.01 ? v.toFixed(4) : v.toFixed(2)}`;
}

/** Difference of two percentages, in percentage points. */
export function fmtPts(v: number): string {
  const n = Math.round(v);
  return `${n < 0 ? "−" : "+"}${Math.abs(n)} pts`;
}

export function cleanTrim(s: string, maxLen: number): string {
  const str = (s || "").trim();
  if (str.length <= maxLen) return str;
  const cut = str.slice(0, maxLen).replace(/\s+\S*$/, "");
  return `${cut || str.slice(0, maxLen)}…`;
}
