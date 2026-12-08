import { Info } from "lucide-react";

export function BlindJudgeInfo({ align = "right" }: { align?: "left" | "right" }) {
  return (
    <span className={`ov-info-wrap ov-info-${align}`}>
      <button type="button" className="ov-info-btn" aria-label="How the blind judge works">
        <Info size={14} aria-hidden="true" />
      </button>
      <span className="ov-info-pop" role="tooltip">
        <span className="ov-info-title">How the blind judge works</span>
        <ul className="ov-info-list">
          <li>
            <strong>Cross-family only:</strong> A harness or model family never judges its own
            work (Claude judges Gemini outputs, Gemini judges Claude outputs; self-judge pairs are
            excluded).
          </li>
          <li>
            <strong>Head-to-head vs off:</strong> Each skill or rule run is paired against the off
            baseline on the same task and repeat, with arm labels stripped.
          </li>
          <li>
            <strong>Order-swapped:</strong> Every pair is judged twice in flipped order (A vs B,
            then B vs A). A win or loss counts only when both passes agree; disagreements become a
            tie.
          </li>
          <li>
            <strong>0 to 10 quality score:</strong> Each side is graded 0 to 2 on four criteria
            (public-interface tests, non-tautological assertions, minimal scope, process quality),
            averaged across both passes and scaled to 0 to 10.
          </li>
          <li>
            <strong>Human check:</strong> Calibrated against blind human labels (Cohen&apos;s κ).
          </li>
        </ul>
      </span>
    </span>
  );
}
