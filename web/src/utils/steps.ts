// Split on " | " only outside backtick spans (shell pipes live inside backticks).
export function splitSteps(s: string): string[] {
  const parts: string[] = [];
  let cur = "";
  let inTick = false;
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "`") inTick = !inTick;
    if (!inTick && s.startsWith(" | ", i)) {
      parts.push(cur);
      cur = "";
      i += 2;
    } else cur += s[i];
  }
  parts.push(cur);
  return parts
    .map((p) => p.trim().replace(/^- /, "").trim())
    .filter(Boolean)
    .map((p) => (p.length > 160 ? p.slice(0, 159) + "…" : p));
}
