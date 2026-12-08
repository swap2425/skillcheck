import type { ArtifactInfo } from "../types";
import "./results.css";

interface ArtifactCardProps {
  artifact: ArtifactInfo;
  /** Hide the "About this skill/rule" disclosure. */
  compact?: boolean;
}

function oneLineSummary(a: ArtifactInfo): string {
  if (a.kind === "rule" && a.derived_from) {
    return `Same instructions as the ${a.derived_from} skill, loaded into every prompt.`;
  }
  const body = (a.what_it_does || "").trim();
  const desc = (a.when_to_use || "").trim();
  const raw = !body || body.endsWith(":") ? desc || body : body;
  if (!raw) return "";
  const match = raw.match(/^.*?[.!?](?=\s|$)/);
  const first = (match ? match[0] : raw).trim();
  return first.replace(/:+$/, "");
}

export function ArtifactCard({ artifact: a, compact }: ArtifactCardProps) {
  const isRule = a.kind === "rule";
  const isDerivedRule = isRule && Boolean(a.derived_from);
  const summary = oneLineSummary(a);
  const fullSummary = a.what_it_does.trim();
  const showFullSummary = Boolean(
    !isDerivedRule && fullSummary && fullSummary !== summary && !fullSummary.endsWith(":")
  );
  const showWhenToUse = !isRule && Boolean(a.when_to_use.trim());
  const hasDetails =
    showFullSummary ||
    showWhenToUse ||
    a.sections.length > 0 ||
    a.files.length > 0 ||
    a.size_tokens > 0 ||
    Boolean(a.source);

  return (
    <div className="ac">
      <div className="ac-head">
        <span className="ac-name">{a.name}</span>
        <span className={`ac-badge ${isRule ? "rule" : "skill"}`}>
          {isRule ? "Rule · always on" : "Skill · loads on demand"}
        </span>
      </div>
      {summary && <p className="ac-what">{summary}</p>}
      {!compact && hasDetails && (
        <details className="ac-details">
          <summary>{isRule ? "About this rule" : "About this skill"}</summary>
          <dl>
            {showFullSummary && (
              <>
                <dt>Summary</dt>
                <dd>{fullSummary}</dd>
              </>
            )}
            {showWhenToUse && (
              <>
                <dt>Meant for</dt>
                <dd>{a.when_to_use}</dd>
              </>
            )}
            {a.sections.length > 0 && (
              <>
                <dt>Sections</dt>
                <dd>{a.sections.join(", ")}</dd>
              </>
            )}
            {a.files.length > 0 && (
              <>
                <dt>Files</dt>
                <dd className="ac-mono">{a.files.join(", ")}</dd>
              </>
            )}
            {a.size_tokens > 0 && (
              <>
                <dt>Size</dt>
                <dd>~{a.size_tokens.toLocaleString()} tokens</dd>
              </>
            )}
            {a.source && (
              <>
                <dt>Source</dt>
                <dd className="ac-mono">{a.source}</dd>
              </>
            )}
          </dl>
        </details>
      )}
    </div>
  );
}
