import type { AgentEvent, RunSummary } from "./types";

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  examples: () => fetch("/api/examples").then((r) => json<string[]>(r)),
  runs: () => fetch("/api/runs").then((r) => json<RunSummary[]>(r)),
  start: (question: string, provider: string) =>
    fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, provider }),
    }).then((r) => json<{ id: string; model: string }>(r)),
};

/** Streams a run's events. Returns a function that closes the stream. */
export function streamEvents(id: string, onEvent: (e: AgentEvent) => void, onEnd: () => void): () => void {
  const source = new EventSource(`/api/runs/${id}/events`);
  source.onmessage = (msg) => {
    const event = JSON.parse(msg.data) as AgentEvent;
    onEvent(event);
    if (event.type === "final" || event.type === "stopped") {
      source.close();
      onEnd();
    }
  };
  source.onerror = () => {
    // EventSource reconnects by itself; the reducer drops events it has already seen.
  };
  return () => source.close();
}
