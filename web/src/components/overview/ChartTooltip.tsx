import type { ReactNode } from "react";

export interface TooltipAnchor {
  x: number;
  y: number;
}

export function ChartTooltip({ at, children }: { at: TooltipAnchor; children: ReactNode }) {
  return (
    <div
      className="tooltip-floating"
      style={{ left: Math.min(window.innerWidth - 310, at.x + 14), top: Math.max(12, at.y - 12) }}
    >
      {children}
    </div>
  );
}

/** Anchor for keyboard focus, where there is no pointer position. */
export function focusAnchor(el: Element): TooltipAnchor {
  const r = el.getBoundingClientRect();
  return { x: r.right, y: r.top };
}
