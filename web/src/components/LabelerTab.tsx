import { useCallback, useEffect, useRef, useState } from "react";
import type {
  LabelChoice,
  LabelDeleteResponse,
  LabelPairDetail,
  LabelQueueResponse,
  LabelSaveResponse,
} from "../types";
import { DiffView } from "./DiffView";
import "./labeler.css";

function stepText(label: string, status: string): string {
  if (status === "green") return "tests pass";
  if (status === "red") return "tests fail";
  return label.replace(/^Write\b/, "wrote").replace(/^Edit\b/, "edited");
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as T;
}

const errText = (e: unknown) => (e instanceof Error ? e.message : "request failed");

type DetailState = { status: "loading" } | { status: "error"; message: string } | { status: "ok"; data: LabelPairDetail };

interface LabelerTabProps {
  onLabelChange: () => void;
  onSummaryUpdate: (labeled: number, target: number) => void;
}

export function LabelerTab({ onLabelChange, onSummaryUpdate }: LabelerTabProps) {
  const [queue, setQueue] = useState<LabelQueueResponse | null>(null);
  const [idx, setIdx] = useState(0);
  const [notes, setNotes] = useState("");
  const [subView, setSubView] = useState<"diff" | "thread">("diff");
  const [toast, setToast] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<{ msg: string; retry: () => void } | null>(null);
  const [details, setDetails] = useState<Record<string, DetailState>>({});
  const requested = useRef(new Set<string>());
  const toastTimer = useRef<number | undefined>(undefined);
  // Parents may pass fresh callbacks every render; reloading the queue must not depend on them.
  const callbacks = useRef({ onLabelChange, onSummaryUpdate });
  useEffect(() => {
    callbacks.current = { onLabelChange, onSummaryUpdate };
  });

  const loadQueue = useCallback(async (jumpToFirstUnlabeled = false) => {
    try {
      const data = await request<LabelQueueResponse>("/api/label-queue");
      setQueue(data);
      setProblem(null);
      callbacks.current.onSummaryUpdate(data.labeled_count, data.target_sample);
      if (jumpToFirstUnlabeled) {
        const firstOpen = data.items.findIndex((it) => !it.existing_label);
        if (firstOpen !== -1) setIdx(firstOpen);
      }
    } catch (e) {
      setProblem({ msg: `Could not load the label queue (${errText(e)}).`, retry: () => void loadQueue(jumpToFirstUnlabeled) });
    }
  }, []);

  // Jump to the first unlabeled pair only when the tab opens, never on later refreshes.
  useEffect(() => {
    void loadQueue(true);
  }, [loadQueue]);

  const loadDetail = useCallback(async (pairId: string) => {
    requested.current.add(pairId);
    setDetails((d) => ({ ...d, [pairId]: { status: "loading" } }));
    try {
      const data = await request<LabelPairDetail>(`/api/label-queue/${encodeURIComponent(pairId)}`);
      setDetails((d) => ({ ...d, [pairId]: { status: "ok", data } }));
    } catch (e) {
      requested.current.delete(pairId);
      setDetails((d) => ({ ...d, [pairId]: { status: "error", message: errText(e) } }));
    }
  }, []);

  const items = queue?.items || [];
  const target = queue?.target_sample ?? 0;
  // Stay inside the stratified first `target` pairs until they are all labeled; then allow extras.
  const limit = queue && queue.labeled_count >= target ? items.length : Math.min(target, items.length);
  const safeIdx = Math.max(0, Math.min(limit - 1, idx));
  const current = items[safeIdx];
  const currentId = current?.pair_id;
  const nextId = items[safeIdx + 1]?.pair_id;
  const existingChoice = current?.existing_label?.chosen_option;
  const existingNotes = current?.existing_label?.notes;

  useEffect(() => {
    setNotes(existingNotes || "");
  }, [currentId, existingNotes]);

  // Fetch the shown pair on demand and prefetch the next one.
  useEffect(() => {
    [currentId, nextId].forEach((id) => {
      if (id && !requested.current.has(id)) void loadDetail(id);
    });
  }, [currentId, nextId, loadDetail]);

  useEffect(() => () => window.clearTimeout(toastTimer.current), []);

  const showToast = (msg: string) => {
    setToast(msg);
    window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 1800);
  };

  const submitVote = useCallback(
    async (choice: LabelChoice) => {
      if (!currentId || saving) return;
      setSaving(true);
      setProblem(null);
      try {
        const p = await request<LabelSaveResponse>("/api/labels", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pair_id: currentId, chosen_option: choice, notes }),
        });
        const pick = choice === "tie" ? "Tie" : `Option ${choice}`;
        showToast(
          p.kappa_unlocked
            ? `Saved (${pick}), κ=${p.kappa?.kappa ?? "n/a"}`
            : `Saved (${pick}), ${p.labeled_count}/${p.target_sample} (κ locked until ${p.target_sample})`
        );
        callbacks.current.onSummaryUpdate(p.labeled_count, p.target_sample);
        if (safeIdx + 1 < limit) setIdx(safeIdx + 1);
        await loadQueue(false);
        callbacks.current.onLabelChange();
      } catch (e) {
        setProblem({ msg: `Could not save the label (${errText(e)}).`, retry: () => void submitVote(choice) });
      } finally {
        setSaving(false);
      }
    },
    [currentId, saving, notes, loadQueue, safeIdx, limit]
  );

  const undoCurrent = async () => {
    if (!currentId || !existingChoice || saving) return;
    setSaving(true);
    setProblem(null);
    try {
      const p = await request<LabelDeleteResponse>(`/api/labels/${encodeURIComponent(currentId)}`, { method: "DELETE" });
      showToast("Label removed");
      callbacks.current.onSummaryUpdate(p.labeled_count, p.target_sample);
      await loadQueue(false);
      callbacks.current.onLabelChange();
    } catch (e) {
      setProblem({ msg: `Could not remove the label (${errText(e)}).`, retry: () => void undoCurrent() });
    } finally {
      setSaving(false);
    }
  };

  const next = useCallback(() => setIdx(Math.max(0, Math.min(limit - 1, safeIdx + 1))), [limit, safeIdx]);
  const prev = useCallback(() => setIdx(Math.max(0, Math.min(limit - 1, safeIdx - 1))), [limit, safeIdx]);

  // Instant keyboard shortcuts (zero animation delay per design spec)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.repeat) return;
      const el = e.target as HTMLElement | null;
      if (el?.tagName === "INPUT" || el?.tagName === "TEXTAREA" || el?.tagName === "SELECT") return;
      if (document.querySelector('[aria-modal="true"]')) return;
      const key = e.key.toLowerCase();
      if (key === "1") void submitVote("1");
      else if (key === "2") void submitVote("2");
      else if (key === "t") void submitVote("tie");
      else if (key === "s" || key === "arrowright") next();
      else if (key === "arrowleft") prev();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [submitVote, next, prev]);

  if (!queue) {
    return (
      <div className="section">
        {problem ? (
          <div className="empty" role="alert">
            {problem.msg}{" "}
            <button className="link-btn" onClick={problem.retry}>
              Retry
            </button>
          </div>
        ) : (
          <div className="empty" role="status" aria-live="polite">Loading blind label queue…</div>
        )}
      </div>
    );
  }

  if (!items.length || !current) {
    return (
      <div className="section">
        <div className="empty">
          No judged pairs available yet. Run{" "}
          <span className="mono">skillcheck score --judge cross-family</span> first.
        </div>
      </div>
    );
  }

  const kappa = queue.kappa;
  const kappaText = queue.kappa_unlocked
    ? `Agreement with the judge: κ = ${kappa.kappa} (${Math.round((kappa.raw_agreement || 0) * 100)}% agree, n=${kappa.n})`
    : `Agreement with the judge appears after ${queue.target_sample} labels`;
  const detail = details[current.pair_id];

  return (
    <div className="lb">
      <div>
        <div className="lb-head">
          <div>
            <h2>Blind review</h2>
            <p className="lb-2">Pick the better change. Harness, model and mode are hidden. Tests are shown first.</p>
          </div>
          <div className="lb-prog lb-2">
            <div>
              {queue.labeled_count} of {queue.target_sample} labelled
            </div>
            <div>{kappaText}</div>
          </div>
        </div>

        <div className="lb-nav">
          <div className="lb-nav-l">
            <button className="lb-btn" disabled={safeIdx === 0} onClick={prev}>
              Previous
            </button>
            <span>
              Pair {safeIdx + 1} of {safeIdx < target ? target : items.length}
              {safeIdx >= target ? ", optional extra" : ""}
            </span>
            <button className="lb-btn" disabled={safeIdx >= limit - 1} onClick={next}>
              Next
            </button>
            <span className="lb-id">{current.case_id}</span>
            {existingChoice && (
              <span className="lb-2">Labelled: {existingChoice === "tie" ? "Tie" : `Option ${existingChoice}`}</span>
            )}
          </div>

          <div className="lb-nav-r">
            <div role="group" aria-label="Show">
              <button className={`lb-tab${subView === "diff" ? " on" : ""}`} aria-pressed={subView === "diff"} onClick={() => setSubView("diff")}>
                diff
              </button>
              <button className={`lb-tab${subView === "thread" ? " on" : ""}`} aria-pressed={subView === "thread"} onClick={() => setSubView("thread")}>
                steps
              </button>
            </div>
            {existingChoice && (
              <button className="lb-btn" onClick={undoCurrent} disabled={saving}>
                Undo
              </button>
            )}
          </div>
        </div>

        {problem && (
          <div className="lb-alert" role="alert">
            {problem.msg}{" "}
            <button className="link-btn" onClick={problem.retry}>
              Retry
            </button>
          </div>
        )}

        {detail?.status === "ok" ? (
          <div className="lb-cols">
            {(
              [
                { label: "Option 1", key: "1" as const, opt: detail.data.option_1 },
                { label: "Option 2", key: "2" as const, opt: detail.data.option_2 },
              ] as const
            ).map(({ label, key, opt }) => (
              <div key={key} className="lb-col">
                <h3>{label}</h3>

                <ul className="lb-steps">
                  {opt.timeline.slice(0, 14).map((t, i) => (
                    <li key={i}>
                      <span className={`lb-mk${t.status === "green" ? " ok" : t.status === "red" ? " bad" : ""}`} />
                      {stepText(t.label, t.status)}
                    </li>
                  ))}
                </ul>

                {subView === "diff" ? (
                  <DiffView diff={opt.tests_first_diff} />
                ) : (
                  <div className="lb-thread">{opt.redacted_thread || "(no trajectory)"}</div>
                )}
              </div>
            ))}
          </div>
        ) : detail?.status === "error" ? (
          <div className="empty" role="alert">
            Could not load this pair ({detail.message}).{" "}
            <button className="link-btn" onClick={() => void loadDetail(current.pair_id)}>
              Retry
            </button>
          </div>
        ) : (
          <div className="empty" role="status" aria-live="polite">Loading pair…</div>
        )}

        <div className="lb-foot">
          <input
            type="text"
            className="lb-note"
            aria-label="Reason for your pick (optional)"
            maxLength={500}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Optional one-line reason"
          />
          <div className="lb-votes">
            <button className="lb-btn main" disabled={saving} onClick={() => void submitVote("1")}>
              Option 1 is better (1)
            </button>
            <button className="lb-btn main" disabled={saving} onClick={() => void submitVote("2")}>
              Option 2 is better (2)
            </button>
            <button className="lb-btn" disabled={saving} onClick={() => void submitVote("tie")}>
              Tie (T)
            </button>
            <button className="lb-btn" onClick={next}>
              Skip (S)
            </button>
          </div>
        </div>
      </div>

      {toast && <div className="toast" role="status" aria-live="polite">{toast}</div>}
    </div>
  );
}
