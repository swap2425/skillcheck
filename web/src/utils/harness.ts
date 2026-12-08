export const HARNESS_ORDER = ["antigravity", "claude", "cursor"];

export function orderHarness(h: string): number {
  const idx = HARNESS_ORDER.indexOf(h);
  return idx === -1 ? 99 : idx;
}
