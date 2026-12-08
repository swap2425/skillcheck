import type { ReportPayload } from "../types";

// The offline build ships the payload inside <script id="skillcheck-data">. Until the
// server fills it in, the element holds a placeholder that never starts with "{".
function readEmbedded(): ReportPayload | null {
  const text = document.getElementById("skillcheck-data")?.textContent?.trim();
  if (!text?.startsWith("{")) return null;
  try {
    return JSON.parse(text) as ReportPayload;
  } catch {
    return null;
  }
}

export const embeddedData = readEmbedded();
export const OFFLINE = embeddedData !== null;
