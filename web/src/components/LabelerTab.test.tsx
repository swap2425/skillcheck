import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LabelerTab } from "./LabelerTab";

const opt = { tests_first_diff: "+x", redacted_thread: "t", timeline: [] };
const queue = (labeled: number) => ({
  total_judged_pairs: 3,
  labeled_count: labeled,
  target_sample: 3,
  kappa_unlocked: false,
  kappa: { n: 0, kappa: null, raw_agreement: null, status: "" },
  items: ["a", "b", "c"].map((id, i) => ({
    pair_id: id,
    case_id: `case-${id}`,
    existing_label: i < labeled ? { chosen_option: "1", notes: "" } : null,
  })),
});

let calls: string[];
let queueFails = false;

beforeEach(() => {
  calls = [];
  queueFails = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${url}`);
      const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body });
      if (url === "/api/label-queue") return queueFails ? { ok: false, status: 500, json: async () => ({}) } : json(queue(1));
      if (url.startsWith("/api/label-queue/")) {
        const id = decodeURIComponent(url.split("/").pop()!);
        return json({ pair_id: id, case_id: `case-${id}`, prompt: "", option_1: opt, option_2: opt, existing_label: null });
      }
      return json({ saved: true, pair_id: "b", labeled_count: 2, target_sample: 3, kappa_unlocked: false, kappa: { n: 0, kappa: null } });
    })
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const queueFetches = () => calls.filter((c) => c === "GET /api/label-queue").length;

describe("LabelerTab", () => {
  it("jumps to the first unlabeled pair once and refetches the queue once per vote", async () => {
    const onSummary = vi.fn();
    const { rerender } = render(<LabelerTab onLabelChange={() => {}} onSummaryUpdate={onSummary} />);
    await screen.findByText("case-b");
    // Re-rendering with a new callback must not reload or jump anywhere.
    rerender(<LabelerTab onLabelChange={() => {}} onSummaryUpdate={(l, t) => onSummary(l, t)} />);
    expect(queueFetches()).toBe(1);

    await screen.findByText("Option 1", { selector: "h3" });
    fireEvent.keyDown(window, { key: "1" });
    await waitFor(() => expect(queueFetches()).toBe(2));
    await screen.findByText("case-c");
    expect(calls).toContain("POST /api/labels");
    expect(onSummary).toHaveBeenCalledWith(2, 3);
    expect(queueFetches()).toBe(2);
  });

  it("ignores shortcuts with modifiers, repeats, inputs and an open dialog", async () => {
    render(<LabelerTab onLabelChange={() => {}} onSummaryUpdate={() => {}} />);
    await screen.findByText("Option 1", { selector: "h3" });
    fireEvent.keyDown(window, { key: "1", metaKey: true });
    fireEvent.keyDown(window, { key: "1", repeat: true });
    fireEvent.keyDown(screen.getByLabelText(/Reason/), { key: "1" });
    const dialog = document.body.appendChild(document.createElement("div"));
    dialog.setAttribute("aria-modal", "true");
    fireEvent.keyDown(window, { key: "1" });
    dialog.remove();
    await act(async () => {});
    expect(calls.filter((c) => c.startsWith("POST"))).toEqual([]);
  });

  it("shows an error with Retry instead of loading forever", async () => {
    queueFails = true;
    render(<LabelerTab onLabelChange={() => {}} onSummaryUpdate={() => {}} />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("HTTP 500");
    queueFails = false;
    fireEvent.click(screen.getByText("Retry"));
    await screen.findByText("Blind review");
  });
});
