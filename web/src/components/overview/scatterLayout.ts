import type { OutcomeArm, PrimaryMetric } from "../../types";
import { friendlyTarget } from "../../utils/labels";
import { armMetric } from "./metrics";

export type XAxis = "latency" | "cost" | "tokens";

const W = 880;
const H = 330;
const pad = { l: 62, r: 40, t: 28, b: 56 };

interface Box {
  x1: number;
  x2: number;
  y1: number;
  y2: number;
}

export function xValue(a: OutcomeArm, xAxis: XAxis): number | null {
  return xAxis === "cost" ? a.mean_cost_usd : xAxis === "tokens" ? a.median_total_tokens : a.median_latency_s;
}

/** Color = harness, shape = condition, only up to 3 story points labeled. */
export function buildScatter(arms: OutcomeArm[], xAxis: XAxis, metric: PrimaryMetric) {
  const yMax = metric === "judge" ? 10 : 100;
  const pts = arms
    .map((arm) => ({ arm, xVal: xValue(arm, xAxis), yVal: armMetric(arm, metric).y }))
    .filter(
      (p): p is { arm: OutcomeArm; xVal: number; yVal: number } =>
        p.xVal != null && p.yVal != null && Number.isFinite(p.xVal) && Number.isFinite(p.yVal)
    );

  const omittedTargets =
    xAxis === "cost"
      ? Array.from(
          new Set(arms.filter((a) => a.mean_cost_usd == null).map((a) => friendlyTarget(a.harness, a.model).pairLabel))
        )
      : [];

  const lines: {
    key: string;
    harness: string;
    color: string;
    isRealSetup: boolean;
    x1: number;
    y1: number;
    x2: number;
    y2: number;
  }[] = [];
  if (!pts.length) return { W, H, pad, maxX: 1, yMax, items: [], lines, omittedTargets };

  const maxX = Math.max(...pts.map((p) => p.xVal)) * 1.14 || 1;
  const sx = (v: number) => pad.l + (v / maxX) * (W - pad.l - pad.r);
  const sy = (v: number) => H - pad.b - (v / yMax) * (H - pad.t - pad.b);

  // Story points: best skill_on, the rule point of the harness whose skill loaded least, and that least-loaded skill_on.
  const skillPts = pts.filter((p) => p.arm.condition === "skill_on");
  const rulePts = pts.filter((p) => p.arm.condition === "rule_on");
  const bestSkillPt = skillPts.slice().sort((a, b) => b.yVal - a.yVal)[0];
  const lowSkillPt = skillPts
    .slice()
    .sort((a, b) => (a.arm.skill_trigger_rate ?? 1) - (b.arm.skill_trigger_rate ?? 1))[0];
  const bestRulePt =
    rulePts.find((p) => lowSkillPt && p.arm.harness === lowSkillPt.arm.harness) ??
    rulePts.slice().sort((a, b) => b.yVal - a.yVal)[0];
  const keySet = new Set([bestSkillPt, bestRulePt, lowSkillPt].filter(Boolean));
  const keyLabel = (p: (typeof pts)[number]): string | null => {
    if (!keySet.has(p)) return null;
    const name = friendlyTarget(p.arm.harness, p.arm.model).harnessName;
    return `${name}, ${p.arm.condition === "rule_on" ? "rule" : "skill"}`;
  };

  // Nudge overlapping markers apart (e.g. skill vs rule at the same time).
  const coords = pts.map((p) => ({ cx: sx(p.xVal), cy: sy(p.yVal) }));
  for (let i = 0; i < coords.length; i++) {
    for (let j = i + 1; j < coords.length; j++) {
      const dx = coords[j].cx - coords[i].cx;
      const dy = coords[j].cy - coords[i].cy;
      if (Math.hypot(dx, dy) >= 14) continue;
      if (Math.abs(dx) >= Math.abs(dy)) {
        const dir = dx >= 0 ? 1 : -1;
        coords[i].cx = Math.max(pad.l + 8, coords[i].cx - dir * 7);
        coords[j].cx = Math.min(W - pad.r - 8, coords[j].cx + dir * 7);
      } else {
        const dir = dy >= 0 ? 1 : -1;
        coords[i].cy = Math.max(pad.t + 8, coords[i].cy - dir * 7);
        coords[j].cy = Math.min(H - pad.b - 8, coords[j].cy + dir * 7);
      }
    }
  }

  const placed: Box[] = coords.map((c) => ({ x1: c.cx - 10, x2: c.cx + 10, y1: c.cy - 10, y2: c.cy + 10 }));
  const dyOffsets = [0, -13, 13, -26, 26];

  const items = pts.map((p, idx) => {
    const { cx, cy } = coords[idx];
    const meta = friendlyTarget(p.arm.harness, p.arm.model, p.arm.isolation_mode, p.arm.resolved_model, p.arm.effort);
    const label = keyLabel(p);
    let anchor: "start" | "end" = cx > W - pad.r - 135 ? "end" : "start";
    let lx = anchor === "end" ? cx - 12 : cx + 12;
    let ly = cy + 4;
    let leader = false;

    if (label) {
      const estW = label.length * 7 + 12;
      const anchors: ("start" | "end")[] = anchor === "start" ? ["start", "end"] : ["end", "start"];
      let found = false;
      for (const aCand of anchors) {
        const candLx = aCand === "end" ? cx - 12 : cx + 12;
        const x1 = aCand === "end" ? candLx - estW : candLx;
        const x2 = aCand === "end" ? candLx : candLx + estW;
        if (x1 < pad.l + 4 || x2 > W - pad.r - 4) continue;
        for (const dy of dyOffsets) {
          const candY = cy + 4 + dy;
          if (candY < pad.t + 12 || candY > H - pad.b - 6) continue;
          const box = { x1: x1 - 3, x2: x2 + 3, y1: candY - 13, y2: candY + 3 };
          if (placed.some((b) => !(box.x2 < b.x1 || box.x1 > b.x2 || box.y2 < b.y1 || box.y1 > b.y2))) continue;
          anchor = aCand;
          lx = candLx;
          ly = candY;
          placed.push(box);
          leader = Math.abs(dy) > 14;
          found = true;
          break;
        }
        if (found) break;
      }
    }
    return { arm: p.arm, meta, cx, cy, lx, ly, anchor, label, leader };
  });

  // Off -> skill/rule connectors per harness+model.
  const byTarget = new Map<string, typeof items>();
  items.forEach((it) => {
    const k = `${it.arm.harness}|${it.arm.model}`;
    byTarget.set(k, [...(byTarget.get(k) ?? []), it]);
  });
  byTarget.forEach((group, k) => {
    const offPt = group.find((it) => it.arm.condition === "off");
    if (!offPt) return;
    (["skill_on", "rule_on"] as const).forEach((cond) => {
      const target = group.find((it) => it.arm.condition === cond);
      if (!target) return;
      lines.push({
        key: `${k}-${cond}`,
        harness: offPt.arm.harness,
        color: offPt.meta.color,
        isRealSetup: offPt.meta.isRealSetup,
        x1: offPt.cx,
        y1: offPt.cy,
        x2: target.cx,
        y2: target.cy,
      });
    });
  });

  return { W, H, pad, maxX, yMax, items, lines, omittedTargets };
}

export type ScatterLayout = ReturnType<typeof buildScatter>;
