export function DiffView({ diff }: { diff: string }) {
  if (!diff || !diff.trim()) {
    return <div className="empty">No code changes recorded.</div>;
  }
  const lines = diff.split("\n");
  return (
    <div className="lb-diff">
      {lines.map((line, i) => {
        let cls = "";
        if (
          line.startsWith("+++") ||
          line.startsWith("---") ||
          line.startsWith("@@") ||
          line.startsWith("diff ")
        ) {
          cls = "hdr";
        } else if (line.startsWith("+")) {
          cls = "add";
        } else if (line.startsWith("-")) {
          cls = "del";
        }
        return (
          <div key={i} className={cls || undefined}>
            {line || " "}
          </div>
        );
      })}
    </div>
  );
}
