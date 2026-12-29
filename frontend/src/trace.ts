import type { AgentEvent } from "./types";

/** Everything the UI shows about one run, built up one event at a time. */
export interface Trace {
  question: string;
  model: string;
  events: AgentEvent[];
  status: "idle" | "running" | "answered" | "unverified" | "stopped";
  answer: string | null;
  stopReason: string | null;
  unsupported: string[];
  toolCalls: number;
  errors: number;
  toolMs: number;
  lastSeq: number;
}

export const emptyTrace: Trace = {
  question: "", model: "", events: [], status: "idle", answer: null, stopReason: null,
  unsupported: [], toolCalls: 0, errors: 0, toolMs: 0, lastSeq: 0,
};

/** Pure reducer: the same events always give the same trace, in any number of replays. */
export function applyEvent(t: Trace, e: AgentEvent): Trace {
  if (e.seq <= t.lastSeq) return t; // a duplicate from a reconnect
  const next: Trace = { ...t, events: [...t.events, e], lastSeq: e.seq };
  switch (e.type) {
    case "run_started":
      return { ...next, question: e.question, model: e.model, status: "running" };
    case "tool_call":
      return { ...next, toolCalls: t.toolCalls + 1 };
    case "tool_result":
      return { ...next, toolMs: t.toolMs + e.ms };
    case "tool_error":
    case "error":
      return { ...next, errors: t.errors + 1 };
    case "final":
      return { ...next, status: e.verified ? "answered" : "unverified", answer: e.answer, unsupported: e.unsupported ?? [] };
    case "stopped":
      return { ...next, status: "stopped", stopReason: e.reason };
    default:
      return next;
  }
}

export const replay = (events: AgentEvent[]): Trace => events.reduce(applyEvent, emptyTrace);

const REASONS: Record<string, string> = {
  too_many_errors: "Stopped after 3 failed steps in a row.",
  step_budget: "Stopped: the step budget ran out before an answer.",
  llm_error: "Stopped: the language model could not be reached.",
  internal_error: "Stopped by an internal error.",
};

export const reasonText = (r: string | null) => (r ? REASONS[r] ?? `Stopped: ${r}` : "");

/** Groups events by agent step, for the timeline. Events without a step go with the step before. */
export function bySteps(events: AgentEvent[]): { step: number; events: AgentEvent[] }[] {
  const groups: { step: number; events: AgentEvent[] }[] = [];
  let current = 0;
  for (const e of events) {
    if (e.type === "run_started") continue;
    const step = "step" in e && typeof e.step === "number" ? e.step : current;
    current = step;
    const last = groups[groups.length - 1];
    if (last && last.step === step) last.events.push(e);
    else groups.push({ step, events: [e] });
  }
  return groups;
}
